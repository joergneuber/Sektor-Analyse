import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import trading_radar_report_gate as gate


def test_external_cli_rejects_legacy_eight_section_report(tmp_path, monkeypatch, capsys):
    legacy = "\n".join(
        f"{i}. {title}\n\nInhalt des Abschnitts {i}."
        for i, title in enumerate(
            [
                "Trading-Radar",
                "Thesen-Update",
                "Ereignisradar",
                "Assetklassenvergleich",
                "Technische Kandidaten",
                "Portfolio & Risiko",
                "MSCI-Vergleich",
                "Daten-/Prüfanhang",
            ],
            start=1,
        )
    ) + "\nTRADING_RADAR_FACHLICH_FINAL=FINAL\n"
    path = tmp_path / "legacy.txt"
    path.write_text(legacy, encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["trading_radar_report_gate.py", str(path)])
    assert gate.main() == 1
    output = capsys.readouterr().out
    assert "REPORT_CHECK=FAIL" in output
    assert "REPORT_CHECK=PASS" not in output
    assert "Legacy-Hauptüberschriften" in output


def _five_section_report(annex_lines):
    from trading_radar_five_part import FIVE_SECTION_NAMES

    bodies = [
        "Marktregime: neutral.\n[[TRADING_RADAR_EVENTS_BEGIN]]\nKeine Ereignisse.\n[[TRADING_RADAR_EVENTS_END]]",
        "Thesenregister geprüft.\n```TRADING_RADAR_THESEN_JSON\n{\"theses\": []}\n```",
        "Keine relevanten Ereignisse.",
        "Relative-Stärke-Matrix: keine verifizierten Werte.",
        "Portfolio-Auswirkung: keine Positionen.\nTECHNISCHE ANLAGE\n" + annex_lines,
    ]
    return "\n\n".join(
        f"{number}. {title}\n{body}"
        for number, (title, body) in enumerate(zip(FIVE_SECTION_NAMES, bodies), start=1)
    ) + "\nTRADING_RADAR_FACHLICH_FINAL=FINAL\n"


def test_external_cli_rejects_duplicate_annex_references(tmp_path, monkeypatch, capsys):
    report = _five_section_report(
        "Datei: first.zip\nSHA-256: " + "a" * 64
        + "\nDatei: second.zip\nSHA-256: " + "b" * 64
    )
    path = tmp_path / "duplicate-annex.txt"
    path.write_text(report, encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["trading_radar_report_gate.py", str(path)])

    assert gate.main() == 1
    output = capsys.readouterr().out
    assert "genau eine eindeutige Datei- und SHA-256-Referenz" in output


def test_external_cli_fails_closed_on_malformed_annex_manifest_without_traceback(
    tmp_path, monkeypatch, capsys
):
    import hashlib
    import zipfile

    annex_path = tmp_path / "malformed.zip"
    with zipfile.ZipFile(annex_path, "w") as archive:
        archive.writestr("manifest.json", "[]")
    digest = hashlib.sha256(annex_path.read_bytes()).hexdigest()
    report = _five_section_report(f"Datei: {annex_path.name}\nSHA-256: {digest}")
    path = tmp_path / "malformed-annex-report.txt"
    path.write_text(report, encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["trading_radar_report_gate.py", str(path)])

    assert gate.main() == 1
    output = capsys.readouterr().out
    assert "Technische Anlage nicht prüfbar" in output
    assert "Traceback" not in output
