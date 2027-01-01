"""Equal-weighted arithmetic mean of one-unit trade returns in percent.

Each unique trade contributes exactly one share/unit:
- closed trades: entry to exit price
- open trades: entry to current price
- long and short directions are handled explicitly
- costs are zero
- currencies are deliberately ignored because each trade return is calculated
  as a percentage in its own quote currency; individual trade percentages are averaged equally.

This is a trade-return basket metric, not a capital-weighted portfolio return.
"""
from __future__ import annotations

import csv
import hashlib
import math
from datetime import datetime, timedelta
from pathlib import Path
from typing import Iterable


CLOSED = {"verkauft", "gestoppt", "geschlossen", "closed", "sold", "stopped"}
OPEN = {"offen", "open", "aktiv", "active"}
LONG = {"long", "buy", "kauf", "long-position"}
SHORT = {"short", "sell", "verkauf", "leer", "short-position"}
# EUNL.DE is the externally selected MSCI World comparison instrument in this
# Trading-Radar project, not a system-generated trade. It must never dilute
# the equal-weighted system-trade result. Other rows can be explicitly marked
# as system trades via Portfolio_Rolle/Trade_Rolle if they share this ticker.
EXTERNAL_BENCHMARK_TICKERS = {"EUNL.DE"}
BENCHMARK_ROLE_VALUES = {"benchmark", "benchmarkposition", "benchmark_position", "vergleichsindex", "vergleichsposition"}


def _num(value):
    raw = str(value or "").strip().replace("%", "")
    if not raw:
        return None
    raw = raw.replace(" ", "").replace("’", "").replace("'", "")
    if "," in raw and "." in raw:
        raw = raw.replace(".", "").replace(",", ".") if raw.rfind(",") > raw.rfind(".") else raw.replace(",", "")
    elif "," in raw:
        raw = raw.replace(",", ".")
    try:
        number = float(raw)
        return number if math.isfinite(number) else None
    except (ValueError, TypeError):
        return None


def _date_key(value):
    raw = str(value or "").strip()
    if not raw:
        return None
    for fmt in ("%d.%m.%Y", "%Y-%m-%d", "%d/%m/%Y", "%d.%m.%Y %H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(raw, fmt).date().isoformat()
        except ValueError:
            pass
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).date().isoformat()
    except ValueError:
        # Google Sheets UNFORMATTED_VALUE exports date cells as serial numbers.
        # Accept only a plausible calendar range; ordinary prices must not be
        # reinterpreted as dates. Google Sheets/Excel share the 1899-12-30 epoch.
        try:
            serial = float(raw)
            if math.isfinite(serial) and 30000 <= serial <= 60000:
                return (datetime(1899, 12, 30) + timedelta(days=serial)).date().isoformat()
        except (TypeError, ValueError, OverflowError):
            pass
        return None


def _csv_delimiter(handle) -> str:
    sample = handle.read(8192)
    handle.seek(0)
    first = next((line for line in sample.splitlines() if line.strip()), "")
    return max((";", ",", "\t", "|"), key=lambda d: first.count(d))


def _read_rows(path: Path):
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle, delimiter=_csv_delimiter(handle)))


def _read_headers(path: Path) -> list[str]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return next(csv.reader(handle, delimiter=_csv_delimiter(handle)), [])


def select_master_sheet_performance_sources(
    input_files: dict | None = None, *, working_directory: str | Path = ".",
) -> list[str]:
    """Select Tab 1 for open trades and only the exported master Tab 2 for closed trades.

    The local recovery/initialbestand CSVs are intentionally never returned.
    If Tab 2 is absent, its expected path is still returned so calculation fails closed.
    """
    workdir = Path(working_directory)
    open_candidates = {"check": set(), "raw": set()}
    for source_value in (input_files or {}).values():
        if not isinstance(source_value, (str, Path)):
            continue
        source_path = str(source_value)
        base_name = Path(source_path).name.casefold()
        if base_name == "offene positionen+check.csv":
            open_candidates["check"].add(source_path)
        elif base_name == "offene_positionen.csv":
            open_candidates["raw"].add(source_path)
    local_check = workdir / "Offene Positionen+Check.csv"
    local_raw = workdir / "Offene_Positionen.csv"
    if local_check.is_file():
        open_candidates["check"].add(str(local_check))
    if local_raw.is_file():
        open_candidates["raw"].add(str(local_raw))
    if local_check.is_file():
        selected = [str(local_check)]
    elif open_candidates["check"]:
        selected = [sorted(open_candidates["check"], key=str.casefold)[0]]
    elif local_raw.is_file():
        selected = [str(local_raw)]
    elif open_candidates["raw"]:
        selected = [sorted(open_candidates["raw"], key=str.casefold)[0]]
    else:
        # An expected open-source path keeps the overall result fail-closed
        # instead of silently reporting a closed-only portfolio as complete.
        selected = [str(local_check)]
    selected.append(str(workdir / "Geschlossene Positionen_Tab2.csv"))
    return selected


