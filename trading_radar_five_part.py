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
    r"(?im)^[ \t]{0,3}(?:#{1,6}[ \t]*)?(?P<number>[1-8])[ \t]*[.·][ \t]*(?P<title>[^\r\n]+?)[ \t]*\r?$"
)
FIVE_HEADER_RE = re.compile(
    r"(?im)^[ \t]{0,3}(?:#{1,6}[ \t]*)?(?P<number>[1-5])[ \t]*[.·][ \t]*"
    r"(?P<title>Gesamtmarkt und Marktregime|Relative Stärke und Kapitalrotation|"
    r"Thesen, Szenarien und Vorschau|Technische Kandidaten und Trading|Portfolio-Auswirkung)[ \t]*\r?$"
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
    # "Nr." is a display/order column in the Google Sheets export, not a
    # durable trade identifier. Excel exposes it as e.g. 1.0 while the Sheets
    # API/CSV export commonly serializes the same value as "1". Using it as
    # identity therefore makes the exact same 53 trades appear unrelated.
    for field in ("Trade-ID", "Trade_ID", "Position-ID", "Position_ID", "Positions-ID", "ID"):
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



_REFRESHABLE_POSITION_FIELDS = frozenset({
    "Aktueller_Kurs", "Performance_Seit_Einstieg%", "Technischer_Zustand",
    "Trendrichtung", "Technische_Lage", "Support_1", "Support_2",
    "Widerstand_1", "Widerstand_2", "Widerstand_1_Label",
    "Widerstand_2_Label", "Breakout_Status", "A-B-C_Status",
    "Fibonacci_Status", "Fibonacci_Ziel_1", "Fibonacci_Ziel_2",
    "Fibonacci_Ziel_3", "Trendkanal_Obergrenze", "Measured_Move_Ziel",
    "Formation", "Round_Number_Zone", "Uebergeordneter_Widerstand",
    "Uebergeordneter_Widerstand_Label", "Ueberdehnung",
    "Relative_Staerke_Sektor", "Konfluenz", "Retest_Support",
    "Technische_Zielzone", "Datenqualitaet", "Analysehinweis",
})


def _build_run_bound_master_snapshot(
    master_bytes: bytes,
    csv_headers: list[str],
    csv_rows: list[dict[str, str]],
) -> tuple[bytes, list[dict[str, str]]]:
    """Build a local two-tab snapshot with the final verified technical Tab-1 values.

    The downloaded Drive master remains immutable evidence. Only explicitly
    refreshable technical fields may differ from it; identity and all portfolio
    master fields must remain unchanged. Tab 2 is copied byte-for-byte at the
    workbook-cell level from the downloaded master.
    """
    try:
        import openpyxl
    except ImportError as exc:
        raise RuntimeError("openpyxl für den run-gebundenen Positionssnapshot fehlt") from exc

    workbook = openpyxl.load_workbook(io.BytesIO(master_bytes), data_only=False)
    try:
        sheet_name = "Offene Positionen+Check"
        if sheet_name not in workbook.sheetnames:
            raise ValueError(f"Master-XLSX enthält den Tab '{sheet_name}' nicht")
        worksheet = workbook[sheet_name]
        header_row = None
        headers = []
        for row_number in range(1, min(5, worksheet.max_row) + 1):
            values = [str(worksheet.cell(row_number, col).value or "").strip()
                      for col in range(1, worksheet.max_column + 1)]
            if "Ticker" in values:
                header_row, headers = row_number, values
                break
        if header_row is None:
            raise ValueError("Master-XLSX Tab 1 besitzt keine Ticker-Kopfzeile")
        while headers and not headers[-1]:
            headers.pop()
        if len(headers) != len(set(headers)) or any(not item for item in headers):
            raise ValueError("Master-XLSX Tab 1 besitzt doppelte/leere Spaltenüberschriften")
        missing_columns = sorted(set(csv_headers) - set(headers))
        if missing_columns:
            raise ValueError(
                "Finale Tab-1-CSV enthält Spalten, die im Master-XLSX fehlen: "
                + ", ".join(missing_columns)
            )

        csv_by_identity = {}
        for row in csv_rows:
            identity = _position_identity_key(row)
            if identity is None or identity in csv_by_identity:
                raise ValueError("Finale Tab-1-CSV enthält fehlende oder doppelte Positionsidentitäten")
            csv_by_identity[identity] = row

        master_rows = {}
        row_numbers = {}
        for row_number in range(header_row + 1, worksheet.max_row + 1):
            record = {
                header: worksheet.cell(row_number, index + 1).value
                for index, header in enumerate(headers)
            }
            if not any(str(value or "").strip() for value in record.values()):
                continue
            if not str(record.get("Ticker") or "").strip() or str(record.get("Ticker")).strip() == "ANLEITUNG":
                continue
            identity = _position_identity_key(record)
            if identity is None or identity in master_rows:
                raise ValueError("Master-XLSX Tab 1 enthält fehlende oder doppelte Positionsidentitäten")
            master_rows[identity] = record
            row_numbers[identity] = row_number

        if set(master_rows) != set(csv_by_identity):
            missing = sorted(set(master_rows) - set(csv_by_identity))
            extra = sorted(set(csv_by_identity) - set(master_rows))
            raise ValueError(
                "Master-XLSX und finaler Tab-1-CSV-Refresh haben abweichende Identitäten "
                f"(CSV-fehlt={len(missing)}, CSV-zusätzlich={len(extra)})"
            )

        differences = []
        for identity in sorted(master_rows):
            original = master_rows[identity]
            refreshed = csv_by_identity[identity]
            ticker = str(original.get("Ticker") or "")
            entry_date = (
                _date_value(original.get("Einstiegsdatum")).isoformat()
                if _date_value(original.get("Einstiegsdatum")) else ""
            )
            for field in sorted(set(original) & set(refreshed)):
                before = _normalize_comparison_value(original.get(field))
                after = _normalize_comparison_value(refreshed.get(field))
                if before == after:
                    continue
                if field not in _REFRESHABLE_POSITION_FIELDS:
                    raise ValueError(
                        f"Nicht-technisches Masterfeld wurde durch den OHLCV-Refresh verändert: "
                        f"{ticker} {field} ({original.get(field)!r} -> {refreshed.get(field)!r})"
                    )
                differences.append({
                    "ticker": ticker, "entry_date": entry_date, "field": field,
                    "master": str(original.get(field, "")),
                    "refreshed": str(refreshed.get(field, "")),
                })
            row_number = row_numbers[identity]
            for col_index, field in enumerate(headers, start=1):
                if field not in csv_headers:
                    continue
                value = refreshed.get(field, "")
                worksheet.cell(row_number, col_index).value = value if str(value).strip() else None

        output = io.BytesIO()
        workbook.save(output)
        snapshot_bytes = output.getvalue()
        if not snapshot_bytes:
            raise RuntimeError("Run-gebundener Positionssnapshot ist leer")
        return snapshot_bytes, differences
    finally:
        workbook.close()


def _xlsx_position_rows_from_bytes(raw: bytes) -> list[dict[str, Any]]:
    return _xlsx_sheet_records_from_bytes(raw, "Offene_Positionen", fallback_first_sheet=False)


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


_POSITION_SNAPSHOT_DATE_FIELDS = frozenset({
    "Einstiegsdatum", "Ausstiegsdatum", "Exit_Date", "Ausstieg Datum",
})
_POSITION_SNAPSHOT_NUMERIC_FIELDS = frozenset({
    "Einstieg", "Aktueller_Kurs", "Stop", "TP1", "TP2", "Ausstiegskurs",
    "Performance_Seit_Einstieg%", "OS_Einstiegskurs", "OS_Aktueller_Kurs",
    "OS_Performance%", "Nr.",
})

def _normalize_position_snapshot_value(field: str, value: Any) -> str:
    """Normalize only XLSX serialization differences in known position fields."""
    if value is None or str(value).strip() == "":
        return ""
    if field in _POSITION_SNAPSHOT_DATE_FIELDS:
        parsed = _date_value(value)
        if parsed is not None:
            return parsed.isoformat()
    if field in _POSITION_SNAPSHOT_NUMERIC_FIELDS:
        from decimal import Decimal, InvalidOperation
        raw = str(value).strip().replace("%", "").replace(",", ".")
        try:
            number = Decimal(raw)
            if number.is_finite():
                return format(number.normalize(), "f")
        except (InvalidOperation, ValueError):
            pass
    return str(value)

def _position_rows_match_snapshot_semantics(
    left_rows: list[dict[str, Any]], right_rows: list[dict[str, Any]]
) -> bool:
    """Compare ordered Tab-2 rows while ignoring numeric XLSX display coercion."""
    if len(left_rows) != len(right_rows):
        return False
    for left, right in zip(left_rows, right_rows):
        if set(left) != set(right):
            return False
        for field in left:
            if _normalize_position_snapshot_value(field, left.get(field)) != _normalize_position_snapshot_value(field, right.get(field)):
                return False
    return True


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
            # The secondary workbook is a plausibility source, not a complete
            # duplicate of the master schema. Blank cells are non-assertions:
            # they neither contradict nor replace a populated master value.
            # Compare only when both sources actually provide a value.
            if primary_value is None or secondary_value is None:
                continue
            if not str(primary_value).strip() or not str(secondary_value).strip():
                continue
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
    run_snapshot_bytes = b""
    master_refresh_differences: list[dict[str, str]] = []
    original_master_positions = {"open_positions": [], "closed_positions": []}
    if master_xlsx_bytes:
        original_master_positions = _xlsx_master_position_rows_from_bytes(master_xlsx_bytes)
        if _position_identity_set(original_master_positions["open_positions"]) != _position_identity_set(open_csv_rows):
            errors = ["Offene Positionen+Check.xlsx und finaler Tab-1-CSV-Refresh haben abweichende Positionsidentitäten"]
            open_rows = original_master_positions["open_positions"]
            closed_rows = original_master_positions["closed_positions"]
            open_export_differences = _compare_primary_export_fields(open_rows, open_csv_rows)
            closed_export_differences = _compare_primary_export_fields(closed_rows, closed_csv_rows)
        else:
            errors = []
            try:
                run_snapshot_bytes, master_refresh_differences = _build_run_bound_master_snapshot(
                    master_xlsx_bytes, open_csv_headers, open_csv_rows
                )
                run_snapshot_path = output_dir / "Offene Positionen+Check_Snapshot.xlsx"
                run_snapshot_path.write_bytes(run_snapshot_bytes)
                snapshot_positions = _xlsx_master_position_rows_from_bytes(run_snapshot_bytes)
                open_rows = snapshot_positions["open_positions"]
                # Tab 2 is never refreshed. Keep positions.json sourced directly
                # from the immutable Drive master; validate the snapshot separately.
                closed_rows = original_master_positions["closed_positions"]
                if not _position_rows_match_snapshot_semantics(
                    snapshot_positions["closed_positions"], original_master_positions["closed_positions"]
                ):
                    errors.append("Run-Snapshot Tab 2 verändert geschlossene Masterdaten")
                if _position_identity_set(closed_rows) != _position_identity_set(closed_csv_rows):
                    errors.append("Run-Snapshot Tab 2 und Geschlossene-Positionen-CSV haben abweichende Identitäten")
                open_export_differences = _compare_primary_export_fields(open_rows, open_csv_rows)
                closed_export_differences = _compare_primary_export_fields(closed_rows, closed_csv_rows)
                if open_export_differences:
                    errors.append("Run-Snapshot-XLSX und finaler Tab-1-CSV-Refresh haben Feldabweichungen")
                if closed_export_differences:
                    errors.append("Run-Snapshot-XLSX und Tab-2-CSV haben Feldabweichungen")
            except Exception as exc:
                errors.append(f"Run-gebundener Positionssnapshot konnte nicht erstellt/verifiziert werden: {type(exc).__name__}: {exc}")
                open_rows = original_master_positions["open_positions"]
                closed_rows = original_master_positions["closed_positions"]
                open_export_differences = _compare_primary_export_fields(open_rows, open_csv_rows)
                closed_export_differences = _compare_primary_export_fields(closed_rows, closed_csv_rows)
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

    source_files: dict[str, bytes] = {}
    if open_path:
        source_files[f"original_sources/{open_path.name}"] = open_path.read_bytes()
    if master_xlsx_path:
        source_files[f"original_sources/{master_xlsx_path.name}"] = master_xlsx_bytes
    if run_snapshot_bytes:
        source_files["run_snapshot/Offene Positionen+Check_Snapshot.xlsx"] = run_snapshot_bytes
    if secondary_open_path:
        source_files[f"original_sources/{secondary_open_path.name}"] = secondary_open_path.read_bytes()
    if closed_path.is_file():
        source_files[f"original_sources/{Path(closed_path).name}"] = Path(closed_path).read_bytes()
    if json_bytes:
        source_files[f"original_sources/{json_path.name}"] = json_bytes
    if raw_csv_bytes:
        source_files[f"original_sources/{raw_csv_path.name}"] = raw_csv_bytes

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
    # Public candidate records remain in section 4; no historical fixed-count
    # reconciliation is part of the annex completeness contract.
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
        },
        "candidate_status_counts": candidate_statuses,
        "secondary_open_positions_comparison": secondary_open_comparison,
        "primary_csv_export_comparison": {
            "open_positions_field_differences": open_export_differences,
            "closed_positions_field_differences": closed_export_differences,
            "status": "MATCH" if not open_export_differences and not closed_export_differences else "DIFFER",
            "compared_against": "run_snapshot/Offene Positionen+Check_Snapshot.xlsx",
        },
        "master_to_run_snapshot_refresh": {
            "status": "REFRESHED" if run_snapshot_bytes else "NOT_AVAILABLE",
            "allowed_technical_field_differences": master_refresh_differences,
            "difference_count": len(master_refresh_differences),
            "original_master_sha256": sha256_bytes(master_xlsx_bytes) if master_xlsx_bytes else None,
            "run_snapshot_sha256": sha256_bytes(run_snapshot_bytes) if run_snapshot_bytes else None,
        },
        "raw_universe_csv_columns": raw_csv_headers,
        "missing_sources": missing_sources,
        "validation_errors": errors,
        "completeness_status": "COMPLETE" if not missing_sources and not errors else "INCOMPLETE",
        "scope": "The original Google Drive master XLSX is preserved byte-for-byte. The run-bound two-tab snapshot overlays only allowlisted final technical Tab-1 fields from the final verified CSV; all other master fields and Tab-2 history remain unchanged. positions.json is derived from that snapshot. Original Trade-Story JSON/CSV are copied byte-for-byte.",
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
            master_files = [
                name for name in names
                if name == "original_sources/Offene Positionen+Check.xlsx"
            ]
            snapshot_files = [
                name for name in names
                if name == "run_snapshot/Offene Positionen+Check_Snapshot.xlsx"
            ]
            if len(master_files) != 1:
                errors.append("Unveränderter autoritativer Offene-Positionen-Masterexport fehlt oder ist nicht eindeutig")
                original_master_positions = {"open_positions": [], "closed_positions": []}
                original_master_bytes = b""
            else:
                original_master_bytes = archive.read(master_files[0])
                original_master_positions = _xlsx_master_position_rows_from_bytes(original_master_bytes)
            if len(snapshot_files) != 1:
                errors.append("Run-gebundener finaler Positionssnapshot fehlt oder ist nicht eindeutig")
                snapshot_positions = {"open_positions": [], "closed_positions": []}
            else:
                snapshot_bytes = archive.read(snapshot_files[0])
                snapshot_positions = _xlsx_master_position_rows_from_bytes(snapshot_bytes)
                if snapshot_positions["open_positions"] != positions.get("open_positions", []):
                    errors.append("Offene Positionsdaten in positions.json weichen vom Run-Snapshot-XLSX ab")
                if not _position_rows_match_snapshot_semantics(
                    snapshot_positions["closed_positions"], original_master_positions["closed_positions"]
                ):
                    errors.append("Geschlossene Positionsdaten im Run-Snapshot weichen vom unveränderten Master ab")
                if positions.get("closed_positions", []) != original_master_positions["closed_positions"]:
                    errors.append("Geschlossene Positionsdaten in positions.json weichen vom unveränderten Master ab")
                snapshot_meta = manifest.get("master_to_run_snapshot_refresh") or {}
                if snapshot_meta.get("run_snapshot_sha256") != sha256_bytes(snapshot_bytes):
                    errors.append("Run-Snapshot-SHA256 im Manifest inkonsistent")
                if snapshot_meta.get("original_master_sha256") != sha256_bytes(original_master_bytes):
                    errors.append("Original-Master-SHA256 im Snapshot-Manifest inkonsistent")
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
                if _position_identity_set(open_csv_records) != _position_identity_set(snapshot_positions["open_positions"]):
                    errors.append("Tab-1-CSV und Run-Snapshot-XLSX haben abweichende Positionsidentitäten")
                if _position_identity_set(closed_csv_records) != _position_identity_set(original_master_positions["closed_positions"]):
                    errors.append("Tab-2-CSV und unveränderter Master-XLSX haben abweichende Positionsidentitäten")
                primary_csv_comparison = {
                    "open_positions_field_differences": _compare_primary_export_fields(snapshot_positions["open_positions"], open_csv_records),
                    "closed_positions_field_differences": _compare_primary_export_fields(original_master_positions["closed_positions"], closed_csv_records),
                    "compared_against": "run_snapshot/Offene Positionen+Check_Snapshot.xlsx",
                }
                primary_csv_comparison["status"] = (
                    "MATCH" if not primary_csv_comparison["open_positions_field_differences"]
                    and not primary_csv_comparison["closed_positions_field_differences"] else "DIFFER"
                )
                if manifest.get("primary_csv_export_comparison") != primary_csv_comparison:
                    errors.append("Run-Snapshot/CSV-Feldvergleich im Manifest inkonsistent")
                if primary_csv_comparison["status"] != "MATCH":
                    errors.append("Finale CSV-Exporte enthalten Feldabweichungen zum Run-Snapshot-XLSX")
                try:
                    _regenerated_snapshot, regenerated_differences = _build_run_bound_master_snapshot(
                        original_master_bytes, _open_csv_headers, open_csv_records
                    )
                    expected_snapshot_meta = {
                        "status": "REFRESHED",
                        "allowed_technical_field_differences": regenerated_differences,
                        "difference_count": len(regenerated_differences),
                        "original_master_sha256": sha256_bytes(original_master_bytes),
                        "run_snapshot_sha256": sha256_bytes(snapshot_bytes),
                    }
                    if manifest.get("master_to_run_snapshot_refresh") != expected_snapshot_meta:
                        errors.append("Master-zu-Run-Snapshot-Refreshnachweis im Manifest inkonsistent")
                    regenerated_positions = _xlsx_master_position_rows_from_bytes(_regenerated_snapshot)
                    if regenerated_positions["open_positions"] != snapshot_positions["open_positions"]:
                        errors.append("Run-Snapshot enthält nicht exakt die finalen technischen CSV-Felder")
                except Exception as exc:
                    errors.append(f"Master-zu-Run-Snapshot-Refresh nicht reproduzierbar: {type(exc).__name__}: {exc}")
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



