"""Regression coverage for the deferred M-05 thesis-register recovery."""
from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path

_fixture_path = Path(__file__).with_name("test_trading_radar_report_gate.py")
_fixture_spec = importlib.util.spec_from_file_location("trading_radar_report_gate_fixture", _fixture_path)
_fixture_module = importlib.util.module_from_spec(_fixture_spec)
_fixture_spec.loader.exec_module(_fixture_module)
report_fixture = _fixture_module.report_fixture

import Trading_Radar_Alleinauswertung as production
from trading_radar_report_gate import validate_report
from trading_radar_thesen import _validate_register_snapshot


def _thesis_payload(*, counter_evidence: str) -> dict:
    return {
        "data_cutoff": "2026-10-30T21:30:00+00:00",
        "theses": [{
            "thesis_id": "T-1",
            "version": 1,
            "updated_at": "2026-10-30T21:30:00+00:00",
            "data_cutoff": "2026-10-30T21:30:00+00:00",
            "thesis": "Eine durch aktuelle Marktbelege gestützte Makrothese.",
            "horizon": "4 Wochen",
            "alternative": "Eine belegte alternative Marktentwicklung.",
            "evidence": ["S&P 500 und Marktbreite bestätigen das Szenario."],
            "counter_evidence": [counter_evidence],
            "confidence": "mittel",
            "confirm_triggers": ["Marktbreite bestätigt sich."],
            "invalidate_triggers": ["Marktbreite fällt unter die Schwelle."],
            "event_dependencies": [],
            "asset_classes": ["Aktien"],
            "candidates": ["AAA"],
            "status": "BESTÄTIGT",
            "replaced_by": None,
        }],
    }


def _baseline_register() -> dict:
    payload = _thesis_payload(counter_evidence="Vorheriger Gegenbeleg: Marktbreite schwächer.")
    record = dict(payload["theses"][0])
    record.update({
        "created_at": "2026-10-01T00:00:00+00:00",
        "active": True,
        "last_seen_at": "2026-10-29T21:30:00+00:00",
    })
    return {"schema_version": 1, "updated_at": "2026-10-29T21:30:00+00:00", "theses": [record]}


