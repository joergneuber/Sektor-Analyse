"""Forensic regressions derived from the original RUN1478 report/artifacts."""
from __future__ import annotations

import json
from pathlib import Path

import Trading_Radar_Alleinauswertung as radar

from trading_radar_neuauswertung import (
    audit_market_first_content,
    ensure_structured_thesis_block,
)
from trading_radar_thesen import update_register
from trading_radar_quality_repairs import synchronize_authoritative_tips_claims
from trading_radar_report_gate import _validate_five_part_live_market_delta_consistency


def _thesis_record():
    return {
        "thesis_id": "makro_zins_infrastruktur_2026",
        "version": 45,
        "updated_at": "2026-12-27T13:18:13+00:00",
        "data_cutoff": "2026-12-24T00:00:00+00:00",
        "thesis": "Anhaltend robuste Energiepreise und hohe Industriemetallnotierungen stützen physische Infrastruktur und Grundstoffe bei straffem monetärem Umfeld.",
        "horizon": "Mittel- bis langfristig",
        "alternative": "Rückfall in deflationäre Tendenzen oder abrupte Nachfrageschwäche bei Rohstoffen bei gleichzeitiger Rezession.",
        "evidence": [
            "ISM Manufacturing PMI bei 55.4 (Quelle: ISM, Datenstand: Dezember 2026)",
            "Realzins (10Y TIPS, Serie: FRED: DFII10) bei 2.86 % (Quelle: FRED DFII10, Datenstand: 2026-12-22)",
            "Energie-ETF (XLE) 3M-Relative-Stärke bei +4.63 % (Quelle: Alpaca Adjustment.ALL, Datenstichtag: 2026-12-24)",
        ],
        "counter_evidence": [
            "Edelmetall-Futures unter EMA200/WMA200 (Gold Future (GC=F) bei 3607.30, Silber Future (SI=F) bei 40.98, Quelle: Yahoo Finance, Datenstichtag: 2026-12-23)"
        ],
        "confidence": "mittel",
        "confirm_triggers": [
            "Anhaltende Stärke bei Energie- und Rohstoff-Futures",
            "ISM Manufacturing PMI verbleibt über 50.0 (Quelle: ISM, Datenstand: Dezember 2026)",
        ],
        "invalidate_triggers": [
            "Einbruch von Rohöl- und Industriemetallpreisen unter ihre jeweiligen 200-Tage-Durchschnitte",
            "ISM Manufacturing PMI under 50.0 (Quelle: ISM, Datenstand: Dezember 2026)",
        ],
        "event_dependencies": ["FOMC_DECISION"],
        "asset_classes": ["Energie/Rohstoffe", "Aktien/ETFs"],
        "candidates": [
            "Nucor Corporation (NUE)", "Chevron Corporation (CVX)",
            "AbbVie Inc. (ABBV)", "Shell plc (SHEL)",
        ],
        "status": "BESTÄTIGT",
        "replaced_by": None,
        "active": True,
        "metric_snapshot": {},
    }


def _yaml_record(record):
    scalar = ("status", "thesis", "horizon", "confidence", "alternative", "replaced_by")
    lists = ("asset_classes", "candidates", "evidence", "counter_evidence", "confirm_triggers", "invalidate_triggers", "event_dependencies")
    lines = [f"- thesis_id: {record['thesis_id']}"]
    for key in scalar:
        value = record[key]
        lines.append(f"  {key}: {'null' if value is None else value}")
    for key in lists:
        lines.append(f"  {key}:")
        lines.extend(f"    - {value}" for value in record[key])
    return "\n".join(lines)


