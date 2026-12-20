import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from trading_radar_five_part import (
    EVENTS_BEGIN,
    EVENTS_END,
    normalize_public_report_tokens,
)


def test_known_entity_resolution_corruption_is_restored_exactly():
    source = (
        "[[Name nicht aufgelöst (TRADING_RADAR_EVENTS_BEGIN)]]\n"
        "Sektoren (USA (SPY)-relative Verhältnis-Reliance, Inc. (RS)):\n"
        "- XLP 1M-Reliance, Inc. (RS) +2.00%; 3M-Reliance, Inc. (RS) +4.00%\n"
        "TECHNISCHE Name nicht aufgelöst (ANLAGE)\n"
        "Name nicht aufgelöst (IDENTITIES_MATCH)\n"
        "[[Name nicht aufgelöst (TRADING_RADAR_EVENTS_END)]]\n"
        "MAKROPHASE\n"
        "Status: NICHT EINDEUTIG\n"
        "Makro-Gate: FREIGEGEBEN\n"
        "---\n"
    )
    result = normalize_public_report_tokens(source)
    assert EVENTS_BEGIN in result
    assert EVENTS_END in result
    assert "Verhältnis-RS" in result
    assert "1M-RS" in result and "3M-RS" in result
    assert "TECHNISCHE ANLAGE" in result
    assert "IDENTITIES_MATCH" in result
    assert "Makro-Datenpaket-Gate: FREIGEGEBEN" in result
    assert "Makrophasen-Gate: GESPERRT" in result
    assert "Makro-Gate: FREIGEGEBEN" not in result
    assert "Reliance, Inc. (RS)" not in result
    nested_legacy = (
        "Sektoren (USA (SPY)-relative Verhältnis-Reliance, Inc. "
        "(kurzfristiger Reliance, Inc. (RS))):\n"
        "- XLP 1M-Reliance, Inc. (kurzfristiger Reliance, Inc. (RS)) +2.00%; "
        "3M-Reliance, Inc. (kurzfristiger Reliance, Inc. (RS)) +4.00%\n"
        "kurzfristiger Reliance, Inc. (RS)-Divergenz"
    )
    restored = normalize_public_report_tokens(nested_legacy)
    assert "Verhältnis-RS" in restored
    assert "1M-RS" in restored and "3M-RS" in restored
    assert "kurzfristiger Reliance" not in restored
    assert normalize_public_report_tokens(result) == result


def test_normalizer_does_not_rewrite_a_real_reliance_company_name():
    source = "Reliance Industries Limited and Reliance, Inc. are company names."
    assert normalize_public_report_tokens(source) == source


def test_macro_phase_validator_rejects_an_approved_phase_gate_for_indeterminate_status():
    from trading_radar_neuauswertung import validate_macro_phase_block

    block = (
        "MAKROPHASE\n"
        "Status: NICHT EINDEUTIG\n"
        "Phase:\n"
        "Sonderzustand: KEINER\n"
        "Übergang nach:\n"
        "Kurzbegründung: Evidenz reicht nicht für eine eindeutige Phase.\n"
        "Stützende Evidenz: PMI über 50.\n"
        "Gegenbelege: Marktbreite eingeschränkt.\n"
        "Datenlücken und Revisionen: US-10Y-Quellenbindung unvollständig.\n"
        "Makro-Datenpaket-Gate: FREIGEGEBEN\n"
        "Makrophasen-Gate: FREIGEGEBEN\n"
    )
    findings = validate_macro_phase_block(block)
    assert any("Makrophasen-Gate muss GESPERRT" in item for item in findings), findings


def test_mixed_phase_is_not_approved_by_the_interpretive_phase_gate():
    from trading_radar_neuauswertung import validate_macro_phase_block

    block = (
        "MAKROPHASE\n"
        "Status: GEMISCHT\n"
        "Phase:\n"
        "Sonderzustand: KEINER\n"
        "Übergang nach:\n"
        "Kurzbegründung: Konkurrierende Evidenz lässt keine einzelne Kernphase zu.\n"
        "Stützende Evidenz: PMI über 50.\n"
        "Gegenbelege: Schwache Marktbreite.\n"
        "Datenlücken und Revisionen: Keine bekannten Revisionen.\n"
        "Makro-Datenpaket-Gate: FREIGEGEBEN\n"
        "Makrophasen-Gate: FREIGEGEBEN\n"
    )
    findings = validate_macro_phase_block(block)
    assert any("Makrophasen-Gate muss GESPERRT" in item for item in findings), findings


