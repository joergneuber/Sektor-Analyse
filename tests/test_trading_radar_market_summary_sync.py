import ast
import datetime
import re
from pathlib import Path


_SOURCE = Path(__file__).resolve().parents[1] / "Trading_Radar_Alleinauswertung.py"
_TREE = ast.parse(_SOURCE.read_text(encoding="utf-8"))
_NAMES = {
    "_trading_radar_report_sections",
    "_trading_radar_kennzahlwerte",
    "_trading_radar_tips_real_yield_values",
    "_trading_radar_numerische_werte",
    "_trading_radar_numerik_in_vorbericht_belegt",
    "_trading_radar_delta_metric_keys",
    "_trading_radar_sector_rs_key",
    "_trading_radar_live_snapshot_delta_ausgabe_synchronisieren",
    "_trading_radar_five_part_live_market_summary_synchronisieren",
    "_trading_radar_marktkennzahlen_aus_live_snapshot_synchronisieren",
    "_trading_radar_unprovenanzierte_treasury_narrative_sperren",
    "_trading_radar_validate_market_summary_snapshot_consistency",
    "_trading_radar_index_snapshot_metrics",
    "_trading_radar_sync_current_index_summary_line",
    "_trading_radar_validate_current_index_summary_line",
    "_trading_radar_validate_report_consistency",
    "_trading_radar_validate_precious_metal_futures_consistency",
    "_trading_radar_validate_current_breadth_consistency",
    "_trading_radar_validate_event_period_provenance",
    "_trading_radar_delta_metric_display",
    "_trading_radar_delta_evidence_value",
    "_trading_radar_sector_rs_key",
    "_trading_radar_relative_staerke_matrix_kanonischen_block",
    "_trading_radar_relative_staerke_matrix_duplikate_bereinigen",
    "_trading_radar_tips_real_yield_provenienz_synchronisieren",
    "_trading_radar_validate_tips_real_yield_against_macro_source",
    "_trading_radar_index_delta_datenstand_synchronisieren",
    "_trading_radar_sp500_delta_live_snapshot_synchronisieren",
    "_trading_radar_false_rs_entity_expansion_normalisieren",
}
_NODES = []
for node in _TREE.body:
    if isinstance(node, ast.FunctionDef) and node.name in _NAMES:
        _NODES.append(node)
    elif isinstance(node, ast.Assign) and any(
        isinstance(target, ast.Name) and target.id in {
            "_SECTION_RE", "_METAL_FUTURES", "_TRADING_RADAR_SECTOR_ETF_TICKERS",
            "_TRADING_RADAR_DELTA_METRIC_PATTERNS", "_TRADING_RADAR_SECTOR_ETF_TICKER_PATTERN",
        }
        for target in node.targets
    ):
        _NODES.append(node)
import math
from decimal import Decimal, ROUND_HALF_UP
from trading_radar_five_part import public_section_matches
from trading_radar_report_gate import extract_us10y_observations

_NS = {
    "re": re,
    "datetime": datetime,
    "math": math,
    "Decimal": Decimal,
    "ROUND_HALF_UP": ROUND_HALF_UP,
    "_trading_radar_public_section_matches": public_section_matches,
    "extract_us10y_observations": extract_us10y_observations,
}
exec(compile(ast.Module(body=_NODES, type_ignores=[]), str(_SOURCE), "exec"), _NS)

synchronize = _NS["_trading_radar_marktkennzahlen_aus_live_snapshot_synchronisieren"]
sanitize_treasury = _NS["_trading_radar_unprovenanzierte_treasury_narrative_sperren"]
validate_market = _NS["_trading_radar_validate_market_summary_snapshot_consistency"]
validate_all = _NS["_trading_radar_validate_report_consistency"]


def test_interest_rate_delta_displays_two_decimals_but_cpi_keeps_index_precision():
    display = _NS["_trading_radar_delta_metric_display"]
    evidence = _NS["_trading_radar_delta_evidence_value"]
    assert display("US10Y_NOMINAL", 5.01) == "5.01 %"
    assert display("US10Y_TIPS_REAL_YIELD", 2.45) == "2.45 %"
    assert display("US2Y_TREASURY", 4.39) == "4.39 %"
    assert display("FED_FUNDS_EFFECTIVE_RATE", 3.64) == "3.64 %"
    assert evidence("US10Y_NOMINAL", 5.01) == "5.01 %"
    assert evidence("US10Y_TIPS_REAL_YIELD", 2.45) == "2.45 %"
    assert evidence("US2Y_TREASURY", 4.39) == "4.39 %"
    assert evidence("FED_FUNDS_EFFECTIVE_RATE", 3.64) == "3.64 %"
    assert evidence("CME_FEDWATCH_PROBABILITY", 62.5) == "62.50 %"
    assert evidence("CPI_INDEX", 336.789) == "336.7890"


def _report():
    return """1. Trading-Radar
Wichtigste Veränderungen seit dem letzten Bericht:
1. [NEU] Der S&P 500 Index (^GSPC) schließt bei 7257.08 Punkten mit einer 3M-Performance von -4.97%.
Stärkste Belege: Gesundheit-ETF (XLV) (Relative-Stärke-Matrix (3M) +11.54%) und Basiskonsum-ETF (XLP) (Relative-Stärke-Matrix (3M) +11.48%).
Wichtigste Gegenbelege: negative Relative-Stärke-Matrix (3M)-Relative-Stärke beim Energie-ETF (XLE) von -3.49% und beim Technologie-ETF (XLK) von -14.98%.
Indizes/Marktbreite: S&P 500 Index (^GSPC) bei 7257.08 Punkten; ISM Manufacturing PMI bei 55.4; Marktbreite-Proxy SMA50 bei 8/11 Sektor-ETFs (Datenstand 2026-12-08).
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->
- Index S&P 500 (^GSPC): letzter Schluss 7258.07; 1M -3.87%; 3M -4.39%.
- Marktbreite: SMA50: 9/11 von 11 ETFs.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->

2. Thesen-Update
Thesenregister.

3. Ereignisradar
Keine relevanten Ereignisse.

4. Assetklassenvergleich
Zinsen / Dollar: Restriktiv. Belege: Fed Funds Rate 3.89%, 10Y Treasury bei 5.0040 %, Realzins 2.90%.
Relative-Stärke-Matrix (3M):
Gewinner: Gesundheit-ETF (XLV) (+11.54%), Basiskonsum-ETF (XLP) (+11.48%), US-Dollar (UUP) (+7.04%).
Verlierer: Technologie-ETF (XLK) (-14.98%), Silber Future (SI=F) (-32.94%).
Divergenz: 56.26 Prozentpunkte (Relative-Stärke-Matrix (3M)-Spannweite).
Relative-Stärke-Matrix (Adj Close; 1M=21 Handelstage, 3M=63 Handelstage):
Gemeinsamer Datenstichtag: 2026-12-09T00:00:00+00:00
Sektoren (SPY-relative Verhältnis-RS):
- Energie-ETF (XLE) 1M-RS +1.42%; 3M-RS -2.67%
- Technologie-ETF (XLK) 1M-RS -5.86%; 3M-RS -13.05%
- Basiskonsum-ETF (XLP) 1M-RS +0.55%; 3M-RS +10.71%
- Gesundheit-ETF (XLV) 1M-RS -2.40%; 3M-RS +11.38%
Gewinner: UUP (+7.04% 3M), Basiskonsum-ETF (XLP) (+10.71% 3M), Gesundheit-ETF (XLV) (+11.38% 3M)
Verlierer: SLV (-26.07% 3M), USO (-13.36% 3M), Technologie-ETF (XLK) (-13.05% 3M)
Divergenz: 37.45 Prozentpunkte (3M-Spannweite)

5. Technische Kandidaten
Keine bestätigten Setups.

8. Daten-/Prüfanhang
Widersprüche: US10Y Treasury 5.01% (Quelle: NICHT VERFÜGBAR) via FRED vs. 5.004% via Yahoo Live.
"""


def test_legacy_snapshot_without_contract_v2_does_not_require_new_metal_rows():
    # Historical snapshots predate the four-contract canonical metal panel.
    # They remain valid historical evidence and are not upgraded by inference.
    findings = _NS["_trading_radar_validate_precious_metal_futures_consistency"](_report())
    assert findings == []


def test_contract_v2_snapshot_requires_all_four_exchange_bound_metal_rows():
    report = _report().replace(
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->\n",
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->\n"
        "- Snapshot-Vertrag: 2; Edelmetall-Futures: GC=F, SI=F, PL=F, PA=F.\n",
        1,
    )
    findings = _NS["_trading_radar_validate_precious_metal_futures_consistency"](report)
    assert len([item for item in findings if "Kanonischer Edelmetall-Snapshot für" in item]) == 4
    assert {ticker for ticker in ("GC=F", "SI=F", "PL=F", "PA=F")
            if any(ticker in item for item in findings)} == {"GC=F", "SI=F", "PL=F", "PA=F"}


