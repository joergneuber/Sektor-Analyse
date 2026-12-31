import ast
import datetime
import re
from pathlib import Path

# Load the exact pure helper definitions from the production source without
# importing the large production module and its unrelated external services.
_PRODUCTION_SOURCE = Path(__file__).resolve().parents[1] / "Trading_Radar_Alleinauswertung.py"
_PRODUCTION_TREE = ast.parse(_PRODUCTION_SOURCE.read_text(encoding="utf-8"))
_HELPER_NAMES = {
    "_trading_radar_report_sections",
    "_trading_radar_synchronize_public_current_metal_futures_quotes",
    "_trading_radar_parse_report_number",
    "_trading_radar_validate_precious_metal_futures_consistency",
    "_trading_radar_validate_current_breadth_consistency",
    "_trading_radar_validate_event_period_provenance",
    "_trading_radar_validate_report_consistency",
    "_trading_radar_validate_market_summary_snapshot_consistency",
    "_trading_radar_apply_report_consistency_gate",
    "_trading_radar_index_snapshot_metrics",
    "_trading_radar_validate_current_index_summary_line",
    "_trading_radar_live_snapshot_weitere_kennzahlen_synchronisieren",
    "_trading_radar_five_part_live_market_summary_synchronisieren",
}
_SELECTED_NODES = []
for _node in _PRODUCTION_TREE.body:
    if isinstance(_node, ast.FunctionDef) and _node.name in _HELPER_NAMES:
        _SELECTED_NODES.append(_node)
    elif isinstance(_node, ast.Assign) and any(
        isinstance(_target, ast.Name) and _target.id in {"_SECTION_RE", "_METAL_FUTURES"}
        for _target in _node.targets
    ):
        _SELECTED_NODES.append(_node)
_HELPER_NAMESPACE = {"re": re, "datetime": datetime, "_trading_radar_public_section_matches": __import__("trading_radar_five_part").public_section_matches}
exec(
    compile(ast.Module(body=_SELECTED_NODES, type_ignores=[]), str(_PRODUCTION_SOURCE), "exec"),
    _HELPER_NAMESPACE,
)
validate_precious_metal_futures_consistency = _HELPER_NAMESPACE[
    "_trading_radar_validate_precious_metal_futures_consistency"
]
validate_current_breadth_consistency = _HELPER_NAMESPACE[
    "_trading_radar_validate_current_breadth_consistency"
]
validate_event_period_provenance = _HELPER_NAMESPACE[
    "_trading_radar_validate_event_period_provenance"
]
validate_report_consistency = _HELPER_NAMESPACE[
    "_trading_radar_validate_report_consistency"
]
apply_report_consistency_gate = _HELPER_NAMESPACE[
    "_trading_radar_apply_report_consistency_gate"
]


def _metal_report(section1, section2, section4):
    return f"""# 1. Trading-Radar
{section1}

# 2. Thesen-Update
{section2}

# 3. Ereignisradar
Keine relevanten Ereignisse.

# 4. Assetklassenvergleich
{section4}

# 5. Technische Kandidaten
Keine bestätigten Setups.

# 6. Portfolio & Risiko
Portfolio geprüft.

# 7. MSCI-Vergleich
Vergleich geprüft.

# 8. Daten-/Prüfanhang
Daten geprüft.
"""


def test_silver_future_conflict_from_nicht_final_report_is_rejected():
    report = _metal_report(
        "Wichtigste Gegenbelege: Silber Future (SI=F) bei 44.63 USD.",
        "Gegenbelege: Silber Future (SI=F) bei 45.68.",
        "Konkrete Belege: Silber Future (SI=F) bei 44.63 USD.",
    )
    findings = validate_precious_metal_futures_consistency(report)
    assert len(findings) == 1
    assert "SI=F" in findings[0]
    assert "44.63" in findings[0]
    assert "45.68" in findings[0]


def test_silver_future_consistent_positive_final_reference_is_accepted():
    report = _metal_report(
        "Wichtigste Gegenbelege: Silber Future (SI=F) bei 45.68 USD.",
        "Gegenbelege: Silber Future (SI=F) bei 45.68.",
        "Konkrete Belege: Silber Future (SI=F) bei 45.68 USD.",
    )
    assert validate_precious_metal_futures_consistency(report) == []


def test_distinct_metal_observations_are_allowed_only_with_own_source_and_date():
    report = _metal_report(
        "Silber Future (SI=F) bei 44.63 USD; Datenstand: 2026-12-07; Quelle: Feed A.",
        "Silber Future (SI=F) bei 45.68 USD; Datenstand: 2026-12-04; Quelle: Feed B.",
        "Silber Future (SI=F) bei 44.63 USD; Datenstand: 2026-12-07; Quelle: Feed A.",
    )
    assert validate_precious_metal_futures_consistency(report) == []


def test_event_period_is_not_verified_by_forexfactory_previous_and_consensus_fields_only():
    report = """# 1. Trading-Radar
Executive.

# 2. Thesen-Update
Thesenregister.

# 3. Ereignisradar
- Ereignis: Revised Nonfarm Productivity q/q
- Event-ID: NONFARM_PRODUCTIVITY
- Datum: 2026-12-08
- Zeitraum: Q3 2026
- Quelle: ForexFactory LIVE adapter
- Wert-Provenienz: ForexFactory JSON; Felder=Vorwert,Konsens; URL=https://nfs.faireconomy.media/ff_calendar_thisweek.json

# 4. Assetklassenvergleich
Relative Stärke.
"""
    findings = validate_event_period_provenance(report)
    assert len(findings) == 1
    assert "NONFARM_PRODUCTIVITY" in findings[0]


