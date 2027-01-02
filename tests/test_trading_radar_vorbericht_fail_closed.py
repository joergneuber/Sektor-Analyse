import ast
import datetime
import hashlib
import json
import os
import re
import tempfile

import pytest
from pathlib import Path

from trading_radar_five_part import public_section_matches

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "Trading_Radar_Alleinauswertung.py"
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "Trading_Radar(2026-12-17).txt"
RUN1498_FIXTURE = Path(__file__).resolve().parent / "fixtures" / "Trading_Radar(2026-12-31).txt"

tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
names = {
    "_trading_radar_vorbericht_delta_nicht_verifizierbar",
    "_trading_radar_vorbericht_text_gueltig",
    "_trading_radar_vorbericht_vergleichsgrund",
    "_trading_radar_post_render_vorbericht_status_pruefen",
    "_trading_radar_synchronize_public_current_metal_futures_quotes",
    "_trading_radar_validate_precious_metal_futures_consistency",
    "_trading_radar_report_sections",
    "_trading_radar_write_vorbericht_diagnostic",
    "_trading_radar_vorbericht_diagnostic_predecessor",
    "_trading_radar_vorbericht_delta_klassifikationen_zaehlen",
    "_trading_radar_post_render_metal_snapshot_repair",
    "_trading_radar_thesenregister_evidence_lines",
    "_trading_radar_thesenregister_nachweis_text",
    "_trading_radar_parse_report_number",
}
nodes = [
    node for node in tree.body
    if isinstance(node, ast.FunctionDef) and node.name in names
]
namespace = {
    "re": re,
    "datetime": datetime,
    "hashlib": hashlib,
    "json": json,
    "os": os,
    "tempfile": tempfile,
    "Path": Path,
    "_trading_radar_public_section_matches": public_section_matches,
    "_METAL_FUTURES": {
        "GC=F": r"(?:Gold|Gold Futures?|Gold Future)",
        "SI=F": r"(?:Silber|Silver|Silber Futures?|Silver Future)",
        "PL=F": r"(?:Platin|Platinum|Platin Future)",
        "PA=F": r"(?:Palladium|Palladium Future)",
    },
}
exec(compile(ast.Module(body=nodes, type_ignores=[]), str(SOURCE), "exec"), namespace)

clear_delta = namespace["_trading_radar_vorbericht_delta_nicht_verifizierbar"]
predecessor_valid = namespace["_trading_radar_vorbericht_text_gueltig"]
comparison_reason = namespace["_trading_radar_vorbericht_vergleichsgrund"]
status_check = namespace["_trading_radar_post_render_vorbericht_status_pruefen"]


def _current_report(delta_block):
    return f"""# 1. Gesamtmarkt und Marktregime
{delta_block}
Stärkste Belege: Aktuelle Evidenz bleibt erhalten.

# 2. Relative Stärke und Kapitalrotation
RS-Matrix.

# 3. Thesen, Szenarien und Vorschau
Szenarien.

# 4. Technische Kandidaten und Trading
Kandidaten.

# 5. Portfolio-Auswirkung
Portfolio.
"""


def test_exact_2026_12_17_predecessor_is_valid_for_five_part_comparison():
    predecessor = FIXTURE.read_text(encoding="utf-8")
    assert predecessor_valid(predecessor)
    assert re.findall(
        r"(?m)^TRADING_RADAR_FACHLICH_FINAL=(FINAL|NICHT_FINAL)\s*$",
        predecessor,
    ) == ["FINAL"]

    current = _current_report(
        "Wichtigste Veränderungen seit dem letzten Bericht:\n"
        "Vorberichtvergleich: VERIFIZIERT\n"
        "Keine verifizierbaren Delta-Aussagen."
    )
    assert comparison_reason(current, predecessor, public_output_expected=True) is None


