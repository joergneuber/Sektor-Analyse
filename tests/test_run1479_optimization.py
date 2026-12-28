from __future__ import annotations

import ast
import datetime
import json
import re
import sys
import types
from pathlib import Path
from types import SimpleNamespace


ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests" / "fixtures" / "run1479"
REPORT = (FIXTURE / "Trading_Radar_2026-12-28_NICHT_FINAL.txt").read_text(encoding="utf-8")
MACRO_BRIEFING = (FIXTURE / "Makro_Briefing_2026-12-28.txt").read_text(encoding="utf-8")


def _top_level_function(path: str, name: str):
    source = (ROOT / path).read_text(encoding="utf-8")
    tree = ast.parse(source)
    return source, next(
        node for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name
    )


def _run_function(path: str, name: str, namespace: dict):
    source, node = _top_level_function(path, name)
    exec(compile(ast.Module(body=[node], type_ignores=[]), path, "exec"), namespace)
    return namespace[name]


def _five_sections(report: str) -> dict[str, str]:
    pattern = re.compile(
        r"(?im)^[ \t]{0,3}(?:#{1,6}[ \t]*)?(?P<number>[1-5])[ \t]*[.·][ \t]*"
        r"(?P<title>Gesamtmarkt und Marktregime|Relative Stärke und Kapitalrotation|"
        r"Thesen, Szenarien und Vorschau|Technische Kandidaten und Trading|Portfolio-Auswirkung)[ \t]*$"
    )
    keys = {
        1: "gesamtmarkt_marktregime",
        2: "relative_staerke_kapitalrotation",
        3: "thesen_szenarien_vorschau",
        4: "technische_kandidaten_trading",
        5: "portfolio_auswirkung",
    }
    matches = list(pattern.finditer(report))
    result = {}
    for i, match in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(report)
        result[keys[int(match.group("number"))]] = report[match.end():end].strip("\r\n ")
    return result


def _tnx_nested_helper(report_text: str):
    main_source, outer = _top_level_function(
        "Trading_Radar_Alleinauswertung.py",
        "_trading_radar_treasury_provenienz_ergänzen",
    )
    main_tree = ast.parse(main_source)
    outer = next(
        node for node in main_tree.body
        if isinstance(node, ast.FunctionDef)
        and node.name == "_trading_radar_treasury_provenienz_ergänzen"
    )
    nested_nodes = [
        node for node in ast.walk(outer)
        if isinstance(node, ast.FunctionDef)
        and node.name != "_trading_radar_treasury_provenienz_ergänzen"
    ]
    us10y_pattern = next(
        node for node in ast.walk(outer)
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "us10y_value_pattern"
                for target in node.targets)
    )

    gate_source = (ROOT / "trading_radar_report_gate.py").read_text(encoding="utf-8")
    gate_tree = ast.parse(gate_source)
    gate_constants = [
        node for node in gate_tree.body
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id.startswith("_US10Y_")
                for target in node.targets)
    ]
    gate_helpers = [
        node for node in gate_tree.body
        if isinstance(node, ast.FunctionDef)
        and any(token in node.name.lower()
                for token in ("parenthetical", "provenance", "us10y", "treasury"))
    ]

    namespace = {
        "re": re,
        "datetime": datetime,
        "date": datetime.date,
        "Decimal": __import__("decimal").Decimal,
        "Path": Path,
        "math": __import__("math"),
        "json": json,
        "os": __import__("os"),
        "text": report_text,
        "makro_text": MACRO_BRIEFING,
        "eingabedateien": {},
    }
    nodes = gate_constants + gate_helpers + [us10y_pattern] + nested_nodes
    exec(compile(ast.Module(body=nodes, type_ignores=[]), "Trading_Radar_Alleinauswertung.py", "exec"), namespace)
    return namespace["report_yahoo_tnx_metadata_for"]