def test_market_summary_is_synchronized_to_snapshot_and_matrix():
    original = _report()
    assert validate_market(original)
    updated = sanitize_treasury(synchronize(original))

    assert "7258.07 Punkten" in updated
    assert "3M-Performance von -4.97%" in updated
    assert "Marktbreite-Proxy SMA50 bei 9/11" in updated
    assert "Datenstand 2026-12-09" in updated
    assert "ISM Manufacturing PMI bei 55.4" in updated
    assert "XLV) (Relative-Stärke-Matrix (3M) +11.38%)" in updated
    assert "XLP) (Relative-Stärke-Matrix (3M) +10.71%)" in updated
    assert "Energie-ETF (XLE) von -2.67%" in updated
    assert "Technologie-ETF (XLK) von -13.05%" in updated
    assert "Gewinner: UUP (+7.04% 3M), Basiskonsum-ETF (XLP) (+10.71% 3M), Gesundheit-ETF (XLV) (+11.38% 3M)" in updated
    assert "Divergenz: 37.45 Prozentpunkte (3M-Spannweite)" in updated
    assert "10Y Treasury bei 5.0040 %" not in updated
    assert "US10Y Treasury 5.01%" not in updated
    assert "US10Y Treasury: Quellenprovenienz nicht eindeutig" in updated
    assert not any("DXY" in finding for finding in validate_market(updated))
    assert validate_all(updated) == []


def test_breadth_percentage_after_ratio_is_rebound_to_live_snapshot():
    report = _report().replace(
        "- Marktbreite: SMA50: 9/11 von 11 ETFs.",
        "- Marktbreite: SMA50: 3/11 von 11 ETFs.",
    ).replace(
        "Marktbreite-Proxy SMA50 bei 8/11 Sektor-ETFs (Datenstand 2026-12-08).",
        "Marktbreite Sektor-ETFs über eigenem SMA50: 3/11 gültige ETFs (18.2%) "
        "(Quelle: Yahoo Finance, Datenstichtag: 2026-12-08).",
    )
    updated = synchronize(report)
    executive = _NS["_trading_radar_report_sections"](updated)[1]

    assert "3/11 gültige ETFs (27.3%)" in executive
    assert "3/11 gültige ETFs (18.2%)" not in executive
    assert _NS["_trading_radar_validate_current_breadth_consistency"](updated) == []


def test_market_summary_synchronization_is_idempotent():
    first = sanitize_treasury(synchronize(_report()))
    second = sanitize_treasury(synchronize(first))
    assert second == first


def test_missing_snapshot_does_not_invent_or_rewrite_values():
    report = re.sub(
        r"(?is)<!--\s*TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START\s*-->.*?"
        r"<!--\s*TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END\s*-->\s*",
        "",
        _report(),
    )
    assert synchronize(report) == report


def test_pipeline_runs_summary_sync_after_live_snapshot_without_legacy_scenario_stage():
    tree = ast.parse(_SOURCE.read_text(encoding="utf-8"))
    function = next(
        node for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "speichere_ergebnis"
    )
    calls = [
        (node.func.id, node.lineno)
        for node in ast.walk(function)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    ]
    names = [name for name, _ in calls]
    assert names.count("_trading_radar_tips_real_yield_provenienz_synchronisieren") >= 3
    render_line = min(
        line for name, line in calls
        if name == "_render_trading_radar_five_part_report"
    )
    assert any(
        line > render_line
        for name, line in calls
        if name == "_trading_radar_tips_real_yield_provenienz_synchronisieren"
    ), "DFII10-Provenienz muss nach dem letzten öffentlichen Renderer erneut geprüft werden"
    assert any(
        line > render_line
        for name, line in calls
        if name == "_trading_radar_validate_tips_real_yield_against_macro_source"
    ), "TIPS-Validator muss den final gerenderten Bericht prüfen"
    first_treasury = min(line for name, line in calls if name == "_trading_radar_treasury_provenienz_ergänzen")
    first_tips = min(line for name, line in calls if name == "_trading_radar_tips_real_yield_provenienz_synchronisieren")
    first_unprovenanced = min(line for name, line in calls if name == "_trading_radar_unprovenanzierte_thesen_treasury_werte_sperren")
    assert first_treasury < first_tips < first_unprovenanced
    positions = {name: min(line for found, line in calls if found == name)
                 for name in (
                     "append_live_market_snapshot",
                     "_trading_radar_marktkennzahlen_aus_live_snapshot_synchronisieren",
                     "_trading_radar_unprovenanzierte_treasury_narrative_sperren",
                 )}
    assert (
        positions["append_live_market_snapshot"]
        < positions["_trading_radar_marktkennzahlen_aus_live_snapshot_synchronisieren"]
        < positions["_trading_radar_unprovenanzierte_treasury_narrative_sperren"]
    )


def test_conflicting_quantitative_breadth_claims_collapse_to_live_snapshot_and_matrix_date():
    report = _report().replace(
        "- Marktbreite: SMA50: 9/11 von 11 ETFs.",
        "- Marktbreite Sektor-ETFs über eigenem SMA50: 9/11 gültige ETFs; "
        "Coverage 11/11; SMA50: 9/11; gemeinsamer abgeschlossener Datenstichtag 2026-12-09.",
    ).replace(
        "Indizes/Marktbreite: S&P 500 Index (^GSPC) bei 7257.08 Punkten; "
        "ISM Manufacturing PMI bei 55.4; "
        "Marktbreite-Proxy SMA50 bei 8/11 Sektor-ETFs (Datenstand 2026-12-08).",
        "Indizes/Marktbreite: S&P 500 Index (^GSPC) bei 7257.08 Punkten; "
        "Quantitative Marktbreite (SMA50; gemeinsamer Datenstichtag 2026-12-11): "
        "4/11 Sektor-ETFs über ihrem 50-Tage-Durchschnitt; "
        "Quantitative Marktbreite: 3/11 gültige Sektor-ETFs über ihrem eigenen SMA50; "
        "Coverage 11/11 (XNYS-Stichtag 2026-12-11); 5-/10-Sitzungs-Dynamik siehe Live-Marktbelege.",
    )
    updated = synchronize(report)
    executive = _NS["_trading_radar_report_sections"](updated)[1]

    assert executive.count("Quantitative Marktbreite") == 1
    assert (
        "Quantitative Marktbreite (SMA50; gemeinsamer Datenstichtag 2026-12-09): "
        "9/11 gültige Sektor-ETFs über ihrem eigenen SMA50; Coverage 11/11"
    ) in executive
    assert "4/11 Sektor-ETFs über ihrem 50-Tage-Durchschnitt" not in executive
    assert "3/11 gültige Sektor-ETFs" not in executive
    assert "5-/10-Sitzungs-Dynamik siehe Live-Marktbelege" in executive


def test_all_current_index_summary_metrics_sync_to_live_snapshot_without_touching_history():
    report = _report().replace(
        "Indizes/Marktbreite: S&P 500 Index (^GSPC) bei 7257.08 Punkten; "
        "ISM Manufacturing PMI bei 55.4; Marktbreite-Proxy SMA50 bei 8/11 Sektor-ETFs "
        "(Datenstand 2026-12-08).",
        "Indizes/Marktbreite: S&P 500 Index (^GSPC) bei 7066.17 (1M -6.31%, Gewinner (3M) -7.97%), "
        "Nasdaq Composite (^IXIC) bei 23334.34 (1M -6.91%, Gewinner (3M) -11.39%), "
        "Russell 2000 Index (^RUT) bei 2653.03 (1M -5.97%, Gewinner (3M) -8.64%); "
        "ISM Manufacturing PMI bei 55.4.",
    ).replace(
        "- Index S&P 500 (^GSPC): letzter Schluss 7258.07; 1M -3.87%; 3M -4.39%.",
        "- Index S&P 500 (^GSPC): letzter Schluss 7066.17; 1M -7.26%; 3M -7.27%.\n"
        "- Index Nasdaq Composite (^IXIC): letzter Schluss 23587.96; 1M -7.38%; 3M -9.92%.\n"
        "- Index Russell 2000 (^RUT): letzter Schluss 2646.16; 1M -7.03%; 3M -8.51%.",
    )
    updated = synchronize(report)
    current = next(line for line in updated.splitlines() if line.startswith("Indizes/Marktbreite:"))

    assert "S&P 500 Index (^GSPC) bei 7066.17 (1M -7.26%, Gewinner (3M) -7.27%)" in current
    assert "Nasdaq Composite (^IXIC) bei 23587.96 (1M -7.38%, Gewinner (3M) -9.92%)" in current
    assert "Russell 2000 Index (^RUT) bei 2646.16 (1M -7.03%, Gewinner (3M) -8.51%)" in current
    assert synchronize(updated) == updated
    # The historical predecessor delta remains exactly as written.
    assert "3M-Performance von -4.97%" in updated


