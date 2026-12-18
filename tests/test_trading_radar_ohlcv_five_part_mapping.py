import ast
import re
from pathlib import Path

from trading_radar_market_first import (
    downgrade_ohlcv_affected_candidates,
    report_explicitly_declares_no_technical_candidates,
    report_has_explicit_empty_candidate_groups,
    get_candidate_section_body,
    validate_ohlcv_audit,
)
from trading_radar_five_part import _mask_fenced_code



ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "Trading_Radar_Alleinauswertung.py"
TREE = ast.parse(SOURCE.read_text(encoding="utf-8"))
NODE = next(
    node for node in TREE.body
    if isinstance(node, ast.FunctionDef)
    and node.name == "_trading_radar_kandidaten_aus_abschnitt5"
)
NAMESPACE = {
    "re": re,
    "get_candidate_section_body": get_candidate_section_body,
    "_trading_radar_mask_markdown_code": _mask_fenced_code,
}
exec(compile(ast.Module(body=[NODE], type_ignores=[]), str(SOURCE), "exec"), NAMESPACE)
extract_candidate_tickers = NAMESPACE["_trading_radar_kandidaten_aus_abschnitt5"]


def _report(candidate_group="NICHT HANDELBAR", status_group="NICHT HANDELBAR"):
    if candidate_group == "NICHT HANDELBAR":
        candidate = f"""NICHT HANDELBAR:
- Asset/Ticker: Test Corp (TEST) | Setup-ID: TEST-001 | Quelle: source.json | Quellzeile: 10
  - Richtung: LONG
  - Trigger: NICHT VERFÜGBAR (kein objektiv prüfbarer Trigger in der Quelle)
  - Regel-/Datenstatus: Status aus Quelle: NICHT AUSGELESEN; keine Handelsfreigabe.
  - Statusgruppe: {status_group}
"""
    else:
        candidate = f"""{candidate_group}:
- Asset/Ticker: Test Corp (TEST) | Setup-ID: TEST-001 | Quelle: source.json | Quellzeile: 10
  - Richtung: LONG
  - Trigger: Ausbruch über den quellenbelegten Widerstand.
  - Regel-/Datenstatus: FREIGEGEBEN
  - Statusgruppe: {status_group}
NICHT HANDELBAR: Keine Kandidaten
"""
    return f"""1. Gesamtmarkt und Marktregime
Marktregime: Testmarkt.

2. Relative Stärke und Kapitalrotation
Relative-Stärke-Matrix: Test.

3. Thesen, Szenarien und Vorschau
Thesenregister geprüft.

4. Technische Kandidaten und Trading
JETZT TECHNISCH PRÜFEN: Keine Kandidaten
AUF TRIGGER WARTEN: Keine Kandidaten
EREIGNIS ABWARTEN: Keine Kandidaten
{candidate}
5. Portfolio-Auswirkung
Portfolio nachgelagert.
"""


def test_candidate_extractor_uses_public_section_four_and_excludes_nontradable_records():
    report = _report()
    assert get_candidate_section_body(report)
    assert extract_candidate_tickers(report) == []


def test_candidate_extractor_maps_active_candidate_from_public_section_four():
    report = _report(candidate_group="AUF TRIGGER WARTEN", status_group="AUF TRIGGER WARTEN")
    assert extract_candidate_tickers(report) == ["TEST"]


def test_zero_active_candidates_can_coexist_with_classified_nontradable_records():
    report = _report()
    assert report_explicitly_declares_no_technical_candidates(report)
    assert report_has_explicit_empty_candidate_groups(report)


def test_zero_active_candidates_fails_if_an_actionable_group_contains_a_candidate():
    report = _report(candidate_group="JETZT TECHNISCH PRÜFEN", status_group="JETZT TECHNISCH PRÜFEN")
    assert not report_explicitly_declares_no_technical_candidates(report)
    assert not report_has_explicit_empty_candidate_groups(report)