def test_event_period_is_accepted_when_field_level_provenance_includes_period():
    report = """# 1. Trading-Radar
Executive.

# 2. Thesen-Update
Thesenregister.

# 3. Ereignisradar
- Ereignis: Revised Nonfarm Productivity q/q
- Event-ID: NONFARM_PRODUCTIVITY
- Datum: 2026-12-08
- Zeitraum: Q3 2026
- Quelle: Official release calendar
- Wert-Provenienz: Official source; Felder=Berichtszeitraum,Vorwert,Konsens; URL=https://example.com/calendar; Payload-SHA256=cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc
- Quellenprüfung: LIVE_VERIFIZIERT — Official release calendar; Payload-SHA256=cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc

# 4. Assetklassenvergleich
Relative Stärke.
"""
    assert validate_event_period_provenance(report) == []


def test_fomc_session_month_is_not_mistaken_for_statistical_reporting_period():
    report = """# 1. Trading-Radar
Executive.

# 2. Thesen-Update
Thesenregister.

# 3. Ereignisradar
- Ereignis: FOMC-Zinsentscheid
- Event-ID: FOMC_DECISION
- Datum: 2026-12-09
- Berichtszeitraum: NICHT VERFÜGBAR (Sitzungstermin; kein statistischer Berichtszeitraum)
- Zeitraum: Dezember 2026

# 4. Assetklassenvergleich
Relative Stärke.
"""
    assert validate_event_period_provenance(report) == []


def test_actual_nicht_final_report_extract_is_blocked_by_both_new_checks():
    # Anonymized excerpts from the 2026-12-08 NICHT_FINAL report.
    report = """# 1. Trading-Radar
Wichtigste Gegenbelege: Silber Future (SI=F) bei 44.63 USD.

# 2. Thesen-Update
Gegenbelege: Silber Future (SI=F) bei 45.68.

# 3. Ereignisradar
- Ereignis: Revised Nonfarm Productivity q/q
- Event-ID: NONFARM_PRODUCTIVITY
- Zeitraum: Q3 2026
- Wert-Provenienz: ForexFactory JSON; Felder=Vorwert,Konsens

# 4. Assetklassenvergleich
Konkrete Belege: Silber Future (SI=F) bei 44.63 USD.
"""
    findings = validate_report_consistency(report)
    assert any("SI=F" in item for item in findings)
    assert any("NONFARM_PRODUCTIVITY" in item for item in findings)


def test_actual_final_report_positive_metal_reference_remains_consistent():
    # The FINAL report's SI=F counter-evidence is consistently 45.68 in the
    # executive, thesis and asset-class sections.
    report = _metal_report(
        "Wichtigste Gegenbelege: Silber Future (SI=F) bei 45.68.",
        "Gegenbelege: Silber Future (SI=F) bei 45.68.",
        "Konkrete Belege: Silber Future (SI=F) bei 45.68.",
    )
    assert validate_report_consistency(report) == []



def test_consistency_gate_downgrades_final_and_is_idempotent():
    report = _metal_report(
        "Wichtigste Gegenbelege: Silber Future (SI=F) bei 44.63 USD.",
        "Gegenbelege: Silber Future (SI=F) bei 45.68.",
        "Konkrete Belege: Silber Future (SI=F) bei 44.63 USD.",
    ) + "\nTRADING_RADAR_FACHLICH_FINAL=FINAL\n"

    downgraded, findings = apply_report_consistency_gate(report)
    downgraded_again, findings_again = apply_report_consistency_gate(downgraded)

    assert findings
    assert findings_again
    assert "TRADING_RADAR_FACHLICH_FINAL=NICHT_FINAL" in downgraded
    assert downgraded.rstrip().endswith("TRADING_RADAR_FACHLICH_FINAL=NICHT_FINAL")
    assert "TRADING_RADAR_FACHLICH_FINAL=FINAL" not in downgraded
    assert "44.63" in downgraded and "45.68" in downgraded
    assert downgraded_again == downgraded
    assert downgraded.count("### Audit: Berichtskonsistenz") == 1



def test_undated_stale_executive_breadth_from_earlier_nicht_final_report_is_rejected():
    report = """# 1. Trading-Radar
Indizes/Marktbreite: Marktbreite 9/11 Sektor-ETFs über ihrem 50-Tage-Durchschnitt; Quantitative Marktbreite (SMA50; gemeinsamer abgeschlossener Datenstichtag 2026-12-07): 8/11.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->
SMA50: 8/11 von 11 ETFs
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->
# 2. Thesen-Update
Thesenregister.
# 4. Assetklassenvergleich
Relative Stärke.
"""
    findings = validate_current_breadth_consistency(report)
    assert len(findings) == 1
    assert "9/11" in findings[0]
    assert "8/11" in findings[0]


def test_dated_historical_breadth_and_current_snapshot_are_both_accepted():
    report = """# 1. Trading-Radar
Quantitative Marktbreite (SMA50; gemeinsamer Datenstichtag 2026-12-04): 9/11.
Quantitative Marktbreite (SMA50; gemeinsamer Datenstichtag 2026-12-07): 8/11.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->
SMA50: 8/11 von 11 ETFs
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->
# 2. Thesen-Update
Thesenregister.
# 4. Assetklassenvergleich
Relative Stärke.
"""
    assert validate_current_breadth_consistency(report) == []