def normalize_public_report_tokens(report: str) -> str:
    """Restore literal public-contract tokens damaged by entity-name resolution.

    These substitutions are intentionally narrow: they only match known
    corrupted marker/abbreviation forms and never rewrite ordinary company names.
    """
    text = str(report or "")
    text = re.sub(
        r"\[\[\s*Name nicht aufgelöst\s*\(\s*TRADING_RADAR_EVENTS_BEGIN\s*\)\s*\]\]",
        EVENTS_BEGIN, text, flags=re.I,
    )
    text = re.sub(
        r"\[\[\s*Name nicht aufgelöst\s*\(\s*TRADING_RADAR_EVENTS_END\s*\)\s*\]\]",
        EVENTS_END, text, flags=re.I,
    )
    text = re.sub(
        r"(?i)\bTECHNISCHE\s+Name nicht aufgelöst\s*\(\s*ANLAGE\s*\)",
        "TECHNISCHE ANLAGE", text,
    )
    text = re.sub(
        r"(?i)\bName nicht aufgelöst\s*\(\s*IDENTITIES_MATCH\s*\)",
        "IDENTITIES_MATCH", text,
    )
    text = re.sub(
        r"(?i)\b(1M|3M)\s*-\s*Reliance,\s*Inc\.\s*\(RS\)",
        lambda m: m.group(1).upper() + "-RS", text,
    )
    text = re.sub(
        r"(?i)\b(1M|3M)\s*-\s*Reliance,\s*Inc\.\s*"
        r"\(kurzfristiger\s+Reliance,\s*Inc\.\s*\(RS\)\)",
        lambda m: m.group(1).upper() + "-RS", text,
    )
    text = re.sub(
        r"(?i)\bkurzfristiger\s+Reliance,\s*Inc\.\s*\(RS\)(?=-Divergenz)",
        "RS", text,
    )
    text = re.sub(
        r"(?i)\bVerhältnis\s*-\s*Reliance,\s*Inc\.\s*"
        r"\(kurzfristiger\s+Reliance,\s*Inc\.\s*\(RS\)\)",
        "Verhältnis-RS", text,
    )
    text = re.sub(
        r"(?i)\bVerhältnis\s*-\s*Reliance,\s*Inc\.\s*\(RS\)",
        "Verhältnis-RS", text,
    )
    text = re.sub(
        r"(?i)\bRelative[- ]Stärke\s*-\s*Reliance,\s*Inc\.\s*\(RS\)",
        "Relative-Stärke-RS", text,
    )
    text = re.sub(
        r"(?i)\bSektor\s*-\s*Reliance,\s*Inc\.\s*\(RS\)\s*-",
        "Sektor-RS-", text,
    )

    # The authoritative Python macro-data gate and the interpretive macro-phase
    # classification are different controls. Keep the data-package decision
    # unchanged, but expose a separate phase gate so NICHT EINDEUTIG can never
    # be mistaken for an approved phase classification.
    macro_block = re.compile(
        r"(?ims)(^[ \t]*(?:#{1,6}[ \t]*)?MAKROPHASE[ \t]*\r?\n)"
        r"(?P<body>.*?)(?=^[ \t]*---[ \t]*$|^<!--[ \t]*TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START|"
        r"^[ \t]*(?:#{1,6}[ \t]*)?2[.·][ \t]*(?:Relative Stärke und Kapitalrotation|Thesen-Update)\b|\Z)"
    )

    def _clarify_macro_gates(match):
        body = match.group("body")
        status = re.search(
            r"(?im)^[ \t]*Status[ \t]*:[ \t]*(EINDEUTIG|ÜBERGANG|GEMISCHT|NICHT EINDEUTIG)[ \t]*$",
            body,
        )
        data_gate = re.search(
            r"(?im)^[ \t]*Makro-(?:Datenpaket-)?Gate[ \t]*:[ \t]*(FREIGEGEBEN|GESPERRT)[ \t]*$",
            body,
        )
        if not status or not data_gate:
            return match.group(0)
        data_gate_label = "Makro-Datenpaket-Gate"
        body = re.sub(
            r"(?im)^([ \t]*)Makro-Gate([ \t]*:)",
            lambda item: item.group(1) + data_gate_label + item.group(2),
            body,
            count=1,
        )
        phase_gate = (
            "GESPERRT"
            if status.group(1).upper() in {"NICHT EINDEUTIG", "GEMISCHT"}
            or data_gate.group(1).upper() == "GESPERRT"
            else "FREIGEGEBEN"
        )
        phase_line = re.search(
            r"(?im)^[ \t]*Makrophasen-Gate[ \t]*:[^\r\n]*$",
            body,
        )
        if phase_line:
            body = (
                body[:phase_line.start()]
                + f"Makrophasen-Gate: {phase_gate}"
                + body[phase_line.end():]
            )
        else:
            data_line = re.search(
                r"(?im)^[ \t]*Makro-Datenpaket-Gate[ \t]*:[^\r\n]*$",
                body,
            )
            if data_line:
                insert_at = data_line.end()
                body = body[:insert_at] + f"\nMakrophasen-Gate: {phase_gate}" + body[insert_at:]
        return match.group(1) + body

    text = macro_block.sub(_clarify_macro_gates, text)
    return text