def test_run1479_tnx_duplicate_same_value_same_date_resolves_complete_yahoo_provenance():
    lines = [line for line in REPORT.splitlines() if "^TNX" in line]
    formal = next(line for line in lines if line.startswith("Zinsen/Renditen:"))
    live = next(line for line in lines if line.startswith("- US-10J-Rendite (^TNX):"))
    resolver = _tnx_nested_helper(REPORT)
    resolved = resolver(5.03, 2, target_line=formal)
    assert resolved == {
        "Quelle": "Yahoo Finance (^TNX)",
        "Abrufzeit": "2026-12-28T04:55:50+00:00",
        "Datenstichtag": "2026-12-24",
        "Einheit": "%",
        "Verzögerung": "Tages-Schlusskurs",
    }
    assert "2026-12-24" in live
    assert "DGS10" not in resolved["Quelle"]
    assert "DFII10" not in resolved["Quelle"]


def test_run1479_tnx_resolver_rejects_conflicting_provenance_signatures():
    lines = [line for line in REPORT.splitlines() if "^TNX" in line]
    formal = next(line for line in lines if line.startswith("Zinsen/Renditen:"))
    live = next(line for line in lines if line.startswith("- US-10J-Rendite (^TNX):"))
    conflicting = live.replace("04:55:50", "04:55:51")
    altered_report = REPORT + "\n" + conflicting
    resolver = _tnx_nested_helper(altered_report)
    assert resolver(5.03, 2, target_line=formal) == {}


def test_run1479_tnx_resolver_never_uses_dgs10_or_dfii10_as_tnx_metadata():
    lines = [line for line in REPORT.splitlines() if "^TNX" in line]
    formal = next(line for line in lines if line.startswith("Zinsen/Renditen:"))
    fred_only = "\n".join(
        line for line in REPORT.splitlines()
        if "DGS10" in line or "DFII10" in line
    )
    resolver = _tnx_nested_helper(fred_only)
    assert resolver(5.03, 2, target_line=formal) == {}


def test_macro_validator_uses_explicit_frozen_risk_session_cutoff():
    source, node = _top_level_function(
        "trading_radar_neuauswertung.py", "validate_macro_phase_block"
    )
    namespace = {
        "re": re,
        "date": datetime.date,
        "is_placeholder_value": lambda value: not str(value or "").strip(),
    }
    exec(compile(ast.Module(body=[node], type_ignores=[]), "trading_radar_neuauswertung.py", "exec"), namespace)
    macro = REPORT.split("MAKROPHASE\n", 1)[1].split("\n\nIndizes und Marktbreite", 1)[0]
    macro = "MAKROPHASE\n" + macro
    assert namespace["validate_macro_phase_block"](macro, data_cutoff="2026-12-24") == []
    errors = namespace["validate_macro_phase_block"](macro)
    assert any("ohne Daten-Cutoff nicht prüfbar" in error for error in errors)


def test_macro_validator_recognizes_series_qualified_tips_claim_and_attached_fred_source():
    _source, node = _top_level_function(
        "trading_radar_neuauswertung.py", "validate_macro_phase_block"
    )
    namespace = {
        "re": re,
        "date": datetime.date,
        "is_placeholder_value": lambda value: not str(value or "").strip(),
    }
    exec(compile(ast.Module(body=[node], type_ignores=[]), "trading_radar_neuauswertung.py", "exec"), namespace)
    macro = """MAKROPHASE
- Status: EINDEUTIG
- Phase: Hochkonjunktur
- Sonderzustand: KEINER
- Übergang nach:
- Kurzbegründung: Die Realzinsen (10Y TIPS, Serie: FRED: DFII10) verzeichnen einen Wert von 2.86 % (Quelle: FRED DFII10, Datenstand: 2026-12-22).
- Stützende Evidenz: Realzins 10Y TIPS bei 2.86 % (Quelle: FRED DFII10, Datenstand: 2026-12-22).
- Gegenbelege: Keine belastbaren Gegenbelege.
- Datenlücken und Revisionen: Keine bekannten Revisionen.
- Makro-Gate: FREIGEGEBEN
"""
    assert namespace["validate_macro_phase_block"](
        macro, data_cutoff="2026-12-24"
    ) == []