def test_consistency_gate_preserves_final_when_positive_reference_is_consistent():
    report = _metal_report(
        "Wichtigste Gegenbelege: Silber Future (SI=F) bei 45.68.",
        "Gegenbelege: Silber Future (SI=F) bei 45.68.",
        "Konkrete Belege: Silber Future (SI=F) bei 45.68.",
    ) + "\nTRADING_RADAR_FACHLICH_FINAL=FINAL\n"

    checked, findings = apply_report_consistency_gate(report)

    assert findings == []
    assert "TRADING_RADAR_FACHLICH_FINAL=FINAL" in checked
    assert "TRADING_RADAR_FACHLICH_FINAL=NICHT_FINAL" not in checked
    assert "### Audit: Berichtskonsistenz" not in checked



def test_bls_jolts_period_from_official_verified_calendar_is_accepted():
    report = """# 1. Trading-Radar
Executive.

# 2. Thesen-Update
Thesenregister.

# 3. Ereignisradar
- Ereignis: JOLTS Job Openings
- Event-ID: BLS_JOLTS_RELEASE
- Datum: 2026-12-09
- Berichtszeitraum: October 2026
- Quelle: BLS official calendar
- Quellenprüfung: LIVE_VERIFIZIERT — BLS LIVE-Kalender: HTTP 200; Event=JOLTS Job Openings; Berichtszeitraum=October 2026; Datum=2026-12-09; Uhrzeit=10:00; Zeitzone=America/New_York; Payload-SHA256="""+"a"*64+"""; Abrufzeit=2026-12-08T10:00:00+00:00; Abruf=https://www.bls.gov/schedule/news_release/jolts.htm; Final=https://www.bls.gov/schedule/news_release/jolts.htm

# 4. Assetklassenvergleich
Relative Stärke.
"""
    assert validate_event_period_provenance(report) == []


def test_period_field_name_without_payload_url_and_hash_is_not_provenance():
    report = """# 1. Trading-Radar
Executive.

# 2. Thesen-Update
Thesenregister.

# 3. Ereignisradar
- Ereignis: Example release
- Event-ID: EXAMPLE_RELEASE
- Berichtszeitraum: Q3 2026
- Wert-Provenienz: Quelle=unbekannt; Felder=Berichtszeitraum

# 4. Assetklassenvergleich
Relative Stärke.
"""
    findings = validate_event_period_provenance(report)
    assert len(findings) == 1
    assert "EXAMPLE_RELEASE" in findings[0]


def test_conflicting_period_fields_cannot_borrow_one_provenance_record():
    report = """# 1. Trading-Radar
Executive.

# 2. Thesen-Update
Thesenregister.

# 3. Ereignisradar
- Ereignis: Example release
- Event-ID: EXAMPLE_RELEASE
- Berichtszeitraum: Q3 2026
- Zeitraum: Q4 2026
- Wert-Provenienz: Quelle=Example; Felder=Berichtszeitraum; URL=https://example.com/data; Payload-SHA256="""+"b"*64+"""

# 4. Assetklassenvergleich
Relative Stärke.
"""
    findings = validate_event_period_provenance(report)
    assert len(findings) == 1
    assert "EXAMPLE_RELEASE" in findings[0]


def test_metal_conflict_is_not_cleared_by_placeholder_source_or_invalid_date():
    report = _metal_report(
        "Silber Future (SI=F) bei 44.63 USD; Datenstand: 2026-99-99; Quelle: NICHT VERFÜGBAR.",
        "Silber Future (SI=F) bei 45.68 USD; Datenstand: 2026-12-04; Quelle: Yahoo Finance.",
        "Silber Future (SI=F) bei 44.63 USD; Datenstand: 2026-99-99; Quelle: NICHT VERFÜGBAR.",
    )
    findings = validate_precious_metal_futures_consistency(report)
    assert len(findings) == 1
    assert "SI=F" in findings[0]


def test_dated_historical_breadth_after_value_is_accepted():
    report = """# 1. Trading-Radar
Quantitative Marktbreite (SMA50): 9/11; Datenstichtag 2026-12-04.
Quantitative Marktbreite (SMA50): 8/11; Datenstichtag 2026-12-07.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->
SMA50: 8/11 von 11 ETFs
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->
# 2. Thesen-Update
Thesenregister.
# 4. Assetklassenvergleich
Relative Stärke.
"""
    assert validate_current_breadth_consistency(report) == []



def test_production_pipeline_wires_consistency_gate_before_final_status_persistence():
    tree = ast.parse(_PRODUCTION_SOURCE.read_text(encoding="utf-8"))
    main_function = next(
        node for node in tree.body
        if isinstance(node, ast.If)
        and isinstance(node.test, ast.Compare)
        and isinstance(node.test.left, ast.Name)
        and node.test.left.id == "__name__"
    )
    consistency_calls = [
        node.lineno for node in ast.walk(main_function)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "_trading_radar_apply_report_consistency_gate"
    ]
    final_status_calls = [
        node.lineno for node in ast.walk(main_function)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "_trading_radar_report_text_with_final_status_at_eof"
    ]
    assert len(consistency_calls) == 1
    assert len(final_status_calls) >= 2
    assert consistency_calls[0] < min(final_status_calls)
    source_text = _PRODUCTION_SOURCE.read_text(encoding="utf-8")
    assert source_text.rfind("validate_trading_radar_five_part_report(report_text, annex=globals().get(\"_annex_result\"), require_macro=True, require_final_marker=False)") > consistency_calls[0]
    assert source_text.rfind("validate_trading_radar_five_part_report(persisted_report_text, annex=globals().get(\"_annex_result\"), require_macro=True, require_final_marker=False)") > source_text.rfind(
        "validate_trading_radar_five_part_report(report_text, annex=globals().get(\"_annex_result\"), require_macro=True, require_final_marker=False)"
    )
    # Content validation intentionally excludes the final marker: status is
    # calculated only after all content gates. The persisted marker is checked
    # independently against that calculated status during read-back.
    assert "if len(persisted_status) != 1:" in source_text
    assert "if persisted_status[0] != fachlich_final:" in source_text

    downgrade_blocks = [
        node for node in ast.walk(main_function)
        if isinstance(node, ast.If)
        and isinstance(node.test, ast.Name)
        and node.test.id == "report_consistency_findings"
    ]
    assert len(downgrade_blocks) == 1
    assert any(
        isinstance(child, ast.Assign)
        and any(
            isinstance(target, ast.Name) and target.id == "fachlich_final"
            for target in child.targets
        )
        and isinstance(child.value, ast.Constant)
        and child.value.value == "NICHT_FINAL"
        for child in ast.walk(downgrade_blocks[0])
    )