def _remove_legacy_sector_rs_matrix_from_public_section(report: str) -> str:
    """Remove the superseded model-authored RS table when the live Adj-Close matrix exists.

    The legacy Gemini table is not historical predecessor-delta evidence. Keeping it
    beside the run-bound Adj-Close matrix makes both tables look current and creates
    contradictory values for every sector. Preserve all prose before it and the
    deterministic live matrix from its exact heading onward.
    """
    text = str(report or "")
    headings = public_section_matches(text)
    if len(headings) != 5:
        return text
    section_start = headings[1].end()
    section_end = headings[2].start()
    body = text[section_start:section_end]
    canonical = re.search(
        r"(?im)^[ \t]*(?:#{1,6}[ \t]*)?Relative-Stärke-Matrix\s*\(\s*Adj\s+Close\s*;",
        body,
    )
    if canonical is None:
        return text
    legacy = re.search(
        r"(?im)^[ \t]*(?:#{1,6}[ \t]*)?Relative-Stärke-Matrix\s*\((?!\s*Adj\s+Close\s*;)",
        body[:canonical.start()],
    )
    if legacy is None:
        return text
    cleaned_body = body[:legacy.start()] + body[canonical.start():]
    return text[:section_start] + cleaned_body + text[section_end:]


def _normalize_numbered_open_position_entries(section: str) -> str:
    """Render model-authored position rows as list items, not public report headings."""
    text = str(section or "")
    start = re.search(
        r"(?im)^[ \t]*Vollständige Prüfung aller \d+ autoritativen offenen Positionen[^\r\n]*\r?$",
        text,
    )
    if start is None:
        return text
    tail = text[start.end():]
    boundary = re.search(r"(?im)^[ \t]*(?:#{1,6}[ \t]*)?Risikocluster\b", tail)
    end = start.end() + boundary.start() if boundary else len(text)
    block = text[start.end():end]
    block = re.sub(
        r"(?m)^([ \t]{0,3})\d{1,2}\.[ \t]+(?=\*\*.+\*\*:[ \t]*$)",
        r"\1- ",
        block,
    )
    return text[:start.end()] + block + text[end:]


