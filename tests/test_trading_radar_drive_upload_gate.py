from pathlib import Path


WORKFLOW = (
    Path(__file__).resolve().parents[1]
    / ".github"
    / "workflows"
    / "main.yml"
)


def test_drive_upload_requires_successful_report_gate_and_final_gate_output():
    text = WORKFLOW.read_text(encoding="utf-8")
    marker = "      - name: Daten hochladen\n"
    assert text.count(marker) == 1
    block = text.split(marker, 1)[1].split("\n      # ", 1)[0]

    assert "steps.trading-radar-report-check.outcome == 'success'" in block
    assert (
        "steps.trading-radar-report-check.outputs.TRADING_RADAR_FACHLICH_FINAL == 'FINAL'"
        in block
    )
    assert (
        "TRADING_RADAR_FACHLICH_FINAL: ${{ steps.trading-radar-report-check.outputs.TRADING_RADAR_FACHLICH_FINAL || 'NICHT_FINAL' }}"
        in block
    )
    assert "steps.trading-radar.outputs.fachlich_final == 'FINAL'" not in block