def test_market_cutoff_reader_uses_risk_session_and_fails_closed(tmp_path):
    reader = _run_function(
        "Trading_Radar_Alleinauswertung.py",
        "_gemini_radar_market_cutoff_from_inputs",
        {"json": json, "Path": Path, "datetime": datetime, "re": re},
    )
    path = tmp_path / "market-first.json"
    path.write_text(
        json.dumps({"risk_session": "2026-12-24", "as_of_date": "2026-12-23", "xnys_session": "2026-12-24"}),
        encoding="utf-8",
    )
    assert reader({"Trading-Radar Market-First Datenpaket": str(path)}) == "2026-12-24"
    path.write_text(json.dumps({"risk_session": "not-a-date"}), encoding="utf-8")
    assert reader({"Trading-Radar Market-First Datenpaket": str(path)}) is None


def test_market_cutoff_reader_prefers_production_raw_json_over_text_evidence(tmp_path):
    reader = _run_function(
        "Trading_Radar_Alleinauswertung.py",
        "_gemini_radar_market_cutoff_from_inputs",
        {"json": json, "Path": Path, "datetime": datetime, "re": re},
    )
    raw = tmp_path / "Trading_Radar_Market_First_Datenpaket.json"
    evidence = tmp_path / "Trading_Radar_Market_First_Gemini_Evidenz.txt"
    raw.write_text(
        json.dumps({"risk_session": "2026-12-24", "as_of_date": "2026-12-23"}),
        encoding="utf-8",
    )
    evidence.write_text(
        "TRADING RADAR MARKET-FIRST DATENPAKET\n"
        "as_of_date=2026-12-23\n"
        "captured_at_utc=2026-12-28T11:00:00+00:00\n",
        encoding="utf-8",
    )
    inputs = {
        "Trading-Radar Market-First Datenpaket": str(evidence),
        "Trading-Radar Market-First Rohdatenpaket": str(raw),
    }
    assert reader(inputs) == "2026-12-24"
    assert reader({"Trading-Radar Market-First Datenpaket": str(evidence)}) == "2026-12-23"


def test_predecessor_pre_render_and_post_render_share_one_immutable_snapshot(tmp_path):
    import os

    source = (ROOT / "Trading_Radar_Alleinauswertung.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    setter = next(
        node for node in tree.body
        if isinstance(node, ast.FunctionDef)
        and node.name == "_trading_radar_vorbericht_snapshot_setzen"
    )
    getter = next(
        node for node in tree.body
        if isinstance(node, ast.FunctionDef)
        and node.name == "_trading_radar_vorbericht_snapshot_abrufen"
    )
    predecessor = tmp_path / "previous-report.txt"
    predecessor.write_text("original predecessor", encoding="utf-8")
    namespace = {
        "_TRADING_RADAR_VORBERICHT_KEY": "Letzter_Trading_Radar(...).txt",
        "_TRADING_RADAR_VORBERICHT_SNAPSHOT": None,
        "_TRADING_RADAR_VORBERICHT_SNAPSHOT_CAPTURED": False,
        "os": os,
        "_lese_validen_trading_radar_vorbericht": lambda path: Path(path).read_text(encoding="utf-8"),
    }
    exec(compile(ast.Module(body=[setter, getter], type_ignores=[]), "predecessor_snapshot.py", "exec"), namespace)
    inputs = {"Letzter_Trading_Radar(...).txt": str(predecessor)}
    namespace["_trading_radar_vorbericht_snapshot_setzen"]("original predecessor")
    predecessor.write_text("changed after generation started", encoding="utf-8")
    assert namespace["_trading_radar_vorbericht_snapshot_abrufen"](inputs) == "original predecessor"
    namespace["_trading_radar_vorbericht_snapshot_setzen"](None)
    assert namespace["_trading_radar_vorbericht_snapshot_abrufen"](inputs) is None


def test_macro_retry_prompt_contains_frozen_cutoff_and_forbids_guessing():
    namespace = {
        "re": re,
        "FIVE_PHASE_REPORT_CONTRACT": "FIVE_PHASE_CONTRACT",
        "_gemini_radar_abschnitte": lambda *_args: {"1. Trading-Radar": "existing section"},
        "_gemini_radar_targeted_retry_source_context": lambda *_args: "SOURCE_CONTEXT",
    }
    prompt = _run_function(
        "Trading_Radar_Alleinauswertung.py",
        "_gemini_radar_targeted_macro_retry_prompt",
        namespace,
    )("report", {}, ("1. Trading-Radar",), data_cutoff="2026-12-24")
    assert "FROZEN MARKET-FIRST DATEN-CUTOFF: 2026-12-24" in prompt
    assert "keinen Cutoff ableiten oder erfinden" not in prompt
    no_cutoff = namespace["_gemini_radar_targeted_macro_retry_prompt"](
        "report", {}, ("1. Trading-Radar",), data_cutoff=None
    )
    assert "DATEN-CUTOFF: NICHT VERFÜGBAR" in no_cutoff
    assert "keinen Cutoff ableiten oder erfinden" in no_cutoff


