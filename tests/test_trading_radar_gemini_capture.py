import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import trading_radar_gemini_capture as capture_module
from trading_radar_gemini_capture import GeminiResponseCapture


def test_primary_response_is_saved_byte_exact_without_stripping(tmp_path):
    capture = GeminiResponseCapture(tmp_path)
    original = "\n  Gemini-Antwort\r\nmit Leerraum  \n"

    saved = capture.capture("primary", original, "Trading-Radar-Eigenlauf", model="gemini-test")

    assert saved.name.startswith("GEMINI_PRIMARY_0001_")
    assert saved.read_bytes() == original.encode("utf-8")
    manifest = json.loads((tmp_path / "GEMINI_RESPONSE_MANIFEST.json").read_text(encoding="utf-8"))
    entry = manifest["responses"][0]
    assert entry["stage"] == "primary"
    assert entry["byte_count"] == len(original.encode("utf-8"))
    assert entry["sha256"] == hashlib.sha256(original.encode("utf-8")).hexdigest()
    assert entry["model"] == "gemini-test"


def test_retries_are_separate_and_never_overwrite_each_other(tmp_path):
    capture = GeminiResponseCapture(tmp_path)

    first = capture.capture("retry", "section one", "Trading-Radar-Abschnittsretry-1")
    second = capture.capture("retry", "macro block", "Trading-Radar-MAKROPHASE-Retry")

    assert first != second
    assert first.read_text(encoding="utf-8") == "section one"
    assert second.read_text(encoding="utf-8") == "macro block"
    manifest = json.loads((tmp_path / "GEMINI_RESPONSE_MANIFEST.json").read_text(encoding="utf-8"))
    assert [item["stage"] for item in manifest["responses"]] == ["retry", "retry"]
    assert len({item["file"] for item in manifest["responses"]}) == 2


def test_sdk_response_text_is_captured_without_normalization(tmp_path):
    capture = GeminiResponseCapture(tmp_path)
    response = SimpleNamespace(text="  exact SDK text\n")

    # Exercise the class boundary with the SDK's text payload, including whitespace.
    saved = capture.capture("primary", response.text, "primary")

    assert saved.read_bytes() == b"  exact SDK text\n"


def test_sdk_response_wrapper_writes_to_runner_temp_without_changing_text(tmp_path, monkeypatch):
    monkeypatch.setenv("RUNNER_TEMP", str(tmp_path))
    monkeypatch.setattr(capture_module, "_CAPTURE", None)
    response = SimpleNamespace(text="\n  untouched SDK text  \r\n")

    saved = capture_module.capture_gemini_response(
        "primary", response, "Trading-Radar-Eigenlauf", model="gemini-test"
    )

    assert saved.parent == tmp_path / "trading-radar-gemini-capture"
    assert saved.name.startswith("GEMINI_PRIMARY_0001_")
    assert saved.read_bytes() == response.text.encode("utf-8")


def test_assembled_report_and_manifest_include_all_capture_stages(tmp_path):
    capture = GeminiResponseCapture(tmp_path)
    capture.capture("primary", "initial", "primary")
    capture.capture("retry", "retry body", "retry")
    capture.capture("assembled", "assembled report", "assembled")

    manifest = json.loads((tmp_path / "GEMINI_RESPONSE_MANIFEST.json").read_text(encoding="utf-8"))
    assert [item["stage"] for item in manifest["responses"]] == ["primary", "retry", "assembled"]
    assert manifest["capture_status"] == "COMPLETE"
    assembled = next(item for item in manifest["responses"] if item["stage"] == "assembled")
    assert (tmp_path / assembled["file"]).read_text(encoding="utf-8") == "assembled report"
    assert capture.verify_manifest(manifest)["status"] == "PASS"


def test_capture_failure_is_fail_soft(tmp_path, monkeypatch):
    capture = GeminiResponseCapture(tmp_path / "file-as-parent")
    (tmp_path / "file-as-parent").write_text("not a directory", encoding="utf-8")

    assert capture.capture("primary", "text", "primary") is None


def test_workflow_uploads_short_lived_artifact_outside_workspace_before_archive_build():
    root = Path(__file__).resolve().parents[1]
    workflow = (root / ".github/workflows/main.yml").read_text(encoding="utf-8")
    marker = "- name: Gemini-Rohantworten und zusammengesetzten Bericht als Kurzzeit-Artifact sichern"
    assert marker in workflow
    start = workflow.index(marker)
    block_end = workflow.find("\n      - name:", start + len(marker))
    block = workflow[start:block_end if block_end >= 0 else None]
    assert "actions/upload-artifact@v6" in block
    assert "${{ runner.temp }}/trading-radar-gemini-capture/" in block
    assert "retention-days: 30" in block
    assert "continue-on-error: true" in block
    assert "if-no-files-found: ignore" in block
    assert workflow.index(marker) < workflow.index("- name: Vollstaendiges Trading-Radar-Laufarchiv erstellen")


def test_python_capture_hooks_cover_primary_section_macro_and_thesis_retries_and_assembled_report():
    root = Path(__file__).resolve().parents[1]
    source = (root / "Trading_Radar_Alleinauswertung.py").read_text(encoding="utf-8")
    assert 'capture_gemini_response("primary", response' in source
    assert 'capture_gemini_response("retry", response, label' in source
    assert '"retry", thesis_response, retry_label' in source
    assert 'capture_gemini_assembled_report(radar_text or ""' in source


def test_repeated_primary_and_assembled_captures_are_immutable_and_manifest_verifiable(tmp_path):
    capture = GeminiResponseCapture(tmp_path)
    primary_one = capture.capture("primary", "primary-v1", "primary")
    primary_two = capture.capture("primary", "primary-v2", "primary")
    assembled_one = capture.capture("assembled", "assembled-v1", "assembled")
    assembled_two = capture.capture("assembled", "assembled-v2", "assembled")

    assert len({primary_one, primary_two, assembled_one, assembled_two}) == 4
    assert primary_one.read_text(encoding="utf-8") == "primary-v1"
    assert primary_two.read_text(encoding="utf-8") == "primary-v2"
    assert assembled_one.read_text(encoding="utf-8") == "assembled-v1"
    assert assembled_two.read_text(encoding="utf-8") == "assembled-v2"
    manifest = json.loads((tmp_path / "GEMINI_RESPONSE_MANIFEST.json").read_text(encoding="utf-8"))
    assert len({entry["file"] for entry in manifest["responses"]}) == 4
    assert capture.verify_manifest(manifest) == {"status": "PASS", "entries": 4, "findings": []}


def test_manifest_verifier_detects_post_capture_mutation(tmp_path):
    capture = GeminiResponseCapture(tmp_path)
    saved = capture.capture("primary", "original", "primary")
    saved.write_text("tampered", encoding="utf-8")
    result = capture.verify_manifest()
    assert result["status"] == "FAIL"
    assert any("byte_count mismatch" in finding or "sha256 mismatch" in finding for finding in result["findings"])
