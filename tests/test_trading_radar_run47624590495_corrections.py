"""Focused regression tests for the five Run 47624590495 report corrections."""
from __future__ import annotations

import json
from pathlib import Path

import Trading_Radar_Alleinauswertung as production
from trading_radar_neuauswertung import (
    audit_market_first_content,
    extract_thesis_json,
    normalize_market_first_report_structure,
    validate_thesis_ids_match_report,
)
from trading_radar_report_gate import _treasury_observation_has_complete_provenance


THESIS_ID = "makro_zins_infrastruktur_2026"
THESIS_JSON = {
    "data_cutoff": "2026-12-06T08:27:03+00:00",
    "theses": [{
        "thesis_id": THESIS_ID,
        "version": 19,
        "updated_at": "2026-12-06T08:27:03+00:00",
        "data_cutoff": "2026-12-06T08:27:03+00:00",
        "thesis": "Robuste Energiepreise und Industriemetalle stützen Infrastruktur.",
        "horizon": "Mittel- bis langfristig",
        "alternative": "Deflationäre Tendenzen oder abrupte Rohstoffnachfrageschwäche.",
        "evidence": ["ISM Manufacturing PMI bei 55.4"],
        "counter_evidence": ["Energie-ETF (XLE) 3M-Relative-Stärke bei -1.21 %"],
        "confidence": "mittel",
        "confirm_triggers": ["ISM Manufacturing PMI verbleibt über 50.0"],
        "invalidate_triggers": ["ISM Manufacturing PMI unter 50.0"],
        "event_dependencies": ["FOMC_DECISION"],
        "asset_classes": ["Energie/Rohstoffe", "Aktien/ETFs"],
        "candidates": ["Nucor Corporation (NUE)"],
        "status": "BESTÄTIGT",
        "replaced_by": None,
    }],
}


def _thesis_report(*, duplicate_alternative: str | None = None) -> str:
    duplicate = ""
    if duplicate_alternative is not None:
        duplicate = (
            f"\nThesen-ID: {THESIS_ID}\n"
            f"Alternative: {duplicate_alternative}\n"
            "Status: BESTÄTIGT\n"
        )
    return (
        "1. Trading-Radar\n"
        "Indizes/Marktbreite: S&P 500 +1.0%; Nasdaq +0.5%; Marktbreite 8/11.\n"
        "Dollar/Liquidität/Volatilität: Dollar-Proxy DXY 104.90; VIX 21.67.\n"
        "Basisszenario: Seitwärts. Eintrittsbedingung: Marktbreite mindestens 7/11. "
        "Bestätigungstrigger: Marktbreite bleibt mindestens 7/11. Status: ERFÜLLT. "
        "Invalidierungstrigger: Marktbreite unter 7/11. Zeithorizont: 4 Wochen. "
        "Indikatoren: Marktbreite 8/11. Konsequenz: keine automatische Freigabe.\n"
        "Positives Alternativszenario: Aufwärts. Eintrittsbedingung: Marktbreite mindestens 8/11. "
        "Bestätigungstrigger: Marktbreite bleibt mindestens 8/11. Status: ERFÜLLT. "
        "Invalidierungstrigger: Marktbreite unter 8/11. Zeithorizont: 4 Wochen. "
        "Indikatoren: Marktbreite 8/11. Konsequenz: beobachten.\n"
        "Negatives Alternativszenario: Abwärts. Eintrittsbedingung: Marktbreite unter 5/11. "
        "Bestätigungstrigger: Marktbreite fällt unter 5/11. Status: NICHT ERFÜLLT. "
        "Invalidierungstrigger: Marktbreite über 5/11. Zeithorizont: 4 Wochen. "
        "Indikatoren: Marktbreite 8/11. Konsequenz: beobachten.\n"
        "4. Assetklassenvergleich\nRelative-Stärke-Matrix: Aktien, Regionen, Sektoren und Anlageklassen; Gewinner und Verlierer.\n"
        "2. Thesen-Update\n"
        f"- Thesis ID: {THESIS_ID} (Version 19) | Status: BESTÄTIGT\n"
        "Gegenbelege: Energie-ETF (XLE) 3M-Relative-Stärke bei -1.21 %.\n"
        "Alternative: Deflationäre Tendenzen oder abrupte Rohstoffnachfrageschwäche.\n"
        "Bestätigungstrigger: ISM Manufacturing PMI verbleibt über 50.0.\n"
        "Invalidierungstrigger: ISM Manufacturing PMI unter 50.0.\n"
        + duplicate
        + "```json\n" + json.dumps(THESIS_JSON, ensure_ascii=False) + "\n```\n"
        "THESENREGISTER-VERGLEICH: NOT_UPDATED\n"
        "THESIS_ID: NICHT NACHWEISBAR\n"
        "REGISTER-VERSION: NICHT NACHWEISBAR\n"
        "3. Ereignisradar\nKeine relevanten Ereignisse.\n"
        "5. Technische Kandidaten\n"
        "JETZT TECHNISCH PRÜFEN: Keine Kandidaten\n"
        "AUF TRIGGER WARTEN: Keine Kandidaten\n"
        "EREIGNIS ABWARTEN: Keine Kandidaten\n"
        "NICHT HANDELBAR: Keine Kandidaten\n"
        "Kandidatenquellen: geprüft.\n"
        "BESTÄTIGTE SETUPS: Keine bestätigten Setups; kein vollständig bestätigtes Setup.\n"
        "WATCHLIST: Keine Einträge; kein belastbarer Trigger.\n"
        "VERWORFENE KANDIDATEN: Keine; keine formal geprüften Kandidaten.\n"
        "6. Portfolio & Risiko\nPositionen werden getrennt geführt.\n"
        "7. MSCI-Vergleich\nBenchmark-Performance: NICHT VERFÜGBAR.\n"
        "8. Daten-/Prüfanhang\nDatenstände und Quellen sind dokumentiert.\n"
    )