def test_run1498_post_render_conflict_clears_entire_delta_region_not_only_marked_rows():
    # Reproduction of the failure shape recorded in Run #1498 logs:
    # status NICHT VERIFIZIERBAR while classified rows remained visible.
    delta = """Wichtigste Veränderungen seit dem letzten Bericht:
Vorberichtvergleich: NICHT VERIFIZIERBAR
1. [GEÄNDERT] Ein Delta außerhalb des historischen Markerblocks.
ENTFALLEN AUS DER DELTA-LISTE:
- Eine entfallene Aussage.
<!-- TRADING_RADAR_HISTORICAL_DELTA_START -->
Wichtigste Veränderungen seit dem letzten Bericht:
2. [UNVERÄNDERT] Ein zweites Delta innerhalb des Markerblocks.
<!-- TRADING_RADAR_HISTORICAL_DELTA_END -->
Vergleichshinweis: vorheriger Vergleich nicht eindeutig."""
    report = _current_report(delta)

    cleaned, findings = clear_delta(
        report, hinweis="POST_RENDER_DELTA_CLASSIFICATION_CONFLICT"
    )

    assert findings == []
    executive = cleaned.split("# 2. Relative Stärke")[0]
    assert executive.count("Vorberichtvergleich: NICHT VERIFIZIERBAR") == 1
    assert "Keine verifizierbaren Delta-Aussagen." in executive
    assert "POST_RENDER_DELTA_CLASSIFICATION_CONFLICT" in executive
    assert "[GEÄNDERT]" not in executive
    assert "[UNVERÄNDERT]" not in executive
    assert "ENTFALLEN AUS DER DELTA-LISTE" not in executive
    assert "Stärkste Belege: Aktuelle Evidenz bleibt erhalten." in executive
    assert "TRADING_RADAR_HISTORICAL_DELTA_START" not in executive


def test_fail_closed_cleanup_is_idempotent():
    report = _current_report(
        "Wichtigste Veränderungen seit dem letzten Bericht:\n"
        "Vorberichtvergleich: NICHT VERIFIZIERBAR\n"
        "1. [NEU] Unzulässige Klassifikation."
    )
    first, first_findings = clear_delta(report, hinweis="POST_RENDER_DELTA_CLASSIFICATION_CONFLICT")
    second, second_findings = clear_delta(first, hinweis="POST_RENDER_DELTA_CLASSIFICATION_CONFLICT")
    assert first_findings == []
    assert second_findings == []
    assert second == first


def test_fail_closed_cleanup_does_not_claim_success_without_evidence_boundary():
    report = """# 1. Gesamtmarkt und Marktregime
Wichtigste Veränderungen seit dem letzten Bericht:
Vorberichtvergleich: NICHT VERIFIZIERBAR
1. [GEÄNDERT] Nicht verifizierbar.

# 2. Relative Stärke und Kapitalrotation
RS-Matrix.
# 3. Thesen, Szenarien und Vorschau
Szenarien.
# 4. Technische Kandidaten und Trading
Kandidaten.
# 5. Portfolio-Auswirkung
Portfolio.
"""
    unchanged, findings = clear_delta(report)
    assert findings == ["TRADING_RADAR_VORBERICHT_DELTA_CLEAR_BOUNDARY_MISSING"]
    assert unchanged == report


def test_cleanup_also_works_without_historical_marker_comments():
    report = _current_report(
        "Wichtigste Veränderungen seit dem letzten Bericht:\n"
        "Vorberichtvergleich: NICHT VERIFIZIERBAR\n"
        "1. [GEÄNDERT] Keine Marker vorhanden."
    )
    cleaned, findings = clear_delta(report)
    assert findings == []
    assert "[GEÄNDERT]" not in cleaned
    assert "Keine verifizierbaren Delta-Aussagen." in cleaned


def test_post_render_status_downgrade_and_final_marker_remain_consistent():
    report = _current_report(
        "Wichtigste Veränderungen seit dem letzten Bericht:\n"
        "Vorberichtvergleich: VERIFIZIERT\n"
        "1. [NEU] Testaussage."
    ) + "\nTRADING_RADAR_FACHLICH_FINAL=FINAL\n"

    downgraded, findings = status_check(report, "NICHT_VERIFIZIERBAR")
    assert len(findings) == 1
    assert "Vorberichtvergleich: NICHT VERIFIZIERBAR" in downgraded
    assert "TRADING_RADAR_FACHLICH_FINAL=NICHT_FINAL" in downgraded
    assert "TRADING_RADAR_FACHLICH_FINAL=FINAL" not in downgraded


