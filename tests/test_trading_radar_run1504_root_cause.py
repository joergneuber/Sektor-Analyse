from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
from pathlib import Path

import pytest

import trading_radar_five_part as five
import trading_radar_market_first as market_first
import trading_radar_neuauswertung as radar
import trading_radar_quality_repairs as quality
import trading_radar_report_gate as report_gate
import Trading_Radar_Alleinauswertung as production


FIXTURES = Path(__file__).parent / "fixtures"


def _run1504_report() -> str:
    return (FIXTURES / "trading_radar_run1504_original.txt").read_text(encoding="utf-8")


def _run1504_register_path(tmp_path: Path) -> Path:
    path = tmp_path / ".trading_radar_thesen.json"
    path.write_bytes((FIXTURES / "trading_radar_run1504_thesenregister.json").read_bytes())
    return path


def test_run1504_exact_public_report_replay_repairs_root_causes(tmp_path, monkeypatch):
    """Replay the actual failed Run-1504 report against its archived register."""
    report = _run1504_report()
    register_path = _run1504_register_path(tmp_path)
    before_digest = hashlib.sha256(register_path.read_bytes()).hexdigest()

    # 1) Restore the missing historical-delta boundary and rebind current
    #    market claims to the same-run snapshot.
    report, market_findings = production._trading_radar_five_part_live_market_summary_synchronisieren(report)
    assert market_findings == []
    assert report.count("TRADING_RADAR_HISTORICAL_DELTA_START") == 1
    assert report.count("TRADING_RADAR_HISTORICAL_DELTA_END") == 1
    assert re.search(
        r"(?m)^<!-- TRADING_RADAR_HISTORICAL_DELTA_END -->$",
        report,
    )
    assert "Russell 2000 Index (^RUT) bei 2645.18" not in report
    breadth_row = next(
        line for line in report.splitlines()
        if line.startswith("- Marktbreite SMA50:")
    )
    assert "3 von 11" in breadth_row and "27.3%" in breadth_row
    assert "45.5%" not in breadth_row

    # 2) Reconcile visible thesis IDs with the authoritative register. The
    #    inactive archived thesis is removed from the current public thesis
    #    section; the JSON is copied from the active register record.
    report, synthesized = radar.ensure_structured_thesis_block(
        report, register_path=register_path
    )
    assert synthesized is True
    assert report.count("```TRADING_RADAR_THESEN_JSON") == 1
    assert "kapitalrotation_energie_rohstoffe_2026" not in report
    assert "makro_zins_infrastruktur_2026" in report
    assert radar.validate_radar_report_strict(report) == []

    # The deferred deterministic register comparison must now recover against
    # the exact pre-run bytes and preserve all archived history.
    initial_result = {
        "updated": False,
        "comparison_status": "NOT_UPDATED",
        "reason": "Bericht-/Thesenprüfung nicht bestanden: JSON-Block fehlte",
    }
    report, register_result, recovered, recovery_findings = (
        production._trading_radar_thesenregister_spaetvalidierung(
            report,
            str(register_path),
            before_digest,
            initial_result,
            data_cutoff="2026-12-31T00:00:00+00:00",
        )
    )
    assert recovered is True
    assert register_result["comparison_status"] == "PASS"
    assert recovery_findings == []
    persisted = json.loads(register_path.read_text(encoding="utf-8"))
    archived = next(
        item for item in persisted["theses"]
        if item["thesis_id"] == "kapitalrotation_energie_rohstoffe_2026"
    )
    assert archived["active"] is False
    assert archived.get("archived_at")

    # The downstream production metal/register repair must now succeed because
    # the exact public report contains one valid structured block.
    report, metal_result = production._trading_radar_post_render_metal_snapshot_repair(
        report, str(register_path), "2026-12-31T00:00:00+00:00"
    )
    assert metal_result["comparison_status"] == "PASS"
    assert report.count("```TRADING_RADAR_THESEN_JSON") == 1

    # 3) Audit only explicit event records in the marked public event block.
    #    Narrative bullets and their orphaned placeholders are not fictitious
    #    events. Keep the official preliminary source bytes unchanged.
    monkeypatch.setattr(market_first, "_enrich_fomc_event", lambda body, *args, **kwargs: body)
    report, event_findings = market_first.normalize_event_section(
        report, today=dt.date(2027, 1, 1)
    )
    blockers, warnings = production._trading_radar_partition_event_quality_findings(
        event_findings
    )
    assert blockers == []
    assert any("FOMC" in item for item in warnings)
    assert "Federal Reserve preliminary annual meeting calendar" in report

    # 4) Collapse only duplicate first-page setup summaries with the same count.
    report, setup_findings = production._trading_radar_five_part_setup_status_singleton(report)
    assert setup_findings == []
    section_one = report.split("2. Relative Stärke und Kapitalrotation", 1)[0]
    assert len(re.findall(r"(?im)^\s*(?:[-*•]\s*)?(?:\*\*|__)?Setup-Status(?:\*\*|__)?\s*:", section_one)) == 1

    # 5) The S&P source conflict remains a hard data gap; no current numeric
    #    value is manufactured or substituted.
    report, quality_findings = quality.suppress_market_index_quality_conflicts(
        report,
        (FIXTURES / "trading_radar_run1504_macro_briefing.txt").read_text(encoding="utf-8")
        if (FIXTURES / "trading_radar_run1504_macro_briefing.txt").exists()
        else "",
    )
    assert quality_findings == []
    assert "S&P 500 (^GSPC): NICHT VERFÜGBAR" in report
    assert "Status: SOURCE_CONFLICT" in report

    # All root-cause validators now pass on the exact replayed report.
    assert radar.audit_market_first_content(report) == []
    assert radar.validate_radar_report_strict(report) == []
    assert five.validate_five_part_contract(
        report + "\nTRADING_RADAR_FACHLICH_FINAL=FINAL\n"
    ) == []
    assert report_gate._validate_five_part_live_market_delta_consistency(report) == []
    assert report_gate._validate_five_part_additional_snapshot_metrics(report) == []
    assert report_gate._validate_five_part_sector_rs_consistency(report) == []
    assert production.validate_trading_radar_five_part_report(
        report + "\nTRADING_RADAR_FACHLICH_FINAL=FINAL\n",
        annex=None,
        require_macro=True,
    ) == []
    registry_summary = json.loads(
        (FIXTURES / "trading_radar_run1504_data_registry_summary.json").read_text(
            encoding="utf-8"
        )
    )
    assert registry_summary["record_count"] == 135
    assert registry_summary["conflict_count"] == 0