def _legacy_report(record):
    return "\n\n".join((
        "1. Trading-Radar\nDatenstand UTC: 2026-12-27T16:30:00+00:00\nGemeinsamer Datenstichtag: 2026-12-24T00:00:00+00:00\n",
        "2. Thesen-Update\n\n" + _yaml_record(record),
        "3. Ereignisradar\nEin Ereignis ist dokumentiert.",
        "4. Assetklassenvergleich\nRelative Stärke und Kapitalrotation zeigen eine Divergenz.",
        "5. Technische Kandidaten\nKeine Kandidaten.",
        "6. Portfolio & Risiko\nPortfolioauswirkung ist dokumentiert.",
        "7. MSCI-Vergleich\nBenchmarkvergleich ist dokumentiert.",
        "8. Daten-/Prüfanhang\nDatenquellen und Prüfungen sind dokumentiert.",
    ))


def test_yaml_thesis_record_promoted_only_from_exact_matching_register(tmp_path):
    record = _thesis_record()
    register = {"schema_version": 1, "updated_at": record["updated_at"], "theses": [record]}
    register_path = tmp_path / ".trading_radar_thesen.json"
    original_register = json.dumps(register, ensure_ascii=False, indent=2).encode()
    register_path.write_bytes(original_register)

    report_record = json.loads(json.dumps(record, ensure_ascii=False))
    report_record["evidence"][1] = (
        "Realzins (10Y TIPS, Serie: FRED: Trading-Radar Market-First Datenpaket, "
        "Yahoo Finance, FRED (DFII10)) bei 2.86 % "
        "(Quelle: FRED Trading-Radar Market-First Datenpaket, Yahoo Finance, "
        "FRED (DFII10), Datenstand: 2026-12-22), Quelle: FRED Trading-Radar "
        "Market-First Datenpaket, Yahoo Finance, FRED (DFII10), Datenstand: 2026-12-22)"
    )
    report_record["evidence"][2] += "; Sektor-RS-Datenstichtag: 2026-12-24"
    report = _legacy_report(report_record)
    promoted, changed = ensure_structured_thesis_block(report, register_path=register_path)

    assert changed is True
    assert promoted.count("TRADING_RADAR_THESEN_JSON") == 1
    assert '"version": 45' in promoted
    assert '"metric_snapshot": {}' in promoted
    promoted_again, changed_again = ensure_structured_thesis_block(
        report, register_path=register_path
    )
    assert changed_again is True
    assert promoted_again == promoted
    result = update_register(
        promoted, register_path, data_cutoff="2026-12-24T00:00:00+00:00"
    )
    assert result["comparison_status"] == "PASS"
    assert result["unchanged_theses"] == [record["thesis_id"]]
    persisted_after = json.loads(register_path.read_text(encoding="utf-8"))
    active_after = next(item for item in persisted_after["theses"] if item["active"])
    assert active_after["version"] == 45
    assert original_register != register_path.read_bytes()  # lifecycle receipt/top-level timestamp only


def test_yaml_thesis_record_mismatch_is_not_promoted(tmp_path):
    record = _thesis_record()
    register = {"schema_version": 1, "updated_at": record["updated_at"], "theses": [record]}
    register_path = tmp_path / ".trading_radar_thesen.json"
    register_path.write_text(json.dumps(register, ensure_ascii=False), encoding="utf-8")

    report = _legacy_report(record).replace(
        "Anhaltende Stärke bei Energie- und Rohstoff-Futures",
        "Nicht belegter neuer Trigger",
    )
    promoted, changed = ensure_structured_thesis_block(report, register_path=register_path)

    assert changed is False
    assert "TRADING_RADAR_THESEN_JSON" not in promoted


