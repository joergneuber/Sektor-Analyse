"""Phase-9 acceptance tests for exclusive Five-Phase reports and legacy isolation."""
from __future__ import annotations

import ast
import re
from pathlib import Path

from trading_radar_neuauswertung import (
    audit_market_first_content,
    ensure_structured_thesis_block,
    normalize_market_first_report_structure,
    validate_macro_phase_block,
)

ROOT = Path(__file__).resolve().parents[1]


def _macro_block() -> str:
    return """### MAKROPHASE
Status: GEMISCHT
Phase:
Sonderzustand: KEINER
Übergang nach:
Kurzbegründung: Wachstum und Inflation liefern widersprüchliche Hinweise.
Stützende Evidenz: Quelle A mit Messwert B und Datenstichtag C.
Gegenbelege: Quelle D widerspricht der Richtung von Quelle A.
Datenlücken und Revisionen: Eine Zeitreihe ist vorläufig und wird überwacht.
Makro-Gate: GESPERRT
"""


def _current_report_with_legacy_artifacts() -> str:
    return (
        "### 1. Trading-Radar\n"
        "Hauptaussage: Das frühere Basisszenario bleibt als historische Vergleichsreferenz dokumentiert.\n"
        "Indizes/Marktbreite: S&P 500 +0,8%; Marktbreite 8/11.\n"
        "Zinsen/Renditen: US 10Y Treasury bei 4,2%.\n"
        "Dollar/Liquidität/Volatilität: VIX 18,2; DXY 101,4.\n"
        "Marktregime: Selektive Rotation mit widersprüchlichen Signalen.\n"
        "Basisszenario: Aktiver alter Ausblick mit Eintrittsbedingung A.\n\n"
        "Eintrittsbedingung: Marktbreite mindestens 7/11.\n\n"
        "Bestätigungstrigger: Marktbreite bleibt über 7/11.\n\n"
        "Invalidierungstrigger: Marktbreite fällt unter 5/11.\n\n"
        "Ein historischer Hinweis auf das frühere Basisszenario bleibt erhalten.\n"
        "Fortsetzung des alten Basisszenario-Blocks.\n"
        "Positives Alternativszenario: Aktiver positiver Ausblick.\n"
        "Negatives Alternativszenario: Aktiver negativer Ausblick.\n"
        + _macro_block()
        + "Szenarien-Definition:\n"
        "Eintrittsbedingung: Marktbreite >= 7/11.\n"
        "Aktuelle Indikatoren: Marktbreite 8/11.\n"
        "Status: NICHT ERFÜLLT.\n"
        "Eine unbeschriftete Eintrittsbedingung gehört weiterhin zum alten Definitionsblock.\n\n"
        "### 2. Thesen-Update\n"
        "Thesen-ID: T-PHASE9-1\n"
        "Gegenbelege: Die jüngste Renditebewegung widerspricht der These teilweise.\n"
        "Alternative: Seitwärtsbewegung bei stabiler Inflation.\n"
        "Bestätigungstrigger: Marktbreite verbessert sich nachhaltig.\n"
        "Invalidierungstrigger: Reale Renditen steigen deutlich weiter.\n"
        "THESENREGISTER-VERGLEICH: PASS\n"
        "### 3. Ereignisradar\nKeine relevanten Ereignisse.\n"
        "### 4. Assetklassenvergleich\nSPY-relative Sektorstärke: AdjClose_Sektor / AdjClose_SPY; 21/63 gemeinsame Sitzungen.\n"
        "Marktbreite: 8/11; identische Kohorte für 5-/10-Sitzungsvergleiche.\n"
        "### 5. Technische Kandidaten\nTicker: AAA | Status: AUF TRIGGER WARTEN.\n"
        "### 6. Portfolio & Risiko\nPortfolio-Bestand unverändert; Risikoprüfung dokumentiert.\n"
        "### 7. MSCI-Vergleich\nBenchmarkvergleich dokumentiert.\n"
        "### 8. Daten-/Prüfanhang\nENTFALLEN AUS DER DELTA-LISTE:\n- Historischer Delta-Eintrag bleibt erhalten.\n"
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->\n"
        "- Marktbreite Sektor-ETFs: SMA50 8/11 von 11 ETFs.\n"
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->\n"
    )