def test_all_current_index_summary_metrics_are_gate_checked():
    snapshot = (
        "- Index S&P 500 (^GSPC): letzter Schluss 7066.17; 1M -7.26%; 3M -7.27%.\n"
        "- Index Nasdaq Composite (^IXIC): letzter Schluss 23587.96; 1M -7.38%; 3M -9.92%.\n"
        "- Index Russell 2000 (^RUT): letzter Schluss 2646.16; 1M -7.03%; 3M -8.51%."
    )
    metrics = _NS["_trading_radar_index_snapshot_metrics"](snapshot)
    bad = (
        "Indizes/Marktbreite: S&P 500 Index (^GSPC) bei 7066.17 (1M -6.31%, Gewinner (3M) -7.97%), "
        "Nasdaq Composite (^IXIC) bei 23334.34 (1M -6.91%, Gewinner (3M) -11.39%), "
        "Russell 2000 Index (^RUT) bei 2653.03 (1M -5.97%, Gewinner (3M) -8.64%)."
    )
    findings = _NS["_trading_radar_validate_current_index_summary_line"](bad, metrics)
    assert len(findings) == 8
    assert any("S&P 500" in item and "1M-Performance" in item for item in findings)
    assert any("Nasdaq Composite" in item and "3M-Performance" in item for item in findings)
    assert any("Russell 2000" in item and "Schlussstand" in item for item in findings)

    corrected = _NS["_trading_radar_sync_current_index_summary_line"](bad, metrics)
    assert _NS["_trading_radar_validate_current_index_summary_line"](corrected, metrics) == []

    # Exercise the production validator wiring with a complete report, not
    # only the isolated helper.
    report = _report().replace(
        "Indizes/Marktbreite: S&P 500 Index (^GSPC) bei 7257.08 Punkten; "
        "ISM Manufacturing PMI bei 55.4; Marktbreite-Proxy SMA50 bei 8/11 Sektor-ETFs "
        "(Datenstand 2026-12-08).",
        bad,
    ).replace(
        "- Index S&P 500 (^GSPC): letzter Schluss 7258.07; 1M -3.87%; 3M -4.39%.",
        snapshot,
    )
    integrated_findings = validate_market(report)
    index_findings = [item for item in integrated_findings if "in Indizes/Marktbreite" in item]
    assert len(index_findings) == 8
    assert any("S&P 500" in item and "1M-Performance" in item for item in index_findings)
    assert any("Nasdaq Composite" in item and "3M-Performance" in item for item in index_findings)
    assert any("Russell 2000" in item and "Schlussstand" in item for item in index_findings)


def test_index_summary_sync_and_validation_accept_und_heading_variant():
    report = _report().replace(
        "Indizes/Marktbreite: S&P 500 Index (^GSPC) bei 7257.08 Punkten; "
        "ISM Manufacturing PMI bei 55.4; Marktbreite-Proxy SMA50 bei 8/11 Sektor-ETFs (Datenstand 2026-12-08).",
        "Indizes und Marktbreite: S&P 500 Index (^GSPC) bei 7257.08 (1M -6.31%, Gewinner (3M) -7.97%), "
        "ISM Manufacturing PMI bei 55.4; Marktbreite-Proxy SMA50 bei 8/11 Sektor-ETFs (Datenstand 2026-12-08).",
    ).replace(
        "- Index S&P 500 (^GSPC): letzter Schluss 7258.07; 1M -3.87%; 3M -4.39%.",
        "- Index S&P 500 (^GSPC): letzter Schluss 7066.17; 1M -7.26%; 3M -7.27%.",
    )
    updated = sanitize_treasury(synchronize(report))
    current = next(line for line in updated.splitlines() if line.startswith("Indizes und Marktbreite:"))
    assert "bei 7066.17" in current
    assert "1M -7.26%" in current
    assert "Gewinner (3M) -7.27%" in current
    assert not any("DXY" in finding for finding in validate_market(updated))


def test_sector_rs_rank_labels_are_relative_not_absolute_winners_or_losers():
    normalize = _NS["_trading_radar_relative_staerke_matrix_duplikate_bereinigen"]
    report = (
        "4. Assetklassenvergleich\n"
        "Relative-Stärke-Matrix (Adj Close; Sektoren = AdjClose_Sektor / AdjClose_SPY):\n"
        "Sektoren (SPY-relative Verhältnis-RS):\n"
        "- Finanz-ETF (XLF) 1M-RS +0.07%; 3M-RS +2.61%\n"
        "- Technologie-ETF (XLK) 1M-RS -4.30%; 3M-RS -9.58%\n"
        "Sektor-RS-Gewinner: Finanz-ETF (XLF) (+2.61% 3M-RS)\n"
        "Sektor-RS-Verlierer: Technologie-ETF (XLK) (-9.58% 3M-RS)\n"
        "5. Technische Kandidaten\n"
    )
    updated = normalize(report)
    assert "Sektor-RS-Spitzenreiter:" in updated
    assert "Sektor-RS-Nachzügler:" in updated
    assert "Sektor-RS-Verlierer:" not in updated


def test_tips_provenance_sync_uses_dfii10_and_preserves_predecessor_history():
    sync_tips = _NS["_trading_radar_tips_real_yield_provenienz_synchronisieren"]
    validate_tips = _NS["_trading_radar_validate_tips_real_yield_against_macro_source"]
    report = (
        "1. Trading-Radar\n"
        "Datenstand UTC: 2026-12-15T18:57:00+00:00\n"
        "Wichtigste Veränderungen seit dem letzten Bericht:\n"
        "- Vorher: Realzins 10Y TIPS bei 2.70 % (Quelle: FRED DFII10, Datenstand: 2026-10-21).\n"
        "Stärkste Belege: Realzins 10Y TIPS (FRED: DFII10) bei 2.80 % (Datenstand: 2026-10-21, Quelle: US Treasury).\n"
        "Haupthese: Restriktives Umfeld (10Y TIPS bei 2.80 %, Quelle: US Treasury, Datenstand: 2026-10-21).\n"
        "MAKROPHASE\nStützende Evidenz: Realzins 10Y TIPS bei 2.80 % (Quelle: US Treasury, Datenstand: 2026-10-21).\n"
    )
    matching_macro = (
        "Realzins 10Y TIPS: 2.80 | Datenstand=2026-12-10 | STATUS=REAL | "
        "SOURCE=https://api.stlouisfed.org/fred/series/observations\n"
    )
    updated = sync_tips(report, matching_macro)
    assert "Vorher: Realzins 10Y TIPS bei 2.70 % (Quelle: FRED DFII10, Datenstand: 2026-10-21)" in updated
    assert updated.count("Realzins 10Y TIPS bei 2.80 % (Quelle: FRED DFII10, Datenstand: 2026-12-10)") == 2
    assert "10Y TIPS bei 2.80 % (Quelle: FRED DFII10, Datenstand: 2026-12-10)" in updated
    assert "Quelle: US Treasury, Datenstand: 2026-10-21" not in updated.replace(
        "Vorher: Realzins 10Y TIPS bei 2.70 % (Quelle: FRED DFII10, Datenstand: 2026-10-21)", ""
    )
    assert validate_tips(updated, matching_macro) == []
    assert sync_tips(updated, matching_macro) == updated

    conflicting_macro = matching_macro.replace("2.80 |", "2.85 |")
    conflicting = sync_tips(report, conflicting_macro)
    assert "10Y TIPS bei 2.80 %" in conflicting
    assert "Realzins 10Y TIPS bei 2.80 %" in conflicting
    assert any("weicht von der aktuellen" in item for item in validate_tips(conflicting, conflicting_macro))


def test_tips_sync_collapses_nested_duplicate_citations_without_changing_the_value():
    sync_tips = _NS["_trading_radar_tips_real_yield_provenienz_synchronisieren"]
    validate_tips = _NS["_trading_radar_validate_tips_real_yield_against_macro_source"]
    report = (
        "1. Trading-Radar\n"
        "Datenstand UTC: 2026-12-18T18:00:00+00:00\n"
        "MAKROPHASE\n"
        "Stützende Evidenz: Realzins 10Y TIPS bei 2.81 % "
        "(Quelle: FRED DFII10, Datenstand: 2026-12-16)"
        "(Quelle: FRED FRED Yahoo Finance, FRED (DFII10), Datenstand: 2026-12-16)"
        "(Quelle: FRED Yahoo Finance, FRED (DFII10), Datenstand: 2026-12-16).\n"
        "Zinsen / Dollar: Realzins bei 2.81 % "
        "(Quelle: FRED Yahoo Finance, FRED (DFII10), Datenstand: 2026-12-16).\n"
    )
    macro = (
        "Realzins 10Y TIPS: 2.81 | Datenstand=2026-12-16 | STATUS=REAL | "
        "SOURCE=https://api.stlouisfed.org/fred/series/observations\n"
    )
    updated = sync_tips(report, macro)
    assert "Realzins 10Y TIPS bei 2.81 % (Quelle: FRED DFII10, Datenstand: 2026-12-16)." in updated
    assert updated.count("Quelle: FRED DFII10, Datenstand: 2026-12-16") == 2
    assert "Realzins bei 2.81 % (Quelle: FRED DFII10, Datenstand: 2026-12-16)" in updated
    assert "FRED Yahoo Finance" not in updated
    assert validate_tips(updated, macro) == []