def test_deferred_register_update_recovers_after_final_strict_validation(tmp_path):
    register_path = tmp_path / ".trading_radar_thesen.json"
    register_path.write_text(
        json.dumps(_baseline_register(), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    before_digest = hashlib.sha256(register_path.read_bytes()).hexdigest()

    report = report_fixture()
    payload = _thesis_payload(counter_evidence="Aktueller Gegenbeleg: Energie-ETF bleibt relativ schwach.")
    report = report.replace(
        "2. Thesen-Update\n",
        "2. Thesen-Update\n"
        "```json\n" + json.dumps(payload, ensure_ascii=False, indent=2) + "\n```\n",
        1,
    )
    # The first M-05 pass rejected the report; the final strict pass now accepts
    # its normalized structured thesis. The deferred path must verify the exact
    # unchanged baseline before writing and must then pass the production gate.
    initial_result = {
        "updated": False,
        "comparison_status": "NOT_UPDATED",
        "reason": "Bericht-/Thesenprüfung nicht bestanden: stale duplicate identity echo",
    }
    recovered_report, result, recovered, findings = production._trading_radar_thesenregister_spaetvalidierung(
        report,
        str(register_path),
        before_digest,
        initial_result,
        data_cutoff="2026-10-30T21:30:00+00:00",
    )

    assert recovered is True, findings
    assert findings == []
    assert result["comparison_status"] == "PASS"
    assert result["updated_theses"] == ["T-1"]
    assert result["previous_sha256"] == before_digest
    assert result["current_sha256"] != before_digest
    assert "THESENREGISTER-VERGLEICH: PASS" in recovered_report
    assert "THESEN_AKTUALISIERT: T-1" in recovered_report
    assert validate_report(recovered_report) == []

    persisted = json.loads(register_path.read_text(encoding="utf-8"))
    _validate_register_snapshot(persisted, label="Regressionstest-Nachzustand")
    assert persisted["theses"][0]["version"] == 2


def test_deferred_register_update_refuses_changed_baseline(tmp_path):
    register_path = tmp_path / ".trading_radar_thesen.json"
    register_path.write_text(
        json.dumps(_baseline_register(), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    stale_digest = "0" * 64
    initial_result = {
        "updated": False,
        "comparison_status": "NOT_UPDATED",
        "reason": "Bericht-/Thesenprüfung nicht bestanden: stale duplicate identity echo",
    }
    report = report_fixture()
    payload = _thesis_payload(counter_evidence="Aktueller Gegenbeleg: Energie-ETF bleibt relativ schwach.")
    report = report.replace(
        "2. Thesen-Update\n",
        "2. Thesen-Update\n"
        "```json\n" + json.dumps(payload, ensure_ascii=False, indent=2) + "\n```\n",
        1,
    )
    unchanged_report, result, recovered, findings = production._trading_radar_thesenregister_spaetvalidierung(
        report, str(register_path), stale_digest, initial_result,
        data_cutoff="2026-10-30T21:30:00+00:00",
    )
    assert recovered is False
    assert result is initial_result
    assert unchanged_report == report
    assert findings and "Register wurde seit dem Vorher-Snapshot verändert" in findings[0]


def test_deferred_register_update_refuses_report_that_still_fails_strict_validation(tmp_path):
    register_path = tmp_path / ".trading_radar_thesen.json"
    register_path.write_text(
        json.dumps(_baseline_register(), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    before_digest = hashlib.sha256(register_path.read_bytes()).hexdigest()
    original_bytes = register_path.read_bytes()
    report = report_fixture()  # No structured thesis JSON: strict validation must fail.
    initial_result = {
        "updated": False,
        "comparison_status": "NOT_UPDATED",
        "reason": "Bericht-/Thesenprüfung nicht bestanden: structured thesis block missing",
    }

    unchanged_report, result, recovered, findings = production._trading_radar_thesenregister_spaetvalidierung(
        report, str(register_path), before_digest, initial_result,
        data_cutoff="2026-10-30T21:30:00+00:00",
    )

    assert recovered is False
    assert result is initial_result
    assert unchanged_report == report
    assert findings == []
    assert register_path.read_bytes() == original_bytes


def _predecessor_delta_report(delta_lines: str) -> str:
    return (
        "1. Trading-Radar\n"
        "EXECUTIVE ENTSCHEIDUNG\n"
        "Wichtigste Veränderungen seit dem letzten Bericht:\n"
        + delta_lines
        + "\nStärkste Belege: Daten belegen die Aussagen.\n"
        "Zinsen/Renditen: US-10J-Rendite (^TNX): 5.01% "
        "(Quelle: Yahoo Finance (^TNX); Abrufzeit: 2026-12-10T20:00:00+00:00; "
        "Datenstichtag: 2026-12-09; Einheit: %; Verzögerung: Tages-Schlusskurs); "
        "Realzins 10Y TIPS 2.9000 %.\n\n"
        "2. Thesen-Update\nThese.\n"
        "3. Ereignisradar\nKeine.\n"
        "4. Assetklassenvergleich\nDaten.\n"
        "5. Technische Kandidaten\nKeine.\n"
        "6. Portfolio & Risiko\nDaten.\n"
        "7. MSCI-Vergleich\nDaten.\n"
        "8. Daten-/Prüfanhang\nDaten.\n"
    )


def test_final_predecessor_normalization_repairs_stale_changed_label_after_later_rewrite():
    previous = _predecessor_delta_report(
        "1. [GEÄNDERT] US10Y_NOMINAL 5.0100 % (Vorher: 5.0800 → Nachher: 5.0100).\n"
        "2. [UNVERÄNDERT] ISM Manufacturing PMI 55.4\n"
        "3. [UNVERÄNDERT] Kern-CPI 339.9000\n"
        "4. [GEÄNDERT] Der S&P 500 Index (^GSPC) verzeichnet im Monatsvergleich "
        "eine Anpassung der Trendstruktur (Datenstand 2026-12-08)."
    )
    current = _predecessor_delta_report(
        "1. [GEÄNDERT] US10Y_NOMINAL 5.0100 % (Vorher: 5.0100 → Nachher: 5.0100).\n"
        "2. [UNVERÄNDERT] ISM Manufacturing PMI 55.4\n"
        "3. [UNVERÄNDERT] Kern-CPI 339.9000\n"
        "4. [UNVERÄNDERT] Realzins 10Y TIPS 2.9000 %"
    )

    normalized = production._trading_radar_vorbericht_delta_ausgabe_kanonisieren(
        current, previous
    )
    findings = production._pruefe_trading_radar_vorberichtsausgabe(normalized, previous)

    assert "1. [UNVERÄNDERT] US10Y_NOMINAL 5.01 %" in normalized
    assert "[GEÄNDERT] US10Y_NOMINAL" not in normalized
    assert "4. [UNVERÄNDERT] Realzins 10Y TIPS 2.90 %" in normalized
    assert "ENTFALLEN AUS DER DELTA-LISTE:" in normalized
    assert findings == []