def test_actual_run1498_artifact_and_exact_predecessor_fail_closed_pair():
    """Replay the actual persisted #1498 report together with its selected predecessor."""
    predecessor = FIXTURE.read_text(encoding="utf-8")
    actual_report = RUN1498_FIXTURE.read_text(encoding="utf-8")

    assert predecessor_valid(predecessor)
    assert re.findall(
        r"(?m)^TRADING_RADAR_FACHLICH_FINAL=(FINAL|NICHT_FINAL)\s*$",
        predecessor,
    ) == ["FINAL"]
    assert comparison_reason(
        actual_report, predecessor, public_output_expected=True
    ) is None

    # The persisted run artifact is already downgraded and contains an empty
    # delta list. The correction must preserve that status and never promote it.
    assert "Vorberichtvergleich: NICHT VERIFIZIERBAR" in actual_report
    cleaned, findings = clear_delta(
        actual_report, hinweis="POST_RENDER_DELTA_CLASSIFICATION_CONFLICT"
    )
    assert findings == []
    assert "Vorberichtvergleich: NICHT VERIFIZIERBAR" in cleaned
    assert "TRADING_RADAR_FACHLICH_FINAL=NICHT_FINAL" in cleaned
    executive = cleaned.split("2. Relative Stärke und Kapitalrotation", 1)[0]
    assert not re.search(
        r"(?i)\[(?:NEU|GEÄNDERT|UNVERÄNDERT)\]|ENTFALLEN AUS DER DELTA-LISTE\s*:",
        executive,
    )
    assert "Keine verifizierbaren Delta-Aussagen." in executive
    status_aligned, status_findings = status_check(
        cleaned, "NICHT_VERIFIZIERBAR"
    )
    assert status_findings == []
    assert status_aligned == cleaned


def test_actual_run1498_artifact_metal_snapshot_repair_is_consistent():
    actual_report = RUN1498_FIXTURE.read_text(encoding="utf-8")
    synchronize_metals = namespace[
        "_trading_radar_synchronize_public_current_metal_futures_quotes"
    ]
    validate_metals = namespace[
        "_trading_radar_validate_precious_metal_futures_consistency"
    ]

    repaired = synchronize_metals(actual_report)
    assert repaired != actual_report
    assert validate_metals(repaired) == []

    # Stale prices may remain in historical audit diagnostics, but not in the
    # public five-section report. No diagnostics are rewritten as history.
    public = repaired.split("TECHNISCHE ANLAGE", 1)[0]
    assert "3564.20" not in public
    assert "41.13" not in public
    assert "Gold Future (GC=F) bei 3533.60 USD" in public
    assert "Silber Future (SI=F) bei 40.27 USD" in public
    assert "TRADING_RADAR_FACHLICH_FINAL=NICHT_FINAL" in repaired



def test_vorbericht_diagnostic_sidecar_is_atomic_json_and_preserves_stage_evidence(tmp_path):
    diagnostic = {
        "schema_version": 1,
        "predecessor": {"filename": "Trading_Radar(2026-12-17).txt", "sha256": "abc"},
        "comparison": {"status": "NICHT_VERIFIZIERBAR"},
        "stages": [
            {"stage": "PRE_RENDER", "status": "DEFERRED_TO_PUBLIC_REPORT", "report_sha256": None},
            {"stage": "POST_RENDER_AUDIT_COMPLETE", "status": "NICHT_VERIFIZIERBAR"},
        ],
    }
    target = tmp_path / "nested" / "report.vorbericht-diagnostic.json"
    written = namespace["_trading_radar_write_vorbericht_diagnostic"](target, diagnostic)

    assert written == str(target)
    assert json.loads(target.read_text(encoding="utf-8")) == diagnostic
    assert not list(target.parent.glob(f".{target.name}.*.tmp"))


def test_vorbericht_diagnostic_writer_cleans_unique_temp_file_when_replace_fails(tmp_path, monkeypatch):
    target = tmp_path / "report.vorbericht-diagnostic.json"
    target.write_text('{"previous": true}\n', encoding="utf-8")

    def fail_replace(_source, _destination):
        raise OSError("simulated replace failure")

    monkeypatch.setattr(namespace["os"], "replace", fail_replace)
    with pytest.raises(OSError, match="simulated replace failure"):
        namespace["_trading_radar_write_vorbericht_diagnostic"](
            target, {"schema_version": 1, "status": "NICHT_FINAL"}
        )

    assert target.read_text(encoding="utf-8") == '{"previous": true}\n'
    assert not list(tmp_path.glob(f".{target.name}.*.tmp"))


def test_production_trace_explicitly_marks_pre_render_gate_as_deferred_not_reconstructed():
    source = SOURCE.read_text(encoding="utf-8")
    assert '"stage": "PRE_RENDER"' in source
    assert '"status": "DEFERRED_TO_PUBLIC_REPORT"' in source
    assert 'TRADING_RADAR_VORBERICHT_DIAGNOSTIC=' in source
    assert '.vorbericht-diagnostic.json' in source



