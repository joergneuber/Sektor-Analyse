"""Five-part Trading-Radar renderer and run-bound technical annex.

This module is deliberately downstream of the existing legacy report pipeline:
all existing trading rules and legacy validators run before the final render.
It only changes report presentation and packages source evidence; it does not
calculate or qualify trading setups.
"""
from __future__ import annotations

import csv
import datetime as dt
import hashlib
import io
import json
import os
import re
import sqlite3
import zipfile
from pathlib import Path
from typing import Any, Mapping
from zoneinfo import ZoneInfo

FIVE_SECTION_NAMES = (
    "Gesamtmarkt und Marktregime",
    "Relative Stärke und Kapitalrotation",
    "Thesen, Szenarien und Vorschau",
    "Technische Kandidaten und Trading",
    "Portfolio-Auswirkung",
)
LEGACY_SECTION_NAMES = (
    "Trading-Radar", "Thesen-Update", "Ereignisradar", "Assetklassenvergleich",
    "Technische Kandidaten", "Portfolio & Risiko", "MSCI-Vergleich", "Daten-/Prüfanhang",
)
LEGACY_HEADER_RE = re.compile(
    r"(?im)^[ \t]*(?:#{1,6}[ \t]*)?(?P<number>[1-8])[ \t]*[.·][ \t]*(?P<title>[^\r\n]+?)[ \t]*$"
)
FIVE_HEADER_RE = re.compile(
    r"(?im)^[ \t]*(?:#{1,6}[ \t]*)?(?P<number>[1-5])[ \t]*[.·][ \t]*"
    r"(?P<title>Gesamtmarkt und Marktregime|Relative Stärke und Kapitalrotation|"
    r"Thesen, Szenarien und Vorschau|Technische Kandidaten und Trading|Portfolio-Auswirkung)[ \t]*$"
)
EVENTS_BEGIN = "[[TRADING_RADAR_EVENTS_BEGIN]]"
EVENTS_END = "[[TRADING_RADAR_EVENTS_END]]"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _legacy_sections(report: str) -> tuple[dict[int, str], str]:
    text = str(report or "")
    matches = [m for m in LEGACY_HEADER_RE.finditer(text)
               if int(m.group("number")) <= 8
               and m.group("title").strip().casefold() == LEGACY_SECTION_NAMES[int(m.group("number")) - 1].casefold()]
    sections: dict[int, str] = {}
    for match in matches:
        number = int(match.group("number"))
        if number in sections:
            raise ValueError(f"Legacy-Abschnitt {number} mehrfach vorhanden")
        later = next((m.start() for m in matches if m.start() > match.start()), len(text))
        sections[number] = text[match.end():later].strip("\r\n ")
    missing = [n for n in range(1, 9) if n not in sections]
    if missing:
        raise ValueError("Legacy-Bericht unvollständig; fehlende Abschnitte: " + ", ".join(map(str, missing)))
    # Text before section 1 is preserved as preamble; trailing appendices after
    # section 8 are collected separately by the caller through the source text.
    return sections, text


def _csv_rows(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    raw = path.read_text(encoding="utf-8-sig")
    sample = raw[:8192]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=";,|\t")
    except csv.Error:
        dialect = csv.excel
    reader = csv.DictReader(io.StringIO(raw), dialect=dialect)
    headers = [str(x or "").strip() for x in (reader.fieldnames or [])]
    # Google Sheets exports can append empty trailing columns. Trim only those
    # columns; an empty interior header or duplicate named column is invalid.
    while headers and not headers[-1]:
        headers.pop()
    if not headers or any(not h for h in headers) or len(headers) != len(set(headers)):
        raise ValueError(f"Ungültige CSV-Kopfzeile: {path.name}")
    rows = []
    for row in reader:
        normalized = {header: ("" if row.get(header) is None else str(row.get(header))) for header in headers}
        if any(value.strip() for value in normalized.values()):
            rows.append(normalized)
    return headers, rows


def _date_value(value: Any) -> dt.date | None:
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    raw = str(value or "").strip()
    if not raw:
        return None
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%d/%m/%Y", "%Y/%m/%d", "%m/%d/%Y"):
        try:
            return dt.datetime.strptime(raw[:10], fmt).date()
        except ValueError:
            pass
    # Google Sheets UNFORMATTED_VALUE and Excel exports may represent dates
    # as serial numbers (base 1899-12-30). Only plausible calendar serials are
    # interpreted; ordinary numeric position values remain numeric.
    if re.fullmatch(r"\d+(?:\.\d+)?", raw):
        try:
            serial = float(raw)
            if 30000 <= serial <= 60000:
                return (dt.datetime(1899, 12, 30) + dt.timedelta(days=serial)).date()
        except (OverflowError, ValueError):
            pass
    # ISO timestamps are accepted only when they explicitly contain a date.
    try:
        return dt.datetime.fromisoformat(raw.replace("Z", "+00:00")).date()
    except ValueError:
        return None


def _calendar_sessions(ticker: str, start: dt.date, end: dt.date) -> list[dt.date]:
    """Use the repository's existing ticker-to-exchange calendar contract."""
    import historical_ohlcv as history
    symbol = str(ticker or "").strip().upper()
    calendar_name = history._calendar_name_for_ticker(symbol)
    if not calendar_name:
        raise ValueError(f"Kein verifizierter Handelskalender für {symbol or '<ohne Ticker>'}")
    if calendar_name == "24/7":
        return [start + dt.timedelta(days=i) for i in range((end - start).days + 1)]
    if calendar_name == "24/5":
        excluded = set(history.NON_TRADING_SESSIONS_BY_CALENDAR.get(calendar_name, ()))
        return [d.date() for d in __import__("pandas").bdate_range(start=start, end=end)
                if d.date().isoformat() not in excluded]
    values = history._calendar_session_dates(calendar_name, start.isoformat(), end.isoformat())
    return [dt.date.fromisoformat(value) for value in values]


def _last_completed_sessions(ticker: str, report_date: dt.date, as_of: dt.datetime, count: int = 10) -> list[dt.date]:
    import historical_ohlcv as history
    symbol = str(ticker or "").strip().upper()
    calendar_name = history._calendar_name_for_ticker(symbol)
    if not calendar_name:
        raise ValueError(f"Kein verifizierter Handelskalender für {symbol or '<ohne Ticker>'}")
    start = report_date - dt.timedelta(days=45)
    sessions = _calendar_sessions(symbol, start, report_date)
    if calendar_name not in {"24/5", "24/7"}:
        import exchange_calendars as xc
        cal = xc.get_calendar(calendar_name)
        completed = []
        now_utc = as_of.astimezone(dt.timezone.utc)
        for session in sessions:
            close = cal.session_close(__import__("pandas").Timestamp(session))
            if close.tzinfo is None:
                close = close.tz_localize("UTC")
            else:
                close = close.tz_convert("UTC")
            if close.to_pydatetime() <= now_utc:
                completed.append(session)
        sessions = completed
    else:
        # For continuous markets, a daily session is complete only after the
        # report's local date has ended. The current date is not presumed closed.
        if as_of.date() <= report_date:
            sessions = [d for d in sessions if d < as_of.date()]
    if len(sessions) < count:
        raise ValueError(f"Nur {len(sessions)} abgeschlossene Handelstage für {symbol} verfügbar; benötigt {count}")
    return sessions[-count:]


def select_recent_closed_positions(
    rows: list[dict[str, str]], *, report_date: dt.date, as_of: dt.datetime | None = None,
    session_count: int = 10,
) -> tuple[list[dict[str, str]], list[str], dict[str, list[str]]]:
    now = as_of or dt.datetime.now(dt.timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=dt.timezone.utc)
    grouped: dict[str, list[dict[str, str]]] = {}
    errors: list[str] = []
    session_map: dict[str, list[str]] = {}
    sessions_by_calendar: dict[str, tuple[list[dt.date] | None, str | None]] = {}
    import historical_ohlcv as history
    for row in rows:
        ticker = str(row.get("Ticker", "")).strip().upper()
        exit_date = _date_value(row.get("Ausstiegsdatum") or row.get("Exit_Date") or row.get("Ausstieg Datum"))
        if not ticker or exit_date is None:
            errors.append(f"Geschlossene Position ohne eindeutigen Ticker/Ausstiegsdatum: {row!r}")
            continue
        calendar_name = history._calendar_name_for_ticker(ticker)
        if calendar_name not in sessions_by_calendar:
            try:
                sessions_by_calendar[calendar_name] = (
                    _last_completed_sessions(ticker, report_date, now, session_count), None,
                )
            except Exception as exc:
                sessions_by_calendar[calendar_name] = (None, f"{type(exc).__name__}: {exc}")
        sessions, calendar_error = sessions_by_calendar[calendar_name]
        if calendar_error or sessions is None:
            errors.append(f"Handelskalender {ticker} nicht verifizierbar: {calendar_error or 'unbekannter Fehler'}")
            continue
        session_map[ticker] = [d.isoformat() for d in sessions]
        if exit_date in set(sessions):
            grouped.setdefault(ticker, []).append(row)
    selected = [row for ticker_rows in grouped.values() for row in ticker_rows]
    # Stable source ordering is retained; no sorting or deduplication.
    selected_ids = {id(row) for row in selected}
    selected_ordered = [row for row in rows if id(row) in selected_ids]
    return selected_ordered, errors, session_map