def test_exact_duplicate_thesis_identity_echo_is_collapsed_without_touching_json_or_evidence():
    report = _thesis_report(duplicate_alternative="Deflationäre Tendenzen oder abrupte Rohstoffnachfrageschwäche.")
    normalized = normalize_market_first_report_structure(report)
    assert normalized.count(f"Thesen-ID: {THESIS_ID}") == 0
    assert normalized.count(f"Thesis ID: {THESIS_ID}") == 1
    assert "```json" in normalized
    assert json.dumps(THESIS_JSON, ensure_ascii=False) in normalized
    assert "THESENREGISTER-VERGLEICH: NOT_UPDATED" in normalized
    payload = extract_thesis_json(normalized)
    assert validate_thesis_ids_match_report(normalized, payload) == []
    thesis_findings = [
        item for item in audit_market_first_content(normalized)
        if "These" in item or "Gegenbelege" in item or "Bestätigungstrigger" in item
        or "Invalidierungstrigger" in item
    ]
    assert thesis_findings == []


def test_conflicting_duplicate_thesis_echo_is_not_silently_removed():
    report = _thesis_report(duplicate_alternative="Eine abweichende Alternative, die nicht übereinstimmt.")
    normalized = normalize_market_first_report_structure(report)
    assert normalized.count(THESIS_ID) >= 2
    payload = extract_thesis_json(normalized)
    findings = validate_thesis_ids_match_report(normalized, payload)
    assert any("doppelte These-IDs" in item for item in findings)


def test_duplicate_identity_is_not_collapsed_using_fields_from_an_unrelated_thesis():
    from trading_radar_neuauswertung import _collapse_exact_thesis_identity_echoes

    report = (
        "2. Thesen-Update\n"
        "Thesis ID: THESIS_A\n"
        "Alternative: Alternative A\n"
        "Status: BESTÄTIGT\n"
        "Version: 1\n"
        "Konfidenz: mittel\n"
        "Thesis ID: THESIS_B\n"
        "Alternative: Alternative B\n"
        "Status: BESTÄTIGT\n"
        "Version: 1\n"
        "Konfidenz: mittel\n"
        "Thesis ID: THESIS_A\n"
        "Alternative: Alternative B\n"
        "Status: BESTÄTIGT\n"
        "Version: 1\n"
        "Konfidenz: mittel\n"
        "3. Ereignisradar\n"
    )
    normalized = _collapse_exact_thesis_identity_echoes(report)
    assert normalized.count("Thesis ID: THESIS_A") == 2
    assert "Alternative: Alternative B" in normalized