def test_tips_phase_evidence_is_checked_against_exact_current_macro_observation():
    validate_tips = _NS["_trading_radar_validate_tips_real_yield_against_macro_source"]
    report = """1. Trading-Radar
Datenstand UTC: 2026-12-15T18:57:00+00:00
### MAKROPHASE
Status: EINDEUTIG
Phase: Hochkonjunktur
Sonderzustand: KEINER
Übergang nach:
Kurzbegründung: Robustes Wachstum.
Stützende Evidenz: Realzins 10Y TIPS bei 2.80 % (Quelle: FRED DFII10, Datenstand: 2026-12-10).
Gegenbelege: Keine belastbaren Gegenbelege.
Datenlücken und Revisionen: Keine bekannten Revisionen.
Makro-Gate: FREIGEGEBEN
2. Thesen-Update
"""
    macro = (
        "Realzins 10Y TIPS: 2.80 | Datenstand=2026-12-10 | STATUS=REAL | "
        "SOURCE=https://api.stlouisfed.org/fred/series/observations\n"
    )
    assert validate_tips(report, macro) == []
    stale_macro = macro.replace("2026-12-10", "2026-12-01")
    assert any("älter als 7 Kalendertage" in item for item in validate_tips(report, stale_macro))
    wrong_value = report.replace("2.80 %", "2.70 %")
    assert any("weicht von der aktuellen" in item for item in validate_tips(wrong_value, macro))
    wrong_date = report.replace("2026-12-10", "2026-10-21")
    assert any("weicht von der aktuellen" in item for item in validate_tips(wrong_date, macro))
    detached = report.replace(
        "Realzins 10Y TIPS bei 2.80 % (Quelle: FRED DFII10, Datenstand: 2026-12-10)",
        "Realzins 10Y TIPS bei 2.80 %; Quelle: FRED DFII10, Datenstand: 2026-12-10",
    )
    assert any("weicht von der aktuellen" in item for item in validate_tips(detached, macro))
    cached_macro = macro.replace("STATUS=REAL", "STATUS=REAL_CACHED")
    assert validate_tips(report, cached_macro) == []
    invalid_cached_source = cached_macro.replace(
        "api.stlouisfed.org", "example.invalid"
    )
    assert any(
        "nicht gegen eine aktuelle REAL-DFII10-Quelle" in item
        for item in validate_tips(report, invalid_cached_source)
    )


def test_tips_validation_fails_closed_for_unverified_claims_outside_macro_phase():
    validate_tips = _NS["_trading_radar_validate_tips_real_yield_against_macro_source"]
    report = (
        "1. Trading-Radar\n"
        "Stärkste Belege: Realzins 10Y TIPS bei 2.80 % "
        "(Quelle: US Treasury, Datenstand: 2026-10-21).\n"
        "2. Thesen-Update\n"
    )
    cached_macro = (
        "Realzins 10Y TIPS: 2.80 | Datenstand=2026-12-10 | STATUS=REAL_CACHED | "
        "SOURCE=https://api.stlouisfed.org/fred/series/observations\n"
    )
    errors = validate_tips(report, cached_macro)
    assert errors and any(
        "weicht von der aktuellen FRED-DFII10-Beobachtung ab" in error
        for error in errors
    )


def test_tips_sync_never_rewrites_predecessor_delta_without_following_evidence_heading():
    sync_tips = _NS["_trading_radar_tips_real_yield_provenienz_synchronisieren"]
    report = (
        "1. Trading-Radar\n"
        "Wichtigste Veränderungen seit dem letzten Bericht:\n"
        "- Realzins 10Y TIPS bei 2.70 % "
        "(Quelle: FRED DFII10, Datenstand: 2026-10-21).\n"
        "Historischer Kontext bleibt unverändert.\n"
        "2. Thesen-Update\n"
    )
    macro = (
        "Realzins 10Y TIPS: 2.85 | Datenstand=2026-12-10 | STATUS=REAL | "
        "SOURCE=https://api.stlouisfed.org/fred/series/observations\n"
    )
    updated = sync_tips(report, macro)
    assert "- Realzins 10Y TIPS bei 2.70 % (Quelle: FRED DFII10, Datenstand: 2026-10-21)." in updated
    assert "Historischer Kontext bleibt unverändert." in updated


def test_current_dxy_and_sector_rs_prose_are_rebound_to_same_run_snapshot_and_matrix():
    report = _report().replace(
        "- Energie-ETF (XLE) 1M-RS +1.42%; 3M-RS -2.67%",
        "- Energie-ETF (XLE) 1M-RS +1.42%; 3M-RS +1.90%",
    ).replace(
        "Zinsen / Dollar: Restriktiv. Belege: Fed Funds Rate 3.89%, 10Y Treasury bei 5.0040 %, Realzins 2.90%.",
        "Zinsen / Dollar: Restriktiv. Belege: DXY bei 105.50 "
        "(Quelle: Yahoo Finance (DX-Y.NYB), Datenstichtag: 2026-12-08).\n"
        "Aktien / ETFs: Belege: Basiskonsum-ETF (XLP) (+15.57% 3M-RS), "
        "Gesundheit-ETF (XLV) (+14.59% 3M-RS), Technologie-ETF (XLK) (-8.93% 3M-RS). "
        "Gegenargumente: Eingeschränkte Marktbreite (nur 2 von 11 Sektor-ETFs über SMA50); "
        "Datenstichtag: 2026-12-08.\n"
        "Energie / Rohstoffe: Gegenargumente: Kurzfristig negative 3M-Relative-Stärke "
        "im Energie-ETF (XLE) (-2.50% 3M-RS); Datenstichtag: 2026-12-08.",
    ).replace(
        "- Marktbreite: SMA50: 9/11 von 11 ETFs.",
        "- Marktbreite: SMA50: 9/11 von 11 ETFs.\n"
        "- Dollar-Proxy DXY (DX-Y.NYB): 106.29 | Datenstichtag: 2026-12-08.",
    )
    updated = synchronize(report)
    asset = _NS["_trading_radar_report_sections"](updated)[4]
    assert "DXY bei 106.29" in asset
    assert "Datenstichtag: 2026-12-08" in asset
    assert "XLP) (+10.71% 3M-RS)" in asset
    assert "XLV) (+11.38% 3M-RS)" in asset
    assert "XLK) (-13.05% 3M-RS)" in asset
    assert "9 von 11 Sektor-ETFs über SMA50" in asset
    assert "Datenstichtag: 2026-12-09" in next(l for l in asset.splitlines() if "Aktien / ETFs" in l)
    energy_line = next(l for l in asset.splitlines() if "Energie / Rohstoffe" in l)
    assert "Datenstichtag: 2026-12-09" in energy_line
    assert "Energie-ETF (XLE) (+1.90% 3M-RS)" in energy_line
    assert "positive 3M-Relative-Stärke" in energy_line
    assert "negative 3M-Relative-Stärke" not in energy_line


def test_partial_breadth_coverage_keeps_valid_cohort_denominator_separate_from_universe():
    report = _report().replace(
        "- Marktbreite: SMA50: 9/11 von 11 ETFs.",
        "- Marktbreite: SMA50: 8/10 von 11 ETFs.",
    ).replace(
        "Marktbreite-Proxy SMA50 bei 8/11 Sektor-ETFs",
        "Marktbreite-Proxy SMA50 bei 9/11 Sektor-ETFs; "
        "Quantitative Marktbreite (SMA50): 6/11 Sektor-ETFs über ihrem eigenen SMA50; Coverage 11/11",
    )
    updated = synchronize(report)
    executive = _NS["_trading_radar_report_sections"](updated)[1]

    assert "Marktbreite-Proxy SMA50 bei 8/10" in executive
    assert "8/10 gültige Sektor-ETFs über ihrem eigenen SMA50; Coverage 10/11" in executive
    assert "8/11 gültige Sektor-ETFs" not in executive
    assert "Coverage 10/11" in executive


def test_dxy_current_delta_and_section_two_claim_are_synchronized_to_snapshot():
    report = _report().replace(
        "Wichtigste Veränderungen seit dem letzten Bericht:\n1. [NEU] Der S&P 500 Index",
        "Wichtigste Veränderungen seit dem letzten Bericht:\n"
        "1. [NEU] Der US-Dollar-Index (DX-Y.NYB) stieg auf 106.62.\n"
        "2. [NEU] Der S&P 500 Index",
    ).replace(
        "- Index S&P 500 (^GSPC): letzter Schluss 7258.07; 1M -3.87%; 3M -4.39%.",
        "- Index S&P 500 (^GSPC): letzter Schluss 7258.07; 1M -3.87%; 3M -4.39%.\n"
        "- Dollar-Proxy DXY (DX-Y.NYB): 106.29 | Datenstichtag: 2026-12-09.",
    ).replace(
        "Zinsen / Dollar: Restriktiv. Belege:",
        "Zinsen / Dollar: Restriktiv. DXY 106.62. Belege:",
    )
    updated = synchronize(report)
    assert "stieg auf 106.29" in updated
    assert "DXY 106.29" in updated
    assert "DXY 106.62" not in updated
    assert not any("DXY" in finding for finding in validate_market(updated))