def test_market_first_audit_accepts_english_yaml_decision_field_aliases():
    record = _thesis_record()
    payload = {"data_cutoff": record["data_cutoff"], "theses": [{k: v for k, v in record.items() if k != "active"}]}
    report = "\n\n".join((
        "1. Gesamtmarkt und Marktregime\n"
        "Indizes/Marktbreite: S&P 500 at 5000 points; Nasdaq at 20000 points.\n"
        "Zinsen/Renditen: US Treasury 10Y yield 4.2%.\n"
        "Dollar/Liquidität/Volatilität: DXY 104.2, VIX 18, M2 22000.\n"
        "Marktregime: neutral.\n",
        "2. Relative Stärke und Kapitalrotation\nRelative Stärke und Rotation zeigen klare Divergenzen zwischen Sektoren.",
        "3. Thesen, Szenarien und Vorschau\n\n" + _yaml_record(record)
        + "\n\n```TRADING_RADAR_THESEN_JSON\n"
        + json.dumps(payload, ensure_ascii=False)
        + "\n```",
        "4. Technische Kandidaten und Trading\n"
        "JETZT TECHNISCH PRÜFEN\nKeine Kandidaten.\n"
        "AUF TRIGGER WARTEN\nKeine Kandidaten.\n"
        "EREIGNIS ABWARTEN\nKeine Kandidaten.\n"
        "NICHT HANDELBAR\nKeine Kandidaten.",
        "5. Portfolio-Auswirkung\nPortfolioauswirkung ist dokumentiert.",
    ))
    findings = audit_market_first_content(report)
    assert not any("Pflichtfeld 'Gegenbelege'" in item for item in findings)
    assert not any("Pflichtfeld 'Bestätigungstrigger'" in item for item in findings)
    assert not any("Pflichtfeld 'Invalidierungstrigger'" in item for item in findings)


def test_sp500_conflict_row_with_nested_yahoo_display_name_is_recognized():
    report = "\n\n".join((
        "1. Gesamtmarkt und Marktregime\n"
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->\n"
        "- Index S&P 500 (^GSPC): NICHT VERFÜGBAR; "
        "1M NICHT VERFÜGBAR (YF_SOURCE_CLOSE_CONFLICT); "
        "3M NICHT VERFÜGBAR (YF_SOURCE_CLOSE_CONFLICT); "
        "Datenstichtag: 2026-12-24; Quelle: Yahoo Finance (^GSPC); "
        "Status: SOURCE_CONFLICT; Grund: SOURCE_CONFLICT.\n"
        "- Dollar-Proxy DXY (DX-Y.NYB): 106.06; Datenstichtag: 2026-12-24\n"
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->",
        "2. Relative Stärke und Kapitalrotation\n"
        "Relative-Stärke-Matrix (Adj Close):\n"
        "- S&P 500 (S&P 500 Index (^GSPC)) 1M NICHT VERFÜGBAR "
        "(YF_SOURCE_CLOSE_CONFLICT); 3M NICHT VERFÜGBAR "
        "(YF_SOURCE_CLOSE_CONFLICT).",
        "3. Thesen, Szenarien und Vorschau\nThesen.",
        "4. Technische Kandidaten und Trading\nKandidaten.",
        "5. Portfolio-Auswirkung\nPortfolio.",
    ))
    assert _validate_five_part_live_market_delta_consistency(report) == []


def test_tips_provenance_collapses_mixed_provider_chain_and_preserves_dxy():
    macro = (
        "Realzins 10Y TIPS: 2.86 | Datenstand=2026-12-22 | STATUS=REAL | "
        "SOURCE=https://api.stlouisfed.org/fred/series/observations"
    )
    report = (
        "Marktregime-Datenstichtag: 2026-12-24\n"
        "Realzins (10Y TIPS, Serie: FRED: Trading-Radar Market-First Datenpaket, "
        "Yahoo Finance, FRED (DFII10)) bei 2.86 % "
        "(Quelle: FRED Trading-Radar Market-First Datenpaket, Yahoo Finance, "
        "FRED (DFII10), Datenstand: 2026-12-22), "
        "Quelle: FRED Trading-Radar Market-First Datenpaket, Yahoo Finance, "
        "FRED (DFII10), Datenstand: 2026-12-22), "
        "DXY bei 106.06 (Quelle: Yahoo Finance (DX-Y.NYB), Datenstichtag: 2026-12-24).\n"
    )
    repaired, findings = synchronize_authoritative_tips_claims(report, macro)
    assert findings == []
    assert repaired.count("Quelle: FRED DFII10, Datenstand: 2026-12-22") == 1
    assert "Trading-Radar Market-First Datenpaket" not in repaired
    assert "Yahoo Finance (DX-Y.NYB), Datenstichtag: 2026-12-24" in repaired