def synchronize_public_sector_rs_claims(report: str) -> str:
    """Bind current public 3M sector-RS claims to the section-2 canonical matrix.

    Candidate-specific dates remain untouched. Every synchronized RS claim gets
    its own explicit Sektor-RS-Datenstichtag field. Historical predecessor-delta
    statements are deliberately preserved verbatim. A superseded model-authored
    matrix is removed only when the exact run-bound Adj-Close matrix is present.
    """
    text = _remove_legacy_sector_rs_matrix_from_public_section(str(report or ""))
    sections = extract_public_sections(text)
    matrix_section = sections.get("relative_staerke_kapitalrotation", "")
    if not matrix_section:
        return text

    date_match = re.search(
        r"(?im)^[ \t]*(?:Gemeinsamer(?: abgeschlossener)?[ \t]+)?Datenstichtag[ \t]*:[ \t]*"
        r"(20\d{2}-\d{2}-\d{2})(?=T|[ \t]|$)",
        matrix_section,
    )
    matrix_date = date_match.group(1) if date_match else None
    tickers = ("XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY")
    matrix_value_candidates: dict[str, set[str]] = {}
    for line in matrix_section.splitlines():
        # Only canonical ETF rows carrying both horizons define the matrix.
        # Nearby narrative claims in section 2 are checked/rewritten against it.
        if not (
            re.match(r"^[ \t]*[-*•]", line)
            and re.search(r"(?i)\b1M(?:-RS)?\b", line)
            and re.search(r"(?i)\b3M(?:[- ](?:RS|Relative[- ]Stärke))\b", line)
        ):
            continue
        ticker_match = re.search(r"(?i)\((XLRE|XL[A-Z])\)", line)
        if not ticker_match:
            continue
        ticker = ticker_match.group(1).upper()
        if ticker not in tickers:
            continue
        value_match = re.search(
            r"(?i)\b3M(?:[- ](?:RS|Relative[- ]Stärke))\s*(?:bei|:|=)?\s*"
            r"([+-]?\d+(?:[.,]\d+)?)\s*%?",
            line,
        )
        if value_match is None:
            value_match = re.search(
                r"(?i)([+-]?\d+(?:[.,]\d+)?)\s*%?\s*"
                r"3M(?:[- ](?:RS|Relative[- ]Stärke))\b",
                line,
            )
        if value_match:
            matrix_value_candidates.setdefault(ticker, set()).add(value_match.group(1))
    matrix_values = {
        ticker: next(iter(values))
        for ticker, values in matrix_value_candidates.items()
        if len(values) == 1
    }
    if not matrix_date or any(ticker not in matrix_values for ticker in tickers):
        # The renderer cannot certify a partial or undated authority. Leave the
        # report untouched; the downstream gate reports the missing provenance.
        return text

    heading_matches = public_section_matches(text)
    if len(heading_matches) != 5:
        return text
    fenced_ranges = _fenced_code_ranges(text)
    # Synchronize current claims in all five sections. The section-2 matrix
    # rows remain authoritative; section-1 predecessor deltas stay historical.
    replacements: list[tuple[int, int, str]] = []
    for index, heading in enumerate(heading_matches):
        number = int(heading.group("number"))
        if number not in {1, 2, 3, 4, 5}:
            continue
        end = heading_matches[index + 1].start() if index + 1 < len(heading_matches) else len(text)
        body = text[heading.end():end]
        lines = body.splitlines(keepends=True)
        in_historical_delta = False
        output_lines = []
        line_cursor = heading.end()
        for raw_line in lines:
            line_start = line_cursor
            line_cursor += len(raw_line)
            if any(
                fence_start < line_start + len(raw_line) and fence_end > line_start
                for fence_start, fence_end in fenced_ranges
            ):
                # Structured JSON/code fences are never rewritten as prose.
                output_lines.append(raw_line)
                continue
            line = raw_line.rstrip("\r\n")
            ending = raw_line[len(line):]
            if re.search(
                r"(?i)^\s*(?:\*\*|__)?(?:Wichtigste Veränderungen seit dem letzten Bericht|ENTFALLEN AUS DER DELTA-LISTE)",
                line,
            ):
                # Both predecessor-delta sections are historical evidence. Keep
                # their complete bullet blocks verbatim until the next current
                # evidence heading; never rewrite them from today's RS matrix.
                in_historical_delta = True
                output_lines.append(raw_line)
                continue
            if in_historical_delta and re.search(
                r"(?i)^\s*(?:\*\*|__)?(?:Stärkste Belege|Wichtigste Gegenbelege|Belegte Top|Belegte Verlierer|Nächste beobachtbare)\b",
                line,
            ):
                in_historical_delta = False
            if in_historical_delta or re.search(r"(?i)^\s*ENTFALLEN AUS DER DELTA-LISTE", line):
                output_lines.append(raw_line)
                continue
            if not re.search(r"(?i)\b3M(?:[- ](?:RS|Relative[- ]Stärke))\b", line):
                output_lines.append(raw_line)
                continue
            # The section-2 matrix rows are the authority, not derived claims.
            if number == 2 and re.search(r"(?i)\b1M(?:-RS)?\b", line):
                output_lines.append(raw_line)
                continue
            ticker_pattern = re.compile(
                r"(?i)(?<![A-Z0-9])(" + "|".join(tickers) + r")(?![A-Z0-9])"
            )
            ticker_matches = list(ticker_pattern.finditer(line))
            marker_matches = list(re.finditer(
                r"(?i)\b3M(?:[- ](?:RS|Relative[- ]Stärke))\b",
                line,
            ))
            if not ticker_matches or not marker_matches:
                output_lines.append(raw_line)
                continue

            # Handle both single-ETF and compact multi-ETF summary lines. Each
            # 3M marker is paired with its nearest ETF ticker, then only that
            # marker's numeric value is replaced from the canonical matrix.
            value_replacements = []
            parse_failed = False
            for marker_match in marker_matches:
                tail_start = marker_match.end()
                tail = line[tail_start:tail_start + 180]
                value_match = re.match(
                    r"(?i)\s*(?:[:=]\s*)?\(?\s*(?P<value>[+-]?\d+(?:[.,]\d+)?)\s*%?",
                    tail,
                )
                value_start = value_end = None
                if value_match is not None:
                    value_start = tail_start + value_match.start("value")
                    value_end = tail_start + value_match.end("value")
                else:
                    value_match = re.search(
                        r"(?i)\bbei\s*\(?\s*(?P<value>[+-]?\d+(?:[.,]\d+)?)\s*%?",
                        tail,
                    )
                    if value_match is not None:
                        value_start = tail_start + value_match.start("value")
                        value_end = tail_start + value_match.end("value")
                if value_match is None:
                    prefix_start = max(0, marker_match.start() - 180)
                    prefix = line[prefix_start:marker_match.start()]
                    value_match = re.search(
                        r"(?P<value>[+-]?\d+(?:[.,]\d+)?)\s*%?\s*\)?\s*$",
                        prefix,
                    )
                    if value_match is not None:
                        value_start = prefix_start + value_match.start("value")
                        value_end = prefix_start + value_match.end("value")

                if value_start is None or value_end is None:
                    parse_failed = True
                    break
                nearest_ticker = min(
                    ticker_matches,
                    key=lambda match: abs(
                        (match.start() + match.end()) / 2 - (value_start + value_end) / 2
                    ),
                )
                if abs(nearest_ticker.start() - value_start) > 180:
                    parse_failed = True
                    break
                ticker = nearest_ticker.group(1).upper()
                if value_start is None or value_end is None or ticker not in matrix_values:
                    parse_failed = True
                    break
                value_replacements.append((value_start, value_end, matrix_values[ticker]))

            if parse_failed or not value_replacements:
                output_lines.append(raw_line)
                continue
            updated = line
            for value_start, value_end, canonical_value in sorted(value_replacements, reverse=True):
                updated = updated[:value_start] + canonical_value + updated[value_end:]
            # When a line contains exactly one sector-RS claim, its source
            # parenthetical date belongs to that claim. Rebind that date too;
            # otherwise the line would show a current matrix value beside an
            # obsolete source date. Do not touch mixed/multi-claim lines where
            # a nearby date could belong to another instrument.
            if len(value_replacements) == 1:
                _value_start, value_end, _canonical_value = value_replacements[0]
                date_suffix = updated[value_end:value_end + 180]
                source_date = re.search(
                    r"(?i)(?<!Kandidaten-)\bDatenstichtag\s*:\s*(?P<date>20\d{2}-\d{2}-\d{2})",
                    date_suffix,
                )
                if source_date:
                    date_start = value_end + source_date.start("date")
                    date_end = value_end + source_date.end("date")
                    updated = updated[:date_start] + matrix_date + updated[date_end:]
            rs_date = re.search(r"(?i)Sektor-RS-Datenstichtag\s*:\s*20\d{2}-\d{2}-\d{2}", updated)
            if rs_date:
                updated = re.sub(
                    r"(?i)(Sektor-RS-Datenstichtag\s*:\s*)20\d{2}-\d{2}-\d{2}",
                    lambda m: m.group(1) + matrix_date,
                    updated,
                    count=1,
                )
            else:
                updated += ("; " if updated.rstrip().endswith((".", ";")) is False else " ") + (
                    f"Sektor-RS-Datenstichtag: {matrix_date}"
                )
            output_lines.append(updated + ending)
        new_body = "".join(output_lines)
        replacements.append((heading.end(), end, new_body))
    for start, end, new_body in reversed(replacements):
        text = text[:start] + new_body + text[end:]

    # Synchronize sector-RS statements inside the structured thesis payload
    # through parsed JSON values, never by applying the prose line rewriter to
    # serialized JSON source. This preserves valid quoting and register schema.
    for fence_start, fence_end in reversed(_fenced_code_ranges(text)):
        segment = text[fence_start:fence_end]
        fence_lines = segment.splitlines(keepends=True)
        if len(fence_lines) < 3:
            continue
        opening = re.match(r"`{3,}(?P<info>[^\r\n]*)", fence_lines[0])
        if opening is None or opening.group("info").strip().casefold() not in {
            "json", "trading_radar_thesen_json", "json trading_radar_thesen_json"
        }:
            continue
        body_text = "".join(fence_lines[1:-1]).strip()
        try:
            payload = json.loads(body_text)
        except (TypeError, ValueError):
            continue
        theses = payload.get("theses") if isinstance(payload, dict) else None
        if not isinstance(theses, list):
            continue

        json_changed = False

        def sync_json_string(value: str) -> str:
            nonlocal json_changed
            line = value
            ticker_pattern = re.compile(
                r"(?i)(?<![A-Z0-9])(" + "|".join(tickers) + r")(?![A-Z0-9])"
            )
            ticker_matches = list(ticker_pattern.finditer(line))
            marker_matches = list(re.finditer(
                r"(?i)\b3M(?:[- ](?:RS|Relative[- ]Stärke))\b", line
            ))
            if not ticker_matches or not marker_matches:
                return line
            value_replacements = []
            for marker_match in marker_matches:
                tail_start = marker_match.end()
                tail = line[tail_start:tail_start + 180]
                value_match = re.match(
                    r"(?i)\s*(?:[:=]\s*)?\(?\s*(?P<value>[+-]?\d+(?:[.,]\d+)?)\s*%?",
                    tail,
                )
                if value_match is None:
                    value_match = re.search(
                        r"(?i)\bbei\s*\(?\s*(?P<value>[+-]?\d+(?:[.,]\d+)?)\s*%?",
                        tail,
                    )
                if value_match is None:
                    continue
                value_start = tail_start + value_match.start("value")
                value_end = tail_start + value_match.end("value")
                nearest_ticker = min(
                    ticker_matches,
                    key=lambda match: abs(
                        (match.start() + match.end()) / 2 - (value_start + value_end) / 2
                    ),
                )
                ticker = nearest_ticker.group(1).upper()
                if ticker in matrix_values and abs(nearest_ticker.start() - value_start) <= 180:
                    value_replacements.append((value_start, value_end, matrix_values[ticker]))
            if not value_replacements:
                return line
            updated = line
            for value_start, value_end, canonical_value in sorted(value_replacements, reverse=True):
                updated = updated[:value_start] + canonical_value + updated[value_end:]
            if len(value_replacements) == 1:
                _value_start, value_end, _canonical_value = value_replacements[0]
                date_suffix = updated[value_end:value_end + 180]
                source_date = re.search(
                    r"(?i)(?<!Kandidaten-)\bDatenstichtag\s*:\s*(?P<date>20\d{2}-\d{2}-\d{2})",
                    date_suffix,
                )
                if source_date:
                    date_start = value_end + source_date.start("date")
                    date_end = value_end + source_date.end("date")
                    updated = updated[:date_start] + matrix_date + updated[date_end:]
            rs_date = re.search(r"(?i)Sektor-RS-Datenstichtag\s*:\s*20\d{2}-\d{2}-\d{2}", updated)
            if rs_date:
                updated = re.sub(
                    r"(?i)(Sektor-RS-Datenstichtag\s*:\s*)20\d{2}-\d{2}-\d{2}",
                    lambda match: match.group(1) + matrix_date,
                    updated,
                    count=1,
                )
            elif "Sektor-RS-Datenstichtag" not in updated:
                updated += f"; Sektor-RS-Datenstichtag: {matrix_date}"
            if updated != line:
                json_changed = True
            return updated

        def sync_json_value(value):
            if isinstance(value, str):
                return sync_json_string(value)
            if isinstance(value, list):
                return [sync_json_value(item) for item in value]
            if isinstance(value, dict):
                return {key: sync_json_value(item) for key, item in value.items()}
            return value

        updated_payload = sync_json_value(payload)
        if json_changed:
            newline = "\r\n" if "\r\n" in segment else "\n"
            replacement = (
                fence_lines[0]
                + json.dumps(updated_payload, ensure_ascii=False, indent=2).replace("\n", newline)
                + newline
                + fence_lines[-1]
            )
            text = text[:fence_start] + replacement + text[fence_end:]
    return text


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
    section5 = _normalize_numbered_open_position_entries(sections[6].strip())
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
    # Entity resolution can corrupt literal machine markers and the compact
    # abbreviation RS. Restore only the known exact corruption forms before
    # the public contract and downstream gates inspect the final artifact.
    final = normalize_public_report_tokens(final)
    final = synchronize_public_sector_rs_claims(final)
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