def test_changed_dxy_delta_updates_current_and_after_but_preserves_historical_before():
    report = _report().replace(
        "Wichtigste Veränderungen seit dem letzten Bericht:\n1. [NEU] Der S&P 500 Index",
        "Wichtigste Veränderungen seit dem letzten Bericht:\n"
        "1. [GEÄNDERT] Der US-Dollar-Index (DX-Y.NYB) notiert bei 106.62 "
        "(Vorher: 105.90 → Nachher: 106.62).\n"
        "2. [NEU] Der S&P 500 Index",
    ).replace(
        "- Index S&P 500 (^GSPC): letzter Schluss 7258.07; 1M -3.87%; 3M -4.39%.",
        "- Index S&P 500 (^GSPC): letzter Schluss 7258.07; 1M -3.87%; 3M -4.39%.\n"
        "- Dollar-Proxy DXY (DX-Y.NYB): 106.29 | Datenstichtag: 2026-12-09.",
    )
    updated = synchronize(report)
    dxy_delta = next(line for line in updated.splitlines() if "[GEÄNDERT]" in line and "DX-Y.NYB" in line)
    assert "notiert bei 106.29" in dxy_delta
    assert "Vorher: 105.90" in dxy_delta
    assert "Nachher: 106.29" in dxy_delta


def test_run1436_historical_report_replay_fixes_known_errors_without_loosening_gates():
    """Replay a sanitized excerpt of the real non-final Run #1436 report.

    This is a fixed historical regression fixture: a later code change must
    continue to repair the stale DXY claims and damaged public tokens while
    keeping an ambiguous macro phase blocked.
    """
    from trading_radar_five_part import normalize_public_report_tokens
    from trading_radar_report_gate import (
        _validate_five_part_live_market_delta_consistency,
        _validate_five_part_macro_gate_coherence,
    )

    fixture = (
        Path(__file__).resolve().parent
        / "fixtures"
        / "trading_radar"
        / "run1436_known_failure_excerpt.txt"
    )
    original = fixture.read_text(encoding="utf-8")
    assert "stieg auf 106.62" in original
    assert "DXY 106.62" in original
    assert "Reliance, Inc. (RS)" in original
    assert "Name nicht aufgelöst (TRADING_RADAR_EVENTS_BEGIN)" in original

    replayed = normalize_public_report_tokens(synchronize(original))

    # The current DXY claim and the section-2 summary must both bind to the
    # same-run snapshot. The historical S&P predecessor values stay intact.
    assert "stieg auf 106.29" in replayed
    assert "DXY 106.29" in replayed
    assert "stieg auf 106.62" not in replayed
    assert "DXY 106.62" not in replayed
    assert "Vorher: 6984.58" in replayed
    assert "Vorher: -5.97%" in replayed
    assert "Nachher: 7301.33" in replayed
    assert "Nachher: -0.30%" in replayed

    # Prose normalization must not turn the RS metric into a company name or
    # leave schema/event markers damaged by entity resolution.
    assert "Reliance, Inc. (RS)" not in replayed
    assert "1M-RS" in replayed and "3M-RS" in replayed
    assert "[[TRADING_RADAR_EVENTS_BEGIN]]" in replayed
    assert "[[TRADING_RADAR_EVENTS_END]]" in replayed
    assert "Name nicht aufgelöst (TRADING_RADAR_EVENTS_BEGIN)" not in replayed
    assert "TECHNISCHE ANLAGE" in replayed
    assert "Name nicht aufgelöst (ANLAGE)" not in replayed
    assert "IDENTITIES_MATCH" in replayed
    assert "Name nicht aufgelöst (IDENTITIES_MATCH)" not in replayed
    assert "TRADING_RADAR_FACHLICH_FINAL=NICHT_FINAL" in replayed
    # Unverified event evidence is preserved as a blocker, not silently deleted.
    assert "Datum: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)" in replayed
    assert "Quellenprüfung: NICHT VERIFIZIERT" in replayed

    # The old ambiguous legacy macro approval must be replaced by distinct
    # gates, with NICHT EINDEUTIG remaining blocked. No gate is loosened.
    assert "Makro-Datenpaket-Gate: FREIGEGEBEN" in replayed
    assert "Makrophasen-Gate: GESPERRT" in replayed
    assert "Makro-Gate: FREIGEGEBEN" not in replayed

    market_findings = _validate_five_part_live_market_delta_consistency(replayed)
    assert not any("DXY" in finding or "S&P 500" in finding for finding in market_findings), market_findings
    assert _validate_five_part_macro_gate_coherence(replayed, require_macro=True) == []


def test_run1436_historical_report_replay_is_idempotent():
    from trading_radar_five_part import normalize_public_report_tokens

    fixture = (
        Path(__file__).resolve().parent
        / "fixtures"
        / "trading_radar"
        / "run1436_known_failure_excerpt.txt"
    )
    original = fixture.read_text(encoding="utf-8")
    once = normalize_public_report_tokens(synchronize(original))
    twice = normalize_public_report_tokens(synchronize(once))
    assert twice == once


def test_tips_validator_ignores_only_embedded_explicit_predecessor_value():
    validate_tips = _NS["_trading_radar_validate_tips_real_yield_against_macro_source"]
    macro = (
        "Realzins 10Y TIPS: 2.81 % | Datenstand=2026-12-16 | STATUS=REAL | "
        "SOURCE=https://api.stlouisfed.org/fred/series/observations?series_id=DFII10"
    )
    report = (
        "1. Gesamtmarkt und Marktregime\n"
        "Datenstand UTC: 2026-12-20\n"
        "Wichtigste Veränderungen seit dem letzten Bericht:\n"
        "1. [UNVERÄNDERT] Realzins 10Y TIPS 2.80 %.\n"
        "Stärkste Belege: Realzins 10Y TIPS bei 2.81 % "
        "(Quelle: FRED DFII10, Datenstand: 2026-12-16).\n"
        "Dollar/Liquidität: Der historische Vergleich (Vorher: \"Realzins 10Y TIPS bei 2.80 % "
        "(Quelle: FRED DFII10, Datenstand: 2026-12-10)\" → Nachher: \"Realzins 10Y TIPS bei 2.81 % "
        "(Quelle: FRED DFII10, Datenstand: 2026-12-16)\").\n"
        "2. Relative Stärke und Kapitalrotation\nMatrix.\n"
    )
    assert validate_tips(report, macro) == []

    wrong_current = report.replace("bei 2.81 % (Quelle: FRED DFII10", "bei 2.75 % (Quelle: FRED DFII10", 1)
    findings = validate_tips(wrong_current, macro)
    assert any("weicht von der aktuellen FRED-DFII10-Beobachtung ab" in item for item in findings), findings


def test_current_breadth_claim_is_synchronized_without_rewriting_inline_historical_reference():
    report = _report().replace(
        "Indizes/Marktbreite: S&P 500 Index (^GSPC) bei 7257.08 Punkten; "
        "ISM Manufacturing PMI bei 55.4; Marktbreite-Proxy SMA50 bei 8/11 Sektor-ETFs "
        "(Datenstand 2026-12-08).",
        "Indizes/Marktbreite: Eingeschränkte Marktbreite (nur 2 von 11 Sektor-ETFs "
        "über SMA50) (Referenz: 8/11 Sektor-ETFs bzw. 72.7% vor 10 Sitzungen).",
    )
    updated = synchronize(report)
    current_line = next(
        line for line in updated.splitlines()
        if line.startswith("Indizes/Marktbreite:")
    )

    assert "nur 9 von 11 Sektor-ETFs" in current_line
    assert "(Referenz: 8/11 Sektor-ETFs" in current_line
    assert "72.7%" in current_line


def test_current_breadth_claim_preserves_comma_separated_historical_reference():
    report = _report().replace(
        "Indizes/Marktbreite: S&P 500 Index (^GSPC) bei 7257.08 Punkten; "
        "ISM Manufacturing PMI bei 55.4; Marktbreite-Proxy SMA50 bei 8/11 Sektor-ETFs "
        "(Datenstand 2026-12-08).",
        "Indizes/Marktbreite: Eingeschränkte Marktbreite (nur 2 von 11 Sektor-ETFs "
        "über SMA50), Referenz: 8/11 Sektor-ETFs bzw. 72.7% vor 10 Sitzungen.",
    )
    updated = synchronize(report)
    current_line = next(
        line for line in updated.splitlines()
        if line.startswith("Indizes/Marktbreite:")
    )

    assert "nur 9 von 11 Sektor-ETFs" in current_line
    assert "Referenz: 8/11 Sektor-ETFs" in current_line
    assert "72.7%" in current_line