def test_event_period_payload_provenance_requires_matching_live_verification():
    report = """# 1. Trading-Radar
Executive.

# 2. Thesen-Update
Thesenregister.

# 3. Ereignisradar
- Ereignis: Example release
- Event-ID: EXAMPLE_RELEASE
- Berichtszeitraum: Q3 2026
- Wert-Provenienz: Example source; Felder=Berichtszeitraum; URL=https://example.com/data; Payload-SHA256="""+"d"*64+"""

# 4. Assetklassenvergleich
Relative Stärke.
"""
    findings = validate_event_period_provenance(report)
    assert len(findings) == 1
    assert "EXAMPLE_RELEASE" in findings[0]


def _five_part_consistency_report(risk_line, breadth_line):
    return f"""1. Gesamtmarkt und Marktregime
{risk_line}
{breadth_line}
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->
- Datenstand UTC: 2026-12-18T05:23:54+00:00
- Index S&P 500 (^GSPC): letzter Schluss 100.00; 1M +1.00%; 3M +2.00%.
- Volatilität VIX: 20.00 | Quelle: Yahoo Finance (^VIX); Datenstichtag: 2026-12-17.
- Dollar-Proxy DXY (DX-Y.NYB): 105.00 | Quelle: Yahoo Finance (DX-Y.NYB); Datenstichtag: 2026-12-17.
- SMA50: 0/9; gemeinsamer abgeschlossener Datenstichtag 2026-12-17 (XNYS).
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->
[[TRADING_RADAR_EVENTS_BEGIN]]
Keine relevanten Ereignisse.
[[TRADING_RADAR_EVENTS_END]]

2. Relative Stärke und Kapitalrotation
Relative-Stärke-Matrix (Adj Close; Sektoren = AdjClose_Sektor / AdjClose_SPY; 1M=21 vorherige gemeinsame Sitzungen, 3M=63):
- Rohstoff-ETF (XLB) 1M-RS +1.00%; 3M-RS +2.00%

3. Thesen, Szenarien und Vorschau
Thesenregister geprüft.

4. Technische Kandidaten und Trading
JETZT TECHNISCH PRÜFEN: keine Kandidaten
AUF TRIGGER WARTEN: keine Kandidaten
EREIGNIS ABWARTEN: keine Kandidaten
NICHT HANDELBAR: keine Kandidaten

5. Portfolio-Auswirkung
Portfolio wird nachgelagert bewertet.
"""



synchronize_live_snapshot_metrics = _HELPER_NAMESPACE[
    "_trading_radar_live_snapshot_weitere_kennzahlen_synchronisieren"
]
synchronize_five_part_live_summary = _HELPER_NAMESPACE[
    "_trading_radar_five_part_live_market_summary_synchronisieren"
]


def test_current_executive_vix_is_synchronized_in_compact_and_narrative_formats():
    historical = "Historischer VIX: 23.77 (Datenstichtag: 2026-12-16)."
    snapshot = """<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->
- Volatilität VIX: 17.39 | Quelle: Yahoo Finance (^VIX); Datenstichtag: 2026-12-18.
- Dollar-Proxy DXY (DX-Y.NYB): 106.29 | Quelle: Yahoo Finance (DX-Y.NYB); Datenstichtag: 2026-12-18.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->"""
    summary_formats = (
        "Dollar, Liquidität und Volatilität: US-Dollar-Index DXY (DX-Y.NYB): "
        "106.29 (Quelle: Yahoo Finance (DX-Y.NYB), Datenstichtag: 2026-12-18); "
        "Cboe Volatility Index (^VIX): 23.77 "
        "(Quelle: Yahoo Finance (Cboe Global Markets (^VIX)), Datenstichtag: 2026-12-16).",
        "Dollar, Liquidität und Volatilität: Cboe Volatility Index (^VIX) "
        "bei 23.77 Punkten (Quelle: Yahoo Finance (^VIX), Datenstichtag: 2026-12-16).",
    )

    for summary in summary_formats:
        report = f"""# 1. Trading-Radar
{summary}

Wichtigste Veränderungen seit dem letzten Bericht:
{historical}
Stärkste Belege:
Aktuelle Marktdaten.
{snapshot}

# 2. Thesen-Update
Thesenregister.

# 3. Ereignisradar
Keine relevanten Ereignisse.

# 4. Assetklassenvergleich
Relative Stärke.

# 5. Technische Kandidaten
Keine bestätigten Setups.

# 6. Portfolio & Risiko
Portfolio geprüft.

# 7. MSCI-Vergleich
Vergleich geprüft.

# 8. Daten-/Prüfanhang
Daten geprüft.
"""
        synchronized = synchronize_live_snapshot_metrics(report)
        assert "Cboe Volatility Index (^VIX): 17.39" in synchronized or (
            "Cboe Volatility Index (^VIX) bei 17.39 Punkten" in synchronized
        ), synchronized
        assert "(Quelle: Yahoo Finance (^VIX), Datenstichtag: 2026-12-18)" in synchronized
        # The predecessor/history block is intentionally immutable.
        assert historical in synchronized




