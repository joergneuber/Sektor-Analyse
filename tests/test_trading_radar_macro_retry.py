"""Regression tests for the targeted canonical MAKROPHASE retry."""

import Trading_Radar_Alleinauswertung as production
from trading_radar_neuauswertung import validate_macro_phase_block

REQUIRED = (
    "1. Trading-Radar", "2. Thesen-Update", "3. Ereignisradar",
    "4. Assetklassenvergleich", "5. Technische Kandidaten",
    "6. Portfolio & Risiko", "7. MSCI-Vergleich", "8. Daten-/Prüfanhang",
)

ORIGINAL = """### 1. Trading-Radar
Marktregime: Datenlage gemischt.
### 2. Thesen-Update
Keine neue oder aktualisierte These; Thesenregister geprüft, keine Änderung.
### 3. Ereignisradar
Keine relevanten Ereignisse.
### 4. Assetklassenvergleich
Rotation uneinheitlich.
### 5. Technische Kandidaten
Keine belastbaren technischen Kandidaten.
### 6. Portfolio & Risiko
Risiko geprüft.
### 7. MSCI-Vergleich
Benchmark geprüft.
### 8. Daten-/Prüfanhang
Daten geprüft."""

VALID_MACRO_RETRY = """### MAKROPHASE
Status: GEMISCHT
Phase:
Sonderzustand: KEINER
Übergang nach:
Kurzbegründung: Die verfügbaren Indikatoren zeigen kein einheitliches Phasenbild.
Stützende Evidenz: Die gelieferten Wachstums- und Preisdaten weisen unterschiedliche Richtungen auf.
Gegenbelege: Einzelne Frühindikatoren sprechen für eine Stabilisierung.
Datenlücken und Revisionen: Mehrere Zeitreihen sind verzögert oder revisionsanfällig.
Makro-Gate: GESPERRT"""


def test_missing_macro_block_is_repaired_and_other_report_sections_are_preserved():
    sections = production._gemini_radar_abschnitte(ORIGINAL, REQUIRED)
    assert any("kanonischer Block fehlt" in error
               for error in validate_macro_phase_block(sections[REQUIRED[0]]))

    repaired, errors = production._gemini_radar_macro_block_repair(
        ORIGINAL, VALID_MACRO_RETRY, REQUIRED
    )

    assert errors == []
    assert "### MAKROPHASE" in repaired
    assert "Marktregime: Datenlage gemischt." in repaired
    assert "Keine neue oder aktualisierte These" in repaired
    assert "Rotation uneinheitlich." in repaired
    repaired_sections = production._gemini_radar_abschnitte(repaired, REQUIRED)
    assert validate_macro_phase_block(repaired_sections[REQUIRED[0]]) == []


def test_invalid_macro_retry_is_rejected_without_changing_original_report():
    invalid_retry = """### MAKROPHASE
Status: EINDEUTIG
Phase: Aufschwung
Sonderzustand: KEINER
Übergang nach:
Kurzbegründung: Wachstum robust.
Stützende Evidenz: Mehrere Datenreihen.
Gegenbelege: Einzelne schwache Daten.
Datenlücken und Revisionen: Revisionsrisiken bestehen."""

    unchanged, errors = production._gemini_radar_macro_block_repair(
        ORIGINAL, invalid_retry, REQUIRED
    )

    assert unchanged == ORIGINAL
    assert errors
    assert any("Makro-Gate" in error for error in errors)


def test_duplicate_macro_retry_headings_are_rejected():
    ambiguous = VALID_MACRO_RETRY + "\n\n### MAKROPHASE\nDuplikat."
    unchanged, errors = production._gemini_radar_macro_block_repair(
        ORIGINAL, ambiguous, REQUIRED
    )
    assert unchanged == ORIGINAL
    assert any("keinen eindeutigen Einzelblock" in error for error in errors)