PUBLIC_SECTION_KEYS = (
    "gesamtmarkt_marktregime",
    "relative_staerke_kapitalrotation",
    "thesen_szenarien_vorschau",
    "technische_kandidaten_trading",
    "portfolio_auswirkung",
)
PUBLIC_SECTION_KEY_BY_NAME = {name.casefold(): key for name, key in zip(FIVE_SECTION_NAMES, PUBLIC_SECTION_KEYS)}
def _fenced_code_ranges(text: str) -> list[tuple[int, int]]:
    """Return source offsets occupied by Markdown fenced code blocks."""
    ranges: list[tuple[int, int]] = []
    open_fence: tuple[str, int, int] | None = None
    offset = 0
    for line in str(text or "").splitlines(keepends=True):
        marker = re.match(r"^[ \t]{0,3}(`{3,}|~{3,})", line)
        if open_fence is None:
            if marker:
                token = marker.group(1)
                open_fence = (token[0], len(token), offset)
            else:
                # Recover the malformed form emitted by some report producers:
                # prose immediately followed by a fence plus an info string,
                # e.g. ``Invalidierungstrigger: ...-```json``. It is not a
                # CommonMark fence, but treating it as an opener prevents the
                # next standalone closing fence from being mistaken for a new
                # opener and masking the rest of the report.
                inline = re.search(
                    r"(?<!\s)(?<![`~])(`{3,}|~{3,})(?=[A-Za-z][A-Za-z0-9_+-]*)",
                    line,
                )
                if inline:
                    token = inline.group(1)
                    open_fence = (token[0], len(token), offset + inline.start())
        elif marker:
            token = marker.group(1)
            char = token[0]
            if char == open_fence[0] and len(token) >= open_fence[1]:
                # A Markdown closing fence may contain only trailing whitespace.
                # A longer nested fence with an info string is code content, not a close.
                suffix = line[marker.end():].strip(" \t\r\n")
                if not suffix:
                    ranges.append((open_fence[2], offset + len(line)))
                    open_fence = None
        offset += len(line)
    if open_fence is not None:
        ranges.append((open_fence[2], len(str(text or ""))))
    return ranges