def test_ambiguous_prior_record_with_conflicting_fields_is_not_used_to_collapse_duplicate_id():
    from trading_radar_neuauswertung import _collapse_exact_thesis_identity_echoes

    report = (
        "2. Thesen-Update\n"
        "Thesis ID: THESIS_A\n"
        "Alternative: Alternative A\n"
        "Alternative: Alternative B\n"
        "Status: BESTÄTIGT\n"
        "Version: 1\n"
        "Konfidenz: mittel\n"
        "Thesis ID: THESIS_A\n"
        "Alternative: Alternative B\n"
        "Status: BESTÄTIGT\n"
        "Version: 1\n"
        "Konfidenz: mittel\n"
        "3. Ereignisradar\n"
    )
    normalized = _collapse_exact_thesis_identity_echoes(report)
    assert normalized.count("Thesis ID: THESIS_A") == 2


def test_duplicate_identity_echo_is_collapsed_against_its_own_previous_record():
    from trading_radar_neuauswertung import _collapse_exact_thesis_identity_echoes

    report = (
        "2. Thesen-Update\n"
        "Thesis ID: THESIS_A\n"
        "Alternative: Alternative A\n"
        "Status: BESTÄTIGT\n"
        "Version: 1\n"
        "Konfidenz: mittel\n"
        "Thesis ID: THESIS_B\n"
        "Alternative: Alternative B\n"
        "Status: BESTÄTIGT\n"
        "Version: 1\n"
        "Konfidenz: mittel\n"
        "Thesis ID: THESIS_A\n"
        "Alternative: Alternative A\n"
        "Status: BESTÄTIGT\n"
        "Version: 1\n"
        "Konfidenz: mittel\n"
        "3. Ereignisradar\n"
    )
    normalized = _collapse_exact_thesis_identity_echoes(report)
    assert normalized.count("Thesis ID: THESIS_A") == 1
    assert normalized.count("Thesis ID: THESIS_B") == 1


def test_market_first_ignores_register_diagnostic_identity_lines():
    report = _thesis_report()
    normalized = normalize_market_first_report_structure(report)
    findings = audit_market_first_content(normalized)
    assert not any("Thesen-Update" in item and "Pflichtfeld" in item for item in findings)
    assert not any("These 2" in item for item in findings)


def test_dxy_exchange_symbol_is_preserved_as_one_named_market_instrument():
    report = (
        "1. Trading-Radar\n"
        "Dollar/Liquidität/Volatilität: Dollar-Proxy DXY (DX-Y.NYB) bei 104.90; VIX bei 21.67.\n"
    )
    normalized = production._trading_radar_name_ticker_normalisieren(report, {})
    assert "Dollar-Proxy DXY (DX-Y.NYB)" in normalized
    assert "Name nicht aufgelöst (DX)" not in normalized
    assert "Name nicht aufgelöst (Y.NYB)" not in normalized
    assert production._TRADING_RADAR_NAME_TICKER_FINDINGS == []


def test_unverified_tight_stop_claim_is_replaced_with_neutral_position_reference():
    source = (
        "DroneShield Limited (DRH.F) (-61.57%) und American Lithium Corp. (5LA1.F) "
        "(-66.04%) verzeichnen deutliche Buchverluste und unter ihren engen Stopps geführt werden."
    )
    normalized = production._trading_radar_unbelegte_stopnaehe_neutralisieren(source)
    assert "unter ihren engen Stopps" not in normalized
    assert "Stop- und Managementstände werden separat in der Positionsübersicht ausgewiesen" in normalized
    assert "DroneShield Limited (DRH.F)" in normalized
    assert production._trading_radar_unbelegte_stopnaehe_neutralisieren(normalized) == normalized