def test_run1446_tips_280_vs_281_conflict_is_preserved_and_blocked_without_rounding():
    sync_tips = _NS["_trading_radar_tips_real_yield_provenienz_synchronisieren"]
    validate_tips = _NS["_trading_radar_validate_tips_real_yield_against_macro_source"]
    report = (
        "1. Trading-Radar\n"
        "Datenstand UTC: 2026-12-22T06:19:06+00:00\n"
        "Stützende Evidenz: Realzins 10Y TIPS bei 2.80 % "
        "(Quelle: FRED DFII10, Datenstand: 2026-12-16).\n"
        "2. Thesen-Update\n"
    )
    macro = (
        "Realzins 10Y TIPS: 2.81 | Datenstand=2026-12-16 | STATUS=REAL | "
        "SOURCE=https://api.stlouisfed.org/fred/series/observations\n"
    )
    synchronized = sync_tips(report, macro)
    assert "Realzins 10Y TIPS bei 2.80 %" in synchronized
    findings = validate_tips(synchronized, macro)
    assert any("weicht von der aktuellen FRED-DFII10-Beobachtung ab" in item
               for item in findings), findings



def test_five_part_live_sync_clears_stale_dxy_when_snapshot_marks_it_unavailable():
    report = """1. Gesamtmarkt und Marktregime
Dollar/Liquidität/Volatilität: DXY bei 106.62 (Quelle: Yahoo Finance (DX-Y.NYB), Datenstichtag: 2026-12-16); VIX: 17.35.
Wichtigste Veränderungen seit dem letzten Bericht:
Stärkste Belege: DXY bei 106.62 (Quelle: Yahoo Finance (DX-Y.NYB), Datenstichtag: 2026-12-16).
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->
- Volatilität VIX: 17.35 | Datenstichtag: 2026-12-22.
- Dollar-Proxy DXY (DX-Y.NYB): NICHT VERFÜGBAR.
- US-10J-Rendite (^TNX): 4.12 % | Datenstichtag: 2026-12-22.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->
2. Relative Stärke und Kapitalrotation
Zinsen / Dollar: DXY bei 106.62 (Quelle: Yahoo Finance (DX-Y.NYB), Datenstichtag: 2026-12-16).
5. Portfolio-Auswirkung
DXY bei 106.62 (Quelle: Yahoo Finance (DX-Y.NYB), Datenstichtag: 2026-12-16).
"""
    updated, findings = _NS["_trading_radar_five_part_live_market_summary_synchronisieren"](report)
    assert "DXY bei NICHT VERFÜGBAR" in updated
    assert "DXY bei 106.62" not in updated
    assert "Datenstichtag: 2026-12-16" not in updated
    assert any("DXY-Zusammenfassung" in finding for finding in findings)


def test_five_part_live_sync_keeps_uup_as_explicit_proxy_without_equating_it_to_dxy():
    report = """1. Gesamtmarkt und Marktregime
Dollar/Liquidität/Volatilität: Dollarproxy: 26.00; VIX: 17.35.
Wichtigste Veränderungen seit dem letzten Bericht:
Stärkste Belege: DXY bei 106.62 (Quelle: Yahoo Finance (DX-Y.NYB), Datenstichtag: 2026-12-16).
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->
- Volatilität VIX: 17.35 | Datenstichtag: 2026-12-22.
- Dollar-Proxy UUP (US-Dollar-ETF): 26.00 | Quelle: Yahoo Finance (UUP), Datenstichtag: 2026-12-22.
- US-10J-Rendite (^TNX): 4.12 % | Datenstichtag: 2026-12-22.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->
2. Relative Stärke und Kapitalrotation
Keine DXY-Zahl.
5. Portfolio-Auswirkung
DXY bei 106.62 (Quelle: Yahoo Finance (DX-Y.NYB), Datenstichtag: 2026-12-16).
"""
    updated, findings = _NS["_trading_radar_five_part_live_market_summary_synchronisieren"](report)
    assert "DXY bei 106.62" not in updated
    assert "Dollarproxy (UUP) 26.00" in updated
    assert findings == []


def test_live_delta_rows_are_removed_when_the_same_run_snapshot_has_no_spot_value():
    report = """1. Trading-Radar
Wichtigste Veränderungen seit dem letzten Bericht:
1. [NEU] Der US-Dollar-Index (DX-Y.NYB) stieg auf 106.62.
2. [GEÄNDERT] Der S&P 500 Index (^GSPC) schließt bei 6974.08 Punkten.
Stärkste Belege: Der VIX liegt bei 17.35.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->
- Index S&P 500 (^GSPC): NICHT VERFÜGBAR.
- Dollar-Proxy DXY (DX-Y.NYB): NICHT VERFÜGBAR.
- Volatilität VIX: 17.35 | Datenstichtag: 2026-12-22.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->
2. Thesen-Update
Thesenregister.
"""
    updated = _NS["_trading_radar_live_snapshot_delta_ausgabe_synchronisieren"](report, "")
    assert "US-Dollar-Index (DX-Y.NYB) stieg auf 106.62" not in updated
    assert "S&P 500 Index (^GSPC) schließt bei 6974.08" not in updated
    assert "Wichtigste Veränderungen seit dem letzten Bericht:" in updated


def test_legacy_asset_prefix_clears_stale_dxy_when_snapshot_has_no_spot_value():
    report = _report().replace(
        "Zinsen / Dollar: Restriktiv. Belege: Fed Funds Rate 3.89%, 10Y Treasury bei 5.0040 %, Realzins 2.90%.",
        "Zinsen / Dollar: Restriktiv. Belege: DXY bei 106.62 "
        "(Quelle: Yahoo Finance (DX-Y.NYB), Datenstichtag: 2026-12-08); "
        "Fed Funds Rate 3.89%, 10Y Treasury bei 5.0040 %, Realzins 2.90%.",
    )
    updated = synchronize(report)
    asset = _NS["_trading_radar_report_sections"](updated)[4]
    assert "DXY bei NICHT VERFÜGBAR" in asset
    assert "DXY bei 106.62" not in asset
    assert "Datenstichtag: 2026-12-08" not in asset


def test_five_part_sync_clears_stale_index_and_breadth_claims_without_snapshot_values():
    report = """1. Gesamtmarkt und Marktregime
Indizes und Marktbreite: S&P 500 Index (^GSPC) bei 6974.08 Punkten; 1M +2.10%; 3M +4.30%; Nasdaq Composite Index (^IXIC) bei 23448.50 Punkten; 1M +1.20%; 3M +3.40%; Russell 2000 Index (^RUT) bei 2606.77 Punkten; 1M +0.80%; 3M +2.10%; Marktbreite-Proxy SMA50 bei 2/11 Sektor-ETFs (18.2%).
Dollar/Liquidität/Volatilität: DXY bei 106.62 (Quelle: Yahoo Finance (DX-Y.NYB), Datenstichtag: 2026-12-16); VIX: 17.35.
Wichtigste Veränderungen seit dem letzten Bericht:
Stärkste Belege: Keine.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->
- Index S&P 500 (^GSPC): NICHT VERFÜGBAR.
- Index Nasdaq Composite (^IXIC): NICHT VERFÜGBAR.
- Index Russell 2000 (^RUT): NICHT VERFÜGBAR.
- Marktbreite: SMA50: 0/0 von 11 ETFs.
- Volatilität VIX: 17.35 | Datenstichtag: 2026-12-22.
- Dollar-Proxy DXY (DX-Y.NYB): NICHT VERFÜGBAR.
- US-10J-Rendite (^TNX): 4.12 % | Datenstichtag: 2026-12-22.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->
2. Relative Stärke und Kapitalrotation
Keine DXY-Zahl.
5. Portfolio-Auswirkung
Keine zusätzlichen Zahlen.
"""
    updated, findings = _NS["_trading_radar_five_part_live_market_summary_synchronisieren"](report)
    for stale in ("6974.08", "23448.50", "2606.77", "2/11", "18.2%", "106.62"):
        assert stale not in updated, stale
    assert "S&P 500 Index (^GSPC) bei NICHT VERFÜGBAR" in updated
    assert "Nasdaq Composite Index (^IXIC) bei NICHT VERFÜGBAR" in updated
    assert "Russell 2000 Index (^RUT) bei NICHT VERFÜGBAR" in updated
    assert "SMA50 bei NICHT VERFÜGBAR" in updated
    assert any("DXY-Zusammenfassung" in finding for finding in findings)