def test_main_workflow_uploads_diagnostic_sidecar_even_when_report_is_not_final():
    workflow = ROOT / ".github" / "workflows" / "main.yml"
    content = workflow.read_text(encoding="utf-8")
    assert "Trading-Radar Vorberichtvergleich-Diagnostik als Artifact sichern" in content
    assert "always() && hashFiles('*.vorbericht-diagnostic.json') != ''" in content
    assert "trading-radar-vorbericht-diagnostik-${{ github.run_id }}" in content



def test_predecessor_diagnostic_captures_filename_hash_schema_and_final_marker():
    predecessor = FIXTURE.read_text(encoding="utf-8")
    detail = "Drive: Trading_Radar(2026-12-17).txt"
    result = namespace["_trading_radar_vorbericht_diagnostic_predecessor"](
        predecessor, detail, "LOADED_VALID"
    )
    assert result["filename"] == "Trading_Radar(2026-12-17).txt"
    assert result["content_sha256_utf8"] == hashlib.sha256(predecessor.encode("utf-8")).hexdigest()
    assert "sha256" not in result  # no unsupported claim about original Drive bytes
    assert result["schema"] in {"PUBLIC_5", "LEGACY_8"}
    assert result["final_markers"] == ["FINAL"]
    assert result["final_marker_count"] == 1
    assert result["selection_status"] == "LOADED_VALID"


def test_delta_classification_count_is_scoped_to_executive_delta_section():
    report = _current_report(
        "Wichtigste Veränderungen seit dem letzten Bericht:\n"
        "Vorberichtvergleich: NICHT VERIFIZIERBAR\n"
        "Keine verifizierbaren Delta-Aussagen."
    )
    report = report.replace("RS-Matrix.", "RS-Matrix. [GEÄNDERT] kein Vorberichtdelta.")
    count = namespace["_trading_radar_vorbericht_delta_klassifikationen_zaehlen"](report)
    assert count == 0


def test_delta_classification_count_counts_only_executive_delta_claims():
    report = _current_report(
        "Wichtigste Veränderungen seit dem letzten Bericht:\n"
        "Vorberichtvergleich: VERIFIZIERT\n"
        "1. [NEU] Neue These."
    )
    report = report.replace("RS-Matrix.", "RS-Matrix. [GEÄNDERT] kein Vorberichtdelta.")
    count = namespace["_trading_radar_vorbericht_delta_klassifikationen_zaehlen"](report)
    assert count == 1


def test_post_render_metal_repair_updates_existing_thesis_register_atomically(tmp_path):
    from trading_radar_thesen import update_register

    actual_report = RUN1498_FIXTURE.read_text(encoding="utf-8")
    seeded_report = actual_report.replace(
        '      "status": "BESTÄTIGT",',
        '      "metric_snapshot": {"gold_quote": {"value": 3564.2, "unit": "USD", '
        '"source": "Yahoo Finance GC=F", "data_cutoff": "2026-12-29T00:00:00+00:00"}},\n'
        '      "status": "BESTÄTIGT",',
        1,
    )
    register_path = tmp_path / "thesis_register.json"
    seed = update_register(
        seeded_report, str(register_path), data_cutoff="2026-12-31T13:37:28+00:00"
    )
    assert seed["updated"] is True
    assert seed["comparison_status"] == "BASELINE_MISSING"

    repaired, result = namespace["_trading_radar_post_render_metal_snapshot_repair"](
        actual_report, str(register_path), "2026-12-31T13:37:28+00:00"
    )
    assert repaired != actual_report
    assert result["updated"] is True
    assert result["comparison_status"] == "PASS"
    assert "Gold Future (GC=F) bei 3533.60 USD" in repaired
    assert "Silber Future (SI=F) bei 40.27 USD" in repaired


def test_post_render_metal_repair_preserves_report_and_fails_closed_when_register_baseline_is_missing(tmp_path):
    actual_report = RUN1498_FIXTURE.read_text(encoding="utf-8")
    repaired, result = namespace["_trading_radar_post_render_metal_snapshot_repair"](
        actual_report, str(tmp_path / "missing_register.json"),
        "2026-12-31T13:37:28+00:00",
    )

    # Report repair and register persistence are independent operations:
    # corrected public quotes must survive, while a missing/invalid register
    # baseline remains an explicit failure for the caller's finality gate.
    assert repaired != actual_report
    assert result is not None
    assert result["updated"] is False
    assert result["comparison_status"] == "ERROR"
    assert result["report_corrected"] is True
    assert "metric_snapshot" in result["reason"]
    assert namespace["_trading_radar_validate_precious_metal_futures_consistency"](
        repaired
    ) == []