def test_treasury_duplicate_observation_date_and_unscoped_diagnostic_do_not_invalidate_dgs10_provenance():
    line = (
        "Zinsen/Renditen: US-10J-Rendite (^TNX): 5.02% "
        "(Quelle: Yahoo Finance (^TNX); Abrufzeit: 2026-12-06T08:53:48+00:00; "
        "Datenstichtag: 2026-12-04; Einheit: %; Verzögerung: Tages-Schlusskurs) "
        "| Quelldatei: Makro_Briefing(2026-12-06).txt; "
        "US 10Y Treasury (US10Y_NOMINAL) bei 5.0800 % "
        "(Quelle: FRED DGS10 (https://api.stlouisfed.org/fred/series/observations); "
        "Abrufzeit: 2026-12-06T08:17:55+00:00; Datenstichtag: 2026-12-03; Einheit: %; "
        "Verzögerung: 3 Kalendertage) (Datenstand 2026-12-03); Realzins 10Y TIPS bei 2.7800 % "
        "(Datenstand 2026-11-30); US 2Y Treasury bei 4.7400 %. | "
        "Treasury-Provenienzprüfung: MEHRERE_WERTE_NICHT_EINDEUTIG_ZUORDENBAR"
    )
    assert _treasury_observation_has_complete_provenance(line) is True
    wrong_date = line.replace("(Datenstand 2026-12-03)", "(Datenstand 2026-12-02)")
    assert _treasury_observation_has_complete_provenance(wrong_date) is False
    marker_inside_source = line.replace("FRED DGS10", "FRED DGS10 MEHRERE_WERTE_NICHT_EINDEUTIG_ZUORDENBAR")
    assert _treasury_observation_has_complete_provenance(marker_inside_source) is False


def test_register_update_produces_deterministic_before_after_hashes_and_id_version(tmp_path):
    from trading_radar_thesen import update_register, synchronize_report_versions

    cutoff = "2026-12-06T08:00:00+00:00"
    payload = {
        "data_cutoff": cutoff,
        "theses": [{
            "thesis_id": "TEST_MACRO_2026",
            "version": 1,
            "updated_at": cutoff,
            "data_cutoff": cutoff,
            "thesis": "Robuste Nachfrage stützt ausgewählte Industrie- und Infrastrukturwerte.",
            "horizon": "Mittel- bis langfristig",
            "alternative": "Eine abrupte Nachfrageschwäche belastet zyklische Werte.",
            "evidence": ["ISM Manufacturing PMI über 50"],
            "counter_evidence": ["Energie-Relative-Stärke ist negativ"],
            "confidence": "mittel",
            "confirm_triggers": ["ISM Manufacturing PMI bleibt über 50"],
            "invalidate_triggers": ["ISM Manufacturing PMI fällt unter 50"],
            "event_dependencies": [],
            "asset_classes": ["Aktien", "Rohstoffe"],
            "candidates": [],
            "status": "NEU",
            "replaced_by": None,
            "metric_snapshot": {"ISM": {"value": 50, "unit": "Indexpunkte",
                "source": "TEST_FIXTURE", "data_cutoff": cutoff}},
        }],
    }

    def report_for(status: str) -> str:
        current = json.loads(json.dumps(payload))
        current["theses"][0]["status"] = status
        return (
            "2. Thesen-Update\n"
            f"Thesis ID: TEST_MACRO_2026 (Version 1) | Status: {status}\n"
            "Gegenbelege: Energie-Relative-Stärke ist negativ.\n"
            "Alternative: Eine abrupte Nachfrageschwäche belastet zyklische Werte.\n"
            "Bestätigungstrigger: ISM Manufacturing PMI bleibt über 50.\n"
            "Invalidierungstrigger: ISM Manufacturing PMI fällt unter 50.\n"
            "```TRADING_RADAR_THESEN_JSON\n"
            + json.dumps(current, ensure_ascii=False)
            + "\n```\n3. Ereignisradar\n"
        )

    register_path = tmp_path / ".trading_radar_thesen.json"
    baseline = update_register(report_for("NEU"), str(register_path), data_cutoff=cutoff)
    assert baseline.get("updated") is True
    current = update_register(report_for("BESTÄTIGT"), str(register_path), data_cutoff=cutoff)
    assert current.get("comparison_status") == "PASS"
    assert current.get("previous_sha256") != current.get("current_sha256")
    assert len(current.get("comparison_sha256", "")) == 64
    assert current["thesis_versions"][0]["thesis_id"] == "TEST_MACRO_2026"
    assert current["thesis_versions"][0]["version"] == 2
    synced = synchronize_report_versions(report_for("BESTÄTIGT"), current)
    assert '"version": 2' in synced
    evidence = production._trading_radar_thesenregister_evidence_lines(current)
    assert "THESENREGISTER-VERGLEICH: PASS" in evidence
    assert any(line.startswith("VORHER-SHA256: ") and len(line.split(": ", 1)[1]) == 64 for line in evidence)
    assert any(line.startswith("NACHHER-SHA256: ") and len(line.split(": ", 1)[1]) == 64 for line in evidence)
    assert "THESIS_ID: TEST_MACRO_2026" in evidence
    assert "REGISTER-VERSION: 2" in evidence