def test_macro_gate_normalizer_locks_gemischt_without_changing_the_data_package_gate():
    result = normalize_public_report_tokens(
        "MAKROPHASE\nStatus: GEMISCHT\nMakro-Gate: FREIGEGEBEN\n---\n"
    )
    assert "Makro-Datenpaket-Gate: FREIGEGEBEN" in result
    assert "Makrophasen-Gate: GESPERRT" in result


def test_markdown_macro_heading_is_normalized_and_checked_as_one_canonical_block():
    source = (
        "### MAKROPHASE\n"
        "Status: NICHT EINDEUTIG\n"
        "Phase: \nSonderzustand: KEINER\nÜbergang nach: \n"
        "Makro-Gate: FREIGEGEBEN\n---\n"
    )
    result = normalize_public_report_tokens(source)
    assert "### MAKROPHASE" in result
    assert "Makro-Datenpaket-Gate: FREIGEGEBEN" in result
    assert "Makrophasen-Gate: GESPERRT" in result
    from trading_radar_report_gate import _validate_five_part_macro_gate_coherence
    report = "1. Gesamtmarkt und Marktregime\n\n" + result + "\n"
    assert _validate_five_part_macro_gate_coherence(report, require_macro=True) == []


def test_final_entity_normalization_preserves_public_schema_and_rs_metric_tokens():
    import Trading_Radar_Alleinauswertung as production

    source = (
        "[[TRADING_RADAR_EVENTS_BEGIN]]\n"
        "Sektoren (USA (SPY)-relative Verhältnis-RS):\n"
        "- XLP 1M-RS +2.00%; 3M-RS +4.00%\n"
        "kurzfristiger RS-Divergenz\n"
        "TECHNISCHE ANLAGE\nIDENTITIES_MATCH\n"
        "[[TRADING_RADAR_EVENTS_END]]\n"
        "Reliance, Inc. (RS) is an actual issuer.\n"
    )
    import json
    from tempfile import TemporaryDirectory

    with TemporaryDirectory() as tmp:
        source_map = Path(tmp) / "names.json"
        source_map.write_text(
            json.dumps([{"Name": "Reliance, Inc.", "Ticker": "RS"}]),
            encoding="utf-8",
        )
        result = production._trading_radar_name_ticker_normalisieren(
            source, {"source": str(source_map)}
        )
    assert "[[TRADING_RADAR_EVENTS_BEGIN]]" in result
    assert "[[TRADING_RADAR_EVENTS_END]]" in result
    assert "TECHNISCHE ANLAGE" in result
    assert "IDENTITIES_MATCH" in result
    assert "1M-RS" in result and "3M-RS" in result
    assert "Reliance, Inc. (RS) is an actual issuer." in result
    assert "Name nicht aufgelöst" not in result


def test_final_public_token_restoration_runs_after_final_entity_resolution():
    import ast

    source_path = Path(__file__).resolve().parents[1] / "Trading_Radar_Alleinauswertung.py"
    tree = ast.parse(source_path.read_text(encoding="utf-8"))
    writer = next(
        node for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "speichere_ergebnis"
    )
    calls = [
        (node.func.id, node.lineno)
        for node in ast.walk(writer)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    ]
    entity_line = min(line for name, line in calls if name == "_trading_radar_name_ticker_normalisieren")
    restore_line = min(line for name, line in calls if name == "_trading_radar_normalize_public_tokens")
    final_contract_lines = [
        line for name, line in calls
        if name == "validate_trading_radar_five_part_report"
    ]
    assert entity_line < restore_line
    assert final_contract_lines and restore_line < min(final_contract_lines)