def test_live_delta_rows_are_removed_in_public_five_part_report_when_snapshot_has_no_values():
    report = """1. Gesamtmarkt und Marktregime
Wichtigste Veränderungen seit dem letzten Bericht:
1. [NEU] Der US-Dollar-Index DXY (DX-Y.NYB) verzeichnet einen Schlusskurs von 106.62 Indexpunkten.
2. [GEÄNDERT] S&P 500 Index (^GSPC) schließt bei 6974.08 Punkten.
Stärkste Belege: Keine.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->
- Index S&P 500 (^GSPC): NICHT VERFÜGBAR.
- Dollar-Proxy: NICHT VERFÜGBAR.
- Volatilität VIX: 17.35 | Datenstichtag: 2026-12-22.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->
2. Relative Stärke und Kapitalrotation
Keine Daten.
3. Thesen, Szenarien und Vorschau
Keine Thesen.
4. Technische Kandidaten und Trading
Keine Kandidaten.
5. Portfolio-Auswirkung
Keine zusätzlichen Zahlen.
"""
    updated = _NS["_trading_radar_live_snapshot_delta_ausgabe_synchronisieren"](report, "")
    assert "US-Dollar-Index DXY (DX-Y.NYB) verzeichnete 106.62" not in updated
    assert "S&P 500 Index (^GSPC) schließt bei 6974.08" not in updated
    assert "Wichtigste Veränderungen seit dem letzten Bericht:" in updated



def test_tips_real_yield_alias_is_recognized_and_compared_as_changed_not_new():
    previous = "Realzins 10Y TIPS bei 2.80 % (Quelle: FRED DFII10, Datenstand: 2026-12-10)."
    current = (
        "Die 10Y-TIPS-Realrendite (FRED: DFII10) verzeichnet einen Wert von 2.81 % "
        "(Quelle: FRED DFII10, Datenstand: 2026-12-16)."
    )
    same_value = (
        "Die 10Y-TIPS-Realrendite (FRED: DFII10) verzeichnet einen Wert von 2.80 % "
        "(Quelle: FRED DFII10, Datenstand: 2026-12-16)."
    )
    key = "US10Y_TIPS_REAL_YIELD"
    assert _NS["_trading_radar_kennzahlwerte"](previous, key) == [2.8]
    assert _NS["_trading_radar_kennzahlwerte"](current, key) == [2.81]
    assert key in _NS["_trading_radar_delta_metric_keys"](current)
    assert not _NS["_trading_radar_numerik_in_vorbericht_belegt"](current, previous, key=key)
    assert _NS["_trading_radar_numerik_in_vorbericht_belegt"](same_value, previous, key=key)


def test_five_part_delta_sync_reclassifies_repeated_dxy_as_unchanged():
    previous = """1. Gesamtmarkt und Marktregime
Dollar/Liquidität/Volatilität: DXY bei 106.62.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->
- Dollar-Proxy DXY (DX-Y.NYB): 106.62 | Quelle: Yahoo Finance (DX-Y.NYB), Datenstichtag: 2026-12-16.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->
2. Relative Stärke und Kapitalrotation
Keine Daten.
"""
    current = """1. Gesamtmarkt und Marktregime
Wichtigste Veränderungen seit dem letzten Bericht:
1. [NEU] Der US-Dollar-Index DXY (DX-Y.NYB) verzeichnet einen Schlusskurs von 106.62 Indexpunkten.
Stärkste Belege: DXY bei 106.62.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->
- Dollar-Proxy DXY (DX-Y.NYB): 106.62 | Quelle: Yahoo Finance (DX-Y.NYB), Datenstichtag: 2026-12-22.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->
2. Relative Stärke und Kapitalrotation
Keine Daten.
"""
    updated = _NS["_trading_radar_live_snapshot_delta_ausgabe_synchronisieren"](current, previous)
    assert "[UNVERÄNDERT]" in updated
    assert "[NEU]" not in updated
    assert "106.62" in updated


def test_five_part_predecessor_delta_canonicalizer_reclassifies_tips_alias():
    import Trading_Radar_Alleinauswertung as production

    previous = """1. Gesamtmarkt und Marktregime
Wichtigste Veränderungen seit dem letzten Bericht:
1. [UNVERÄNDERT] Realzins 10Y TIPS 2.80 %.
Stärkste Belege: Realzins 10Y TIPS bei 2.80 % (Quelle: FRED DFII10, Datenstand: 2026-12-10).
2. Relative Stärke und Kapitalrotation
Keine Daten.
3. Thesen, Szenarien und Vorschau
Keine Thesen.
4. Technische Kandidaten und Trading
Keine Kandidaten.
5. Portfolio-Auswirkung
Keine zusätzlichen Zahlen.
"""
    current = """1. Gesamtmarkt und Marktregime
Wichtigste Veränderungen seit dem letzten Bericht:
1. [NEU] Die 10Y-TIPS-Realrendite (FRED: DFII10) verzeichnet einen Wert von 2.81 % (Quelle: FRED DFII10, Datenstand: 2026-12-16).
Stärkste Belege: Realzins 10Y TIPS bei 2.81 % (Quelle: FRED DFII10, Datenstand: 2026-12-16).
2. Relative Stärke und Kapitalrotation
Keine Daten.
3. Thesen, Szenarien und Vorschau
Keine Thesen.
4. Technische Kandidaten und Trading
Keine Kandidaten.
5. Portfolio-Auswirkung
Keine zusätzlichen Zahlen.
"""
    previous += "\nTRADING_RADAR_FACHLICH_FINAL=FINAL\n"
    updated = production._trading_radar_vorbericht_delta_ausgabe_kanonisieren(current, previous)
    delta = updated.split("Stärkste Belege:", 1)[0]
    assert "[GEÄNDERT] Realzins 10Y TIPS 2.81 %" in delta
    assert "[NEU]" not in delta
    assert "Vorher: 2.80 % → Nachher: 2.81 %" in delta



def test_five_part_live_sync_builds_missing_canonical_market_fields_from_same_run_snapshot():
    report = """1. Gesamtmarkt und Marktregime
Wichtigste Veränderungen seit dem letzten Bericht:
Vorberichtvergleich: VERIFIZIERT
ENTFALLEN AUS DELTA-LISTE:
- Der S&P 500 Index (^GSPC) verzeichnet einen letzten Schlusskurs von 6984.58 bei einer 1M-Performance von -8.01% (Quelle: Yahoo Finance (^GSPC), Datenstichtag: 2026-12-14).
- ISM Manufacturing PMI 55.4
Stärkste Belege: ISM Manufacturing PMI 55.4.
Zinsen/Renditen: Realzins 10Y TIPS 2.81% (Quelle: FRED DFII10, Datenstichtag: 2026-12-16).
Marktregime: ** Das Marktumfeld bleibt uneinheitlich.
Marktregime-Datenstichtag: 2026-12-16
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->
- Datenstand UTC: 2026-12-23T07:30:00+00:00
- Gemeinsamer abgeschlossener Datenstichtag 2026-12-22 (XNYS)
- Index S&P 500 (^GSPC): letzter Schluss 7315.88; 1M +5.87%; 3M +3.20% | Quelle: Yahoo Finance (^GSPC); Datenstichtag: 2026-12-22.
- Index Nasdaq Composite (^IXIC): letzter Schluss 23448.50; 1M +4.10%; 3M +2.20% | Quelle: Yahoo Finance (^IXIC); Datenstichtag: 2026-12-22.
- Index Russell 2000 (^RUT): letzter Schluss 2606.77; 1M +2.10%; 3M +1.10% | Quelle: Yahoo Finance (^RUT); Datenstichtag: 2026-12-22.
- Volatilität VIX: 17.35 | Quelle: Yahoo Finance (^VIX); Abrufzeit: 2026-12-23T07:30:00+00:00; Datenstichtag: 2026-12-22; Einheit: Indexpunkte; Verzögerung: Tages-Schlusskurs.
- Dollar-Proxy DXY (DX-Y.NYB): 106.50 | Quelle: Yahoo Finance (DX-Y.NYB); Abrufzeit: 2026-12-23T07:30:00+00:00; Datenstichtag: 2026-12-22; Einheit: Indexpunkte; Verzögerung: Tages-Schlusskurs.
- US-10J-Rendite (^TNX): 4.12% | Quelle: Yahoo Finance (^TNX); Abrufzeit: 2026-12-23T07:30:00+00:00; Datenstichtag: 2026-12-22; Einheit: %; Verzögerung: Tages-Schlusskurs.
- Marktbreite Sektor-ETFs über eigenem SMA50: 7/11; Coverage 11/11; SMA50: 7/11 (63.6%); gemeinsamer abgeschlossener Datenstichtag 2026-12-22 (XNYS).
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->
2. Relative Stärke und Kapitalrotation
DXY bei 105.00.
3. Thesen, Szenarien und Vorschau
Theseninhalt.
4. Technische Kandidaten und Trading
Kandidaten.
5. Portfolio-Auswirkung
DXY bei 105.00.
"""

    updated, findings = _NS["_trading_radar_five_part_live_market_summary_synchronisieren"](report)

    assert findings == []
    assert "Marktregime: RISK-ON" in updated
    assert "Marktregime-Datenstichtag: 2026-12-22" in updated
    index_line = next(line for line in updated.splitlines() if line.startswith("Indizes/Marktbreite:"))
    assert "S&P 500 (^GSPC) bei 7315.88 Punkten" in index_line
    assert "Nasdaq Composite (^IXIC) bei 23448.50 Punkten" in index_line
    assert "Marktbreite SMA50 7/11 (63.6%; Datenstichtag: 2026-12-22)" in index_line
    risk_line = next(line for line in updated.splitlines() if line.startswith("Dollar/Liquidität/Volatilität:"))
    assert "VIX 17.35" in risk_line and "DXY (DX-Y.NYB) 106.50" in risk_line
    rates_line = next(line for line in updated.splitlines() if line.startswith("Zinsen/Renditen:"))
    assert "US 10Y Treasury Yield bei 4.12%" in rates_line
    assert len(extract_us10y_observations(rates_line)) == 1
    assert "DXY bei 105.00" not in updated
    assert "letzten Schlusskurs von 6984.58" not in updated
    assert "ISM Manufacturing PMI 55.4" in updated
    assert "Datenstichtag: 2026-12-22" in index_line