def test_marked_event_audit_ignores_narrative_placeholder_but_rejects_bad_event_date(monkeypatch):
    narrative = (
        "1. Gesamtmarkt und Marktregime\n"
        "Marktregime: mixed.\n"
        "[[TRADING_RADAR_EVENTS_BEGIN]]\n"
        "- Ereignis: FOMC-Zinsentscheid\n"
        "Event-ID: FOMC_DECISION\n"
        "Datum: 2027-01-27\n"
        "Uhrzeit: NICHT VERFÜGBAR (vorläufiger Kalender)\n"
        "Zeitzone: NICHT VERFÜGBAR\n"
        "Quelle: Federal Reserve, https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm\n"
        "Quellenprüfung: DATUM_OFFIZIELL_VORLÄUFIG_AUFGEFÜHRT; UHRZEIT_NICHT_VERIFIZIERT\n"
        "* **Wirtschaftsdaten-Veröffentlichungen**:\n"
        "- Datum: NICHT VERFÜGBAR\n"
        "- Quellenprüfung: NICHT VERIFIZIERT\n"
        "2. Relative Stärke und Kapitalrotation\n"
        "RS.\n"
        "[[TRADING_RADAR_EVENTS_END]]\n"
    )
    monkeypatch.setattr(market_first, "_enrich_fomc_event", lambda body, *args, **kwargs: body)
    normalized, findings = market_first.normalize_event_section(
        narrative, today=dt.date(2027, 1, 1)
    )
    assert normalized == narrative
    assert "Ereignis ohne Datum" not in findings
    assert "Ereignis ohne verifizierte Quelle" not in findings

    invalid = (
        narrative
        .replace("FOMC-Zinsentscheid", "CPI-Veröffentlichung")
        .replace("FOMC_DECISION", "CPI_RELEASE")
        .replace("Datum: 2027-01-27", "Datum: NICHT VERFÜGBAR")
        .replace(
            "Quelle: Federal Reserve, https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm",
            "Quelle: NICHT VERFÜGBAR",
        )
        .replace(
            "Quellenprüfung: DATUM_OFFIZIELL_VORLÄUFIG_AUFGEFÜHRT; UHRZEIT_NICHT_VERIFIZIERT",
            "Quellenprüfung: NICHT VERIFIZIERT",
        )
    )
    _, invalid_findings = market_first.normalize_event_section(
        invalid, today=dt.date(2027, 1, 1)
    )
    assert "Ereignis ohne Datum" in invalid_findings
    assert "Ereignis ohne verifizierte Quelle" in invalid_findings