def test_missing_macro_phase_remains_a_hard_failure():
    from trading_radar_neuauswertung import validate_macro_phase_block

    assert "MAKROPHASE: kanonischer Block fehlt" in validate_macro_phase_block(
        "Marktregime: neutral."
    )


def test_run1498_final_metal_sync_updates_public_sections_and_persisted_thesis_register(tmp_path):
    record = _thesis_record()
    register_path = tmp_path / ".trading_radar_thesen.json"
    register_path.write_text(
        json.dumps(
            {"schema_version": 1, "updated_at": record["updated_at"], "theses": [record]},
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    thesis_payload = {
        "schema_version": 1,
        "data_cutoff": "2026-12-24T00:00:00+00:00",
        "theses": [record],
    }
    stale = (
        "Gold Future (GC=F) bei 3564.20, Silber Future (SI=F) bei 41.13, "
        "Quelle: Yahoo Finance, Datenstichtag: 2026-12-29"
    )
    report = f"""1. Gesamtmarkt und Marktregime
Wichtigste Gegenbelege: {stale}.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->
- Snapshot-Vertrag: 2
- Gold Future (GC=F) bei 3533.60 USD | Quelle: Yahoo Finance (GC=F); Datenstichtag: 2026-12-30; Status: AVAILABLE; Börsenkalender: COMEX
- Silber Future (SI=F) bei 40.27 USD | Quelle: Yahoo Finance (SI=F); Datenstichtag: 2026-12-30; Status: AVAILABLE; Börsenkalender: COMEX
- Platin Future (PL=F) bei 1379.20 USD | Quelle: Yahoo Finance (PL=F); Datenstichtag: 2026-12-30; Status: AVAILABLE; Börsenkalender: NYMEX
- Palladium Future (PA=F) bei 885.30 USD | Quelle: Yahoo Finance (PA=F); Datenstichtag: 2026-12-30; Status: AVAILABLE; Börsenkalender: NYMEX
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->

2. Relative Stärke und Kapitalrotation
- Edelmetalle: Gegenbelege {stale}.

3. Thesen, Szenarien und Vorschau
Thesis ID: {record['thesis_id']} (Version {record['version']})
Gegenbelege: {stale}
```TRADING_RADAR_THESEN_JSON
{json.dumps(thesis_payload, ensure_ascii=False, indent=2)}
```
4. Technische Kandidaten und Trading
Keine Kandidaten.

5. Portfolio-Auswirkung
Portfolio geprüft.
"""
    repaired, result = radar._trading_radar_post_render_metal_snapshot_repair(
        report, str(register_path), "2026-12-30T00:00:00+00:00"
    )

    assert "3564.20" not in repaired
    assert "41.13" not in repaired
    assert repaired.count("3533.60") >= 3
    assert repaired.count("40.27") >= 3
    assert result["updated"] is True
    assert result["comparison_status"] == "PASS"

    persisted = json.loads(register_path.read_text(encoding="utf-8"))
    active = next(item for item in persisted["theses"] if item["active"])
    assert active["version"] == record["version"] + 1
    assert "3533.60" in active["counter_evidence"][0]
    assert "40.27" in active["counter_evidence"][0]
    assert "2026-12-30" in active["counter_evidence"][0]

    # Re-running the repair is idempotent and must not create another version.
    repaired_again, second_result = radar._trading_radar_post_render_metal_snapshot_repair(
        repaired, str(register_path), "2026-12-30T00:00:00+00:00"
    )
    assert repaired_again == repaired
    assert second_result is None
    persisted_again = json.loads(register_path.read_text(encoding="utf-8"))
    active_again = next(item for item in persisted_again["theses"] if item["active"])
    assert active_again["version"] == active["version"]