def test_current_five_phase_report_removes_all_structured_legacy_blocks_and_preserves_narrative():
    report = _current_report_with_legacy_artifacts()
    normalized = normalize_market_first_report_structure(report)
    executive = normalized.split("### 2. Thesen-Update", 1)[0]

    for label in (
        "Basisszenario:",
        "Positives Alternativszenario:",
        "Negatives Alternativszenario:",
        "Szenarien-Definition:",
        "Eintrittsbedingung:",
        "Bestätigungstrigger: Marktbreite bleibt über 7/11.",
        "Invalidierungstrigger: Marktbreite fällt unter 5/11.",
        "Aktuelle Indikatoren:",
        "Eine unbeschriftete Eintrittsbedingung gehört weiterhin zum alten Definitionsblock.",
    ):
        assert label not in executive

    assert "frühere Basisszenario bleibt als historische Vergleichsreferenz" in executive
    assert "Ein historischer Hinweis auf das frühere Basisszenario bleibt erhalten." in executive
    assert "MAKROPHASE" in executive and "Status: GEMISCHT" in executive
    assert "Gegenbelege: Quelle D" in executive
    assert "SPY-relative Sektorstärke" in normalized
    assert "Marktbreite: 8/11" in normalized
    assert "Alternative: Seitwärtsbewegung" in normalized
    assert "Bestätigungstrigger:" in normalized
    assert "Invalidierungstrigger:" in normalized
    assert "Ticker: AAA" in normalized
    assert "Portfolio-Bestand unverändert" in normalized
    assert "ENTFALLEN AUS DER DELTA-LISTE:" in normalized
    assert "TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START" in normalized
    assert "TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END" in normalized
    assert validate_macro_phase_block(executive) == []


def test_phase9_normalization_is_idempotent():
    once = normalize_market_first_report_structure(_current_report_with_legacy_artifacts())
    twice = normalize_market_first_report_structure(once)
    assert twice == once








def test_definition_block_inside_macro_section_preserves_remaining_canonical_macro_fields():
    report = """### 1. Trading-Radar
MAKROPHASE
Szenarien-Definition:
Eintrittsbedingung: alte Regel.
Status: NICHT ERFÜLLT
Aktuelle Indikatoren: alte Messung.
Status: GEMISCHT
Phase:
Übergang nach:
Kurzbegründung: gültige Makro-Begründung.
Stützende Evidenz: gültige Quelle.
Gegenbelege: gültiger Gegenbeleg.
Datenlücken und Revisionen: Keine.
Makro-Gate: GESPERRT
### 2. Thesen-Update
These.
"""
    normalized = normalize_market_first_report_structure(report)
    executive = normalized.split("### 2. Thesen-Update", 1)[0]
    assert "Szenarien-Definition:" not in executive
    assert "Eintrittsbedingung: alte Regel." not in executive
    assert "Aktuelle Indikatoren: alte Messung." not in executive
    assert "Status: NICHT ERFÜLLT" not in executive
    assert "Status: GEMISCHT" in executive
    assert "Phase:" in executive
    assert "Kurzbegründung: gültige Makro-Begründung." in executive
    assert "Stützende Evidenz: gültige Quelle." in executive
    assert "Gegenbelege: gültiger Gegenbeleg." in executive
    assert "Makro-Gate: GESPERRT" in executive