def test_post_render_five_part_vix_summary_uses_same_run_snapshot_and_preserves_history():
    historical = "VIX: 23.77 (Datenstichtag: 2026-12-16)"
    report = """1. Gesamtmarkt und Marktregime
EXECUTIVE ENTSCHEIDUNG
Wichtigste Veränderungen seit dem letzten Bericht:
{historical}
Stärkste Belege:
Aktuelle Marktdaten.
Dollar, Liquidität und Volatilität: US-Dollar-Index DXY (DX-Y.NYB): 106.29 (Quelle: Yahoo Finance (DX-Y.NYB), Datenstichtag: 2026-12-18); Cboe Volatility Index (^VIX): 23.77 (Quelle: Yahoo Finance (Cboe Global Markets (^VIX)), Datenstichtag: 2026-12-16).
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->
- Volatilität VIX: 17.39 | Quelle: Yahoo Finance (^VIX); Datenstichtag: 2026-12-18.
- Dollar-Proxy DXY (DX-Y.NYB): 106.29 | Quelle: Yahoo Finance (DX-Y.NYB); Datenstichtag: 2026-12-18.
- US-10J-Rendite (^TNX): 4.98% | Quelle: Yahoo Finance (^TNX); Datenstichtag: 2026-12-18.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->

2. Relative Stärke und Kapitalrotation
Relative-Stärke-Matrix.

3. Thesen, Szenarien und Vorschau
Thesenregister.

4. Technische Kandidaten und Trading
Keine Kandidaten.

5. Portfolio-Auswirkung
Portfolio geprüft.
""".format(historical=historical)

    synchronized, findings = synchronize_five_part_live_summary(report)

    assert findings == [], findings
    assert "Cboe Volatility Index (^VIX): 17.39" in synchronized
    assert "(Quelle: Yahoo Finance (^VIX), Datenstichtag: 2026-12-18)" in synchronized
    assert "US-Dollar-Index DXY (DX-Y.NYB): 106.29" in synchronized
    assert historical in synchronized




def test_post_render_vix_sync_fails_closed_when_snapshot_vix_is_missing():
    report = """1. Gesamtmarkt und Marktregime
Wichtigste Veränderungen seit dem letzten Bericht:
Historischer VIX: 23.77 (Datenstichtag: 2026-12-16)
Stärkste Belege:
Dollar, Liquidität und Volatilität: Cboe Volatility Index (^VIX): 23.77.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->
- Dollar-Proxy DXY (DX-Y.NYB): 106.29 | Quelle: Yahoo Finance (DX-Y.NYB); Datenstichtag: 2026-12-18.
- US-10J-Rendite (^TNX): 4.98% | Quelle: Yahoo Finance (^TNX); Datenstichtag: 2026-12-18.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->

2. Relative Stärke und Kapitalrotation
Relative-Stärke-Matrix.

3. Thesen, Szenarien und Vorschau
Thesenregister.

4. Technische Kandidaten und Trading
Keine Kandidaten.

5. Portfolio-Auswirkung
Portfolio geprüft.
"""
    synchronized, findings = synchronize_five_part_live_summary(report)

    assert any("aktuelle VIX-Zusammenfassung" in item for item in findings), findings
    assert "Cboe Volatility Index (^VIX): 23.77" in synchronized




def test_post_render_vix_sync_blocks_malformed_source_annotation():
    report = """1. Gesamtmarkt und Marktregime
Wichtigste Veränderungen seit dem letzten Bericht:
Historischer VIX: 23.77 (Datenstichtag: 2026-12-16)
Stärkste Belege:
Dollar, Liquidität und Volatilität: Cboe Volatility Index (^VIX): 23.77 (Quelle: Yahoo Finance (^VIX), Datenstichtag: 2026-12-16.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->
- Volatilität VIX: 17.39 | Quelle: Yahoo Finance (^VIX); Datenstichtag: 2026-12-18.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->

2. Relative Stärke und Kapitalrotation
Relative-Stärke-Matrix.

3. Thesen, Szenarien und Vorschau
Thesenregister.

4. Technische Kandidaten und Trading
Keine Kandidaten.

5. Portfolio-Auswirkung
Portfolio geprüft.
"""
    synchronized, findings = synchronize_five_part_live_summary(report)

    assert any("VIX-Quellenannotation ist nicht geschlossen" in item for item in findings), findings
    assert "Cboe Volatility Index (^VIX): 17.39" in synchronized
    assert "(Quelle: Yahoo Finance (^VIX), Datenstichtag: 2026-12-18)" not in synchronized



def test_five_part_consistency_gate_reads_public_sections_and_flags_undated_live_conflicts():
    report = _five_part_consistency_report(
        "Dollar/Liquidität/Volatilität: VIX: 22.00; DXY: 106.62; Liquidität restriktiv.",
        "Quantitative Marktbreite (SMA50): 2/11.",
    )
    findings = validate_report_consistency(report)
    assert any("Marktbreite 2/11" in item for item in findings), findings
    assert any("VIX" in item and "22.00" in item for item in findings), findings
    assert any("DXY" in item and "106.62" in item for item in findings), findings