def test_setup_status_conflicting_counts_remain_fail_closed():
    report = (
        "1. Gesamtmarkt und Marktregime\n"
        "Setup-Status: 0 bestätigte Setups.\n"
        "- **Setup-Status**: 1 bestätigte Setups.\n"
        "2. Relative Stärke und Kapitalrotation\n"
    )
    normalized, findings = production._trading_radar_five_part_setup_status_singleton(report)
    assert normalized == report
    assert any("widersprüchliche Anzahlen" in item for item in findings)


def test_archived_thesis_cannot_be_reactivated_by_visible_version_mismatch(tmp_path):
    report = _run1504_report().replace(
        "makro_zins_infrastruktur_2026 (Version 53)",
        "makro_zins_infrastruktur_2026 (Version 52)",
        1,
    )
    register_path = _run1504_register_path(tmp_path)
    normalized, synthesized = radar.ensure_structured_thesis_block(
        report, register_path=register_path
    )
    assert synthesized is False
    assert "```TRADING_RADAR_THESEN_JSON" not in normalized
    assert "kapitalrotation_energie_rohstoffe_2026" in normalized


def test_s_and_p_conflict_still_rejects_a_numeric_current_replacement():
    report = _run1504_report()
    report, findings = production._trading_radar_five_part_live_market_summary_synchronisieren(report)
    assert findings == []
    injected = report.replace(
        "Marktregime-Datenstichtag: 2026-12-31",
        "Marktregime-Datenstichtag: 2026-12-31\n"
        "S&P 500 (^GSPC) bei 7000 Punkten (Datenstichtag: 2026-12-31)",
        1,
    )
    findings = report_gate._validate_five_part_live_market_delta_consistency(injected)
    assert any("S&P-500-Konflikt" in item for item in findings)


def test_thesis_section_semantic_alias_is_recognized_and_preserved_with_json():
    required = (
        "1. Trading-Radar", "2. Thesen-Update", "3. Ereignisradar",
        "4. Assetklassenvergleich", "5. Technische Kandidaten",
        "6. Portfolio & Risiko", "7. MSCI-Vergleich", "8. Daten-/Prüfanhang",
    )
    raw = (
        "1. Trading-Radar\n" + "Marktbericht. " * 30 + "\n"
        "2. Thesen-Kontinuität\n" + "Theseninhalt. " * 30 + "\n"
        "```TRADING_RADAR_THESEN_JSON\n"
        '{"data_cutoff":"2027-01-02T00:00:00+00:00","theses":[]}\n'
        "```\n"
        "3. Ereignisradar\nEreignisse.\n"
        "4. Assetklassenvergleich\n" + "Assets. " * 30 + "\n"
        "5. Technische Kandidaten\nKeine Kandidaten.\n"
        "6. Portfolio & Risiko\nPortfolio.\n"
        "7. MSCI-Vergleich\nBenchmark.\n"
        "8. Daten-/Prüfanhang\nDaten.\n"
    )
    sections = production._gemini_radar_abschnitte(raw, required)
    assert "2. Thesen-Update" in sections
    assert "2. Thesen-Update" in sections["2. Thesen-Update"]
    assert "TRADING_RADAR_THESEN_JSON" in sections["2. Thesen-Update"]
    assert production._gemini_radar_abschnitte_zusammenfuehren(
        raw, "2. Thesen-Update\nretry prose without JSON", required,
        ["2. Thesen-Update"],
    )[0].count("TRADING_RADAR_THESEN_JSON") == 1