def _mask_fenced_code(text: str) -> str:
    """Mask fenced code and indented structural examples without hiding nested lists."""
    source = str(text or "")
    masked = list(source)
    for start, end in _fenced_code_ranges(source):
        for index in range(start, end):
            if masked[index] not in "\r\n":
                masked[index] = " "
    offset = 0
    structural_example = re.compile(
        r"(?i)^(?:#{1,6}[ \t]*)?\d{1,2}[.)·][ \t]+|"
        r"\[\[TRADING_RADAR_EVENTS_(?:BEGIN|END)\]\]|"
        r"TRADING_RADAR_THESEN_JSON|TECHNISCHE ANLAGE|"
        r"Vollständiger offener Positionsbestand|Geschlossene Positionen|"
        r"Datei:|Schema-Version:|SHA-256:|Datensätze:|OFFEN #|GESCHLOSSEN #|"
        r"JETZT TECHNISCH PRÜFEN:|AUF TRIGGER WARTEN:|EREIGNIS ABWARTEN:|"
        r"NICHT HANDELBAR:|VERWERFEN / INVALIDIERT:|"
        r"BESTÄTIGTE SETUPS:|FREIGEGEBENE SETUPS:|WATCHLIST:|"
        r"VERWORFENE KANDIDATEN:|ABGELEHNTE KANDIDATEN:|"
        r"(?:[-*•][ \t]*)?(?:Asset/Ticker|Ticker|Symbol)[ \t]*[:：=]|"
        r"Indizes(?:/| und )Marktbreite:|Zinsen(?:/| und )Renditen:|"
        r"Dollar(?:/|, )Liquidität(?:/| und )Volatilität:|Marktregime:"
    )
    for line in source.splitlines(keepends=True):
        content = line.rstrip("\r\n")
        indented = re.match(r"^(?: {4,}|\t+)(.*)$", content)
        if indented and structural_example.match(indented.group(1).lstrip()):
            for index in range(offset, offset + len(line)):
                if masked[index] not in "\r\n":
                    masked[index] = " "
        offset += len(line)
    return "".join(masked)