def _position_identity_key(row: Mapping[str, Any]) -> tuple[str, ...] | None:
    for field in ("Trade-ID", "Trade_ID", "Position-ID", "Position_ID", "Positions-ID", "ID", "Nr."):
        value = str(row.get(field, "")).strip()
        if value:
            return ("ROW_ID", field.casefold(), value.casefold())
    ticker = str(row.get("Ticker", "")).strip().casefold()
    entry = _date_value(row.get("Einstiegsdatum"))
    if not ticker or entry is None:
        return None
    direction = str(row.get("Richtung", "")).strip().casefold()
    entry_price = _normalize_comparison_value(row.get("Einstieg"))
    exit_date = _date_value(row.get("Ausstiegsdatum") or row.get("Exit_Date") or row.get("Ausstieg Datum"))
    if exit_date is not None:
        exit_price = _normalize_comparison_value(row.get("Ausstiegskurs"))
        return ("CLOSED", ticker, entry.isoformat(), exit_date.isoformat(), direction, entry_price, exit_price)
    return ("OPEN", ticker, entry.isoformat(), direction, entry_price)


def _identity_errors(rows: list[dict[str, str]], label: str) -> list[str]:
    errors = []
    seen: dict[tuple[str, ...], int] = {}
    for index, row in enumerate(rows, start=1):
        key = _position_identity_key(row)
        if key is None:
            errors.append(f"{label} Zeile {index}: Positionsidentität nicht identifizierbar")
            continue
        seen[key] = seen.get(key, 0) + 1
    duplicates = ["|".join(key) for key, amount in seen.items() if amount > 1]
    if duplicates:
        errors.append(f"{label}: doppelte Positionsschlüssel: " + ", ".join(duplicates))
    return errors


def _find_input(inputs: Mapping[str, Any], key_fragment: str, fallback_names: tuple[str, ...] = ()) -> Path | None:
    for key, value in (inputs or {}).items():
        if key_fragment.casefold() in str(key).casefold() and value:
            path = Path(str(value))
            if path.is_file():
                return path
    for name in fallback_names:
        path = Path(name)
        if path.is_file():
            return path
    return None


def _json_candidate_count(raw: bytes) -> tuple[int, dict[str, dict[str, int]], dict[str, Any]]:
    payload = json.loads(raw.decode("utf-8-sig"))
    if not isinstance(payload, dict) or not isinstance(payload.get("candidates"), list):
        raise ValueError("Trade-Story-JSON enthält keine candidates-Liste")
    candidates = payload["candidates"]
    status_fields = ("trade_story_status", "normal_setup_status", "hebeltrader_status",
                     "final_setup_status", "portfolio_status", "hebeltrader_universe_only_status")
    statuses: dict[str, dict[str, int]] = {}
    for field in status_fields:
        counts: dict[str, int] = {}
        for item in candidates:
            status = str(item.get(field, "NICHT ANGEGEBEN")) if isinstance(item, dict) else "UNGÜLTIGER_DATENSATZ"
            counts[status] = counts.get(status, 0) + 1
        statuses[field] = counts
    return len(candidates), statuses, payload


def _xlsx_sheet_records_from_bytes(raw: bytes, sheet_name: str, *, fallback_first_sheet: bool = False) -> list[dict[str, Any]]:
    try:
        import openpyxl
    except ImportError as exc:
        raise RuntimeError("openpyxl für Positions-Originalquellen nicht verfügbar") from exc
    workbook = openpyxl.load_workbook(io.BytesIO(raw), data_only=True, read_only=True)
    try:
        if sheet_name in workbook.sheetnames:
            worksheet = workbook[sheet_name]
        elif fallback_first_sheet and workbook.sheetnames:
            worksheet = workbook[workbook.sheetnames[0]]
        else:
            raise ValueError(f"Erforderlicher Tabellenreiter fehlt: {sheet_name}")
        rows = list(worksheet.iter_rows(values_only=True))
        header_index = next((index for index, row in enumerate(rows[:5])
                             if "Ticker" in [str(value or "").strip() for value in row]), None)
        if header_index is None:
            raise ValueError(f"Tab {sheet_name} enthält keine erkennbare Ticker-Kopfzeile")
        headers = [str(value or "").strip() for value in rows[header_index]]
        while headers and not headers[-1]:
            headers.pop()
        if not headers or any(not item for item in headers) or len(headers) != len(set(headers)):
            raise ValueError(f"Tab {sheet_name} hat ungültige Spaltenüberschriften")
        result = []
        for row in rows[header_index + 1:]:
            values = list(row[:len(headers)])
            values += [None] * (len(headers) - len(values))
            record = {key: ("" if value is None else str(value)) for key, value in zip(headers, values)}
            if any(value.strip() for value in record.values()) and record.get("Ticker", "").strip() and record.get("Ticker") != "ANLEITUNG":
                result.append(record)
        return result
    finally:
        workbook.close()


def _xlsx_master_position_rows_from_bytes(raw: bytes) -> dict[str, list[dict[str, Any]]]:
    return {
        "open_positions": _xlsx_sheet_records_from_bytes(raw, "Offene Positionen+Check"),
        "closed_positions": _xlsx_sheet_records_from_bytes(raw, "Geschlossene Positionen"),
    }


def _xlsx_master_position_rows(path: Path) -> dict[str, list[dict[str, Any]]]:
    return _xlsx_master_position_rows_from_bytes(Path(path).read_bytes())


def _xlsx_position_rows_from_bytes(raw: bytes) -> list[dict[str, Any]]:
    return _xlsx_sheet_records_from_bytes(raw, "Offene_Positionen", fallback_first_sheet=True)


def _xlsx_position_rows(path: Path) -> list[dict[str, Any]]:
    return _xlsx_position_rows_from_bytes(Path(path).read_bytes())

def _position_identity_set(rows: list[dict[str, Any]]) -> set[tuple[str, ...]]:
    identities = set()
    for row in rows:
        key = _position_identity_key(row)
        if key is not None:
            identities.add(key)
    return identities


def _normalize_comparison_value(value: Any) -> str:
    if value is None or str(value).strip() == "":
        return ""
    parsed_date = _date_value(value)
    if parsed_date is not None:
        return parsed_date.isoformat()
    raw = str(value).strip()
    try:
        from decimal import Decimal, InvalidOperation
        number = Decimal(raw.replace("%", "").replace(",", "."))
        if number.is_finite():
            return format(number.normalize(), "f")
    except (InvalidOperation, ValueError):
        pass
    return re.sub(r"\s+", " ", raw).casefold()


def _compare_primary_export_fields(primary: list[dict[str, Any]], exported: list[dict[str, Any]]) -> list[dict[str, str]]:
    primary_map = {}
    exported_map = {}
    for row in primary:
        identity = _position_identity_key(row)
        if identity is not None:
            primary_map[identity] = row
    for row in exported:
        identity = _position_identity_key(row)
        if identity is not None:
            exported_map[identity] = row
    differences = []
    for identity in sorted(set(primary_map) & set(exported_map)):
        left, right = primary_map[identity], exported_map[identity]
        for field in sorted(set(left) & set(right)):
            if _normalize_comparison_value(left.get(field)) != _normalize_comparison_value(right.get(field)):
                differences.append({
                    "ticker": str(left.get("Ticker", "")),
                    "entry_date": (_date_value(left.get("Einstiegsdatum")).isoformat()
                                   if _date_value(left.get("Einstiegsdatum")) else ""),
                    "field": field,
                    "primary": str(left.get(field, "")), "export": str(right.get(field, "")),
                })
    return differences