def calculate_portfolio_performance(
    source_paths: Iterable[str | Path], *,
    authoritative_closed_source: str | Path | None = None,
) -> dict:
    """Average individual percentage returns for all unique open and closed one-unit trades."""
    chosen: dict[tuple[str, ...], dict] = {}
    source_names: list[str] = []
    source_row_counts: dict[str, int] = {}
    issues: list[str] = []
    duplicate_conflicts: list[str] = []
    benchmark_excluded: set[str] = set()
    benchmark_excluded_ids: set[tuple[str, ...]] = set()
    rows_seen = 0
    open_source_identities: set[tuple[str, str, str]] = set()
    authoritative_path = (
        Path(authoritative_closed_source).expanduser().resolve()
        if authoritative_closed_source is not None else None
    )
    authoritative_source_seen = False
    authoritative_source_rows = 0
    authoritative_source_issues: list[str] = []
    authoritative_source_conflicts: list[str] = []
    ignored_non_authoritative_closed_rows = 0

    def add_issue(message: str, *, authoritative_closed: bool = False) -> None:
        issues.append(message)
        if authoritative_closed:
            authoritative_source_issues.append(message)

    def add_conflict(message: str, *, authoritative_closed: bool = False) -> None:
        duplicate_conflicts.append(message)
        if authoritative_closed:
            authoritative_source_conflicts.append(message)

    for raw_path in source_paths:
        path = Path(raw_path)
        is_authoritative_source = bool(
            authoritative_path is not None and path.expanduser().resolve() == authoritative_path
        )
        if not path.is_file():
            add_issue(
                f"Quelle fehlt: {path.name}",
                authoritative_closed=is_authoritative_source,
            )
            continue
        if path.suffix.lower() not in {".csv", ".tsv"}:
            continue
        try:
            if is_authoritative_source or (
                authoritative_path is not None
                and path.name.casefold() in {"offene positionen+check.csv", "offene_positionen.csv"}
            ):
                headers = {str(value or "").strip().casefold() for value in _read_headers(path)}
                if is_authoritative_source:
                    authoritative_source_seen = True
                    required_headers = {
                        "ticker", "einstiegsdatum", "einstieg", "ausstiegsdatum",
                        "ausstiegskurs", "status", "richtung",
                    }
                    missing_headers = sorted(required_headers - headers)
                    if missing_headers:
                        add_issue(
                            "Autoritativer Google-Drive-Tab-2-Export: Pflichtspalten fehlen: "
                            + ", ".join(missing_headers),
                            authoritative_closed=True,
                        )
                else:
                    required_open_headers = {"ticker", "einstiegsdatum", "einstieg", "status", "richtung"}
                    missing_open_headers = sorted(required_open_headers - headers)
                    if missing_open_headers:
                        add_issue(
                            f"{path.name}: Pflichtspalten für offene Positionen fehlen: "
                            + ", ".join(missing_open_headers),
                        )
            rows = _read_rows(path)
        except (OSError, csv.Error, UnicodeError) as exc:
            add_issue(
                f"{path.name}: Lesefehler {type(exc).__name__}",
                authoritative_closed=is_authoritative_source,
            )
            continue
        source_names.append(path.name)
        source_row_counts[path.name] = 0
        seen_in_source: set[tuple[str, ...]] = set()
        for row_no, row in enumerate(rows, start=2):
            if not any(str(v or "").strip() for v in row.values()):
                continue
            rows_seen += 1
            source_row_counts[path.name] += 1
            if is_authoritative_source:
                authoritative_source_rows += 1
            norm = {str(k or "").strip().casefold(): v for k, v in row.items()}

            def get(*names):
                for name in names:
                    value = norm.get(name.casefold())
                    if value is not None and str(value).strip():
                        return str(value).strip()
                return ""

            ticker = get("Ticker", "Symbol").upper()
            role_raw = get("Portfolio_Rolle", "Portfolio Rolle", "Trade_Rolle", "Trade Rolle", "Positionstyp", "Rolle").casefold().strip()
            benchmark_flag = get("Ist_Benchmark", "Benchmarkposition", "Is_Benchmark").casefold().strip()
            explicitly_benchmark = (role_raw in BENCHMARK_ROLE_VALUES or benchmark_flag in {"1", "true", "ja", "yes", "y"})
            date_raw = get("Einstiegsdatum", "Kaufdatum", "Entry Date")
            entry_date = _date_key(date_raw)
            entry = _num(get("Einstieg", "Einstiegskurs", "Kaufkurs", "Entry"))
            status_raw = get("Status").casefold()
            direction_raw = get("Richtung", "Side").casefold()
            trade_id = get("Trade_ID", "Trade ID", "TradeID", "Position_ID", "Position ID").strip()
            is_closed = status_raw in CLOSED
            if authoritative_path is not None:
                if is_closed and not is_authoritative_source:
                    # A closed row from any other file is never a fallback or
                    # supplement to the authoritative Google Drive Tab 2.
                    ignored_non_authoritative_closed_rows += 1
                    continue
                if is_authoritative_source and not is_closed:
                    add_issue(
                        f"{path.name}:{row_no} {ticker or '[ohne Ticker]'}: Tab 2 enthält einen "
                        f"nicht geschlossenen Status ({status_raw or 'leer'}).",
                        authoritative_closed=True,
                    )
                    continue
            if explicitly_benchmark or ticker in EXTERNAL_BENCHMARK_TICKERS:
                benchmark_excluded.add(ticker or "[ohne Ticker]")
                benchmark_identity = trade_id.casefold() if trade_id else (
                    f"{entry:.12g}" if entry is not None else ""
                ) + "|" + direction_raw
                benchmark_excluded_ids.add((ticker, entry_date or "", benchmark_identity))
                continue

            # Prefer a stable trade identifier. If the source has none, use
            # ticker + entry date + entry price + direction. This prevents two
            # separate same-ticker/same-day entries at different prices from
            # being collapsed into one. Exact same-price collisions without an
            # ID remain ambiguous and fail closed.
            identity_tail = trade_id.casefold() if trade_id else (
                f"{entry:.12g}" if entry is not None else ""
            ) + "|" + direction_raw
            key = (ticker, entry_date or "", identity_tail)
            if status_raw in OPEN and ticker:
                open_source_identities.add(key)
            if key in seen_in_source:
                add_conflict(
                    f"{ticker}/{entry_date}: mehrfacher Eintrag derselben Trade-Identität innerhalb "
                    f"der Quelle {path.name}; ohne eindeutige Trade-ID nicht deduplizierbar",
                    authoritative_closed=is_authoritative_source,
                )
                continue
            if ticker and entry_date:
                seen_in_source.add(key)

            missing = []
            if not ticker: missing.append("Ticker")
            if not entry_date: missing.append("gültiges Einstiegsdatum")
            product_type = get("Produkt_Typ", "Produkt Typ", "Instrumententyp", "Product Type").casefold()
            option_wkn = get("OS_WKN", "Optionsschein_WKN", "WKN")
            is_option = (
                any(token in product_type for token in ("optionsschein", "option", "warrant", "hebelprodukt"))
                or (bool(option_wkn) and not product_type)
            )
            if is_option:
                option_entry = _num(get("OS_Einstiegskurs", "OS Einstiegskurs", "Optionsschein_Einstieg"))
                if option_entry is None or option_entry <= 0:
                    missing.append("gültiger Optionsschein-Einstiegskurs")
            elif entry is None or entry <= 0:
                missing.append("gültiger Einstiegskurs")
            if status_raw not in CLOSED | OPEN: missing.append("gültiger Status")
            if direction_raw not in LONG | SHORT: missing.append("eindeutige Richtung")
            # A lower-priority export may contain a stale/incomplete duplicate
            # of a row already supplied with better fields by the preferred
            # source (e.g. raw open positions vs. the enriched Check export).
            if (missing and not is_authoritative_source and ticker and entry_date
                    and key in chosen and chosen[key]["source"] != path.name):
                continue
            if missing:
                add_issue(
                    f"{path.name}:{row_no} {ticker or '[ohne Ticker]'}: fehlend/ungültig: {', '.join(missing)}",
                    authoritative_closed=is_authoritative_source,
                )
                continue

            # For an option/warrant, the underlying share price is not the
            # traded instrument's return. Use the option's own percentage
            # return, which is already expressed per one unit of that trade.
            # If that quote is absent, fail closed instead of substituting the
            # underlying's performance.
            option_entry = _num(get("OS_Einstiegskurs", "OS Einstiegskurs", "Optionsschein_Einstieg")) if is_option else None
            mark = _num(get("OS_Ausstiegskurs", "OS_Ausstieg", "OS_Manueller_Kurs", "OS_Aktueller_Kurs")) if is_option else _num(
                get("Ausstiegskurs", "Verkaufskurs", "Exit") if is_closed
                else get("Aktueller_Kurs", "Aktueller Kurs", "Kurs aktuell", "Last", "Current Price")
            )
            # Der Optionsschein ist das gehandelte Instrument. Wenn eine
            # explizite OS-Performance fehlt, wird sie aus OS-Einstieg und
            # OS-Ausstiegs-/Marktkurs berechnet. Underlying-Kurse sind tabu.
            option_return = None
            if is_option and option_entry and option_entry > 0 and mark and mark > 0:
                option_return = (mark - option_entry) / option_entry * 100.0
            if is_option and option_return is None:
                add_issue(
                    f"{path.name}:{row_no} {ticker}: Optionsschein-Einstiegs- oder Optionsschein-Ausstiegskurs fehlt/ungültig; Underlying-Rendite wird nicht ersatzweise verwendet",
                    authoritative_closed=is_authoritative_source,
                )
                continue
            if (not is_authoritative_source and not is_option and (mark is None or mark <= 0)
                    and key in chosen and chosen[key]["source"] != path.name):
                # A lower-priority duplicate export may omit the current mark;
                # retain the already validated enriched record.
                continue
            if not is_option and (mark is None or mark <= 0):
                add_issue(
                    f"{path.name}:{row_no} {ticker}: {'Ausstiegskurs' if is_closed else 'aktueller Kurs'} fehlt/ungültig",
                    authoritative_closed=is_authoritative_source,
                )
                continue

            sign = -1.0 if direction_raw in SHORT else 1.0
            return_pct = option_return if is_option else sign * (mark - entry) / entry * 100.0
            # If the source also stores a performance percentage, reconcile it
            # against the independently reproducible price-derived return.
            # Never silently choose whichever number looks more favorable.
            stored_return_raw = get("OS_Performance%", "OS Performance%", "Optionsschein_Performance%") if is_option else get(
                "Performance_Seit_Einstieg%", "Performance Seit Einstieg%", "Performance%", "Rendite%"
            )
            stored_return = _num(stored_return_raw) if stored_return_raw else None
            if stored_return is not None and not math.isclose(
                stored_return, return_pct, rel_tol=0.0, abs_tol=0.15
            ):
                add_issue(
                    f"{path.name}:{row_no} {ticker}: gespeicherte Einzelrendite {stored_return:+.2f}% "
                    f"widerspricht der aus Einstieg und {'Optionsschein-' if is_option else ''}Kurs "
                    f"reproduzierten Rendite {return_pct:+.2f}% (Toleranz 0,15 Prozentpunkte).",
                    authoritative_closed=is_authoritative_source,
                )
            record = {
                "ticker": ticker, "entry_date": entry_date,
                "trade_identity_hash": hashlib.sha256("|".join(key).encode("utf-8")).hexdigest()[:16],
                "identity_key": key,
                "entry": (option_entry if is_option else entry),
                "identity_entry": entry, "mark": mark, "status": "CLOSED" if is_closed else "OPEN",
                "direction": "SHORT" if sign < 0 else "LONG", "sign": sign,
                "pnl_one_unit": (sign * (mark - option_entry) if is_option and mark is not None else (None if is_option else sign * (mark - entry))),
                "return_pct": return_pct,
                "unit": 1, "source": path.name, "row": row_no,
            }
            previous = chosen.get(key)
            if previous is None:
                chosen[key] = record
                continue

            if (not math.isclose(previous.get("identity_entry", previous["entry"]), entry, rel_tol=1e-9, abs_tol=1e-9)
                    or previous["direction"] != record["direction"]):
                add_conflict(
                    f"{ticker}/{entry_date}: widersprüchlicher Einstieg oder Richtung "
                    f"({previous['source']}:{previous['row']} vs {path.name}:{row_no})",
                    authoritative_closed=is_authoritative_source,
                )
                continue

            if previous["status"] != record["status"]:
                # A verified closed row supersedes an older open snapshot.
                if record["status"] == "CLOSED":
                    chosen[key] = record
                continue
            if not math.isclose(previous["mark"], mark, rel_tol=1e-9, abs_tol=1e-9):
                add_conflict(
                    f"{ticker}/{entry_date}: widersprüchliche Kursstände in mehreren Quellen "
                    f"({previous['source']}:{previous['row']} vs {path.name}:{row_no})",
                    authoritative_closed=is_authoritative_source,
                )

    if authoritative_path is not None and not authoritative_source_seen:
        add_issue(
            f"Autoritativer Google-Drive-Tab-2-Export fehlt oder wurde nicht eingelesen: {authoritative_path.name}",
            authoritative_closed=True,
        )

    records = list(chosen.values())
    closed = [r for r in records if r["status"] == "CLOSED"]
    opened = [r for r in records if r["status"] == "OPEN"]
    if not records:
        issues.append("Keine gültigen offenen/geschlossenen Trades gefunden.")
    if duplicate_conflicts:
        issues.extend(duplicate_conflicts)

    valid_open_identities = {tuple(record["identity_key"]) for record in opened}
    unusable_open_identities = open_source_identities - valid_open_identities
    unusable_open_tickers = sorted({item[0] for item in unusable_open_identities})
    complete = bool(records) and not issues and not duplicate_conflicts
    portfolio_pct = (
        sum(r["return_pct"] for r in records) / len(records)
        if complete and records else None
    )
    closed_source_records = [
        record for record in closed
        if authoritative_path is None or record["source"] == authoritative_path.name
    ]
    closed_source_complete = bool(closed_source_records) and not authoritative_source_issues and not authoritative_source_conflicts
    closed_average_pct = (
        sum(record["return_pct"] for record in closed_source_records) / len(closed_source_records)
        if closed_source_complete else None
    )
    # Auch der offene Positionsdurchschnitt ist nur bei vollständiger
    # Abdeckung aller offenen Datensätze ausweisbar. Keine Teilmengenmittel.
    average_open_pct = (
        sum(r["return_pct"] for r in opened) / len(opened)
        if complete and opened else None
    )
    return {
        "status": "AVAILABLE" if complete else "NOT_AVAILABLE",
        "portfolio_total_pct": portfolio_pct,
        "average_trade_return_pct": portfolio_pct,
        "average_position_pct": average_open_pct,
        "closed_average_pct": closed_average_pct,
        "closed_performance_status": "AVAILABLE" if closed_average_pct is not None else "NOT_AVAILABLE",
        "authoritative_closed_source": authoritative_path.name if authoritative_path is not None else None,
        "authoritative_closed_source_rows": authoritative_source_rows,
        "ignored_non_authoritative_closed_rows": ignored_non_authoritative_closed_rows,
        "trade_count": len(records), "closed_count": len(closed), "open_count": len(opened),
        "unusable_open_count": len(unusable_open_identities),
        "unusable_open_tickers": unusable_open_tickers,
        "rows_seen": rows_seen, "source_row_counts": source_row_counts,
        "unit_per_trade": 1, "costs": 0,
        "aggregation": "arithmetic_mean_of_individual_trade_return_percentages",
        "average_position_scope": "currently_open_trades_only",
        "currency_conversion": False, "currency_independent": True,
        # Portfolio trade returns use the instrument's recorded entry/exit or
        # current mark only. Technical OHLCV history is a separate analysis
        # dependency and must never gate this arithmetic aggregation.
        "technical_history_required": False,
        "benchmark_comparison_included": False,
        "benchmark_excluded_tickers": sorted(benchmark_excluded),
        "benchmark_excluded_count": len(benchmark_excluded_ids),
        "sources": sorted(set(source_names)),
        "duplicate_conflicts": duplicate_conflicts, "issues": issues, "records": records,
    }


