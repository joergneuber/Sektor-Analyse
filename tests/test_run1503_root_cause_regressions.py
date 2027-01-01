"""Root-cause regressions for Trading-Radar main run 53148326728 (2027-01-01)."""
from datetime import date
import datetime as datetime_module
import ast
import re
from pathlib import Path

from trading_radar_market_first import normalize_event_section
from trading_radar_quality_repairs import suppress_market_index_quality_conflicts
from trading_radar_report_gate import _validate_m05_m10
from tests.test_trading_radar_fomc_degraded_calendar import requester_for_annual
from tests.test_trading_radar_report_gate import report_fixture


def _load_macro_conflict_dates_helper():
    source_path = Path(__file__).resolve().parents[1] / "makro_szenario.py"
    tree = ast.parse(source_path.read_text(encoding="utf-8"))
    function = next(
        node for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "_market_conflict_dates"
    )
    namespace = {"re": re, "dt": datetime_module}
    exec(
        compile(ast.Module(body=[function], type_ignores=[]), str(source_path), "exec"),
        namespace,
    )
    return namespace["_market_conflict_dates"]


def _run1503_event_report():
    event = """- Ereignis-Uhrzeit: FOMC Zinsentscheid
Event-ID: FOMC_DECISION
- Zeitzone: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)
- Kennzahl: FOMC-Zinsentscheid / Zielkorridor Fed Funds Rate
- Zeitraum: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)
- Letzter Wert: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)
- Konsens: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)
- Quelle: Federal Reserve preliminary annual meeting calendar
- Datum: 2027-01-27
Uhrzeit: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)
- Betroffene These: makro_zins_infrastruktur_2026
- Datum: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)
- Quellenprüfung: NICHT VERIFIZIERT (Datum nicht belegt)
Uhrzeit: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)
Zeitzone: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)
Kennzahl: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)
Berichtszeitraum: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)
Letzter Wert: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)
Konsens: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)"""
    return (
        "1. Gesamtmarkt und Marktregime\n"
        "[[TRADING_RADAR_EVENTS_BEGIN]]\n"
        + event
        + "\n[[TRADING_RADAR_EVENTS_END]]\n"
        "2. Relative Stärke und Kapitalrotation\n"
    )


def _sp500_conflict_fixture(extra_current_claim=""):
    report = """1. Gesamtmarkt und Marktregime
Marktregime-Datenstichtag: 2026-12-31
Datenstand UTC: 2027-01-01T14:27:58+00:00
<!-- TRADING_RADAR_HISTORICAL_DELTA_START -->
Wichtigste Veränderungen seit dem letzten Bericht:
ENTFALLEN AUS DER DELTA-LISTE:
- S&P 500 Index (^GSPC) 1M-Performance -5.97%; Quelle: Yahoo Finance.
- S&P 500 Index (^GSPC) Schlusskurs 6974.08 Punkte; Quelle: Yahoo Finance.
Stärkste Belege:
<!-- TRADING_RADAR_HISTORICAL_DELTA_END -->
""" + extra_current_claim + """
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->
- Index S&P 500 (^GSPC): NICHT VERFÜGBAR; 1M NICHT VERFÜGBAR (Grund=YF_SOURCE_CLOSE_CONFLICT); 3M NICHT VERFÜGBAR (Grund=YF_SOURCE_CLOSE_CONFLICT); Datenstichtag: 2026-12-31; Quelle: Yahoo Finance (^GSPC); Status: SOURCE_CONFLICT; Grund: SOURCE_CONFLICT.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->
Relative-Stärke-Matrix
Indizes (absolute Adj-Close-Performance):
3. Thesen, Szenarien und Vorschau
"""
    macro = (
        "S&P 500: NICHT VERFÜGBAR | STATUS=DATA_QUALITY_CONFLICT | "
        "SOURCE=^GSPC | REASON=YF_SOURCE_CLOSE_CONFLICT | DATES=unbekannt\n"
    )
    return report, macro


def test_macro_conflict_dates_reads_observed_dates_and_legacy_date_without_inference():
    conflict_dates = _load_macro_conflict_dates_helper()
    assert conflict_dates([
        {"observed_dates": ["2026-12-22", "2026-12-23"], "date": "2026-12-23"},
        {"date": "2026-12-24"},
        {"observed_dates": ["not-a-date", "2026-02-30"]},
    ]) == "2026-12-22,2026-12-23,2026-12-24"
    assert conflict_dates([{"observed_dates": ["unknown"]}]) == "unbekannt"