def test_m01_numeric_benchmark_is_not_final_without_explicit_end_date():
    import importlib.util
    from trading_radar_report_gate import validate_report

    fixture_path = Path(__file__).with_name("test_trading_radar_report_gate.py")
    spec = importlib.util.spec_from_file_location("report_fixture_missing_period_end", fixture_path)
    fixture = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fixture)
    report = fixture.report_fixture().replace(
        "Portfolio-Gesamtperformance: NICHT VERFÜGBAR; Ø Positionsperformance: NICHT VERFÜGBAR.\n"
        "Performance-Datenlücken: Berechnungswährung fehlt; keine belegte gemeinsame Währung.",
        "Benchmark-Performance: +5,00%\n"
        "Benchmark-Vergleichsbasis: LIVE-SYSTEM; gleichgewichteter Trade-/Signalvergleich; gleicher Zeitraum je Trade; Start=2026-08-07; Benchmark=EUNL.DE.\n"
        "System-Performance-Live: +8,00%\n"
        "Out-/Underperformance: +3,00 Prozentpunkte\n"
        "Portfolio-Gesamtperformance: NICHT VERFÜGBAR\n"
        "Performance-Datenlücken: Berechnungswährung fehlt; keine belegte gemeinsame Währung.",
    )
    findings = validate_report(report)
    assert any("expliziten Start- und Endstichtag" in item for item in findings)


def test_benchmark_and_portfolio_trade_populations_are_reported_separately():
    report = (
        "7. MSCI-Vergleich\n"
        "Benchmark-Umfang: expected=49; calculated=49; excluded=0; out_of_scope=0.\n"
        "Benchmark-Umfang-Hinweis: Nur vollständig belegte Vergleichstrades.\n"
    )
    performance_block = (
        "Performance-Datenbasis: 66 eindeutige Trades; abgeschlossen=53; offen=13; "
        "zusätzlich nicht aggregierbare offene Quellpositionen=5.\n"
    )
    result = production._trading_radar_benchmark_umfang_mit_portfolio_abgleichen(
        report, performance_block
    )
    assert "49 berechnete Benchmark-Trades" in result
    assert "66 eindeutige Trades (53 abgeschlossen; 13 offen)" in result
    assert "unterschiedliche grundgesamtheiten" in result.casefold()
    assert "vollständig vergleichbare Trades im festgelegten Zeitraum" in result


def test_benchmark_population_note_does_not_hide_inconsistent_counts():
    report = (
        "Benchmark-Umfang: expected=49; calculated=48; excluded=0; out_of_scope=0.\n"
        "Benchmark-Umfang-Hinweis: unverändert.\n"
    )
    performance_block = "Performance-Datenbasis: 66 eindeutige Trades; abgeschlossen=53; offen=13.\n"
    result = production._trading_radar_benchmark_umfang_mit_portfolio_abgleichen(
        report, performance_block
    )
    assert result == report


