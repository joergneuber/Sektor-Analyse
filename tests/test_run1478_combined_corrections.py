"""End-to-end regressions for the consolidated RUN1478 correction set."""
from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

import Trading_Radar_Alleinauswertung as producer
from trading_radar_neuauswertung import (
    audit_market_first_content,
    ensure_structured_thesis_block,
    validate_radar_report_strict,
)
from trading_radar_report_gate import (
    _section_body, _validate_five_part_live_market_delta_consistency, _validate_m05_m10,
)
from trading_radar_quality_repairs import synchronize_authoritative_tips_claims
from trading_radar_thesen import update_register

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "run1478"


def test_public_five_part_thesis_section_is_visible_to_legacy_m05_m07_validators():
    report = """1. Gesamtmarkt und Marktregime
Executive.
2. Relative Stärke und Kapitalrotation
Rotation.
3. Thesen, Szenarien und Vorschau
THESIS_ID: run1478-test
REGISTER-VERSION: 1
THESIS_ACTIVE: YES
THESIS_STATUS: BESTÄTIGT
4. Technische Kandidaten und Trading
Trading.
5. Portfolio-Auswirkung
Portfolio.
"""
    thesis = _section_body(report, 2, "Thesen-Update")
    assert "THESIS_ID: run1478-test" in thesis
    assert "REGISTER-VERSION: 1" in thesis
    assert "THESIS_STATUS: BESTÄTIGT" in thesis


def test_run1478_actual_report_promotes_exact_register_json_and_emits_m05_receipts(tmp_path):
    report = (FIXTURES / "Trading_Radar_2026-12-27_NICHT_FINAL.txt").read_text(encoding="utf-8")
    register_path = tmp_path / ".trading_radar_thesen.json"
    shutil.copy2(FIXTURES / "trading_radar_thesen_fixture.json", register_path)

    promoted, changed = ensure_structured_thesis_block(report, register_path=register_path)
    assert changed is True
    assert promoted.count("```TRADING_RADAR_THESEN_JSON") == 1
    assert validate_radar_report_strict(promoted) == []

    result = update_register(
        promoted,
        register_path,
        data_cutoff="2026-12-24T00:00:00+00:00",
    )
    assert result["comparison_status"] == "PASS"
    assert result["count"] == 37
    assert result["unchanged_theses"] == ["makro_zins_infrastruktur_2026"]
    assert result["previous_sha256"] == hashlib.sha256(
        (FIXTURES / "trading_radar_thesen_fixture.json").read_bytes()
    ).hexdigest()
    assert result["current_sha256"] != result["previous_sha256"]
    assert result["comparison_sha256"]

    evidence = producer._trading_radar_thesenregister_evidence_lines(result)
    final_text = producer._trading_radar_thesenregister_nachweis_text(promoted, evidence)
    assert "THESENREGISTER-VERGLEICH: PASS" in final_text
    assert f"VORHER-SHA256: {result['previous_sha256']}" in final_text
    assert f"NACHHER-SHA256: {result['current_sha256']}" in final_text
    assert validate_radar_report_strict(final_text) == []

    errors: list[str] = []
    _validate_m05_m10(final_text, errors)
    assert not any(item.startswith("M-05:") for item in errors), errors
    assert not any(
        item.startswith("M-07:")
        and "Thesen-Identität" in item
        for item in errors
    ), errors


def test_run1478_actual_report_market_first_aliases_are_present_after_json_promotion(tmp_path):
    report = (FIXTURES / "Trading_Radar_2026-12-27_NICHT_FINAL.txt").read_text(encoding="utf-8")
    register_path = tmp_path / ".trading_radar_thesen.json"
    shutil.copy2(FIXTURES / "trading_radar_thesen_fixture.json", register_path)
    promoted, changed = ensure_structured_thesis_block(report, register_path=register_path)
    assert changed is True
    findings = audit_market_first_content(promoted)
    assert not any("Pflichtfeld 'Gegenbelege'" in item for item in findings), findings
    assert not any("Pflichtfeld 'Bestätigungstrigger'" in item for item in findings), findings
    assert not any("Pflichtfeld 'Invalidierungstrigger'" in item for item in findings), findings


def test_macro_retry_without_numeric_tips_claim_does_not_require_fred_source_context():
    required = (
        "1. Trading-Radar", "2. Thesen-Update", "3. Ereignisradar",
        "4. Assetklassenvergleich", "5. Technische Kandidaten",
        "6. Portfolio & Risiko", "7. MSCI-Vergleich", "8. Daten-/Prüfanhang",
    )
    original = "\n\n".join(f"{heading}\nOriginal {index}" for index, heading in enumerate(required, 1))
    macro = """### MAKROPHASE
Status: GEMISCHT
Phase:
Sonderzustand: KEINER
Übergang nach:
Kurzbegründung: Die verfügbaren Indikatoren zeigen kein einheitliches Phasenbild.
Stützende Evidenz: Die gelieferten Wachstums- und Preisdaten weisen unterschiedliche Richtungen auf.
Gegenbelege: Einzelne Frühindikatoren sprechen für eine Stabilisierung.
Datenlücken und Revisionen: Mehrere Zeitreihen sind verzögert oder revisionsanfällig.
Makro-Gate: GESPERRT"""
    repaired, errors = producer._gemini_radar_macro_block_repair(
        original, macro, required, source_context=""
    )
    assert errors == []
    assert "### MAKROPHASE" in repaired


def test_macro_retry_with_numeric_tips_claim_still_fails_closed_without_exact_dfii10_source():
    required = (
        "1. Trading-Radar", "2. Thesen-Update", "3. Ereignisradar",
        "4. Assetklassenvergleich", "5. Technische Kandidaten",
        "6. Portfolio & Risiko", "7. MSCI-Vergleich", "8. Daten-/Prüfanhang",
    )
    original = "\n\n".join(f"{heading}\nOriginal {index}" for index, heading in enumerate(required, 1))
    macro = """### MAKROPHASE
Status: GEMISCHT
Phase:
Sonderzustand: KEINER
Übergang nach:
Kurzbegründung: Gemischte Datenlage.
Stützende Evidenz: Realzins 10Y TIPS bei 2.86 %.
Gegenbelege: Andere Indikatoren widersprechen.
Datenlücken und Revisionen: Reales BIP nicht verfügbar.
Makro-Gate: GESPERRT"""
    unchanged, errors = producer._gemini_radar_macro_block_repair(
        original, macro, required, source_context=""
    )
    assert unchanged == original
    assert errors
    assert "DFII10" in errors[0]


def test_run1478_actual_sp500_conflict_matrix_row_matches_live_snapshot():
    report = (FIXTURES / "Trading_Radar_2026-12-27_NICHT_FINAL.txt").read_text(encoding="utf-8")
    assert _validate_five_part_live_market_delta_consistency(report) == []


def test_run1478_actual_tips_claims_normalize_to_single_fred_dfii10_provenance():
    report = (FIXTURES / "Trading_Radar_2026-12-27_NICHT_FINAL.txt").read_text(encoding="utf-8")
    macro = (FIXTURES / "Makro_Briefing_2026-12-27.txt").read_text(encoding="utf-8")
    repaired, findings = synchronize_authoritative_tips_claims(report, macro)
    assert findings == []
    assert "Trading-Radar Market-First Datenpaket" not in repaired
    assert "Yahoo Finance, FRED (DFII10)" not in repaired
    assert "Quelle: FRED DFII10, Datenstand: 2026-12-22" in repaired
    assert "Yahoo Finance (DX-Y.NYB), Datenstichtag: 2026-12-24" in repaired
