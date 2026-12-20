"""End-to-end regression for the public five-section render -> TIPS gate path."""
from __future__ import annotations

import ast
import datetime as dt
import json
import zipfile

import run_trading_radar_report_gate_regression_shard as report_gate_shards
from pathlib import Path
from unittest.mock import patch

import trading_radar_five_part as five_part

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "Trading_Radar_Alleinauswertung.py"


def _load_post_render_functions():
    tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
    wanted = {
        "_trading_radar_tips_real_yield_provenienz_synchronisieren",
        "_trading_radar_validate_tips_real_yield_against_macro_source",
    }
    nodes = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in wanted]
    namespace = {"re": __import__("re"), "datetime": dt, "math": __import__("math")}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(SOURCE), "exec"), namespace)
    return namespace


def _legacy_report(tips_claim: str) -> str:
    sections = [
        "Gesamtmarkt und Marktregime\nDatenstand UTC: 2026-12-20\n" + tips_claim,
        "Relative-Stärke-Inhalt",
        "Thesen und Szenarien",
        "Ereignisradar-Inhalt",
        "Relative Stärke und Kapitalrotation",
        "Technische Kandidaten",
        "Portfolio-Auswirkung",
        "Benchmarkvergleich",
    ]
    names = five_part.LEGACY_SECTION_NAMES
    return "\n\n".join(f"{i}. {names[i-1]}\n{sections[i-1]}" for i in range(1, 9)) + "\n"


def _minimal_annex(tmp_path: Path):
    path = tmp_path / "synthetic_annex.zip"
    positions = {
        "open_positions": [],
        "closed_positions": [],
        "main_report_closed_positions_last_10_trading_days": [],
    }
    manifest = {
        "record_counts": {
            "open_positions": 0,
            "closed_positions_full_history": 0,
            "closed_positions_main_report_10_trading_days": 0,
            "trade_story_candidates": 0,
            "raw_universe_csv_rows": 0,
        },
        "secondary_open_positions_comparison": {"status": "NOT_AVAILABLE", "field_differences": []},
        "completeness_status": "COMPLETE",
    }
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("positions/positions.json", json.dumps(positions))
    return {
        "path": str(path),
        "sha256": "synthetic",
        "manifest": manifest,
    }


def _render_public_report(tmp_path: Path, claim: str) -> str:
    open_csv = tmp_path / "Offene Positionen+Check.csv"
    open_csv.write_text("Ticker;Menge\n", encoding="utf-8")
    annex = _minimal_annex(tmp_path)
    # The renderer's structural and annex validators are tested separately;
    # isolate this test on the actual transformation and post-render gate path.
    with patch.object(five_part, "validate_technical_annex", return_value=[]), patch.object(
        five_part, "validate_report_annex_reference", return_value=[]
    ):
        rendered, _ = five_part.render_five_part_report(
            _legacy_report(claim), annex=annex,
            input_files={"Offene Positionen+Check.csv": str(open_csv)},
            report_date=dt.date(2026, 12, 20),
        )
    assert len(five_part.extract_public_sections(rendered)) == 5
    return rendered


def test_public_five_section_renderer_then_post_render_tips_gate_rejects_bad_provenance(tmp_path):
    ns = _load_post_render_functions()
    sync = ns["_trading_radar_tips_real_yield_provenienz_synchronisieren"]
    validate = ns["_trading_radar_validate_tips_real_yield_against_macro_source"]
    macro = (
        "Realzins 10Y TIPS: 1.75 % | Datenstand=2026-12-19 | STATUS=REAL | "
        "SOURCE=https://api.stlouisfed.org/fred/series/observations?series_id=DFII10"
    )

    rendered = _render_public_report(
        tmp_path,
        "Realzins 10Y TIPS bei 1.75 % (FRED FRED Yahoo Finance, FRED (DFII10))",
    )
    # This is deliberately after the real public renderer, mirroring production order.
    post_render = sync(rendered, macro)
    assert "1.75 % (Quelle: FRED DFII10, Datenstand: 2026-12-19)" in post_render
    assert validate(post_render, macro) == []

    # A value mismatch must survive normalization and fail the gate, never be rewritten.
    wrong_value = _render_public_report(tmp_path, "Realzins 10Y TIPS bei 1.62 % (Quelle: FRED DFII10)")
    preserved = sync(wrong_value, macro)
    assert "Realzins 10Y TIPS bei 1.62 %" in preserved
    assert validate(preserved, macro)


def test_production_orchestration_keeps_tips_sync_and_validation_after_public_renderer():
    tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
    required = {
        "_render_trading_radar_five_part_report",
        "_trading_radar_tips_real_yield_provenienz_synchronisieren",
        "_trading_radar_validate_tips_real_yield_against_macro_source",
    }
    matching_functions = []
    for function in (node for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))):
        calls = [
            (node.func.id, node.lineno)
            for node in ast.walk(function)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
            and node.func.id in required
        ]
        if {name for name, _ in calls} == required:
            matching_functions.append((function.name, dict(calls)))
    assert matching_functions, "Kein einzelner Produktionspfad enthält Renderer, TIPS-Sync und TIPS-Gate"
    _function_name, positions = matching_functions[0]
    assert positions["_render_trading_radar_five_part_report"] < positions["_trading_radar_tips_real_yield_provenienz_synchronisieren"]
    assert positions["_trading_radar_tips_real_yield_provenienz_synchronisieren"] < positions["_trading_radar_validate_tips_real_yield_against_macro_source"]


def test_report_gate_regression_shards_cover_all_nodeids_without_overlap():
    nodeids = [f"tests/test_trading_radar_report_gate.py::test_{index}" for index in range(201)]
    shards = [
        report_gate_shards.partition_nodeids(nodeids, index)
        for index in range(report_gate_shards.SHARD_COUNT)
    ]
    flattened = [nodeid for shard in shards for nodeid in shard]
    assert flattened == nodeids
    assert len(flattened) == len(set(flattened))
    assert all(shards)

    # Future test growth must remain covered without changing the shard count.
    grown = nodeids + [f"tests/test_trading_radar_report_gate.py::test_future_{i}" for i in range(7)]
    grown_shards = [
        report_gate_shards.partition_nodeids(grown, index)
        for index in range(report_gate_shards.SHARD_COUNT)
    ]
    assert [nodeid for shard in grown_shards for nodeid in shard] == grown