def test_generated_register_evidence_passes_the_authoritative_m05_gate(tmp_path):
    import importlib.util
    from trading_radar_report_gate import validate_report
    from trading_radar_thesen import update_register

    fixture_path = Path(__file__).with_name("test_trading_radar_report_gate.py")
    spec = importlib.util.spec_from_file_location("report_fixture_m05_generated", fixture_path)
    fixture = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fixture)
    cutoff = "2026-10-30T21:30:00+00:00"

    def thesis_report(status: str) -> str:
        payload = {
            "data_cutoff": cutoff,
            "theses": [{
                "thesis_id": "T-1", "version": 1, "updated_at": cutoff,
                "data_cutoff": cutoff, "thesis": "Robuste Nachfrage stützt ausgewählte Industrie-Werte.",
                "horizon": "Mittel- bis langfristig", "alternative": "Eine Nachfrageschwäche belastet Zykliker.",
                "evidence": ["ISM Manufacturing über 50"], "counter_evidence": ["Zinsen bleiben hoch"],
                "confidence": "mittel", "confirm_triggers": ["ISM bleibt über 50"],
                "invalidate_triggers": ["ISM fällt unter 50"], "event_dependencies": [],
                "asset_classes": ["Aktien"], "candidates": [], "status": status,
                "replaced_by": None,
                "metric_snapshot": {"ISM": {"value": 50, "unit": "Indexpunkte",
                    "source": "TEST_FIXTURE", "data_cutoff": cutoff}},
            }],
        }
        return (
            "2. Thesen-Update\nThesis ID: T-1 (Version 1) | Status: " + status + "\n"
            "Gegenbelege: Zinsen bleiben hoch.\nAlternative: Eine Nachfrageschwäche belastet Zykliker.\n"
            "Bestätigungstrigger: ISM bleibt über 50.\nInvalidierungstrigger: ISM fällt unter 50.\n"
            "```TRADING_RADAR_THESEN_JSON\n" + json.dumps(payload) + "\n```\n3. Ereignisradar\n"
        )

    path = tmp_path / ".trading_radar_thesen.json"
    update_register(thesis_report("NEU"), str(path), data_cutoff=cutoff)
    result = update_register(thesis_report("BESTÄTIGT"), str(path), data_cutoff=cutoff)
    report = fixture.report_fixture()
    evidence = production._trading_radar_thesenregister_evidence_lines(result)
    report = production._trading_radar_thesenregister_nachweis_text(report, evidence)
    findings = validate_report(report)
    assert result["comparison_status"] == "PASS"
    assert not any("M-05:" in item for item in findings), findings


def test_live_benchmark_period_is_required_even_when_portfolio_aggregate_is_numeric():
    import importlib.util
    from trading_radar_report_gate import validate_report

    fixture_path = Path(__file__).with_name("test_trading_radar_report_gate.py")
    spec = importlib.util.spec_from_file_location("report_fixture_numeric_portfolio_period", fixture_path)
    fixture = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fixture)
    report = fixture.report_fixture().replace(
        "Portfolio-Gesamtperformance: NICHT VERFÜGBAR; Ø Positionsperformance: NICHT VERFÜGBAR.\n"
        "Performance-Datenlücken: Berechnungswährung fehlt; keine belegte gemeinsame Währung.",
        "Portfolio-Gesamtperformance: +0,00 %\n"
        "Benchmark-Performance: +5,00 %\n"
        "Benchmark-Vergleichsbasis: LIVE-SYSTEM; gleichgewichteter Trade-/Signalvergleich; gleicher Zeitraum je Trade; Start=2026-08-07; Benchmark=EUNL.DE.\n"
        "System-Performance-Live: +8,00 %\n"
        "Out-/Underperformance: +3,00 Prozentpunkte\n"
        "Performance-Datenlücken: keine.",
    )
    findings = validate_report(report)
    assert any("expliziten Start- und Endstichtag" in item for item in findings)