def test_run1503_bare_betroffene_these_is_continuation_not_phantom_event():
    normalized, findings = normalize_event_section(
        _run1503_event_report(),
        today=date(2027, 1, 1),
        fomc_requester=requester_for_annual,
    )

    assert "Ereignis ohne Datum" not in findings
    assert "Ereignis ohne verifizierte Quelle" not in findings
    assert any(item.startswith("FOMC-Uhrzeit nicht live verifiziert") for item in findings)
    assert normalized.count("Event-ID: FOMC_DECISION") == 1
    assert "Datum: 2027-01-27" in normalized
    # The marker-based public report path is audit-only: it must preserve the
    # source-bound bytes and must not inject transient live-verifier output.
    assert normalized == _run1503_event_report()
    assert "Datum: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)" in normalized
    assert "DATUM_OFFIZIELL_VORLÄUFIG_AUFGEFÜHRT" not in normalized


def test_marked_event_parser_keeps_betroffene_these_assetklasse_field_in_same_record():
    report = (
        "1. Gesamtmarkt und Marktregime\n"
        "[[TRADING_RADAR_EVENTS_BEGIN]]\n"
        "- Ereignis-Uhrzeit: FOMC Zinsentscheid\n"
        "Event-ID: FOMC_DECISION\n"
        "- Quelle: Federal Reserve preliminary annual meeting calendar\n"
        "- Datum: 2027-01-27\n"
        "- Betroffene These / Assetklasse / offene Positionen: makro_zins_infrastruktur_2026\n"
        "- Datum: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)\n"
        "- Quellenprüfung: NICHT VERIFIZIERT (Datum nicht belegt)\n"
        "[[TRADING_RADAR_EVENTS_END]]\n"
        "2. Relative Stärke und Kapitalrotation\n"
    )
    normalized, findings = normalize_event_section(
        report,
        today=date(2027, 1, 1),
        fomc_requester=requester_for_annual,
    )
    assert "makro_zins_infrastruktur_2026" in normalized
    assert "Datum: 2027-01-27" in normalized
    # Marker mode audits the whole source-bound record but does not rewrite it.
    assert normalized == report
    assert "Datum: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)" in normalized
    assert "Ereignis mit widersprüchlichen Datumsangaben" not in findings
    assert "Ereignis ohne Datum" not in findings


def test_marked_event_parser_audits_date_after_betroffene_these_assetklasse_field():
    report = (
        "1. Gesamtmarkt und Marktregime\n"
        "[[TRADING_RADAR_EVENTS_BEGIN]]\n"
        "- Ereignis-Uhrzeit: FOMC Zinsentscheid\n"
        "Event-ID: FOMC_DECISION\n"
        "- Quelle: Federal Reserve preliminary annual meeting calendar\n"
        "- Datum: 2027-01-27\n"
        "- Betroffene These / Assetklasse / offene Positionen: makro_zins_infrastruktur_2026\n"
        "- Datum: 2027-01-28\n"
        "[[TRADING_RADAR_EVENTS_END]]\n"
        "2. Relative Stärke und Kapitalrotation\n"
    )
    normalized, findings = normalize_event_section(
        report,
        today=date(2027, 1, 1),
        fomc_requester=requester_for_annual,
    )
    assert normalized == report
    assert "Ereignis mit widersprüchlichen Datumsangaben" in findings


def test_report_gate_does_not_split_betroffene_these_into_second_event():
    text = report_fixture().replace(
        "Uhrzeit: 14:30 | Zeitzone: ET | Kennzahl: CPI | Berichtszeitraum: Q3 2026 | letzter Wert: 2.8 | Konsens: 2.9.",
        "- Ereignis: FOMC-Zinsentscheid\n"
        "- Datum: 2027-01-27\n"
        "- Uhrzeit: NICHT VERFÜGBAR\n"
        "- Zeitzone: NICHT VERFÜGBAR\n"
        "- Kennzahl: FOMC-Zinsentscheid / Fed Funds Rate\n"
        "- Berichtszeitraum: NICHT VERFÜGBAR\n"
        "- Letzter Wert: NICHT VERFÜGBAR\n"
        "- Betroffene These: makro_zins_infrastruktur_2026\n"
        "- Datum: NICHT VERFÜGBAR",
    )
    errors = []
    _validate_m05_m10(text, errors)
    assert not [item for item in errors if "M-08" in item], errors