def public_section_matches(report: str):
    """Find canonical public headings outside fenced code examples."""
    text = str(report or "")
    ranges = _fenced_code_ranges(text)
    return [
        match for match in FIVE_HEADER_RE.finditer(text)
        if not any(start <= match.start() < end for start, end in ranges)
    ]


PUBLIC_NUMBERED_LINE_RE = re.compile(
    r"(?m)^(?P<indent>[ \t]{0,3})(?P<markdown>#{1,6}[ \t]*)?"
    r"(?P<number>\d{1,2})[.)·][ \t]+(?P<title>[^\r\n]+?)[ \t]*$"
)


def extract_public_sections(report: str) -> dict[str, str]:
    """Extract the five canonical public sections using the single report contract."""
    text = str(report or "")
    matches = public_section_matches(text)
    sections: dict[str, str] = {}
    for index, match in enumerate(matches):
        title = match.group("title").strip()
        key = PUBLIC_SECTION_KEY_BY_NAME.get(title.casefold())
        if key is None or key in sections:
            continue
        next_start = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        sections[key] = text[match.end():next_start].strip("\r\n ")
    return sections


def _additional_public_heading_lines(report: str) -> list[str]:
    """Find extra top-level numbered headings while ignoring fenced examples."""
    text = str(report or "")
    lines = text.splitlines()
    extras: list[str] = []
    expected = {(i, name.casefold()) for i, name in enumerate(FIVE_SECTION_NAMES, 1)}
    fence_ranges = _fenced_code_ranges(text)
    offset = 0
    for index, raw_line in enumerate(text.splitlines(keepends=True)):
        line = raw_line.rstrip("\r\n")
        in_fence = any(start <= offset < end for start, end in fence_ranges)
        offset += len(raw_line)
        if in_fence:
            continue
        match = PUBLIC_NUMBERED_LINE_RE.match(line)
        if not match:
            continue
        number = int(match.group("number"))
        title = match.group("title").strip()
        if (number, title.casefold()) in expected:
            continue
        if re.match(r"(?i)^\[(?:NEU|GEÄNDERT|GEANDERT|UNVERÄNDERT|UNVERAENDERT)\]", title):
            continue
        is_markdown_heading = bool(match.group("markdown"))
        next_line_blank = index + 1 < len(lines) and not lines[index + 1].strip()
        terminal_sentence_punctuation = bool(re.search(r"[.!?;][ \t]*$", title))
        # Preserve ordinary numbered prose when it contains a recognizable
        # finite predicate; a noun-phrase heading with terminal punctuation
        # must still be rejected. Status-tagged delta rows are handled above.
        german_english_finite_verbs = {
            "ist", "sind", "war", "waren", "wird", "werden", "wurde", "wurden",
            "hat", "haben", "hatte", "hatten", "lag", "lagen", "liegt", "liegen",
            "bleibt", "bleiben", "beträgt", "betragen", "notiert", "notieren",
            "stieg", "stiegen", "fiel", "fielen", "zeigt", "zeigen", "weist", "weisen",
            "kann", "können", "dürfte", "dürften", "erreicht", "erreichen", "verzeichnet",
            "verzeichnen", "is", "are", "was", "were", "has", "have", "shows", "trades",
            "rose", "fell", "stands", "remains",
        }
        words = {word.casefold() for word in re.findall(r"[A-Za-zÄÖÜäöüß]+", title)}
        sentence_like = terminal_sentence_punctuation and bool(words & german_english_finite_verbs)
        # A plain numbered top-level heading is still a heading when its body
        # follows immediately (without a blank line). Clear sentence-like
        # observations and explicitly status-tagged delta rows remain content.
        if is_markdown_heading or (not sentence_like and (next_line_blank or number > 5)):
            extras.append(f"{number}. {title}")
    return extras


def validate_five_part_structure(report: str) -> list[str]:
    text = str(report or "")
    errors: list[str] = []
    visible_text = _mask_fenced_code(text)
    matches = public_section_matches(text)
    found = [(int(m.group("number")), m.group("title").strip()) for m in matches]
    expected = list(enumerate(FIVE_SECTION_NAMES, start=1))
    for number, title in expected:
        count = sum(1 for found_number, found_title in found
                    if found_number == number and found_title.casefold() == title.casefold())
        if count != 1:
            errors.append(f"Pflichtabschnitt {number} ({title}): erwartet einmal, gefunden {count}")
    if len(matches) != 5 or [int(m.group("number")) for m in matches] != [1, 2, 3, 4, 5]:
        errors.append("Der Hauptbericht muss exakt fünf Hauptabschnitte in Soll-Reihenfolge enthalten")
    extra_headings = _additional_public_heading_lines(text)
    if extra_headings:
        errors.append("Zusätzliche nummerierte Hauptabschnitte unzulässig: " + "; ".join(extra_headings))
    legacy_headings = [
        match for match in LEGACY_HEADER_RE.finditer(visible_text)
        if int(match.group("number")) <= len(LEGACY_SECTION_NAMES)
        and match.group("title").strip().casefold()
        == LEGACY_SECTION_NAMES[int(match.group("number")) - 1].casefold()
    ]
    if legacy_headings:
        errors.append(
            "Legacy-Hauptüberschriften im öffentlichen Fünfteilbericht verblieben: "
            + ", ".join(f"{m.group('number')}. {m.group('title')}" for m in legacy_headings)
        )
    for index, match in enumerate(matches):
        later = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        body = text[match.end():later]
        if len(re.sub(r"[\W_]", "", body, flags=re.UNICODE)) < 20:
            errors.append(f"Pflichtabschnitt {match.group('number')} enthält zu wenig Inhalt")
    thesis_fences = _fenced_code_ranges(text)
    thesis_block_starts: list[int] = []
    for fence_start, fence_end in thesis_fences:
        fence_lines = text[fence_start:fence_end].splitlines()
        if len(fence_lines) < 2:
            continue
        opening = re.match(r"`{3,}(?P<info>[^\r\n]*)", fence_lines[0])
        if opening is None:
            continue
        info = opening.group("info").strip().casefold()
        if info in {"trading_radar_thesen_json", "json trading_radar_thesen_json"}:
            thesis_block_starts.append(fence_start)
            continue
        if info == "json" and len(fence_lines) >= 3:
            try:
                payload = json.loads("\n".join(fence_lines[1:-1]))
            except (TypeError, ValueError):
                continue
            if isinstance(payload, dict) and isinstance(payload.get("theses"), list):
                thesis_block_starts.append(fence_start)
    if len(thesis_block_starts) != 1:
        errors.append("Abschnitt 3 muss genau einen strukturierten TRADING_RADAR_THESEN_JSON-Block enthalten")
    elif len(matches) >= 4 and not (matches[2].end() < thesis_block_starts[0] < matches[3].start()):
        errors.append("TRADING_RADAR_THESEN_JSON-Block liegt nicht in Abschnitt 3")

    event_starts = list(re.finditer(re.escape(EVENTS_BEGIN), visible_text))
    event_ends = list(re.finditer(re.escape(EVENTS_END), visible_text))
    if len(event_starts) != 1 or len(event_ends) != 1:
        errors.append("Ereignis-Subblock muss genau einen Start- und Endmarker in Abschnitt 1 enthalten")
    elif event_starts[0].start() > event_ends[0].start():
        errors.append("Ereignis-Subblock-Marker sind falsch angeordnet")
    elif not (matches and matches[0].start() < event_starts[0].start() < event_ends[0].start() < matches[1].start()):
        errors.append("Ereignis-Subblock liegt nicht vollständig innerhalb Abschnitt 1")
    return errors