def test_unverifiable_predecessor_clears_xle_delta_attribution_but_keeps_current_rs():
    helper = _run_function(
        "Trading_Radar_Alleinauswertung.py",
        "_trading_radar_vorbericht_delta_nicht_verifizierbar",
        {"re": re, "_trading_radar_public_section_matches": lambda text: list(re.finditer(
            r"(?im)^[ \t]{0,3}(?:#{1,6}[ \t]*)?[1-5][.·][ \t]+"
            r"(?:Gesamtmarkt und Marktregime|Relative Stärke und Kapitalrotation|"
            r"Thesen, Szenarien und Vorschau|Technische Kandidaten und Trading|Portfolio-Auswirkung)[ \t]*$",
            text,
        ))},
    )
    cleaned, findings = helper(REPORT)
    assert findings == []
    assert "Vorberichtvergleich: NICHT VERIFIZIERBAR" in cleaned
    assert "Keine verifizierbaren Delta-Aussagen." in cleaned
    assert "relative Abweichung gegenüber dem Vorbericht gewertet wird" not in cleaned
    assert "XLE" in cleaned and "+4.63 %" in cleaned


def test_unverifiable_predecessor_also_removes_entfallen_list_but_keeps_current_market_text():
    helper = _run_function(
        "Trading_Radar_Alleinauswertung.py",
        "_trading_radar_vorbericht_delta_nicht_verifizierbar",
        {"re": re, "_trading_radar_public_section_matches": lambda text: list(re.finditer(
            r"(?im)^[ \t]{0,3}(?:#{1,6}[ \t]*)?[1-5][.·][ \t]+"
            r"(?:Gesamtmarkt und Marktregime|Relative Stärke und Kapitalrotation|"
            r"Thesen, Szenarien und Vorschau|Technische Kandidaten und Trading|Portfolio-Auswirkung)[ \t]*$",
            text,
        ))},
    )
    report = REPORT.replace(
        "<!-- TRADING_RADAR_HISTORICAL_DELTA_END -->",
        "<!-- TRADING_RADAR_HISTORICAL_DELTA_END -->\n"
        "ENTFALLEN AUS DER DELTA-LISTE:\n"
        "- [ENTFALLEN] CPI 340.7320\n"
        "Dollar/Liquidität: aktueller Markttext bleibt bestehen.",
        1,
    )
    cleaned, findings = helper(report)
    assert findings == []
    assert "ENTFALLEN AUS DER DELTA-LISTE" not in cleaned
    assert "[ENTFALLEN] CPI 340.7320" not in cleaned
    assert "Dollar/Liquidität: aktueller Markttext bleibt bestehen." in cleaned


def test_sp500_enriched_company_name_row_is_recognized_in_canonical_matrix():
    module = types.ModuleType("trading_radar_five_part")
    module.extract_public_sections = _five_sections
    previous = sys.modules.get("trading_radar_five_part")
    sys.modules["trading_radar_five_part"] = module
    try:
        gate = _run_function(
            "trading_radar_report_gate.py",
            "_validate_five_part_live_market_delta_consistency",
            {"re": re},
        )
        findings = gate(REPORT)
    finally:
        if previous is None:
            sys.modules.pop("trading_radar_five_part", None)
        else:
            sys.modules["trading_radar_five_part"] = previous
    assert not any("S&P-500" in item or "S&P 500" in item for item in findings)