def test_sp500_historical_removed_delta_values_do_not_block_explicit_snapshot_gap():
    report, macro = _sp500_conflict_fixture()
    updated, findings = suppress_market_index_quality_conflicts(report, macro)

    assert findings == []
    assert "- S&P 500 Index (^GSPC) 1M-Performance -5.97%" in updated
    assert "- S&P 500 Index (^GSPC) Schlusskurs 6974.08 Punkte" in updated
    assert "Status: SOURCE_CONFLICT" in updated
    assert "Index S&P 500 (^GSPC): NICHT VERFÜGBAR" in updated



def test_sp500_historical_removed_delta_value_is_preserved_while_current_delta_is_blocked():
    report, macro = _sp500_conflict_fixture()
    report = report.replace(
        "ENTFALLEN AUS DER DELTA-LISTE:",
        "- S&P 500 (^GSPC) Schlusskurs 7000 Punkte; Nachher: 7000.\n"
        "ENTFALLEN AUS DER DELTA-LISTE:",
        1,
    )
    updated, findings = suppress_market_index_quality_conflicts(report, macro)

    assert findings == []
    assert "Schlusskurs NICHT VERFÜGBAR (DATA_QUALITY_CONFLICT)" in updated
    assert "Nachher: NICHT VERFÜGBAR" in updated
    assert "Schlusskurs 6974.08 Punkte" in updated


def test_sp500_known_conflict_dates_keep_historical_delta_and_dated_gap_safe():
    report, macro = _sp500_conflict_fixture()
    macro = macro.replace("DATES=unbekannt", "DATES=2026-12-22,2026-12-23")
    updated, findings = suppress_market_index_quality_conflicts(report, macro)

    assert findings == []
    assert "Schlusskurs 6974.08 Punkte" in updated
    snapshot_row = next(line for line in updated.splitlines() if "Index S&P 500 (^GSPC)" in line)
    matrix_row = next(
        line for line in updated.splitlines()
        if line.startswith("- S&P 500 (^GSPC)") and "1M NICHT VERFÜGBAR" in line
    )
    assert "Status: SOURCE_CONFLICT" in snapshot_row
    assert "Status: DATA_QUALITY_CONFLICT" in matrix_row
    assert matrix_row.count("YF_SOURCE_CLOSE_CONFLICT") == 2


def test_sp500_known_conflict_dates_block_current_undated_claim_but_preserve_history():
    current_claim = (
        "S&P 500 (^GSPC) bei 7000 Punkte; Datenstichtag: 2026-12-31.\\n"
    )
    report, macro = _sp500_conflict_fixture(current_claim)
    macro = macro.replace("DATES=unbekannt", "DATES=2026-12-22,2026-12-23")
    updated, findings = suppress_market_index_quality_conflicts(report, macro)

    assert findings == []
    assert "S&P 500 (^GSPC) bei 7000 Punkte" not in updated
    assert "S&P 500 (^GSPC): NICHT VERFÜGBAR | STATUS=DATA_QUALITY_CONFLICT" in updated
    assert "Schlusskurs 6974.08 Punkte" in updated


def test_sp500_newer_numeric_snapshot_supersedes_older_conflict_dates():
    report, macro = _sp500_conflict_fixture()
    macro = macro.replace("DATES=unbekannt", "DATES=2026-12-22,2026-12-23")
    report = report.replace(
        "- Index S&P 500 (^GSPC): NICHT VERFÜGBAR; 1M NICHT VERFÜGBAR "
        "(Grund=YF_SOURCE_CLOSE_CONFLICT); 3M NICHT VERFÜGBAR "
        "(Grund=YF_SOURCE_CLOSE_CONFLICT); Datenstichtag: 2026-12-31; "
        "Quelle: Yahoo Finance (^GSPC); Status: SOURCE_CONFLICT; Grund: SOURCE_CONFLICT.",
        "- Index S&P 500 (^GSPC): letzter Schluss 7000 Punkte; Datenstichtag: "
        "2026-12-31; Quelle: Yahoo Finance (^GSPC); Status: REAL; Grund: NONE.",
    )
    updated, findings = suppress_market_index_quality_conflicts(report, macro)

    assert findings == []
    assert "letzter Schluss 7000 Punkte" in updated


def test_sp500_current_numeric_claim_still_blocks_conflict_gap():
    current_claim = (
        "Aktueller S&P 500 (^GSPC) Schlusskurs 7000 Punkte; "
        "Datenstichtag: 2026-12-31.\n"
    )
    report, macro = _sp500_conflict_fixture(current_claim)
    _, findings = suppress_market_index_quality_conflicts(report, macro)

    assert len(findings) == 1
    assert "ohne bestätigte Snapshot-Gap-Repräsentation" in findings[0]