def test_five_part_consistency_gate_allows_explicitly_dated_prior_observations():
    report = _five_part_consistency_report(
        "Dollar/Liquidität/Volatilität: VIX: 22.00; DXY: 106.62; Datenstichtag: 2026-12-16.",
        "Quantitative Marktbreite (SMA50; gemeinsamer Datenstichtag 2026-12-16): 2/11.",
    )
    assert validate_report_consistency(report) == []


def test_five_part_section_mapping_extracts_event_subblock_and_relative_strength():
    report = _five_part_consistency_report(
        "Dollar/Liquidität/Volatilität: VIX: 20.00; DXY: 105.00.",
        "Quantitative Marktbreite (SMA50; gemeinsamer Datenstichtag 2026-12-17): 0/9.",
    )
    sections = _HELPER_NAMESPACE["_trading_radar_report_sections"](report)
    assert "Dollar/Liquidität" in sections[1]
    assert "Thesenregister" in sections[2]
    assert "Keine relevanten Ereignisse" in sections[3]
    assert "Relative-Stärke-Matrix" in sections[4]
    assert "JETZT TECHNISCH PRÜFEN" in sections[5]
    assert "Portfolio wird" in sections[6]


def _five_part_report_with_metal_quotes(section2: str, section4: str) -> str:
    snapshot_rows = """- Snapshot-Vertrag: 2; Edelmetall-Futures: GC=F, SI=F, PL=F, PA=F.
- Gold Future (GC=F) bei 2650.00 USD | Quelle: Yahoo Finance (GC=F); Datenstichtag: 2026-12-29; Status: AVAILABLE; Börsenkalender: COMEX
- Silber Future (SI=F) bei 31.25 USD | Quelle: Yahoo Finance (SI=F); Datenstichtag: 2026-12-29; Status: AVAILABLE; Börsenkalender: COMEX
- Platin Future (PL=F) bei 990.00 USD | Quelle: Yahoo Finance (PL=F); Datenstichtag: 2026-12-29; Status: AVAILABLE; Börsenkalender: NYMEX
- Palladium Future (PA=F) bei 1020.00 USD | Quelle: Yahoo Finance (PA=F); Datenstichtag: 2026-12-29; Status: AVAILABLE; Börsenkalender: NYMEX"""
    return f"""# 1. Gesamtmarkt und Marktregime
Marktregime geprüft.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->
{snapshot_rows}
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->

# 2. Relative Stärke und Kapitalrotation
{section2}

# 3. Thesen, Szenarien und Vorschau
Thesen geprüft.

# 4. Technische Kandidaten und Trading
{section4}

# 5. Portfolio-Auswirkung
Portfolio geprüft.
"""


def test_current_gold_silver_quotes_in_sections_two_and_three_are_synchronized_to_snapshot():
    report = """1. Gesamtmarkt und Marktregime
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->
- Snapshot-Vertrag: 2
- Gold Future (GC=F) bei 2650.00 USD | Quelle: Yahoo Finance (GC=F); Datenstichtag: 2026-12-30; Status: AVAILABLE; Börsenkalender: COMEX
- Silber Future (SI=F) bei 31.25 USD | Quelle: Yahoo Finance (SI=F); Datenstichtag: 2026-12-30; Status: AVAILABLE; Börsenkalender: COMEX
- Platin Future (PL=F) bei 950.00 USD | Quelle: Yahoo Finance (PL=F); Datenstichtag: 2026-12-30; Status: AVAILABLE; Börsenkalender: NYMEX
- Palladium Future (PA=F) bei 900.00 USD | Quelle: Yahoo Finance (PA=F); Datenstichtag: 2026-12-30; Status: AVAILABLE; Börsenkalender: NYMEX
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->
[[TRADING_RADAR_EVENTS_BEGIN]]
Keine relevanten Ereignisse.
[[TRADING_RADAR_EVENTS_END]]
2. Relative Stärke und Kapitalrotation
- Edelmetalle: Korrektur. Gold Future (GC=F) bei 2649.00, Silber Future (SI=F) bei 31.10; Quelle: Yahoo Finance, Datenstichtag: 2026-12-29.
3. Thesen, Szenarien und Vorschau
Gegenbelege: Edelmetall-Futures (Gold Future (GC=F) bei 2649.00, Silber Future (SI=F) bei 31.10, Quelle: Yahoo Finance, Datenstichtag: 2026-12-29).
Historischer Vorbericht: Gold Future (GC=F) bei 2500.00, Quelle: Yahoo Finance (GC=F), Datenstichtag: 2026-12-01.
```TRADING_RADAR_THESEN_JSON
{"counter_evidence":["Gold Future (GC=F) bei 2649.00, Silber Future (SI=F) bei 31.10, Quelle: Yahoo Finance, Datenstichtag: 2026-12-29"]}
```
4. Technische Kandidaten und Trading
Keine Kandidaten.
5. Portfolio-Auswirkung
Portfolio geprüft.
"""
    sync = _HELPER_NAMESPACE[
        "_trading_radar_synchronize_public_current_metal_futures_quotes"
    ]
    before = validate_precious_metal_futures_consistency(report)
    assert any("weicht vom kanonischen Live-Snapshot ab" in item for item in before), before
    synchronized = sync(report)
    assert "Gold Future (GC=F) bei 2650.00" in synchronized
    assert "Silber Future (SI=F) bei 31.25" in synchronized
    assert "Historischer Vorbericht: Gold Future (GC=F) bei 2500.00, Quelle: Yahoo Finance (GC=F), Datenstichtag: 2026-12-01." in synchronized
    assert validate_precious_metal_futures_consistency(synchronized) == []