def test_legacy_field_after_macro_block_removes_nested_status_and_triggers():
    report = """### 1. Trading-Radar
MAKROPHASE
Status: GEMISCHT
Phase:
Übergang nach:
Kurzbegründung: widersprüchlich.
Stützende Evidenz: Quelle A.
Gegenbelege: Quelle B.
Datenlücken und Revisionen: Keine.
Makro-Gate: GESPERRT
Basisszenario: alter Ausblick.
  Eintrittsbedingung: alte Bedingung.
  Status: NICHT ERFÜLLT
  Bestätigungstrigger: alter Trigger.
  Invalidierungstrigger: alte Invalidierung.
### 2. Thesen-Update
These.
"""
    normalized = normalize_market_first_report_structure(report)
    executive = normalized.split("### 2. Thesen-Update", 1)[0]
    assert "Basisszenario:" not in executive
    assert "Eintrittsbedingung:" not in executive
    assert "Status: NICHT ERFÜLLT" not in executive
    assert "Bestätigungstrigger:" not in executive
    assert "Invalidierungstrigger:" not in executive
    assert "Gegenbelege: Quelle B." in executive


def test_szenarien_definition_cleanup_preserves_following_market_regime_narrative():
    report = """### 1. Trading-Radar
Szenarien-Definition:
Eintrittsbedingung: alte Regel.
Status: NICHT ERFÜLLT.
GESAMTMARKT / MARKTREGIME
Gültige Marktregime-Narrative muss erhalten bleiben.
Indizes/Marktbreite: 8/11.
MAKROPHASE
Status: GEMISCHT
Phase:
Übergang nach:
Kurzbegründung: widersprüchliche Daten.
Stützende Evidenz: Quelle A.
Gegenbelege: Quelle B.
Datenlücken und Revisionen: Keine.
Makro-Gate: GESPERRT
### 2. Thesen-Update
These.
### 3. Ereignisradar
Keine.
"""
    normalized = normalize_market_first_report_structure(report)
    executive = normalized.split("### 2. Thesen-Update", 1)[0]
    assert "Szenarien-Definition:" not in executive
    assert "Eintrittsbedingung: alte Regel." not in executive
    assert "GESAMTMARKT / MARKTREGIME" in executive
    assert "Gültige Marktregime-Narrative muss erhalten bleiben." in executive
    assert "Indizes/Marktbreite: 8/11." in executive
    assert "Status: GEMISCHT" in executive
    assert "Makro-Gate: GESPERRT" in executive


def test_missing_macro_phase_does_not_synthesize_a_legacy_baseline_and_historical_input_is_readable():
    historical = (
        "1. Trading-Radar\n"
        "Hauptaussage: Das frühere Basisszenario bleibt eine historische Referenz.\n"
        "Basisszenario: Historischer Altbestand.\n"
        "2. Thesen-Update\nThese.\n"
        "3. Ereignisradar\nKeine Ereignisse.\n"
    )
    normalized = normalize_market_first_report_structure(historical)
    assert normalized.count("Basisszenario:") == 1
    assert "Basisszenario: Historischer Altbestand." in normalized
    assert "frühere Basisszenario bleibt eine historische Referenz" in normalized
    assert "synthetisch" not in normalized.casefold()


def test_missing_or_invalid_macro_phase_fails_closed_without_legacy_fallback():
    missing = "1. Trading-Radar\nMarktregime: Risk-on.\nBasisszenario: historischer Text.\n2. Thesen-Update\n"
    findings = audit_market_first_content(missing)
    assert any("MAKROPHASE: kanonischer Block fehlt" in item for item in findings)
    assert any("veraltetes Makro-Szenariofeld 'Basisszenario'" in item for item in findings)

    invalid = _macro_block().replace("Status: GEMISCHT", "Status: SCHWEBE")
    findings = validate_macro_phase_block(invalid + "Basisszenario: Alt.\n")
    assert any("Status ist nicht" in item for item in findings)
    assert any("veraltetes Makro-Szenariofeld 'Basisszenario'" in item for item in findings)


def test_szenarien_definition_with_entry_conditions_is_rejected_by_phase_validator():
    findings = validate_macro_phase_block(
        _macro_block() + "### Szenarien-Definition\nEintrittsbedingung: Marktbreite >= 7/11.\n"
    )
    assert any("Legacy-Block 'Szenarien-Definition'" in item for item in findings)