def test_metal_report_correction_survives_register_update_failure(tmp_path, monkeypatch):
    import trading_radar_thesen

    actual_report = (FIXTURES / "trading_radar_run1504_original.txt").read_text(encoding="utf-8")
    # The fixture contains a valid canonical snapshot and stale public metal claims.
    monkeypatch.setattr(
        trading_radar_thesen, "update_register",
        lambda *args, **kwargs: {
            "updated": False, "comparison_status": "NOT_UPDATED",
            "reason": "simulierter Registerfehler",
        },
    )
    repaired, result = production._trading_radar_post_render_metal_snapshot_repair(
        actual_report, str(tmp_path / "register.json"), "2026-12-31T00:00:00+00:00"
    )
    assert result is not None
    assert result["updated"] is False
    assert result["report_corrected"] is True
    assert "simulierter Registerfehler" in result["reason"]
    assert repaired != actual_report
    assert production._trading_radar_validate_precious_metal_futures_consistency(repaired) == []


def test_metal_report_correction_survives_register_update_exception(tmp_path, monkeypatch):
    import trading_radar_thesen

    actual_report = (FIXTURES / "trading_radar_run1504_original.txt").read_text(encoding="utf-8")
    def raise_register_error(*args, **kwargs):
        raise OSError("simulierter Schreibfehler")
    monkeypatch.setattr(trading_radar_thesen, "update_register", raise_register_error)
    repaired, result = production._trading_radar_post_render_metal_snapshot_repair(
        actual_report, str(tmp_path / "register.json"), "2026-12-31T00:00:00+00:00"
    )
    assert result["updated"] is False
    assert result["comparison_status"] == "ERROR"
    assert result["report_corrected"] is True
    assert "simulierter Schreibfehler" in result["reason"]
    assert repaired != actual_report
    assert production._trading_radar_validate_precious_metal_futures_consistency(repaired) == []


def test_thesis_json_integrity_gate_accepts_only_one_valid_supported_fence():
    marked = (
        "2. Thesen-Update\nKeine neuen Thesen.\n"
        "```TRADING_RADAR_THESEN_JSON\n"
        '{"data_cutoff":"2027-01-02T00:00:00+00:00","theses":[]}\n'
        "```\n"
        "3. Ereignisradar\nKeine Ereignisse.\n"
    )
    generic = marked.replace("TRADING_RADAR_THESEN_JSON", "json")
    assert production._gemini_radar_thesis_json_integrity(marked) == []
    assert production._gemini_radar_thesis_json_integrity(generic) == []
    assert production._gemini_radar_thesis_json_integrity(marked + marked)
    assert production._gemini_radar_thesis_json_integrity(marked.replace('"theses":[]', '"theses":{}'))


def test_semantic_thesis_heading_is_normalized_before_raw_report_validators():
    raw = (
        "1. Trading-Radar\n" + "Markt. " * 50 + "\n"
        "2. Thesen-Kontinuität\n" + "Thesen. " * 50 + "\n"
        "```TRADING_RADAR_THESEN_JSON\n"
        '{"data_cutoff":"2027-01-02T00:00:00+00:00","theses":[]}\n'
        "```\n3. Ereignisradar\nKeine Ereignisse.\n"
    )
    normalized = production._gemini_radar_normalize_semantic_section_headings(raw)
    assert "2. Thesen-Kontinuität" not in normalized
    assert normalized.count("2. Thesen-Update") == 1
    assert normalized.count("TRADING_RADAR_THESEN_JSON") == 1
    assert production._gemini_radar_thesis_json_integrity(normalized) == []