def test_current_metal_quote_with_legacy_datenstand_is_rebound_to_snapshot():
    report = _five_part_report_with_metal_quotes(
        "Gold Future (GC=F) bei 2649.00 USD; Datenstand: 2026-12-29; "
        "Makrokommentar: Datenstand 2026-12-29.",
        "Silber Future (SI=F) bei 31.10 USD; Datenstand: 2026-12-29.",
    ).replace("Datenstichtag: 2026-12-29", "Datenstichtag: 2026-12-30")
    sync = _HELPER_NAMESPACE[
        "_trading_radar_synchronize_public_current_metal_futures_quotes"
    ]
    synchronized = sync(report)
    assert "Gold Future (GC=F) bei 2650.00 USD; Datenstand: 2026-12-29" not in synchronized
    assert "Gold Future (GC=F) bei 2650.00 USD; Datenstand: 2026-12-30" in synchronized
    assert "Silber Future (SI=F) bei 31.25 USD; Datenstand: 2026-12-30" in synchronized
    assert "Makrokommentar: Datenstand 2026-12-29" in synchronized
    assert validate_precious_metal_futures_consistency(synchronized) == []


def test_current_metal_quotes_in_portfolio_section_are_synchronized_to_snapshot():
    report = _five_part_report_with_metal_quotes(
        "Keine aktuellen Metallnotierungen.", "Keine aktuellen Metallnotierungen."
    ).replace(
        "Portfolio geprüft.",
        "Portfolio: Gold Future (GC=F) bei 2649.00 USD; Datenstand: 2026-12-29.",
    )
    sync = _HELPER_NAMESPACE[
        "_trading_radar_synchronize_public_current_metal_futures_quotes"
    ]
    synchronized = sync(report)
    assert "Gold Future (GC=F) bei 2650.00 USD" in synchronized
    assert "Datenstichtag: 2026-12-29" in synchronized
    assert validate_precious_metal_futures_consistency(synchronized) == []


def test_five_part_current_metal_quote_in_section2_must_match_canonical_snapshot():
    report = _five_part_report_with_metal_quotes(
        "Silber Future (SI=F) bei 32.10 USD; Quelle: Yahoo Finance (SI=F); "
        "Datenstichtag: 2026-12-29.",
        "Keine aktuelle Edelmetallnotierung.",
    )
    findings = validate_precious_metal_futures_consistency(report)
    assert any("SI=F" in item and "Abschnitt 2" in item for item in findings), findings


def test_five_part_current_metal_quote_in_section4_must_match_canonical_snapshot():
    report = _five_part_report_with_metal_quotes(
        "Keine aktuelle Edelmetallnotierung.",
        "Gold Future (GC=F) bei 2649.00 USD; Quelle: Yahoo Finance (GC=F); "
        "Datenstichtag: 2026-12-29.",
    )
    findings = validate_precious_metal_futures_consistency(report)
    assert any("GC=F" in item and "Abschnitt 4" in item for item in findings), findings


def test_five_part_current_metal_quotes_matching_canonical_snapshot_are_accepted():
    report = _five_part_report_with_metal_quotes(
        "Gold Future (GC=F) bei 2650.00 USD; Quelle: Yahoo Finance (GC=F); "
        "Datenstichtag: 2026-12-29.\n"
        "Silber Future (SI=F) bei 31.25 USD; Quelle: Yahoo Finance (SI=F); "
        "Datenstichtag: 2026-12-29.",
        "Gold Future (GC=F) bei 2650.00 USD; Quelle: Yahoo Finance (GC=F); "
        "Datenstichtag: 2026-12-29.\n"
        "Silber Future (SI=F) bei 31.25 USD; Quelle: Yahoo Finance (SI=F); "
        "Datenstichtag: 2026-12-29.",
    )
    assert validate_precious_metal_futures_consistency(report) == []


def _legacy_report_with_metal_quotes(section2: str, section4: str) -> str:
    snapshot_rows = """- Snapshot-Vertrag: 2; Edelmetall-Futures: GC=F, SI=F, PL=F, PA=F.
- Gold Future (GC=F) bei 2650.00 USD | Quelle: Yahoo Finance (GC=F); Datenstichtag: 2026-12-29; Status: AVAILABLE; Börsenkalender: COMEX
- Silber Future (SI=F) bei 31.25 USD | Quelle: Yahoo Finance (SI=F); Datenstichtag: 2026-12-29; Status: AVAILABLE; Börsenkalender: COMEX
- Platin Future (PL=F) bei 990.00 USD | Quelle: Yahoo Finance (PL=F); Datenstichtag: 2026-12-29; Status: AVAILABLE; Börsenkalender: NYMEX
- Palladium Future (PA=F) bei 1020.00 USD | Quelle: Yahoo Finance (PA=F); Datenstichtag: 2026-12-29; Status: AVAILABLE; Börsenkalender: NYMEX"""
    return f"""# 1. Trading-Radar
Marktregime geprüft.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->
{snapshot_rows}
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->

# 2. Thesen-Update
{section2}

# 3. Ereignisradar
Keine relevanten Ereignisse.

# 4. Assetklassenvergleich
{section4}
"""