def test_live_market_summary_rebuilds_breadth_with_same_run_xnys_provenance():
    report = """1. Gesamtmarkt und Marktregime
Indizes/Marktbreite: Alte Marktbreite 4/11; Datenstichtag: 2026-12-16.
Wichtigste Veränderungen seit dem letzten Bericht:
Vorberichtvergleich: VERIFIZIERT
1. [UNVERÄNDERT] Berichtsbasis geprüft.
Stärkste Belege: ISM Manufacturing PMI 55.4.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->
- Datenstand UTC: 2026-12-24T14:46:51+00:00
- Gemeinsamer abgeschlossener Datenstichtag 2026-12-23 (XNYS)
- Index S&P 500 (^GSPC): letzter Schluss 7413.02; 1M +2.10%; 3M +3.20%; Datenstichtag: 2026-12-23.
- Volatilität VIX: 15.68 | Datenstichtag: 2026-12-23.
- Dollar-Proxy DXY (DX-Y.NYB): 106.37 | Datenstichtag: 2026-12-23.
- Marktbreite Sektor-ETFs über eigenem SMA50: SMA50-Sektorbreite: 5/11 gültige ETFs über SMA50; Universum=11; Coverage=11/11; Quelle=Yahoo Finance Adj Close; SMA50: 5/11; 00 (XNYS)-Stichtag=2026-12-23; Status=COMPLETE; nicht abgedeckt=KEINE.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->
2. Relative Stärke und Kapitalrotation
Relative-Stärke-Matrix (Adj Close; 1M=21, 3M=63):
Gemeinsamer Datenstichtag: 2026-12-23T00:00:00+00:00 (XNYS)
Indizes (absolute Adj-Close-Performance):
- S&P 500 (^GSPC) 1M NICHT VERFÜGBAR (Datenlücke: YF_SOURCE_CLOSE_CONFLICT); 3M NICHT VERFÜGBAR (Datenlücke: YF_SOURCE_CLOSE_CONFLICT); Datenstichtag: 2026-12-23; Quelle: Yahoo Finance (^GSPC); Status: DATA_QUALITY_CONFLICT
Regionen (absolute Adj-Close-Performance):
- USA (SPY) 1M +2.01%; 3M -3.96%; Datenstichtag: 2026-12-23; Quelle: Yahoo Finance Adj Close
Sektoren (SPY-relative Verhältnis-RS):
- Energie-ETF (XLE) 1M-RS +1.43%; 3M-RS +3.04% (Quelle: Yahoo Finance Adj Close; Datenstichtag: 2026-12-23)
3. Thesen, Szenarien und Vorschau
These.
4. Technische Kandidaten und Trading
Kandidaten.
5. Portfolio-Auswirkung
Portfolio.
"""
    updated, findings = _NS["_trading_radar_five_part_live_market_summary_synchronisieren"](report)
    line = next(item for item in updated.splitlines() if item.startswith("Indizes/Marktbreite:"))
    assert findings == []
    assert "Marktbreite SMA50 5/11 (45.5%" in line
    assert "Universum=11" in line
    assert "Coverage=11/11" in line
    assert "Quelle=Yahoo Finance Adj Close" in line
    assert "Status=COMPLETE" in line
    assert "Datenstichtag: 2026-12-23" in line
    assert "4/11" not in line


def _metric_comparison_report(claims):
    numbered = "\\n".join(
        f"{index}. {claim}" for index, claim in enumerate(claims, 1)
    )
    return f"""1. Gesamtmarkt und Marktregime
Wichtigste Veränderungen seit dem letzten Bericht:
{numbered}
Stärkste Belege: Keine zusätzlichen Messwerte.
2. Relative Stärke und Kapitalrotation
Keine Daten.
3. Thesen, Szenarien und Vorschau
Keine Thesen.
4. Technische Kandidaten und Trading
Keine Kandidaten.
5. Portfolio-Auswirkung
Keine zusätzlichen Zahlen.
TRADING_RADAR_FACHLICH_FINAL=FINAL
"""


def test_metric_identity_matching_covers_tips_us10y_pmi_cpi_and_sector_rs():
    import Trading_Radar_Alleinauswertung as production

    cases = [
        ("Realzins 10Y TIPS 2.80 %",
         "Die 10Y-TIPS-Realrendite (FRED: DFII10) verzeichnet einen Wert von 2.81 %"),
        ("US10Y_NOMINAL 4.12 %",
         "10Y Treasury yield 4.15 %"),
        ("ISM Manufacturing PMI 49.2",
         "ISM Manufacturing PMI liegt bei 49.8"),
        ("CPI 320.1",
         "Verbraucherpreisindex CPI 321.0"),
        ("XLE 3M Relative Strength +4.20 %",
         "XLE 3M-Relative-Stärke +5.10 %"),
    ]
    for before, after in cases:
        result = production.vergleiche_trading_radar_vorberichte(
            _metric_comparison_report([before]),
            _metric_comparison_report([after]),
        )
        assert result["status"] == "VERIFIZIERT", (before, after, result)
        assert len(result["geaendert"]) == 1, (before, after, result)
        assert not result["neu"] and not result["entfallen"], result


def test_metric_identity_matching_marks_equal_alias_values_unchanged():
    import Trading_Radar_Alleinauswertung as production

    result = production.vergleiche_trading_radar_vorberichte(
        _metric_comparison_report(["Realzins 10Y TIPS 2.80 %"]),
        _metric_comparison_report([
            "Die 10Y-TIPS-Realrendite (FRED: DFII10) beträgt 2.80 %"
        ]),
    )
    assert result["status"] == "VERIFIZIERT"
    assert len(result["unveraendert"]) == 1
    assert not result["geaendert"]


def test_metric_identity_matching_fails_closed_for_ambiguous_values():
    import Trading_Radar_Alleinauswertung as production

    result = production.vergleiche_trading_radar_vorberichte(
        _metric_comparison_report(["Realzins 10Y TIPS 2.80 %"]),
        _metric_comparison_report([
            "Realzins 10Y TIPS 2.81 % und 10Y-TIPS-Realrendite 2.82 %"
        ]),
    )
    assert result["status"] == "NICHT_VERIFIZIERBAR"


def test_metric_identity_matching_fails_closed_for_duplicate_metric_observations():
    import Trading_Radar_Alleinauswertung as production

    result = production.vergleiche_trading_radar_vorberichte(
        _metric_comparison_report([
            "Realzins 10Y TIPS 2.80 %",
            "10Y-TIPS-Realrendite 2.79 %",
        ]),
        _metric_comparison_report(["Realzins 10Y TIPS 2.81 %"]),
    )
    assert result["status"] == "NICHT_VERIFIZIERBAR"


def test_narrative_matching_remains_available_without_metric_anchors():
    import Trading_Radar_Alleinauswertung as production

    result = production.vergleiche_trading_radar_vorberichte(
        _metric_comparison_report(["Die defensive Marktbreite verbessert sich sichtbar"]),
        _metric_comparison_report(["Die defensive Marktbreite verbessert sich deutlich"]),
    )
    assert result["status"] == "VERIFIZIERT"
    assert len(result["geaendert"]) == 1


def test_delta_metric_key_registry_includes_remaining_rate_and_fedwatch_metrics():
    import Trading_Radar_Alleinauswertung as production

    assert production._trading_radar_delta_metric_keys(
        "US 2Y Treasury 4.10 %"
    ) == ["US2Y_TREASURY"]
    assert production._trading_radar_delta_metric_keys(
        "Fed Funds Effective Rate 3.75 %"
    ) == ["FED_FUNDS_EFFECTIVE_RATE"]
    assert production._trading_radar_delta_metric_keys(
        "CME FedWatch probability zu 55 %"
    ) == ["CME_FEDWATCH_PROBABILITY"]