def test_run1479_source_facts_remain_explicit_and_unrepaired():
    assert "Twelve Data MIC XSTU" in (ROOT / "RUN1479_REPLAY_AND_CAUSE_MATRIX.md").read_text(encoding="utf-8")
    assert "HTTP 404" in (ROOT / "RUN1479_REPLAY_AND_CAUSE_MATRIX.md").read_text(encoding="utf-8")
    assert "expected=60; calculated=0; excluded=60; out_of_scope=11" in (ROOT / "RUN1479_REPLAY_AND_CAUSE_MATRIX.md").read_text(encoding="utf-8")
    assert "OHLCV_QUEUE_GATE=PASS" in (ROOT / "RUN1479_REPLAY_AND_CAUSE_MATRIX.md").read_text(encoding="utf-8")
    assert "OHLCV_PERSISTENCE_GATE=FAIL" in (ROOT / "RUN1479_REPLAY_AND_CAUSE_MATRIX.md").read_text(encoding="utf-8")


def _source_metadata_helper(*, yahoo_metadata, macro_observations):
    source = (ROOT / "Trading_Radar_Alleinauswertung.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    node = next(
        item for item in ast.walk(tree)
        if isinstance(item, ast.FunctionDef) and item.name == "source_metadata_for"
    )
    namespace = {
        "re": re,
        "macro_observations": macro_observations,
        "_is_valid_nominal_us10y_macro_source": lambda metadata: (
            "DFII10" not in str(metadata.get("Quelle", ""))
        ),
        "is_missing": lambda value: not value or str(value).strip().upper() in {
            "NICHT VERFÜGBAR", "UNBEKANNT", "N/A"
        },
        "report_yahoo_tnx_metadata_for": lambda *args, **kwargs: yahoo_metadata,
        "explicit_conflict_metadata_for": lambda *args, **kwargs: {},
    }
    exec(compile(ast.Module(body=[node], type_ignores=[]), "<source_metadata_for>", "exec"), namespace)
    return namespace["source_metadata_for"]


def test_tnx_prefers_same_report_yahoo_metadata_over_same_value_fred_dgs10():
    yahoo = {
        "Quelle": "Yahoo Finance (^TNX)",
        "Abrufzeit": "2026-12-28T04:55:50+00:00",
        "Datenstichtag": "2026-12-24",
        "Einheit": "%",
        "Verzögerung": "Tages-Schlusskurs",
    }
    fred = {
        "Quelle": "FRED DGS10",
        "Abrufzeit": "2026-12-25T00:00:00+00:00",
        "Datenstichtag": "2026-12-24",
        "Einheit": "%",
        "Verzögerung": "1",
    }
    resolver = _source_metadata_helper(
        yahoo_metadata=yahoo, macro_observations=[(5.03, fred)]
    )
    result = resolver(5.03, 2, target_line="US-10J-Rendite (^TNX): 5.03%")
    assert result == yahoo
    assert "DGS10" not in result["Quelle"]
    assert "DFII10" not in result["Quelle"]


def test_tnx_fails_closed_when_only_same_value_fred_dgs10_is_available():
    fred = {
        "Quelle": "FRED DGS10",
        "Abrufzeit": "2026-12-25T00:00:00+00:00",
        "Datenstichtag": "2026-12-24",
        "Einheit": "%",
        "Verzögerung": "1",
    }
    resolver = _source_metadata_helper(
        yahoo_metadata={}, macro_observations=[(5.03, fred)]
    )
    assert resolver(5.03, 2, target_line="US-10J-Rendite (^TNX): 5.03%") == {}


def test_non_tnx_nominal_yield_can_still_use_value_bound_fred_dgs10():
    fred = {
        "Quelle": "FRED DGS10",
        "Abrufzeit": "2026-12-25T00:00:00+00:00",
        "Datenstichtag": "2026-12-24",
        "Einheit": "%",
        "Verzögerung": "1",
    }
    resolver = _source_metadata_helper(
        yahoo_metadata={}, macro_observations=[(5.03, fred)]
    )
    result = resolver(5.03, 2, target_line="US 10Y Treasury: 5.03%")
    assert result == fred


def test_non_tnx_source_metadata_without_target_line_does_not_reference_tnx_local():
    fred = {
        "Quelle": "FRED DGS10",
        "Abrufzeit": "2026-12-25T00:00:00+00:00",
        "Datenstichtag": "2026-12-24",
        "Einheit": "%",
        "Verzögerung": "1",
    }
    resolver = _source_metadata_helper(
        yahoo_metadata={}, macro_observations=[(4.94, fred)]
    )
    assert resolver(4.94, 2) == fred