def test_legacy_current_metal_quote_in_section2_must_match_canonical_snapshot():
    report = _legacy_report_with_metal_quotes(
        "Silber Future (SI=F) bei 32.10 USD; Quelle: Yahoo Finance (SI=F); "
        "Datenstichtag: 2026-12-29.",
        "Keine aktuelle Edelmetallnotierung.",
    )
    findings = validate_precious_metal_futures_consistency(report)
    assert any("SI=F" in item and "Abschnitt 2" in item for item in findings), findings


def test_legacy_current_metal_quote_in_section4_must_match_canonical_snapshot():
    report = _legacy_report_with_metal_quotes(
        "Keine aktuelle Edelmetallnotierung.",
        "Gold Future (GC=F) bei 2649.00 USD; Quelle: Yahoo Finance (GC=F); "
        "Datenstichtag: 2026-12-29.",
    )
    findings = validate_precious_metal_futures_consistency(report)
    assert any("GC=F" in item and "Abschnitt 4" in item for item in findings), findings


def test_final_metal_snapshot_sync_runs_after_last_text_repair():
    function = next(
        node for node in _PRODUCTION_TREE.body
        if isinstance(node, ast.FunctionDef) and node.name == "speichere_ergebnis"
    )
    calls = []
    for node in ast.walk(function):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            calls.append((node.func.id, node.lineno))
    duplicate_repair_line = max(
        line for name, line in calls
        if name == "_repariere_doppelte_pflichtunterabschnitte"
    )
    final_sync_lines = [
        line for name, line in calls
        if name == "_trading_radar_synchronize_public_current_metal_futures_quotes"
        and line > duplicate_repair_line
    ]
    final_validation_lines = [
        line for name, line in calls
        if name == "_trading_radar_validate_precious_metal_futures_consistency"
        and line > duplicate_repair_line
    ]
    assert final_sync_lines, "Futures-Snapshot-Synchronisierung muss nach der letzten Textreparatur laufen"
    assert final_validation_lines, "Futures-Konsistenz muss nach der letzten Synchronisierung geprüft werden"
    assert min(final_validation_lines) > max(final_sync_lines)


def test_five_part_section1_current_metal_quote_is_synchronized_and_validated():
    report = """1. Gesamtmarkt und Marktregime
Wichtigste Gegenbelege: Gold Future (GC=F) bei 3564.20, Silber Future (SI=F) bei 41.13, Quelle: Yahoo Finance, Datenstichtag: 2026-12-29.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->
- Snapshot-Vertrag: 2
- Gold Future (GC=F) bei 3533.60 USD | Quelle: Yahoo Finance (GC=F); Datenstichtag: 2026-12-30; Status: AVAILABLE; Börsenkalender: COMEX
- Silber Future (SI=F) bei 40.27 USD | Quelle: Yahoo Finance (SI=F); Datenstichtag: 2026-12-30; Status: AVAILABLE; Börsenkalender: COMEX
- Platin Future (PL=F) bei 1379.20 USD | Quelle: Yahoo Finance (PL=F); Datenstichtag: 2026-12-30; Status: AVAILABLE; Börsenkalender: NYMEX
- Palladium Future (PA=F) bei 885.30 USD | Quelle: Yahoo Finance (PA=F); Datenstichtag: 2026-12-30; Status: AVAILABLE; Börsenkalender: NYMEX
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->
2. Relative Stärke und Kapitalrotation
Rotation geprüft.
3. Thesen, Szenarien und Vorschau
Thesen geprüft.
4. Technische Kandidaten und Trading
Keine Kandidaten.
5. Portfolio-Auswirkung
Portfolio geprüft.
"""
    findings_before = _HELPER_NAMESPACE[
        "_trading_radar_validate_precious_metal_futures_consistency"
    ](report)
    assert any("GC=F" in item and "Abschnitt 1" in item for item in findings_before)
    assert any("SI=F" in item and "Abschnitt 1" in item for item in findings_before)

    repaired = _HELPER_NAMESPACE[
        "_trading_radar_synchronize_public_current_metal_futures_quotes"
    ](report)
    assert "3564.20" not in repaired
    assert "41.13" not in repaired
    assert not _HELPER_NAMESPACE[
        "_trading_radar_validate_precious_metal_futures_consistency"
    ](repaired)


def test_final_metal_snapshot_repair_is_reachable_in_five_part_branch_before_final_write():
    function = next(
        node for node in _PRODUCTION_TREE.body
        if isinstance(node, ast.FunctionDef) and node.name == "speichere_ergebnis"
    )
    call_lines = {
        node.func.id: node.lineno
        for node in ast.walk(function)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    }
    assert "_trading_radar_post_render_metal_snapshot_repair" in call_lines
    assert "_trading_radar_post_render_sector_rs_polarity_repair" in call_lines
    assert (
        call_lines["_trading_radar_post_render_metal_snapshot_repair"]
        > call_lines["_trading_radar_post_render_sector_rs_polarity_repair"]
    )

    final_writes = []
    for node in ast.walk(function):
        if not isinstance(node, ast.With):
            continue
        for item in node.items:
            context = item.context_expr
            if not isinstance(context, ast.Call) or not isinstance(context.func, ast.Name):
                continue
            if context.func.id == "open" and context.args:
                if isinstance(context.args[0], ast.Name) and context.args[0].id == "radar_output":
                    final_writes.append(node.lineno)
    assert final_writes
    assert call_lines["_trading_radar_post_render_metal_snapshot_repair"] < max(final_writes)
