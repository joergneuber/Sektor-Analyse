"""Production ordering guard for final deterministic scenario synchronization."""
import ast
from pathlib import Path


def test_scenario_synchronization_runs_after_final_text_mutations_before_report_gate():
    source_path = Path(__file__).resolve().parents[1] / "Trading_Radar_Alleinauswertung.py"
    source = source_path.read_text(encoding="utf-8")
    tree = ast.parse(source)
    save_function = next(
        node for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "speichere_ergebnis"
    )

    scenario_calls = [
        node.lineno for node in ast.walk(save_function)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "_trading_radar_szenarien_ergänzen"
    ]
    dedupe_calls = [
        node.lineno for node in ast.walk(save_function)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "deduplicate_event_section_records"
    ]
    gate_input_assignments = [
        node.lineno for node in ast.walk(save_function)
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "final_report_gate_input"
                for target in node.targets)
    ]

    assert len(scenario_calls) >= 2, scenario_calls
    assert len(dedupe_calls) == 1, dedupe_calls
    assert len(gate_input_assignments) == 1, gate_input_assignments
    final_scenario_call = max(scenario_calls)
    assert dedupe_calls[0] < final_scenario_call < gate_input_assignments[0]
