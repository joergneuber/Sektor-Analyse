"""Production guard: legacy three-scenario generation is not active."""
import ast
from pathlib import Path


def test_production_does_not_import_or_call_legacy_scenario_synchronizer():
    source_path = Path(__file__).resolve().parents[1] / "Trading_Radar_Alleinauswertung.py"
    source = source_path.read_text(encoding="utf-8")
    tree = ast.parse(source)
    assert "from trading_radar_szenarien import" not in source
    assert "_trading_radar_szenarien_ergänzen" not in source
    save_function = next(
        node for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "speichere_ergebnis"
    )
    gate_inputs = [
        node.lineno for node in ast.walk(save_function)
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "final_report_gate_input"
                for target in node.targets)
    ]
    dedupe_calls = [
        node.lineno for node in ast.walk(save_function)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "deduplicate_event_section_records"
    ]
    assert len(gate_inputs) == 1, gate_inputs
    assert len(dedupe_calls) == 1, dedupe_calls
    assert dedupe_calls[0] < gate_inputs[0]