def test_production_retry_merge_runs_end_to_end_and_preserves_every_legacy_section():
    repaired, missing, macro_errors = production._gemini_radar_completeness_retry_merge(
        ORIGINAL,
        VALID_MACRO_RETRY,
        REQUIRED,
        [],
        ["MAKROPHASE: kanonischer Block fehlt"],
    )

    assert missing == []
    assert macro_errors == []
    sections = production._gemini_radar_abschnitte(repaired, REQUIRED)
    assert tuple(sections) == REQUIRED
    assert "Marktregime: Datenlage gemischt." in sections[REQUIRED[0]]
    assert "### MAKROPHASE" in sections[REQUIRED[0]]
    assert "Keine neue oder aktualisierte These" in sections[REQUIRED[1]]
    assert "Keine relevanten Ereignisse." in sections[REQUIRED[2]]
    assert "Rotation uneinheitlich." in sections[REQUIRED[3]]
    assert "Keine belastbaren technischen Kandidaten." in sections[REQUIRED[4]]
    assert "Risiko geprüft." in sections[REQUIRED[5]]
    assert "Benchmark geprüft." in sections[REQUIRED[6]]
    assert "Daten geprüft." in sections[REQUIRED[7]]
    assert validate_macro_phase_block(sections[REQUIRED[0]]) == []


def test_production_retry_merge_repairs_macro_independently_when_section_is_missing():
    incomplete = ORIGINAL.rsplit("### 8. Daten-/Prüfanhang", 1)[0].rstrip()
    repaired, missing, macro_errors = production._gemini_radar_completeness_retry_merge(
        incomplete,
        VALID_MACRO_RETRY,
        REQUIRED,
        ["8. Daten-/Prüfanhang"],
        ["MAKROPHASE: kanonischer Block fehlt"],
    )

    assert repaired is not None
    assert missing == ["8. Daten-/Prüfanhang"]
    assert macro_errors == []
    sections = production._gemini_radar_abschnitte(repaired, REQUIRED)
    assert validate_macro_phase_block(sections[REQUIRED[0]]) == []
    assert "Benchmark geprüft." in sections[REQUIRED[6]]


def test_partial_retry_keeps_successful_section_and_macro_when_thesis_section_is_missing():
    incomplete = ORIGINAL.replace(
        "### 2. Thesen-Update\nKeine neue oder aktualisierte These; "
        "Thesenregister geprüft, keine Änderung.\n",
        "",
    ).rsplit("### 8. Daten-/Prüfanhang", 1)[0].rstrip()
    retry = (
        "### 8. Daten-/Prüfanhang\nDatenstand und Lücken geprüft.\n\n"
        + VALID_MACRO_RETRY
    )
    repaired, missing, macro_errors = production._gemini_radar_completeness_retry_merge(
        incomplete,
        retry,
        REQUIRED,
        ["2. Thesen-Update", "8. Daten-/Prüfanhang"],
        ["MAKROPHASE: kanonischer Block fehlt"],
    )

    assert repaired is not None
    assert missing == ["2. Thesen-Update"]
    assert macro_errors == []
    sections = production._gemini_radar_abschnitte(repaired, REQUIRED)
    assert "Datenstand und Lücken geprüft." in sections[REQUIRED[7]]
    assert validate_macro_phase_block(sections[REQUIRED[0]]) == []


def test_public_five_part_report_sections_remain_distinct_after_retry_contract():
    public_report = """1. Gesamtmarkt und Marktregime
Executive-Sentinel.
### MAKROPHASE
Status: GEMISCHT
Phase:
Sonderzustand: KEINER
Übergang nach:
Kurzbegründung: Test.
Stützende Evidenz: Test.
Gegenbelege: Test.
Datenlücken und Revisionen: Test.
Makro-Gate: GESPERRT

2. Relative Stärke und Kapitalrotation
RS-Sentinel.

3. Thesen, Szenarien und Vorschau
Thesen-Sentinel.

4. Technische Kandidaten und Trading
Kandidaten-Sentinel.

5. Portfolio-Auswirkung
Portfolio-Sentinel.
"""
    sections = production._trading_radar_report_sections(public_report)

    assert set(sections) == {1, 2, 3, 4, 5, 6}
    assert sections[3] == ""
    assert "Executive-Sentinel." in sections[1]
    assert "Thesen-Sentinel." in sections[2]
    assert "RS-Sentinel." in sections[4]
    assert "Kandidaten-Sentinel." in sections[5]
    assert "Portfolio-Sentinel." in sections[6]