def validate_five_part_portfolio_content(
    report: str, *, require_position_payload: bool = False
) -> list[str]:
    """Validate portfolio prose and, for production, both complete position payloads."""
    sections = extract_public_sections(report)
    body = _mask_fenced_code(sections.get("portfolio_auswirkung", ""))
    errors: list[str] = []
    if not body:
        return ["Abschnitt 5 (Portfolio-Auswirkung) fehlt oder ist leer"]
    if not re.search(r"(?i)portfolio|position|benchmark|performance|risiko|exponierung", body):
        errors.append("Abschnitt 5 enthält keine erkennbare Portfolio-Auswirkung")
    open_marker = "Vollständiger offener Positionsbestand (autoritative Google-Drive-Quelle)"
    closed_marker = "Geschlossene Positionen – letzte 10 tatsächliche Handelstage"
    portfolio_lines = {line.strip() for line in body.splitlines()}
    has_open = open_marker in portfolio_lines
    has_closed = closed_marker in portfolio_lines
    if require_position_payload and not (has_open and has_closed):
        errors.append("Abschnitt 5: vollständige offene und geschlossene Positionsblöcke fehlen")
    if has_open or has_closed or require_position_payload:
        if not has_open or not has_closed:
            errors.append("Abschnitt 5: offene und geschlossene Positionsblöcke müssen gemeinsam vorhanden sein")
        for marker, prefix, label in (
            (open_marker, "OFFEN", "offene Positionsdaten"),
            (closed_marker, "GESCHLOSSEN", "geschlossene Positionsdaten"),
        ):
            if marker not in body:
                continue
            tail = body.split(marker, 1)[1]
            count_match = re.match(r"\s*Datensätze:\s*(\d+)\s*(?:\r?\n|$)", tail)
            if not count_match:
                errors.append(f"Abschnitt 5: Datensatzzahl für {label} fehlt/ungültig")
                continue
            declared = int(count_match.group(1))
            rows = re.findall(rf"(?m)^{prefix} #(\d+) \|", tail)
            expected_indices = [str(i) for i in range(1, declared + 1)]
            if rows != expected_indices:
                errors.append(
                    f"Abschnitt 5: {label} unvollständig oder nicht fortlaufend "
                    f"(deklarierte {declared}, gefundene Zeilen {len(rows)})"
                )
        if "TECHNISCHE ANLAGE" not in portfolio_lines or not re.search(r"(?im)^SHA-256:\s*[0-9a-f]{64}\s*$", body):
            errors.append("Abschnitt 5: technische Anlage mit SHA-256-Referenz fehlt")
    return errors


def validate_five_part_portfolio_against_annex(
    report: str, annex: Mapping[str, Any]
) -> list[str]:
    """Bind the saved section-5 rows and annex reference to the exact run-bound ZIP."""
    errors: list[str] = []
    annex_path = Path(str(annex.get("path", "")))
    if not annex_path.is_file():
        return ["Abschnitt 5: referenzierte technische Anlage fehlt beim finalen Read-back"]
    try:
        with zipfile.ZipFile(annex_path, "r") as archive:
            positions = json.loads(archive.read("positions/positions.json").decode("utf-8"))
        open_rows = positions.get("open_positions", [])
        closed_rows = positions.get("main_report_closed_positions_last_10_trading_days", [])

        def expected_rows(rows: list[dict[str, Any]], prefix: str) -> list[str]:
            output = []
            for index, row in enumerate(rows, start=1):
                fields = [f"{key}={value}" for key, value in row.items() if str(value).strip()]
                output.append(f"{prefix} #{index} | " + " | ".join(fields))
            return output

        sections = extract_public_sections(report)
        body = _mask_fenced_code(sections.get("portfolio_auswirkung", ""))
        actual_open = [line for line in body.splitlines() if line.startswith("OFFEN #")]
        actual_closed = [line for line in body.splitlines() if line.startswith("GESCHLOSSEN #")]
        if actual_open != expected_rows(open_rows, "OFFEN"):
            errors.append("Abschnitt 5: gespeicherte offene Positionszeilen weichen von positions.json der Anlage ab")
        if actual_closed != expected_rows(closed_rows, "GESCHLOSSEN"):
            errors.append("Abschnitt 5: gespeicherte geschlossene Positionszeilen weichen von positions.json der Anlage ab")
    except Exception as exc:
        errors.append(
            "Abschnitt 5: Positionspayload der technischen Anlage nicht verifizierbar: "
            f"{type(exc).__name__}: {exc}"
        )
    errors.extend(validate_report_annex_reference(report, annex))
    errors.extend(validate_technical_annex(annex_path, annex.get("sha256")))
    return list(dict.fromkeys(errors))


def validate_five_part_contract(
    report: str, *, require_position_payload: bool = True,
    annex: Mapping[str, Any] | None = None,
) -> list[str]:
    """Single public contract used by production and upload gates."""
    errors = validate_five_part_structure(report)
    errors.extend(
        validate_five_part_portfolio_content(
            report, require_position_payload=require_position_payload
        )
    )
    if annex is not None:
        errors.extend(validate_five_part_portfolio_against_annex(report, annex))
    return list(dict.fromkeys(errors))


def validate_report_annex_reference(report: str, annex: Mapping[str, Any]) -> list[str]:
    errors = []
    sections = extract_public_sections(report)
    portfolio_body = _mask_fenced_code(sections.get("portfolio_auswirkung", ""))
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
        f"Anlagenstatus: {manifest.get('completeness_status', 'INCOMPLETE')}",
    ]
    portfolio_lines = {line.strip() for line in portfolio_body.splitlines()}
    for line in expected_lines:
        if line not in portfolio_lines:
            errors.append(f"Anlagenreferenz in Abschnitt 5 fehlt/abweichend: {line}")
    return errors