def test_thesis_json_fallback_never_copies_positive_or_negative_legacy_outlooks():
    report = """1. Trading-Radar
Hauptanalyse: Sektoren bleiben bei hoher Zinsunsicherheit selektiv.
Zeithorizont: 4 Wochen
Konfidenz: mittel
Gemeinsamer Datenstichtag: 2026-12-13T10:00:00+00:00
Datenstand UTC: 2026-12-13T10:00:00+00:00
Stärkste Belege:
- Sektoren zeigen relative Stärke.
Wichtigste Gegenbelege:
- Renditen bleiben erhöht.
Positives Alternativszenario: Alter positiver Ausblick.
Negatives Alternativszenario: Alter negativer Ausblick.
2. Thesen-Update
Thesen-ID: T-LEGACY-1
Version: 1
Status: BESTÄTIGT
Gegenbelege: Renditen bleiben erhöht.
Bestätigungstrigger: Sektor-RS bleibt positiv.
Invalidierungstrigger: Sektor-RS fällt unter null.
3. Ereignisradar
Keine Ereignisse.
"""
    unchanged, synthesized = ensure_structured_thesis_block(report)
    assert unchanged == report
    assert synthesized is False
    assert "TRADING_RADAR_THESEN_JSON" not in unchanged


def test_canonical_thesis_alternative_and_trigger_fields_remain_valid_inputs():
    report = """1. Trading-Radar
Hauptanalyse: Sektoren bleiben bei hoher Zinsunsicherheit selektiv.
Zeithorizont: 4 Wochen
Konfidenz: mittel
Gemeinsamer Datenstichtag: 2026-12-13T10:00:00+00:00
Datenstand UTC: 2026-12-13T10:00:00+00:00
Stärkste Belege:
- Sektoren zeigen relative Stärke.
Wichtigste Gegenbelege:
- Renditen bleiben erhöht.
2. Thesen-Update
Thesen-ID: T-CANONICAL-1
Version: 1
Status: BESTÄTIGT
Gegenbelege: Renditen bleiben erhöht.
Alternative: Seitwärtsbewegung bei stabiler Inflation.
Bestätigungstrigger: Sektor-RS bleibt positiv.
Invalidierungstrigger: Sektor-RS fällt unter null.
3. Ereignisradar
Keine Ereignisse.
"""
    normalized, synthesized = ensure_structured_thesis_block(report)
    assert synthesized is True
    assert '"alternative": "Seitwärtsbewegung bei stabiler Inflation."' in normalized
    assert "Gegenbelege" in normalized
    assert "confirm_triggers" in normalized
    assert "invalidate_triggers" in normalized


def test_active_production_tree_has_no_import_or_call_path_to_legacy_scenario_module():
    violations = []
    for path in ROOT.rglob("*.py"):
        relative = path.relative_to(ROOT)
        if "tests" in relative.parts or path.name == "trading_radar_szenarien.py":
            continue
        if any(part in {"__pycache__", ".pytest_cache"} for part in relative.parts):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                if any(alias.name == "trading_radar_szenarien" for alias in node.names):
                    violations.append(f"{relative}:{node.lineno}: import")
            elif isinstance(node, ast.ImportFrom) and node.module == "trading_radar_szenarien":
                violations.append(f"{relative}:{node.lineno}: from-import")
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                if node.func.id == "trading_radar_szenarien_ergänzen":
                    violations.append(f"{relative}:{node.lineno}: call")
    assert violations == []
    legacy_module = ROOT / "trading_radar_szenarien.py"
    assert legacy_module.is_file()
    assert "Legacy-only" in (ast.get_docstring(ast.parse(legacy_module.read_text(encoding="utf-8"))) or "")

    gate_tree = ast.parse((ROOT / "trading_radar_report_gate.py").read_text(encoding="utf-8"))
    validate_report = next(
        node for node in gate_tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "validate_report"
    )
    assert not any(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "validate_scenario_condition_consistency"
        for node in ast.walk(validate_report)
    )