def _open_position_identity_key(row: Mapping[str, Any]) -> tuple[str, ...] | None:
    ticker = str(row.get("Ticker", "")).strip().casefold()
    entry = _date_value(row.get("Einstiegsdatum"))
    if not ticker or entry is None:
        return None
    direction = str(row.get("Richtung", "")).strip().casefold()
    entry_price = _normalize_comparison_value(row.get("Einstieg"))
    return ("OPEN", ticker, entry.isoformat(), direction, entry_price)


def _compare_secondary_positions(primary: list[dict[str, Any]], secondary: list[dict[str, Any]]) -> dict[str, Any]:
    primary_map = {}
    secondary_map = {}
    for row in primary:
        identity = _open_position_identity_key(row)
        if identity is not None:
            primary_map[identity] = row
    for row in secondary:
        identity = _open_position_identity_key(row)
        if identity is not None:
            secondary_map[identity] = row
    identities_match = set(primary_map) == set(secondary_map)
    field_differences = []
    aliases = {
        "Aktueller_Kurs": ("Aktueller_Kurs", "Aktueller Kurs"),
        "Performance_Seit_Einstieg%": ("Performance_Seit_Einstieg%", "Performance seit Einstieg %"),
        "Einstieg": ("Einstieg", "Einstiegskurs"),
        "Stop": ("Stop",),
        "TP1": ("TP1",), "TP2": ("TP2",),
        "Sektor": ("Sektor",), "Markt": ("Markt",), "Waehrung": ("Waehrung",),
        "Richtung": ("Richtung",), "Name": ("Name",),
    }
    for identity in sorted(set(primary_map) & set(secondary_map)):
        left, right = primary_map[identity], secondary_map[identity]
        for field, names in aliases.items():
            primary_key = next((name for name in names if name in left), None)
            secondary_key = next((name for name in names if name in right), None)
            # Compare only fields represented in both source schemas. A field
            # absent from the master export (e.g. legacy TP1/TP2 columns) is not
            # a discrepancy and must never be copied into the authoritative row.
            if not primary_key or not secondary_key:
                continue
            primary_value = left.get(primary_key, "")
            secondary_value = right.get(secondary_key, "")
            if _normalize_comparison_value(primary_value) != _normalize_comparison_value(secondary_value):
                field_differences.append({
                    "ticker": str(left.get("Ticker", "")), "entry_date": identity[2], "field": field,
                    "primary": str(primary_value), "secondary": str(secondary_value),
                })
    return {
        "status": "IDENTITIES_MATCH" if identities_match else "IDENTITIES_DIFFER",
        "primary_count": len(primary), "secondary_count": len(secondary),
        "only_primary": sorted(set(primary_map) - set(secondary_map)),
        "only_secondary": sorted(set(secondary_map) - set(primary_map)),
        "field_differences": field_differences,
        "authority": "Offene Positionen+Check.xlsx (Google-Drive-Master)",
        "secondary_role": "Plausibilitätsquelle; überschreibt keine Primärwerte",
    }