def test_identical_duplicate_macro_fields_are_collapsed_before_validation():
    duplicate_retry = VALID_MACRO_RETRY.replace(
        "Status: GEMISCHT",
        "Status: GEMISCHT\nStatus: GEMISCHT",
    ).replace(
        "Gegenbelege: Einzelne Frühindikatoren sprechen für eine Stabilisierung.",
        "Gegenbelege: Einzelne Frühindikatoren sprechen für eine Stabilisierung.\n"
        "Gegenbelege: Einzelne Frühindikatoren sprechen für eine Stabilisierung.",
    )
    repaired, errors = production._gemini_radar_macro_block_repair(
        ORIGINAL, duplicate_retry, REQUIRED
    )
    assert errors == []
    section = production._gemini_radar_abschnitte(repaired, REQUIRED)[REQUIRED[0]]
    macro = production._gemini_radar_macro_block_extract(section)
    assert len(__import__("re").findall(r"(?im)^Status:", macro)) == 1
    assert len(__import__("re").findall(r"(?im)^Gegenbelege:", macro)) == 1
    assert validate_macro_phase_block(section) == []


def test_conflicting_duplicate_macro_fields_are_rejected_without_selection():
    conflicting_retry = VALID_MACRO_RETRY.replace(
        "Status: GEMISCHT",
        "Status: GEMISCHT\nStatus: EINDEUTIG",
    )
    unchanged, errors = production._gemini_radar_macro_block_repair(
        ORIGINAL, conflicting_retry, REQUIRED
    )
    assert unchanged == ORIGINAL
    assert any("widersprüchliche Werte" in error for error in errors)


def test_targeted_retry_prompts_use_component_specific_bounded_sources(tmp_path):
    briefing = tmp_path / "Briefing(2026-12-26).txt"
    macro = tmp_path / "Makro_Briefing(2026-12-26).txt"
    trade_story = tmp_path / "Trade_Story_Universum(2026-12-26).json"
    unrelated = tmp_path / "unrelated_large_source.txt"
    market_package = tmp_path / "Trading_Radar_Market_First_Gemini_Evidenz.txt"
    briefing.write_text("MARKET_FACT_SENTINEL", encoding="utf-8")
    macro.write_text("MACRO_FACT_SENTINEL", encoding="utf-8")
    trade_story.write_text("THESIS_FACT_SENTINEL", encoding="utf-8")
    unrelated.write_text("UNRELATED_SENTINEL", encoding="utf-8")
    market_package.write_text("FROZEN_MARKET_EVIDENCE_SENTINEL", encoding="utf-8")
    inputs = {
        "Briefing(2026-12-26).txt": str(briefing),
        "Makro_Briefing(2026-12-26).txt": str(macro),
        "Trade_Story_Universum(2026-12-26).json": str(trade_story),
        "Unrelated": str(unrelated),
        "Trading-Radar Market-First Datenpaket": str(market_package),
    }

    thesis_prompt = production._gemini_radar_targeted_retry_prompt(
        "2. Thesen-Update", ORIGINAL, inputs, REQUIRED
    )
    assert "ausschließlich den fehlenden vollständigen Abschnitt" in thesis_prompt
    assert "MARKET_FACT_SENTINEL" in thesis_prompt
    assert "THESIS_FACT_SENTINEL" in thesis_prompt
    assert "FROZEN_MARKET_EVIDENCE_SENTINEL" in thesis_prompt
    assert "MARKET-FIRST-RETRY-VERTRAG" in thesis_prompt
    assert "UNRELATED_SENTINEL" not in thesis_prompt
    assert len(thesis_prompt) < 60000

    macro_prompt = production._gemini_radar_targeted_macro_retry_prompt(
        ORIGINAL, inputs, REQUIRED
    )
    assert "ausschließlich einen vollständigen, eigenständigen Block" in macro_prompt
    assert "MACRO_FACT_SENTINEL" in macro_prompt
    assert "FROZEN_MARKET_EVIDENCE_SENTINEL" in macro_prompt
    assert "MARKET-FIRST-RETRY-VERTRAG" in macro_prompt
    assert "FÜNF-PHASEN-REPORTVERTRAG" in macro_prompt
    assert len(macro_prompt) < 30000