def format_performance_block(result: dict) -> str:
    def fmt(value):
        return f"{value:+.2f}".replace(".", ",") + " %"
    portfolio = fmt(result["portfolio_total_pct"]) if result["portfolio_total_pct"] is not None else "NICHT VERFÜGBAR"
    average = fmt(result["average_position_pct"]) if result["average_position_pct"] is not None else "NICHT VERFÜGBAR"
    closed_average = fmt(result.get("closed_average_pct")) if result.get("closed_average_pct") is not None else "NICHT VERFÜGBAR"
    detail_payload = ""
    detail_digest = "NICHT VERFÜGBAR"
    if result["status"] == "AVAILABLE":
        ordered = sorted(
            result["records"],
            key=lambda item: (item["ticker"], item["entry_date"], item["status"],
                              item["direction"], item["entry"], item["mark"]),
        )
        detail_payload = ";".join(
            "|".join((
                str(item["ticker"]), str(item["entry_date"]), str(item["trade_identity_hash"]),
                str(item["status"]), str(item["direction"]), f"{float(item['entry']):.10f}",
                f"{float(item['mark']):.10f}", f"{float(item['return_pct']):.10f}",
            ))
            for item in ordered
        )
        detail_digest = hashlib.sha256(detail_payload.encode("utf-8")).hexdigest()
    lines = [
        "Portfolio-Performance (Python-Berechnung):",
        f"Portfolio-Gesamtperformance: {portfolio}",
        f"Ø Positionsperformance: {average}",
        f"Ø Performance geschlossener Positionen: {closed_average} "
        f"(Status={result.get('closed_performance_status', 'NICHT VERFÜGBAR')}; "
        f"Quelle: {result.get('authoritative_closed_source') or 'geschlossene Trade-Datensätze'}; "
        f"Quellzeilen={result.get('authoritative_closed_source_rows', result.get('closed_count', 0))}; "
        f"fremde geschlossene Quellzeilen ignoriert={result.get('ignored_non_authoritative_closed_rows', 0)})",
        f"Performance-Datenbasis: {result['trade_count']} eindeutige Trades; abgeschlossen={result['closed_count']}; offen={result['open_count']}; "
        f"zusätzlich nicht aggregierbare offene Quellpositionen={result.get('unusable_open_count', 0)} "
        f"({', '.join(result.get('unusable_open_tickers', [])) or 'keine'}); Quellzeilen={result.get('rows_seen', 0)}",
        "Berechnungsmethode: gleichgewichteten arithmetischen Mittelwert der individuellen prozentualen Renditen aller eindeutigen offenen und abgeschlossenen System-Trades; jeder Trade zählt genau einmal; genau 1 Stück je Trade; abgeschlossene Trades zum Ausstiegskurs; offene Trades zum aktuellen Kurs; Kosten=0; keine Kapitalgewichtung und keine Währungsumrechnung.",
        "Benchmarkpositionen ausgeschlossen: " + (", ".join(result.get("benchmark_excluded_tickers", [])) if result.get("benchmark_excluded_tickers") else "KEINE") + f" (Anzahl={result.get('benchmark_excluded_count', 0)}); externe Vergleichspositionen zählen nicht als System-Trades.",
        "Formel je Trade: Long=(Kurs-Einstieg)/Einstieg*100; Short=(Einstieg-Kurs)/Einstieg*100. Portfolio-Gesamtperformance=Summe der Einzelrenditen geteilt durch Anzahl eindeutiger Trades; Stückzahl 1; Kosten 0.",
        "Positionsdurchschnitt: arithmetisches Mittel ausschließlich der aktuell offenen Einzelrenditen; kein Ersatz für die Portfolio-Gesamtperformance.",
        "Technische Kurshistorie: für diese Performanceaggregation nicht erforderlich; maßgeblich sind ausschließlich valide Einstiegs- und Ausstiegs-/Aktuellkurse der jeweiligen Position. Benchmarkdaten werden separat geprüft.",
        "Performance-Einzelrenditen: " + (detail_payload or "NICHT VERFÜGBAR"),
        "Performance-Einzelrenditen-SHA256: " + detail_digest,
        "Datenquellen: " + (", ".join(result["sources"]) if result["sources"] else "NICHT VERFÜGBAR"),
    ]
    if result["issues"]:
        lines.append("Performance-Datenlücken: " + " | ".join(result["issues"]))
    return "\n".join(lines)