def _sqlite_evidence_metadata(path: Path) -> list[dict[str, Any]]:
    uri = f"file:{Path(path).resolve().as_posix()}?mode=ro"
    connection = sqlite3.connect(uri, uri=True)
    try:
        tables = connection.execute(
            "SELECT name, sql FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ).fetchall()
        result = []
        for name, create_sql in tables:
            if not re.search(r"(?i)(ohlcv|quality|bar|candle|price)", str(name)):
                continue
            escaped = str(name).replace('"', '""')
            count = connection.execute(f'SELECT COUNT(*) FROM "{escaped}"').fetchone()[0]
            result.append({"table": str(name), "row_count": int(count), "create_sql": create_sql})
        return result
    finally:
        connection.close()


def build_technical_annex(
    *, report_text: str, input_files: Mapping[str, Any], output_dir: Path,
    report_date: dt.date | None = None, run_id: str | None = None,
    commit_sha: str | None = None, closed_csv: Path | None = None,
) -> dict[str, Any]:
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    report_date = report_date or dt.datetime.now(ZoneInfo("Europe/Berlin")).date()
    as_of = dt.datetime.now(dt.timezone.utc)
    open_path = _find_input(input_files, "Offene Positionen+Check.csv")
    master_xlsx_path = _find_input(input_files, "Offene Positionen+Check.xlsx")
    secondary_open_path = _find_input(input_files, "Offene_Positionen.xlsx")
    closed_path = closed_csv if closed_csv and Path(closed_csv).is_file() else Path("Geschlossene Positionen_Tab2.csv")
    json_path = _find_input(input_files, "Trade_Story_Universum", tuple(str(p) for p in Path.cwd().glob("Trade_Story_Universum*.json")))
    raw_csv_path = _find_input(input_files, "Trade_Story_Setup_Rohuniversum", tuple(str(p) for p in Path.cwd().glob("Trade_Story_Setup_Rohuniversum*.csv")))

    missing_sources = []
    effective_run_id = str(run_id or os.getenv("GITHUB_RUN_ID", ""))
    effective_commit = str(commit_sha or os.getenv("GITHUB_SHA", ""))
    if not effective_run_id:
        missing_sources.append("GitHub-Workflow-Run-ID")
    if not re.fullmatch(r"[0-9a-fA-F]{40}", effective_commit):
        missing_sources.append("Git-Commit-SHA")
    if not open_path:
        missing_sources.append("Offene Positionen+Check.csv (aktueller Tab 1 Export)")
    if not master_xlsx_path:
        missing_sources.append("Offene Positionen+Check.xlsx (Originalexport des autoritativen Google-Drive-Masters mit beiden Tabs)")
    if not secondary_open_path:
        missing_sources.append("Offene_Positionen.xlsx (sekundäre Original-/Plausibilitätsquelle)")
    if not closed_path.is_file():
        missing_sources.append("Geschlossene Positionen_Tab2.csv (vollständiger aktueller Tab 2 Export)")
    if not json_path:
        missing_sources.append("Trade_Story_Universum*.json Originalquelle")
    if not raw_csv_path:
        missing_sources.append("Trade_Story_Setup_Rohuniversum*.csv Originalquelle")

    open_csv_headers, open_csv_rows = _csv_rows(open_path) if open_path else ([], [])
    closed_csv_headers, closed_csv_rows = _csv_rows(Path(closed_path)) if Path(closed_path).is_file() else ([], [])
    master_xlsx_bytes = master_xlsx_path.read_bytes() if master_xlsx_path else b""
    if master_xlsx_bytes:
        master_positions = _xlsx_master_position_rows_from_bytes(master_xlsx_bytes)
        open_rows = master_positions["open_positions"]
        closed_rows = master_positions["closed_positions"]
        if _position_identity_set(open_rows) != _position_identity_set(open_csv_rows):
            errors = ["Offene Positionen+Check.xlsx und Tab-1-CSV haben abweichende Positionsidentitäten"]
        else:
            errors = []
        if _position_identity_set(closed_rows) != _position_identity_set(closed_csv_rows):
            errors.append("Offene Positionen+Check.xlsx und Tab-2-CSV haben abweichende Positionsidentitäten")
        open_export_differences = _compare_primary_export_fields(open_rows, open_csv_rows)
        closed_export_differences = _compare_primary_export_fields(closed_rows, closed_csv_rows)
        if open_export_differences:
            errors.append("Tab-1-CSV-Feldwerte weichen vom autoritativen Master-XLSX ab")
        if closed_export_differences:
            errors.append("Tab-2-CSV-Feldwerte weichen vom autoritativen Master-XLSX ab")
    else:
        open_export_differences = []
        closed_export_differences = []
        open_rows = []
        closed_rows = []
        errors = ["Autoritativer Google-Drive-Master-XLSX fehlt; CSV-Exporte werden nicht als Positionsquelle ersatzweise verwendet"]
    errors.extend(_identity_errors(open_rows, "Offene Positionen"))
    errors.extend(_identity_errors(closed_rows, "Geschlossene Positionen"))
    secondary_open_rows: list[dict[str, Any]] = []
    secondary_open_comparison: dict[str, Any] = {"status": "NOT_AVAILABLE"}
    if secondary_open_path:
        try:
            secondary_open_rows = _xlsx_position_rows(secondary_open_path)
            errors.extend(_identity_errors(secondary_open_rows, "Sekundäre offene Positionen"))
            secondary_open_comparison = _compare_secondary_positions(open_rows, secondary_open_rows)
            if secondary_open_comparison.get("status") != "IDENTITIES_MATCH":
                errors.append("Sekundäre Positions-Plausibilitätsquelle hat abweichende Positionsidentitäten")
        except Exception as exc:
            errors.append(f"Sekundäre Positions-Plausibilitätsquelle nicht verifizierbar: {type(exc).__name__}: {exc}")
            secondary_open_comparison = {"status": "UNVERIFIABLE", "error": f"{type(exc).__name__}: {exc}"}
    selected_closed, calendar_errors, session_map = select_recent_closed_positions(
        closed_rows, report_date=report_date, as_of=as_of, session_count=10,
    ) if closed_rows else ([], [], {})
    errors.extend(calendar_errors)

    json_bytes = json_path.read_bytes() if json_path else b""
    raw_csv_bytes = raw_csv_path.read_bytes() if raw_csv_path else b""
    candidate_count = 0
    candidate_statuses: dict[str, int] = {}
    if json_bytes:
        candidate_count, candidate_statuses, _ = _json_candidate_count(json_bytes)
    raw_csv_rows = 0
    raw_csv_headers: list[str] = []
    if raw_csv_bytes:
        text = raw_csv_bytes.decode("utf-8-sig")
        reader = csv.reader(io.StringIO(text), delimiter=";" if text.count(";") >= text.count(",") else ",")
        raw_csv_headers = next(reader, [])
        raw_csv_rows = sum(1 for row in reader if any(str(value).strip() for value in row))

    # The current daily report itself contains the complete Hebeltrader
    # NICHT-HANDELBAR status group. Preserve that exact section as run-bound
    # evidence when no separate raw export is supplied; these are non-A
    # candidates, not missing A-candidates and not trade approvals.
    nontradable_source = _find_input(input_files, "NICHT_HANDELBAR_168")
    nontradable_count = 0
    nontradable_bytes = b""
    nontradable_status_valid = False
    nontradable_archive_path = None
    nontradable_source_type = None
    if nontradable_source:
        nontradable_bytes = nontradable_source.read_bytes()
        try:
            nontradable_count, nontradable_status_valid = _nontradable_records_valid(
                nontradable_bytes, nontradable_source.suffix,
            )
            nontradable_archive_path = f"original_sources/{nontradable_source.name}"
            nontradable_source_type = "separate_original_export"
            if not nontradable_status_valid:
                errors.append("168er Originalquelle enthält nicht ausschließlich explizit NICHT HANDELBAR markierte Datensätze mit eindeutiger Setup-ID")
        except Exception as exc:
            errors.append(f"168er Originalquelle nicht parsebar: {type(exc).__name__}: {exc}")
    else:
        report_block = _extract_nontradable_report_block(report_text)
        nontradable_count, nontradable_status_valid = _nontradable_report_block_valid(report_block)
        if report_block and nontradable_status_valid:
            nontradable_bytes = report_block.encode("utf-8")
            nontradable_archive_path = "evidence/nontradable_candidates_from_current_report_section_5.txt"
            nontradable_source_type = "current_report_section_5"
        else:
            missing_sources.append(
                "Aktueller Tagesbericht enthält keine vollständige, eindeutig identifizierbare "
                "NICHT-HANDELBAR-Statusgruppe mit 168 Datensätzen"
            )
            if report_block:
                errors.append(
                    f"NICHT-HANDELBAR-Statusgruppe im aktuellen Bericht ist unvollständig oder ungültig: "
                    f"{nontradable_count}/168 Datensätze; eindeutige Setup-ID/Quelle/Quellzeile und Status erforderlich"
                )

    source_files: dict[str, bytes] = {}
    if open_path:
        source_files[f"original_sources/{open_path.name}"] = open_path.read_bytes()
    if master_xlsx_path:
        source_files[f"original_sources/{master_xlsx_path.name}"] = master_xlsx_bytes
    if secondary_open_path:
        source_files[f"original_sources/{secondary_open_path.name}"] = secondary_open_path.read_bytes()
    if closed_path.is_file():
        source_files[f"original_sources/{Path(closed_path).name}"] = Path(closed_path).read_bytes()
    if json_bytes:
        source_files[f"original_sources/{json_path.name}"] = json_bytes
    if raw_csv_bytes:
        source_files[f"original_sources/{raw_csv_path.name}"] = raw_csv_bytes
    if nontradable_bytes and nontradable_archive_path:
        source_files[nontradable_archive_path] = nontradable_bytes

    external_evidence_files = []
    evidence_candidates: dict[str, Path] = {}
    for key, value in (input_files or {}).items():
        if not value or not re.search(r"(?i)(ohlcv|quality|run_evidence|market_snapshot|provenance)", str(key)):
            continue
        candidate = Path(str(value))
        if candidate.is_file():
            evidence_candidates[candidate.name] = candidate
    for name in ("historical_ohlcv.sqlite", "ohlcv_quality_registry.csv", "historical_ohlcv_universe.json"):
        candidate = Path.cwd() / name
        if candidate.is_file():
            evidence_candidates[candidate.name] = candidate
    for name, candidate in sorted(evidence_candidates.items()):
        record = {
            "path": str(candidate), "filename": name,
            "size_bytes": candidate.stat().st_size,
            "sha256": sha256_file(candidate), "embedded": False,
        }
        if candidate.suffix.lower() in {".sqlite", ".db"}:
            try:
                record["sqlite_tables"] = _sqlite_evidence_metadata(candidate)
            except Exception as exc:
                record["sqlite_error"] = f"{type(exc).__name__}: {exc}"
                errors.append(f"SQLite-/OHLCV-Beleg nicht lesbar: {candidate} ({type(exc).__name__}: {exc})")
        # Compact quality/provenance exports are included verbatim. Large
        # SQLite research stores are fingerprinted but not duplicated into the
        # report sidecar; their run-bound hash remains independently checkable.
        if candidate.stat().st_size <= 25 * 1024 * 1024:
            archive_name = f"evidence/source_{name}"
            source_files[archive_name] = candidate.read_bytes()
            record["archive_path"] = archive_name
            record["embedded"] = True
        external_evidence_files.append(record)

    # Preserve the report's old technical appendix as separate source evidence.
    # The 168 non-tradable rows are preserved verbatim from the explicit current
    # report block above; this legacy appendix is not used as a substitute.
    legacy_appendix = ""
    try:
        sections, _ = _legacy_sections(report_text)
        legacy_appendix = sections.get(8, "")
    except ValueError:
        pass

    position_payload = {
        "open_positions": open_rows,
        "closed_positions": closed_rows,
        "main_report_closed_positions_last_10_trading_days": selected_closed,
        "closed_position_calendar_sessions_by_ticker": session_map,
    }
    files: dict[str, bytes] = {
        "positions/positions.json": (json.dumps(position_payload, ensure_ascii=False, indent=2, default=str) + "\n").encode("utf-8"),
        "evidence/legacy_data_quality_appendix.txt": legacy_appendix.encode("utf-8"),
    }
    files.update(source_files)
    input_records = []
    for archive_name, content in sorted(files.items()):
        input_records.append({"path": archive_name, "size_bytes": len(content), "sha256": sha256_bytes(content)})

    manifest = {
        "artifact_type": "trading-radar-technical-annex",
        "schema_version": 1,
        "run_id": str(run_id or os.getenv("GITHUB_RUN_ID", "LOCAL_UNBOUND")),
        "commit_sha": str(commit_sha or os.getenv("GITHUB_SHA", "UNVERIFIED")),
        "branch": os.getenv("GITHUB_REF_NAME", "main"),
        "report_date": report_date.isoformat(),
        "created_at_utc": as_of.isoformat(),
        "source_files": input_records,
        "external_evidence_files": external_evidence_files,
        "record_counts": {
            "open_positions": len(open_rows),
            "open_positions_csv_export": len(open_csv_rows),
            "secondary_open_positions": len(secondary_open_rows),
            "closed_positions_full_history": len(closed_rows),
            "closed_positions_csv_export": len(closed_csv_rows),
            "closed_positions_main_report_10_trading_days": len(selected_closed),
            "trade_story_candidates": candidate_count,
            "raw_universe_csv_rows": raw_csv_rows,
            "historical_nontradable_expected": 168,
            "historical_nontradable_present": nontradable_count,
        },
        "candidate_status_counts": candidate_statuses,
        "secondary_open_positions_comparison": secondary_open_comparison,
        "historical_nontradable_source": {
            "archive_path": nontradable_archive_path,
            "source_type": nontradable_source_type,
            "source_description": (
                "Exakter NICHT-HANDELBAR-Block aus Abschnitt 5 des aktuellen Tagesberichts"
                if nontradable_source_type == "current_report_section_5"
                else "Separate Originalexportdatei" if nontradable_source_type else None
            ),
            "identity_fields": ["Asset/Ticker", "Setup-ID", "Quelle", "Quellzeile"],
            "record_count": nontradable_count,
            "status_and_unique_identity_valid": nontradable_status_valid,
        },
        "primary_csv_export_comparison": {
            "open_positions_field_differences": open_export_differences,
            "closed_positions_field_differences": closed_export_differences,
            "status": "MATCH" if not open_export_differences and not closed_export_differences else "DIFFER",
        },
        "raw_universe_csv_columns": raw_csv_headers,
        "missing_sources": missing_sources,
        "validation_errors": errors,
        "completeness_status": "COMPLETE" if not missing_sources and not errors and nontradable_count == 168 else "INCOMPLETE",
        "scope": "Original Trade-Story JSON/CSV are copied byte-for-byte; the 168 non-A Hebeltrader NICHT-HANDELBAR rows are preserved from the current report section 5 when no separate raw export is supplied; position rows come from the current authoritative Google Drive master export.",
    }
    manifest_bytes = (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    archive_path = output_dir / f"Trading_Radar_Anlage({report_date.isoformat()}).zip"
    temp_path = archive_path.with_suffix(archive_path.suffix + ".tmp")
    with zipfile.ZipFile(temp_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        archive.writestr("manifest.json", manifest_bytes)
        for name, content in sorted(files.items()):
            archive.writestr(name, content)
    os.replace(temp_path, archive_path)
    manifest["archive_filename"] = archive_path.name
    manifest["archive_sha256"] = sha256_file(archive_path)
    manifest["archive_size_bytes"] = archive_path.stat().st_size
    return {"path": str(archive_path), "manifest": manifest, "sha256": manifest["archive_sha256"]}


def _canonical_row_key(row: Mapping[str, Any]) -> str:
    return json.dumps(dict(row), ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def _extract_nontradable_report_block(report_text: str) -> str:
    """Return the exact NICHT-HANDELBAR block from section 5 of this report."""
    try:
        sections, _ = _legacy_sections(report_text)
    except (TypeError, ValueError):
        return ""
    candidate_section = sections.get(5, "")
    heading = re.search(r"(?im)^[ \t]*(?:[-*]\s*)?NICHT HANDELBAR\s*:?\s*$", candidate_section)
    if not heading:
        return ""
    tail = candidate_section[heading.end():]
    next_group = re.search(
        r"(?im)^[ \t]*(?:[-*]\s*)?(?:JETZT TECHNISCH PRÜFEN|AUF TRIGGER WARTEN|"
        r"EREIGNIS ABWARTEN|VERWERFEN\s*/\s*INVALIDIERT)\s*:?\s*$",
        tail,
    )
    block = tail[:next_group.start()] if next_group else tail
    return block.strip("\r\n \t") + ("\n" if block.strip() else "")


def _nontradable_report_block_valid(block: str | bytes) -> tuple[int, bool]:
    """Validate report-carried non-A rows by stable Setup-ID and explicit provenance."""
    if isinstance(block, bytes):
        try:
            block = block.decode("utf-8-sig")
        except UnicodeDecodeError:
            return 0, False
    starts = list(re.finditer(r"(?m)^\s*-\s*Asset/Ticker:\s*", str(block)))
    if not starts:
        return 0, False
    records = [
        str(block)[start.start():starts[index + 1].start() if index + 1 < len(starts) else len(str(block))]
        for index, start in enumerate(starts)
    ]
    setup_ids = []
    valid = True
    for record in records:
        identity = re.search(
            r"(?im)^\s*-\s*Asset/Ticker:\s*(?P<asset>.+?)\s*\|\s*"
            r"Setup-ID:\s*(?P<setup>[A-Za-z0-9._:-]+)\s*\|\s*"
            r"Quelle:\s*(?P<source>[^|\r\n]+)\s*\|\s*"
            r"Quellzeile:\s*(?P<line>[^\r\n]+)\s*$",
            record,
        )
        status = re.findall(r"(?im)^\s*-\s*Statusgruppe:\s*([^\r\n]+?)\s*$", record)
        if (
            not identity
            or not identity.group("asset").strip()
            or not re.search(r"(?i)Hebeltrader_Analyse_Daten", identity.group("source"))
            or not re.fullmatch(r"\d+(?:\s*,\s*\d+)*", identity.group("line").strip())
            or len(status) != 1
            or status[0].strip().upper() != "NICHT HANDELBAR"
        ):
            valid = False
            continue
        setup_ids.append(identity.group("setup").strip())
    unique = len(setup_ids) == len(records) and len(set(setup_ids)) == len(setup_ids)
    return len(records), bool(valid and unique)


def _nontradable_records_valid(raw: bytes, suffix: str) -> tuple[int, bool]:
    """Validate explicit non-tradable status plus stable record identity."""
    identity_fields = (
        "setup_id", "Setup-ID", "setupId", "candidate_id", "candidateId",
        "record_id", "recordId", "id", "ID", "Trade-ID", "Trade_ID",
    )

    def identity(record: Mapping[str, Any]) -> str | None:
        for field in identity_fields:
            value = str(record.get(field, "")).strip()
            if value:
                return field.casefold() + ":" + value.casefold()
        ticker = str(record.get("Ticker") or record.get("ticker") or record.get("Asset/Ticker") or "").strip()
        source = str(record.get("Quelle") or record.get("source") or "").strip()
        source_line = str(record.get("Quellzeile") or record.get("source_line") or "").strip()
        if ticker and source and source_line:
            return "source-row:" + "|".join((ticker.casefold(), source.casefold(), source_line.casefold()))
        return None

    if suffix.lower() == ".json":
        payload = json.loads(raw.decode("utf-8-sig"))
        records = payload if isinstance(payload, list) else payload.get("records", payload.get("candidates", []))
        if not isinstance(records, list):
            return 0, False
        valid = all(
            isinstance(record, dict)
            and any(str(record.get(field, "")).strip().upper() == "NICHT HANDELBAR"
                    for field in ("status", "Status", "status_group", "status_label", "Statusgruppe", "Regelstatus", "tradeability_status", "Handelsstatus"))
            for record in records
        )
        identities = [identity(record) for record in records if isinstance(record, dict)]
        unique = len(identities) == len(records) and None not in identities and len(set(identities)) == len(identities)
        return len(records), bool(valid and unique)
    headers, records = _csv_rows_from_bytes(raw)
    status_fields = [h for h in headers if re.search(r"(?i)(status|gruppe)", h)]
    valid = bool(status_fields) and all(
        any(str(record.get(field, "")).strip().upper() == "NICHT HANDELBAR" for field in status_fields)
        for record in records
    )
    identities = [identity(record) for record in records]
    unique = len(identities) == len(records) and None not in identities and len(set(identities)) == len(identities)
    return len(records), bool(valid and unique)


def _csv_rows_from_bytes(raw: bytes) -> tuple[list[str], list[dict[str, str]]]:
    text = raw.decode("utf-8-sig")
    sample = text[:8192]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=";,|\t")
    except csv.Error:
        dialect = csv.excel
    reader = csv.DictReader(io.StringIO(text), dialect=dialect)
    headers = [str(x or "").strip() for x in (reader.fieldnames or [])]
    while headers and not headers[-1]:
        headers.pop()
    if not headers or any(not h for h in headers) or len(headers) != len(set(headers)):
        raise ValueError("CSV-Kopfzeile ungültig")
    rows = []
    for row in reader:
        normalized = {header: ("" if row.get(header) is None else str(row.get(header))) for header in headers}
        if any(value.strip() for value in normalized.values()):
            rows.append(normalized)
    return headers, rows


def validate_technical_annex(path: Path, expected_sha256: str | None = None) -> list[str]:
    errors: list[str] = []
    path = Path(path)
    if not path.is_file() or path.stat().st_size == 0:
        return ["Technische Anlage fehlt oder ist leer"]
    actual = sha256_file(path)
    if expected_sha256 and actual != expected_sha256:
        errors.append("SHA-256 der technischen Anlage stimmt nicht mit dem Report überein")
    try:
        with zipfile.ZipFile(path, "r") as archive:
            bad = archive.testzip()
            if bad:
                errors.append(f"ZIP-CRC-Fehler: {bad}")
                return errors
            names = archive.namelist()
            if len(names) != len(set(names)):
                errors.append("Doppelte Dateipfade in der technischen Anlage")
            manifest = json.loads(archive.read("manifest.json").decode("utf-8"))
            source_paths = [record.get("path") for record in manifest.get("source_files", [])]
            if len(source_paths) != len(set(source_paths)):
                errors.append("Manifest enthält doppelte Quellenpfade")
            expected_archive_names = {"manifest.json"} | set(source_paths)
            if set(names) != expected_archive_names:
                errors.append("ZIP-Inhalt und Manifest-Dateiliste stimmen nicht exakt überein")
            if manifest.get("schema_version") != 1:
                errors.append("Unbekannte Schema-Version der technischen Anlage")
            if not manifest.get("run_id") or str(manifest.get("run_id")).upper() in {"LOCAL_UNBOUND", "NONE"}:
                errors.append("Manifest enthält keine gebundene GitHub-Run-ID")
            if not re.fullmatch(r"[0-9a-fA-F]{40}", str(manifest.get("commit_sha", ""))):
                errors.append("Manifest enthält keinen gültigen Commit-SHA")
            try:
                dt.date.fromisoformat(str(manifest.get("report_date", "")))
                dt.datetime.fromisoformat(str(manifest.get("created_at_utc", "")))
            except ValueError:
                errors.append("Manifest enthält ungültigen Reportstichtag oder Erstellzeitpunkt")
            for record in manifest.get("source_files", []):
                name = record.get("path")
                if name not in names:
                    errors.append(f"Anlagen-Datei fehlt: {name}")
                    continue
                content = archive.read(name)
                if len(content) != record.get("size_bytes") or sha256_bytes(content) != record.get("sha256"):
                    errors.append(f"Anlagen-Hash/Dateigröße inkonsistent: {name}")
            for record in manifest.get("external_evidence_files", []):
                archive_name = record.get("archive_path")
                if archive_name:
                    if archive_name not in names:
                        errors.append(f"OHLCV-/Qualitätsbeleg fehlt in Anlage: {archive_name}")
                    else:
                        content = archive.read(archive_name)
                        if len(content) != record.get("size_bytes") or sha256_bytes(content) != record.get("sha256"):
                            errors.append(f"OHLCV-/Qualitätsbeleg Hash inkonsistent: {archive_name}")
                elif record.get("path"):
                    external_path = Path(record["path"])
                    if not external_path.is_file():
                        errors.append(f"Nicht eingebetteter OHLCV-Beleg nicht mehr vorhanden: {external_path}")
                    elif external_path.stat().st_size != record.get("size_bytes") or sha256_file(external_path) != record.get("sha256"):
                        errors.append(f"Nicht eingebetteter OHLCV-Beleg Hash/Größe geändert: {external_path}")
            positions = json.loads(archive.read("positions/positions.json").decode("utf-8"))
            counts = manifest.get("record_counts", {})
            checks = {
                "open_positions": len(positions.get("open_positions", [])),
                "closed_positions_full_history": len(positions.get("closed_positions", [])),
                "closed_positions_main_report_10_trading_days": len(positions.get("main_report_closed_positions_last_10_trading_days", [])),
            }
            for key, actual_count in checks.items():
                if counts.get(key) != actual_count:
                    errors.append(f"Datensatzanzahl {key} inkonsistent: Manifest={counts.get(key)} Datei={actual_count}")
            errors.extend(_identity_errors(positions.get("open_positions", []), "Anlage offene Positionen"))
            errors.extend(_identity_errors(positions.get("closed_positions", []), "Anlage geschlossene Positionen"))
            master_files = [name for name in names if name.startswith("original_sources/Offene Positionen+Check") and name.lower().endswith(".xlsx")]
            if len(master_files) != 1:
                errors.append("Autoritativer Offene Positionen+Check.xlsx-Masterexport fehlt oder ist nicht eindeutig")
                master_positions = {"open_positions": [], "closed_positions": []}
            else:
                master_positions = _xlsx_master_position_rows_from_bytes(archive.read(master_files[0]))
                if master_positions["open_positions"] != positions.get("open_positions", []):
                    errors.append("Offene Positionsdaten in Anlage weichen vom autoritativen Master-XLSX ab")
                if master_positions["closed_positions"] != positions.get("closed_positions", []):
                    errors.append("Geschlossene Positionsdaten in Anlage weichen vom autoritativen Master-XLSX ab")
            open_csv_files = [name for name in names if name.startswith("original_sources/Offene Positionen+Check") and name.lower().endswith(".csv")]
            closed_csv_files = [name for name in names if name.startswith("original_sources/Geschlossene Positionen_Tab2") and name.lower().endswith(".csv")]
            if len(open_csv_files) != 1 or len(closed_csv_files) != 1:
                errors.append("Aktuelle Tab-1-/Tab-2-CSV-Exporte fehlen oder sind nicht eindeutig")
            else:
                _open_csv_headers, open_csv_records = _csv_rows_from_bytes(archive.read(open_csv_files[0]))
                _closed_csv_headers, closed_csv_records = _csv_rows_from_bytes(archive.read(closed_csv_files[0]))
                if counts.get("open_positions_csv_export") != len(open_csv_records):
                    errors.append("Tab-1-CSV-Datensatzanzahl widerspricht Manifest")
                if counts.get("closed_positions_csv_export") != len(closed_csv_records):
                    errors.append("Tab-2-CSV-Datensatzanzahl widerspricht Manifest")
                if _position_identity_set(open_csv_records) != _position_identity_set(master_positions["open_positions"]):
                    errors.append("Tab-1-CSV und autoritativer Master-XLSX haben abweichende Positionsidentitäten")
                if _position_identity_set(closed_csv_records) != _position_identity_set(master_positions["closed_positions"]):
                    errors.append("Tab-2-CSV und autoritativer Master-XLSX haben abweichende Positionsidentitäten")
                primary_csv_comparison = {
                    "open_positions_field_differences": _compare_primary_export_fields(master_positions["open_positions"], open_csv_records),
                    "closed_positions_field_differences": _compare_primary_export_fields(master_positions["closed_positions"], closed_csv_records),
                }
                primary_csv_comparison["status"] = (
                    "MATCH" if not primary_csv_comparison["open_positions_field_differences"]
                    and not primary_csv_comparison["closed_positions_field_differences"] else "DIFFER"
                )
                if manifest.get("primary_csv_export_comparison") != primary_csv_comparison:
                    errors.append("Primär-XLSX/CSV-Feldvergleich im Manifest inkonsistent")
                if primary_csv_comparison["status"] != "MATCH":
                    errors.append("Primäre CSV-Exporte enthalten Feldabweichungen zum Master-XLSX")
            secondary_files = [name for name in names if name.startswith("original_sources/Offene_Positionen") and name.lower().endswith(".xlsx")]
            if len(secondary_files) != 1:
                errors.append("Sekundäre Offene_Positionen.xlsx fehlt oder ist nicht eindeutig")
            else:
                secondary_rows = _xlsx_position_rows_from_bytes(archive.read(secondary_files[0]))
                errors.extend(_identity_errors(secondary_rows, "Sekundäre offene Positionen"))
                if counts.get("secondary_open_positions") != len(secondary_rows):
                    errors.append("Sekundärpositionsanzahl widerspricht Original-XLSX")
                recomputed_secondary = _compare_secondary_positions(positions.get("open_positions", []), secondary_rows)
                if manifest.get("secondary_open_positions_comparison") != recomputed_secondary:
                    errors.append("Sekundärabgleich im Manifest widerspricht Original-XLSX/Primärbestand")
            full_closed = [_canonical_row_key(row) for row in positions.get("closed_positions", [])]
            selected_closed = [_canonical_row_key(row) for row in positions.get("main_report_closed_positions_last_10_trading_days", [])]
            from collections import Counter
            full_counter = Counter(full_closed)
            selected_counter = Counter(selected_closed)
            if any(amount > full_counter.get(key, 0) for key, amount in selected_counter.items()):
                errors.append("Geschlossene 10-Handelstage-Auswahl ist keine Teilmenge der vollständigen Historie")
            try:
                report_date = dt.date.fromisoformat(str(manifest.get("report_date", "")))
                as_of = dt.datetime.fromisoformat(str(manifest.get("created_at_utc", "")))
                expected_selected, calendar_errors, expected_sessions = select_recent_closed_positions(
                    positions.get("closed_positions", []), report_date=report_date,
                    as_of=as_of, session_count=10,
                )
                if calendar_errors:
                    errors.extend(calendar_errors)
                if [_canonical_row_key(row) for row in expected_selected] != selected_closed:
                    errors.append("Hauptbericht-Auswahl entspricht nicht exakt den letzten 10 tatsächlichen Handelstagen")
                if positions.get("closed_position_calendar_sessions_by_ticker", {}) != expected_sessions:
                    errors.append("Handelskalender-/Sessionnachweis in positions.json ist inkonsistent")
            except Exception as exc:
                errors.append(f"10-Handelstage-Auswahl nicht unabhängig verifizierbar: {type(exc).__name__}: {exc}")
            if counts.get("closed_positions_main_report_10_trading_days") != len(selected_closed):
                errors.append("10-Handelstage-Auswahlanzahl widerspricht Manifest")
            candidate_files = [name for name in names if name.startswith("original_sources/Trade_Story_Universum") and name.endswith(".json")]
            if len(candidate_files) != 1:
                errors.append("Original-Trade-Story-JSON fehlt oder ist nicht eindeutig")
            else:
                candidate_raw = archive.read(candidate_files[0])
                candidate_count, candidate_statuses, candidate_payload = _json_candidate_count(candidate_raw)
                if counts.get("trade_story_candidates") != candidate_count:
                    errors.append("Trade-Story-Kandidatenanzahl widerspricht Original-JSON")
                if manifest.get("candidate_status_counts") != candidate_statuses:
                    errors.append("Trade-Story-Statusgruppen widersprechen Original-JSON")
                candidate_keys = [_canonical_row_key(item) for item in candidate_payload.get("candidates", [])]
                if len(candidate_keys) != len(set(candidate_keys)):
                    errors.append("Trade-Story-JSON enthält vollständig doppelte Kandidatendatensätze")
            raw_universe_files = [name for name in names if name.startswith("original_sources/Trade_Story_Setup_Rohuniversum") and name.endswith(".csv")]
            if len(raw_universe_files) != 1:
                errors.append("Original-Rohuniversum-CSV fehlt oder ist nicht eindeutig")
            else:
                raw_headers, raw_rows = _csv_rows_from_bytes(archive.read(raw_universe_files[0]))
                if counts.get("raw_universe_csv_rows") != len(raw_rows):
                    errors.append("Rohuniversum-CSV-Zeilenanzahl widerspricht Originaldatei")
                raw_keys = [_canonical_row_key(row) for row in raw_rows]
                if len(raw_keys) != len(set(raw_keys)):
                    errors.append("Rohuniversum-CSV enthält vollständig doppelte Datensätze")
            nontradable_source = manifest.get("historical_nontradable_source", {})
            nontradable_archive_path = nontradable_source.get("archive_path")
            if nontradable_archive_path:
                if nontradable_archive_path not in names:
                    errors.append("Nachweisdatei der 168 NICHT-HANDELBAR-Datensätze fehlt im ZIP")
                else:
                    nontradable_raw = archive.read(nontradable_archive_path)
                    if nontradable_source.get("source_type") == "current_report_section_5":
                        actual_nontradable_count, actual_nontradable_valid = _nontradable_report_block_valid(nontradable_raw)
                    else:
                        actual_nontradable_count, actual_nontradable_valid = _nontradable_records_valid(
                            nontradable_raw, Path(nontradable_archive_path).suffix,
                        )
                    if actual_nontradable_count != nontradable_source.get("record_count"):
                        errors.append("168er Nachweisquelle: Datensatzanzahl widerspricht Manifest")
                    if not actual_nontradable_valid or not nontradable_source.get("status_and_unique_identity_valid"):
                        errors.append("168er Nachweisquelle: Status-/Identitätsprüfung nicht bestanden")
            if counts.get("historical_nontradable_expected") != 168 or counts.get("historical_nontradable_present") != 168:
                errors.append("168 historische NICHT-HANDELBAR-Datensätze sind nicht vollständig durch den aktuellen Nachweis belegt")
            if manifest.get("completeness_status") != "COMPLETE":
                errors.append("Technische Anlage ist laut Manifest nicht vollständig")
            errors.extend(manifest.get("validation_errors", []))
            errors.extend(f"Fehlende Originalquelle: {item}" for item in manifest.get("missing_sources", []))
    except Exception as exc:
        errors.append(f"Technische Anlage nicht prüfbar: {type(exc).__name__}: {exc}")
    return list(dict.fromkeys(errors))


def restore_legacy_thesis_json_before_events(report_text: str, thesis_block: str) -> tuple[str, list[str]]:
    """Restore the validated thesis payload removed by the legacy readability pass.

    The internal eight-section report requires the block immediately after
    section 2. The public renderer later moves it into public section 3.
    """
    text = str(report_text or "")
    block = str(thesis_block or "").strip()
    if not block:
        return text, ["Strukturierter Thesen-JSON-Block vor Lesefassungskomprimierung nicht gesichert"]
    if text.count(block) == 1:
        return text, []
    if block in text:
        return text, ["Mehrere/abweichende Thesen-JSON-Blöcke nach Lesefassungskomprimierung"]
    matches = list(re.finditer(
        r"(?im)^[ \t]*(?:#{1,6}[ \t]*)?3[ \t]*[.·][ \t]*Ereignisradar[ \t]*$",
        text,
    ))
    if len(matches) != 1:
        return text, ["Thesen-JSON kann nicht eindeutig zwischen Abschnitt 2 und 3 wiederhergestellt werden"]
    position = matches[0].start()
    restored = text[:position].rstrip() + "\n\n" + block + "\n\n" + text[position:]
    return restored, []


def render_five_part_report(
    legacy_report: str, *, annex: Mapping[str, Any], input_files: Mapping[str, Any],
    report_date: dt.date | None = None,
) -> tuple[str, list[str]]:
    sections, original = _legacy_sections(legacy_report)
    errors: list[str] = []
    manifest = annex.get("manifest", {})
    report_date = report_date or dt.datetime.now(ZoneInfo("Europe/Berlin")).date()
    event_body = sections[3].strip()
    if not event_body:
        event_body = "Ereignisdaten: NICHT VERFÜGBAR (kein auswertbarer Ereignisblock im Zwischenbericht)."
    market_body = sections[1].strip()
    if EVENTS_BEGIN in market_body or EVENTS_END in market_body:
        errors.append("Event-Marker bereits im Marktabschnitt vorhanden")
    section1 = market_body + "\n\n" + EVENTS_BEGIN + "\n" + event_body + "\n" + EVENTS_END
    section2 = sections[4].strip()
    section3 = sections[2].strip()
    thesis_match = re.search(r"```TRADING_RADAR_THESEN_JSON\s*.*?```", original, re.S | re.I)
    thesis_block = thesis_match.group(0) if thesis_match else ""
    if thesis_block and thesis_block not in section3:
        section3 += "\n\n" + thesis_block
    section4 = sections[5].strip()
    nontradable_evidence = manifest.get("historical_nontradable_source", {})
    if (
        manifest.get("record_counts", {}).get("historical_nontradable_present") != 168
        or nontradable_evidence.get("status_and_unique_identity_valid") is not True
    ):
        errors.append(
            "NICHT-HANDELBAR-Statusgruppe ist im aktuellen Lauf nicht vollständig "
            "mit 168 eindeutigen Setup-IDs, Quellen und Quellzeilen belegt"
        )
        section4 += (
            "\n\nNICHT-HANDELBAR-Statusgruppe: VOLLSTÄNDIGKEIT NICHT NACHWEISBAR; "
            "die technische Anlage weist die aktuelle Statusgruppe nicht vollständig nach."
        )
    section5 = sections[6].strip()
    if sections[7].strip():
        section5 += "\n\nBenchmark- und Performancevergleich (aus dem bisherigen MSCI-Vergleich):\n" + sections[7].strip()

    open_path = _find_input(input_files, "Offene Positionen+Check.csv")
    if not open_path:
        errors.append("Aktueller offener Positionsbestand fehlt")
    selected_closed = annex.get("manifest", {}).get("record_counts", {}).get("closed_positions_main_report_10_trading_days", 0)
    # Both full position sets and the exact 10-session subset are read from the
    # same run-bound annex that the report references.
    position_data = {}
    try:
        with zipfile.ZipFile(annex["path"], "r") as archive:
            position_data = json.loads(archive.read("positions/positions.json").decode("utf-8"))
        open_rows = position_data.get("open_positions", [])
        selected_rows = position_data.get("main_report_closed_positions_last_10_trading_days", [])
    except Exception as exc:
        open_rows = []
        selected_rows = []
        errors.append(f"Positionsdaten aus Anlage nicht lesbar: {type(exc).__name__}: {exc}")

    def render_rows(title: str, rows: list[dict[str, str]], row_label: str) -> str:
        lines = [title, f"Datensätze: {len(rows)}"]
        for index, row in enumerate(rows, start=1):
            fields = [f"{key}={value}" for key, value in row.items() if str(value).strip()]
            lines.append(f"{row_label} #{index} | " + " | ".join(fields))
        return "\n".join(lines)

    open_positions_block = render_rows(
        "Vollständiger offener Positionsbestand (autoritative Google-Drive-Quelle)", open_rows, "OFFEN"
    )
    closed_positions_block = render_rows(
        "Geschlossene Positionen – letzte 10 tatsächliche Handelstage", selected_rows, "GESCHLOSSEN"
    )
    section5 += "\n\n" + open_positions_block
    section5 += "\n\n" + closed_positions_block
    reference = (
        "\n\nTECHNISCHE ANLAGE\n"
        f"Datei: {Path(str(annex.get('path', ''))).name}\n"
        "Schema-Version: 1\n"
        f"SHA-256: {annex.get('sha256', 'FEHLT')}\n"
        f"Offene Positionen: {manifest.get('record_counts', {}).get('open_positions', 'FEHLT')}\n"
        f"Geschlossene Positionen (vollständig): {manifest.get('record_counts', {}).get('closed_positions_full_history', 'FEHLT')}\n"
        f"Kandidaten Trade-Story-JSON: {manifest.get('record_counts', {}).get('trade_story_candidates', 'FEHLT')}\n"
        f"Rohuniversum-CSV: {manifest.get('record_counts', {}).get('raw_universe_csv_rows', 'FEHLT')}\n"
        f"Sekundärabgleich offene Positionen: {manifest.get('secondary_open_positions_comparison', {}).get('status', 'NOT_AVAILABLE')} "
        f"(Feldabweichungen: {len(manifest.get('secondary_open_positions_comparison', {}).get('field_differences', []))})\n"
        f"168 NICHT-HANDELBAR-Datensätze (aktueller Berichtsnachweis): {manifest.get('record_counts', {}).get('historical_nontradable_present', 0)}/168\n"
        f"Anlagenstatus: {manifest.get('completeness_status', 'INCOMPLETE')}\n"
    )
    parts = []
    for index, body in enumerate((section1, section2, section3, section4, section5), start=1):
        parts.append(f"{index}. {FIVE_SECTION_NAMES[index - 1]}\n\n{body.strip()}")
    # Legacy data-quality/methodology sections are carried in the sidecar;
    # only the machine-readable annex reference remains in the report.
    first_legacy_heading = next((m.start() for m in LEGACY_HEADER_RE.finditer(original)
                                 if int(m.group("number")) == 1
                                 and m.group("title").strip().casefold() == LEGACY_SECTION_NAMES[0].casefold()), 0)
    preamble = original[:first_legacy_heading].strip()
    final = ((preamble + "\n\n") if preamble else "") + "\n\n".join(parts) + reference
    # Remove legacy appendix headings/blocks from the visible report by design.
    # Non-section audit markers are preserved, except the old chapter bodies.
    final += "\n"
    errors.extend(validate_five_part_structure(final))
    final_lines = set(final.splitlines())
    expected_open_lines = [line for line in open_positions_block.splitlines() if line.startswith("OFFEN #")]
    expected_closed_lines = [line for line in closed_positions_block.splitlines() if line.startswith("GESCHLOSSEN #")]
    actual_open_lines = [line for line in final.splitlines() if line.startswith("OFFEN #")]
    actual_closed_lines = [line for line in final.splitlines() if line.startswith("GESCHLOSSEN #")]
    if len(actual_open_lines) != len(open_rows) or actual_open_lines != expected_open_lines:
        errors.append("Hauptbericht enthält nicht alle offenen Positionen exakt aus der Anlage")
    if len(actual_closed_lines) != len(selected_rows) or actual_closed_lines != expected_closed_lines:
        errors.append("Hauptbericht enthält nicht exakt die geschlossenen Positionen der 10-Handelstage-Auswahl")
    if any(line not in final_lines for line in expected_open_lines + expected_closed_lines):
        errors.append("Positionszeilen des Hauptberichts weichen von der Anlage ab")
    errors.extend(validate_report_annex_reference(final, annex))
    errors.extend(validate_technical_annex(Path(annex["path"]), annex.get("sha256")))
    # Position subset must be exactly the selected annex rows, with no identity loss.
    if len(open_rows) != len(position_data.get("open_positions", [])):
        errors.append("Hauptbericht/Anlage: offene Positionen sind keine vollständige Übereinstimmung")
    if len(selected_rows) != selected_closed:
        errors.append("Hauptbericht/Anlage: geschlossene 10-Handelstage-Auswahl stimmt nicht mit Manifest überein")
    return final, list(dict.fromkeys(errors))


def validate_five_part_structure(report: str) -> list[str]:
    errors = []
    matches = list(FIVE_HEADER_RE.finditer(str(report or "")))
    found = [(int(m.group("number")), m.group("title").strip()) for m in matches]
    expected = list(enumerate(FIVE_SECTION_NAMES, start=1))
    for number, title in expected:
        count = sum(1 for found_number, found_title in found
                    if found_number == number and found_title.casefold() == title.casefold())
        if count != 1:
            errors.append(f"Pflichtabschnitt {number} ({title}): erwartet einmal, gefunden {count}")
    if len(matches) != 5 or [int(m.group("number")) for m in matches] != [1, 2, 3, 4, 5]:
        errors.append("Der Hauptbericht muss exakt fünf Hauptabschnitte in Soll-Reihenfolge enthalten")
    legacy_headings = [
        match for match in LEGACY_HEADER_RE.finditer(str(report or ""))
        if int(match.group("number")) <= len(LEGACY_SECTION_NAMES)
        and match.group("title").strip().casefold()
        == LEGACY_SECTION_NAMES[int(match.group("number")) - 1].casefold()
    ]
    if legacy_headings:
        errors.append(
            "Legacy-Hauptüberschriften im öffentlichen Fünfteilbericht verblieben: "
            + ", ".join(f"{m.group('number')}. {m.group('title')}" for m in legacy_headings)
        )
    for match in matches:
        later = next((m.start() for m in matches if m.start() > match.start()), len(report))
        body = report[match.end():later]
        if len(re.sub(r"[\W_]", "", body, flags=re.UNICODE)) < 20:
            errors.append(f"Pflichtabschnitt {match.group('number')} enthält zu wenig Inhalt")
    thesis_blocks = list(re.finditer(r"(?is)```TRADING_RADAR_THESEN_JSON\s*.*?```", report))
    if len(thesis_blocks) != 1:
        errors.append("Abschnitt 3 muss genau einen strukturierten TRADING_RADAR_THESEN_JSON-Block enthalten")
    elif len(matches) >= 4 and not (matches[2].end() < thesis_blocks[0].start() < matches[3].start()):
        errors.append("TRADING_RADAR_THESEN_JSON-Block liegt nicht in Abschnitt 3")
    if report.count(EVENTS_BEGIN) != 1 or report.count(EVENTS_END) != 1:
        errors.append("Ereignis-Subblock muss genau einen Start- und Endmarker in Abschnitt 1 enthalten")
    elif report.index(EVENTS_BEGIN) > report.index(EVENTS_END):
        errors.append("Ereignis-Subblock-Marker sind falsch angeordnet")
    elif not (matches and matches[0].start() < report.index(EVENTS_BEGIN) < report.index(EVENTS_END) < matches[1].start()):
        errors.append("Ereignis-Subblock liegt nicht vollständig innerhalb Abschnitt 1")
    return errors


def validate_report_annex_reference(report: str, annex: Mapping[str, Any]) -> list[str]:
    errors = []
    path = Path(str(annex.get("path", "")))
    if not path.is_file():
        errors.append("Report referenziert eine nicht vorhandene technische Anlage")
        return errors
    manifest = annex.get("manifest", {})
    expected_lines = [
        f"Datei: {path.name}",
        "Schema-Version: 1",
        f"SHA-256: {annex.get('sha256', '')}",
        f"Offene Positionen: {manifest.get('record_counts', {}).get('open_positions', 'FEHLT')}",
        f"Geschlossene Positionen (vollständig): {manifest.get('record_counts', {}).get('closed_positions_full_history', 'FEHLT')}",
        f"Kandidaten Trade-Story-JSON: {manifest.get('record_counts', {}).get('trade_story_candidates', 'FEHLT')}",
        f"Rohuniversum-CSV: {manifest.get('record_counts', {}).get('raw_universe_csv_rows', 'FEHLT')}",
        f"168 NICHT-HANDELBAR-Datensätze (aktueller Berichtsnachweis): {manifest.get('record_counts', {}).get('historical_nontradable_present', 0)}/168",
        f"Anlagenstatus: {manifest.get('completeness_status', 'INCOMPLETE')}",
    ]
    for line in expected_lines:
        if line not in report:
            errors.append(f"Anlagenreferenz im Hauptbericht fehlt/abweichend: {line}")
    return errors