def test_ohlcv_downgrade_updates_affected_candidate_in_public_section_four():
    report = _report(candidate_group="AUF TRIGGER WARTEN", status_group="AUF TRIGGER WARTEN")
    updated = downgrade_ohlcv_affected_candidates(
        report,
        {"stale_tickers": ["TEST"], "missing_tickers": [], "recent_invalid_ohlcv_tickers": []},
    )
    assert "Regel-/Datenstatus: NICHT HANDELBAR" in updated
    assert "OHLCV-Datenhinweis: OHLCV für TEST" in updated


def test_rejected_candidates_are_nonactionable_and_do_not_break_zero_active_mapping():
    report = _report()
    rejected = """- Asset/Ticker: Rejected Corp (REJ) | Setup-ID: REJ-001 | Quelle: source.json | Quellzeile: 11
  - Trigger: NICHT VERFÜGBAR (verworfen)
  - Regel-/Datenstatus: VERWERFEN / INVALIDIERT
  - Statusgruppe: VERWERFEN / INVALIDIERT
"""
    report = report.replace("5. Portfolio-Auswirkung", rejected + "\n5. Portfolio-Auswirkung")
    assert extract_candidate_tickers(report) == []
    assert report_explicitly_declares_no_technical_candidates(report)
    assert report_has_explicit_empty_candidate_groups(report)


def test_explicit_no_active_candidates_does_not_create_false_ohlcv_mapping_blocker():
    audit = {
        "status": "gaps",
        "universe_count": 892,
        "covered_count": 892,
        "affected_candidates": [],
        "candidate_tickers_checked": [],
        "unmapped_candidate_tickers": [],
        "candidate_mapping_complete": False,
    }
    assert validate_ohlcv_audit(audit, explicit_no_candidates=True) == []
    assert validate_ohlcv_audit(audit, explicit_no_candidates=False)


def test_candidate_extractor_ignores_fenced_example_candidate_rows():
    report = _report(candidate_group="AUF TRIGGER WARTEN", status_group="AUF TRIGGER WARTEN")
    report = report.replace(
        "- Asset/Ticker: Test Corp (TEST)",
        "```text\n- Asset/Ticker: Example Corp (FAKE) | Setup-ID: FAKE-1\n```\n- Asset/Ticker: Test Corp (TEST)",
    )
    assert extract_candidate_tickers(report) == ["TEST"]


def test_ohlcv_downgrade_does_not_modify_candidate_examples_inside_fences():
    report = _report(candidate_group="AUF TRIGGER WARTEN", status_group="AUF TRIGGER WARTEN")
    report = report.replace(
        "AUF TRIGGER WARTEN:\n",
        "AUF TRIGGER WARTEN:\n```text\n- Asset/Ticker: Example Corp (FAKE)\n```\n",
    )
    updated = downgrade_ohlcv_affected_candidates(
        report,
        {"stale_tickers": ["FAKE"], "missing_tickers": [], "recent_invalid_ohlcv_tickers": []},
    )
    assert updated == report


def test_nontradable_group_parser_ignores_fake_candidate_inside_fenced_code():
    report = _report()
    report = report.replace(
        "NICHT HANDELBAR:\n",
        "NICHT HANDELBAR:\n```text\n"
        "- Asset/Ticker: Fake Corp (FAKE) | Setup-ID: FAKE-1\n"
        "  - Statusgruppe: NICHT HANDELBAR\n```\n",
    )
    assert report_explicitly_declares_no_technical_candidates(report)
    assert report_has_explicit_empty_candidate_groups(report)


def test_candidate_extractor_ignores_indented_structural_code_example():
    report = _report(candidate_group="AUF TRIGGER WARTEN", status_group="AUF TRIGGER WARTEN")
    report = report.replace(
        "AUF TRIGGER WARTEN:\n",
        "AUF TRIGGER WARTEN:\n"
        "    - Asset/Ticker: Fake Corp (FAKE) | Setup-ID: FAKE-1\n"
        "    - Statusgruppe: AUF TRIGGER WARTEN\n",
    )
    assert extract_candidate_tickers(report) == ["TEST"]
