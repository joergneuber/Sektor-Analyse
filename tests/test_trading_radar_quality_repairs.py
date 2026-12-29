import json
import re

import Trading_Radar_Alleinauswertung as radar

from trading_radar_quality_repairs import (
    reconcile_stale_tips_claims,
    remove_executive_duplicate_fragments,
    suppress_market_index_quality_conflicts,
    synchronize_authoritative_tips_claims,
    normalize_market_breadth_stichtag_claims,
    deduplicate_finality_findings,
    build_dxy_validator_input_audit,
)

MACRO = """Realzins 10Y TIPS: 2.81 | Datenstand=2026-12-16 | STATUS=REAL | SOURCE=https://api.stlouisfed.org/fred/series/observations
Nasdaq Composite: NICHT VERFÜGBAR | STATUS=DATA_QUALITY_CONFLICT | SOURCE=^IXIC | REASON=YF_SOURCE_CLOSE_CONFLICT | DATES=2026-12-21
Russell 2000: NICHT VERFÜGBAR | STATUS=DATA_QUALITY_CONFLICT | SOURCE=^RUT | REASON=YF_SOURCE_CLOSE_CONFLICT | DATES=2026-12-21
"""

PREVIOUS = """Datenstand UTC: 2026-12-16
Stützende Evidenz: Realzins 10Y TIPS bei 2.80 % (Quelle: FRED DFII10, Datenstand: 2026-12-10).
Zinsen und Renditen: Realzins 10Y TIPS: 2.80 % (Quelle: FRED DFII10, Datenstand: 2026-12-10)
"""


def test_tips_stale_carryforward_is_corrected_only_with_prior_and_current_fred_evidence():
    report = """Datenstand UTC: 2026-12-21
Wichtigste Veränderungen seit dem letzten Bericht:
1. [UNVERÄNDERT] Realzins 10Y TIPS 2.80 %
Stärkste Belege: Realzins (10Y TIPS) von 2.80 % (Quelle: FRED DFII10, Datenstand: 2026-12-10).
Kurzbegründung: Realzins 10Y TIPS bei 2.80 %.
Stützende Evidenz: Realzins 10Y TIPS bei 2.80 %.
Zinsen und Renditen: Realzins 10Y TIPS: 2.80 %.
- Zinsen / Dollar: Realzins bei 2.80 % (Quelle: FRED DFII10, Datenstand: 2026-12-10).
"""
    repaired = reconcile_stale_tips_claims(report, MACRO, PREVIOUS)
    assert "[GEÄNDERT] Realzins 10Y TIPS 2.81 % (Vorher: 2.80 % → Nachher: 2.81 %)" in repaired
    assert "Realzins (10Y TIPS) von 2.81 %" in repaired
    assert "Realzins 10Y TIPS bei 2.81 %" in repaired
    assert "Realzins 10Y TIPS: 2.81 %" in repaired
    assert "Realzins bei 2.81 %" in repaired
    assert "Quelle: FRED DFII10, Datenstand: 2026-12-16" in repaired
    assert "Quelle: FRED DFII10, Datenstand: 2026-12-10" not in repaired
    assert repaired.count("2.80") == 1  # only the explicit historical Vorher value remains


def test_tips_does_not_overwrite_arbitrary_mismatch_or_run_without_prior_provenance():
    report = """Datenstand UTC: 2026-12-21
Stützende Evidenz: Realzins 10Y TIPS bei 1.62 %.
"""
    assert reconcile_stale_tips_claims(report, MACRO, PREVIOUS) == report
    stale = """Datenstand UTC: 2026-12-21
Stützende Evidenz: Realzins 10Y TIPS bei 2.80 %.
"""
    assert reconcile_stale_tips_claims(stale, MACRO, "") == stale
    assert reconcile_stale_tips_claims(stale, MACRO.replace("STATUS=REAL", "STATUS=PROXY"), PREVIOUS) == stale


def test_tips_does_not_repair_ambiguous_prior_or_missing_cutoff():
    report = "Datenstand UTC: 2026-12-21\nStützende Evidenz: Realzins 10Y TIPS bei 2.80 %.\n"
    ambiguous = PREVIOUS + "\nZinsen und Renditen: Realzins 10Y TIPS: 2.75 % (Quelle: FRED DFII10, Datenstand: 2026-12-09)\n"
    assert reconcile_stale_tips_claims(report, MACRO, ambiguous) == report
    no_cutoff = report.replace("Datenstand UTC: 2026-12-21\n", "")
    assert reconcile_stale_tips_claims(no_cutoff, MACRO, PREVIOUS) == no_cutoff


def test_executive_duplicate_fragments_are_removed_but_canonical_fields_remain():
    report = """Indizes und Marktbreite: S&P 500 Index (^GSPC) bei 7349.16.
Zinsen und Renditen: Realzins 10Y TIPS: 2.81 %.
Dollar, Liquidität und Volatilität: VIX 17.00.
Indizes/Marktbreite: Haupthese: duplicate; Kurzbegründung: duplicate; Stützende Evidenz: duplicate.
Dollar/Liquidität/Volatilität: Haupthese: duplicate; Kurzbegründung: duplicate; Dollar, Liquidität und Volatilität: duplicate.
"""
    cleaned = remove_executive_duplicate_fragments(report)
    assert "Indizes/Marktbreite: Haupthese" not in cleaned
    assert "Dollar/Liquidität/Volatilität: Haupthese" not in cleaned
    assert "Indizes und Marktbreite:" in cleaned
    assert "Zinsen und Renditen:" in cleaned
    assert "Dollar, Liquidität und Volatilität:" in cleaned
    assert remove_executive_duplicate_fragments(cleaned) == cleaned


def test_conflicted_nasdaq_and_russell_are_suppressed_from_summary_snapshot_and_rs_matrix():
    report = """Datenstand UTC: 2026-12-22T06:19:06+00:00
Marktregime-Datenstichtag: 2026-12-21
Indizes und Marktbreite: S&P 500 Index (^GSPC) bei 7349.16; Nasdaq Composite Index (^IXIC) bei 25017.28 (1M 4.77%, 3M -8.17%); Russell 2000 Index (^RUT) bei 2695.66 (1M 1.53%, 3M -6.72%).
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->
- Index Nasdaq Composite (NASDAQ Composite Index (^IXIC)): letzter Schluss 25017.28; 1M +4.77%; 3M -8.17%.
- Index Russell 2000 (Russell 2000 Index (^RUT)): letzter Schluss 2695.66; 1M +1.53%; 3M -6.72%.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->
Relative-Stärke-Matrix (Adj Close):
Indizes (absolute Adj-Close-Performance):
- Nasdaq (^IXIC) 1M +4.77%; 3M -8.17%
- Russell 2000 (Russell 2000 Index (^RUT)) 1M +1.53%; 3M -6.72%
"""
    result, findings = suppress_market_index_quality_conflicts(report, MACRO)
    assert findings == []
    assert "Nasdaq Composite (^IXIC): NICHT VERFÜGBAR" in result
    assert "Russell 2000 (^RUT): NICHT VERFÜGBAR" in result
    assert "letzter Schluss 25017.28" not in result
    assert "letzter Schluss 2695.66" not in result
    assert "- Nasdaq Composite (^IXIC) 1M NICHT VERFÜGBAR (Datenlücke: YF_SOURCE_CLOSE_CONFLICT" in result
    assert "- Russell 2000 (^RUT) 1M NICHT VERFÜGBAR (Datenlücke: YF_SOURCE_CLOSE_CONFLICT" in result
    assert "3M NICHT VERFÜGBAR" in result
    assert "Indizes (absolute Adj-Close-Performance):" in result
    assert "25017.28 (1M" not in result
    assert "2695.66 (1M" not in result
    assert suppress_market_index_quality_conflicts(result, MACRO) == (result, [])


def test_conflict_on_different_date_does_not_suppress_newer_valid_snapshot():
    report = """Marktregime-Datenstichtag: 2026-12-16
- Index Nasdaq Composite (^IXIC): letzter Schluss 23448.50; 1M -4.33%; 3M -11.24%.
"""
    old_conflict = "Nasdaq Composite: NICHT VERFÜGBAR | STATUS=DATA_QUALITY_CONFLICT | SOURCE=^IXIC | REASON=YF_SOURCE_CLOSE_CONFLICT | DATES=2026-12-15"
    assert suppress_market_index_quality_conflicts(report, old_conflict) == (report, [])


def test_no_macro_quality_conflict_leaves_index_evidence_unchanged():
    report = "Marktregime-Datenstichtag: 2026-12-21\n- Index Nasdaq Composite (^IXIC): letzter Schluss 25017.28; 1M +4.77%; 3M -8.17%.\n"
    assert suppress_market_index_quality_conflicts(report, "Nasdaq Composite: 25017.28 | STATUS=REAL") == (report, [])


def test_tips_preserves_explicitly_dated_historical_claims():
    report = """Datenstand UTC: 2026-12-21
Historischer Vergleich am 10.12.2026: Realzins 10Y TIPS bei 2.80 %.
Stützende Evidenz: Realzins 10Y TIPS bei 2.80 %.
"""
    repaired = reconcile_stale_tips_claims(report, MACRO, PREVIOUS)
    assert "Historischer Vergleich am 10.12.2026: Realzins 10Y TIPS bei 2.80 %." in repaired
    assert "Stützende Evidenz: Realzins 10Y TIPS bei 2.81 %." in repaired


def test_conflict_after_stale_claim_date_suppresses_older_index_summary():
    report = """Marktregime-Datenstichtag: 2026-12-22
Indizes und Marktbreite: Nasdaq Composite Index (^IXIC) bei 23448.50 (Quelle: Yahoo Finance, Datenstichtag: 2026-12-16); Russell 2000 Index (^RUT) bei 2606.77 (Quelle: Yahoo Finance, Datenstichtag: 2026-12-16).
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->
- Index Nasdaq Composite (^IXIC): NICHT VERFÜGBAR.
- Index Russell 2000 (^RUT): NICHT VERFÜGBAR.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->
"""
    macro = """Nasdaq Composite: NICHT VERFÜGBAR | STATUS=DATA_QUALITY_CONFLICT | SOURCE=^IXIC | REASON=YF_SOURCE_CLOSE_CONFLICT | DATES=2026-12-21
Russell 2000: NICHT VERFÜGBAR | STATUS=DATA_QUALITY_CONFLICT | SOURCE=^RUT | REASON=YF_SOURCE_CLOSE_CONFLICT | DATES=2026-12-21
"""
    result, findings = suppress_market_index_quality_conflicts(report, macro)
    assert findings == []
    assert "23448.50" not in result
    assert "2606.77" not in result
    assert "Nasdaq Composite (^IXIC): NICHT VERFÜGBAR" in result
    assert "Russell 2000 (^RUT): NICHT VERFÜGBAR" in result


def test_fresh_numeric_snapshot_after_conflict_preserves_new_observation():
    report = """Marktregime-Datenstichtag: 2026-12-22
Indizes und Marktbreite: Nasdaq Composite Index (^IXIC) bei 25017.28 (Quelle: Yahoo Finance, Datenstichtag: 2026-12-22).
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->
- Index Nasdaq Composite (^IXIC): letzter Schluss 25017.28; 1M +4.77%; 3M -8.17%; Datenstichtag: 2026-12-22.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->
"""
    macro = "Nasdaq Composite: NICHT VERFÜGBAR | STATUS=DATA_QUALITY_CONFLICT | SOURCE=^IXIC | REASON=YF_SOURCE_CLOSE_CONFLICT | DATES=2026-12-21"
    assert suppress_market_index_quality_conflicts(report, macro) == (report, [])


def test_authoritative_tips_sync_updates_current_shorthand_and_inline_dfii10_date():
    macro = (
        "Realzins 10Y TIPS: 2.86 | Datenstand=2026-12-22 | STATUS=REAL_CACHED | "
        "SOURCE=https://api.stlouisfed.org/fred/series/observations"
    )
    report = """Marktregime-Datenstichtag: 2026-12-23
Hauptthese: restriktive Realzinsen (2.81%) prägen das Marktumfeld.
Stützende Evidenz: Realzins 2.81% (FRED: DFII10, 2026-12-16).
Weitere Zins- und Renditeindikatoren: Die 10Y TIPS Realrendite liegt bei 2.81%.
Historischer Vergleich: Realzins 2.80%.
"""
    repaired, findings = synchronize_authoritative_tips_claims(report, macro)
    assert findings == []
    assert "Realzinsen (2.86 %) (Quelle: FRED DFII10, Datenstand: 2026-12-22)" in repaired
    assert "Realzins 2.86 % (FRED: DFII10, Datenstand: 2026-12-22)" in repaired
    assert "10Y TIPS Realrendite liegt bei 2.86 %" in repaired
    assert "Historischer Vergleich: Realzins 2.80%." in repaired


def test_breadth_malformed_xnys_labels_are_normalized_without_changing_values():
    raw = (
        "5S aktuell 5 von 11 am 00 (XNYS)-Stichtag=2026-12-23; "
        "Referenz 2 von 11 am 00 (XNYS)-Referenzstichtag=2026-12-16."
    )
    fixed = normalize_market_breadth_stichtag_claims(raw)
    assert "am XNYS-Stichtag 2026-12-23" in fixed
    assert "am XNYS-Referenzstichtag 2026-12-16" in fixed
    assert "5 von 11" in fixed and "2 von 11" in fixed
    assert normalize_market_breadth_stichtag_claims(fixed) == fixed


def test_finality_finding_dedup_groups_hyphenated_sp500_root_and_keeps_all_paths():
    findings = [
        "Finaler Fünf-Abschnitt-Vertrag: Live-Markt-Konsistenz: S&P-500-Schlussstand fehlt.",
        "Letzte gespeicherte Vertragsprüfung: Live-Markt-Konsistenz: S&P-500-Schlussstand fehlt.",
        "Finales Fünfteil-Gate: Live-Markt-Konsistenz: S&P-500-Schlussstand fehlt.",
    ]
    grouped = deduplicate_finality_findings(findings)
    assert len(grouped) == 1
    assert "ROOT=SP500_SNAPSHOT/S&P500/UNDATED" in grouped[0]
    assert "Fundstellen (3)" in grouped[0]
    assert all(item in grouped[0] for item in findings)



def test_post_render_sector_rs_polarity_repair_updates_report_and_register(tmp_path):
    thesis = {
        "thesis_id": "makro_zins_infrastruktur_2026",
        "version": 43,
        "updated_at": "2026-12-27T06:12:24+00:00",
        "data_cutoff": "2026-12-27T06:12:24+00:00",
        "thesis": (
            "Anhaltend robuste Energiepreise und hohe Industriemetallnotierungen "
            "stützen physische Infrastruktur und Grundstoffe bei straffem monetärem Umfeld."
        ),
        "horizon": "Mittel- bis langfristig",
        "alternative": "Rückfall in deflationäre Tendenzen oder abrupte Nachfrageschwäche.",
        "evidence": [
            "ISM Manufacturing PMI bei 55.4 (Quelle: ISM, Datenstand: Dezember 2026)",
            "Realzins (10Y TIPS) bei 2.86 % (Quelle: FRED DFII10, Datenstand: 2026-12-22)",
        ],
        "counter_evidence": [
            "Edelmetall-Futures unter EMA200/WMA200 (Gold Future (GC=F) bei 3607.30, Silber Future (SI=F) bei 40.98)",
            "Energie-ETF (XLE) 3M-Relative-Stärke bei +4.63 % (Quelle: Alpaca Adjustment.ALL, Datenstichtag: 2026-12-24)",
        ],
        "confidence": "mittel",
        "confirm_triggers": ["Anhaltende Stärke bei Energie- und Rohstoff-Futures"],
        "invalidate_triggers": ["Einbruch von Rohöl- und Industriemetallpreisen unter ihre jeweiligen 200-Tage-Durchschnitte"],
        "event_dependencies": ["FOMC_DECISION"],
        "asset_classes": ["Energie/Rohstoffe", "Aktien/ETFs"],
        "candidates": ["Nucor Corporation (NUE)"],
        "status": "BESTÄTIGT",
        "replaced_by": None,
        "metric_snapshot": {},
        "created_at": "2026-11-23T05:06:04+00:00",
        "active": True,
        "last_seen_at": "2026-12-27T06:47:40+00:00",
    }
    register_path = tmp_path / ".trading_radar_thesen.json"
    register_path.write_text(
        json.dumps({
            "schema_version": 1,
            "updated_at": "2026-12-25T13:04:26+00:00",
            "theses": [thesis],
        }, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    report_thesis = dict(thesis)
    report_thesis["updated_at"] = "2026-12-27T06:12:24+00:00"
    report_json = {
        "data_cutoff": "2026-12-27T06:12:24+00:00",
        "theses": [report_thesis],
    }
    report = f"""1. Gesamtmarkt und Marktregime
Wichtigste Gegenbelege: positive 3M-Relative-Stärke im Energie-ETF (XLE) bei +4.63 % (Quelle: Alpaca Adjustment.ALL, Datenstichtag: 2026-12-24).

2. Relative Stärke und Kapitalrotation
Relative-Stärke-Matrix
- Energie-ETF (XLE) 1M-RS +0.11%; 3M-RS +4.63% (Quelle: Alpaca Adjustment.ALL; Datenstichtag: 2026-12-24)

3. Thesen, Szenarien und Vorschau
Wichtigste Gegenbelege: Energie-ETF (XLE) 3M-Relative-Stärke bei +4.63 %.
```TRADING_RADAR_THESEN_JSON
{json.dumps(report_json, ensure_ascii=False, indent=2)}
```

4. Technische Kandidaten und Trading
Keine bestätigten Setups.

5. Portfolio-Auswirkung
Keine neue Portfolioauswirkung.
"""

    repaired, result = radar._trading_radar_post_render_sector_rs_polarity_repair(
        report, register_path, "2026-12-27T06:12:24+00:00"
    )

    block = re.search(
        r"```TRADING_RADAR_THESEN_JSON\s*(\{.*?\})\s*```",
        repaired,
        re.DOTALL,
    )
    assert block
    repaired_thesis = json.loads(block.group(1))["theses"][0]
    persisted_thesis = json.loads(register_path.read_text(encoding="utf-8"))["theses"][0]

    assert result["updated"] is True
    assert repaired_thesis["version"] == 44
    assert any("XLE" in item for item in repaired_thesis["evidence"])
    assert not any("XLE" in item for item in repaired_thesis["counter_evidence"])
    assert persisted_thesis["version"] == 44
    assert any("XLE" in item for item in persisted_thesis["evidence"])
    assert not any("XLE" in item for item in persisted_thesis["counter_evidence"])
    assert "THESENREGISTER-VERGLEICH: PASS" in repaired
    assert "Wichtigste Gegenbelege: positive 3M-Relative-Stärke" not in repaired


def test_dxy_audit_binds_trailing_instrument_source_date_not_nearest_unrelated_m2_date():
    report = (
        "1. Gesamtmarkt und Marktregime\n"
        "Dollar, Liquidität und Volatilität: DXY bei 106.06; "
        "M2-Geldmenge: 23623.4000 Mrd. USD "
        "(Quelle: FRED M2SL, Datenstand: 2026-11-01); "
        "Chicago Fed NFCI: -0.4380 (Quelle: FRED NFCI, Datenstand: 2026-12-18); "
        "VIX bei 14.82 (Quelle: Yahoo Finance (^VIX), Datenstichtag: 2026-12-24). "
        "(Quelle: Yahoo Finance (DX-Y.NYB), Datenstichtag: 2026-12-24)\n"
    )
    audit = build_dxy_validator_input_audit(report)
    observations = audit["dxy_observations"]
    assert len(observations) == 1
    assert observations[0]["value"] == "106.06"
    assert observations[0]["date"] == "2026-12-24"
    assert observations[0]["source"] == "Yahoo Finance (DX-Y.NYB)"


def test_dxy_audit_canonical_binding_passes_when_all_report_occurrences_use_snapshot_date(monkeypatch):
    import pandas as pd
    import trading_radar_data_registry as registry_module

    class FakeRegistry:
        def get(self, key):
            assert key == "trading_radar:canonical_market_snapshot"
            return {
                "record_id": 135,
                "metadata": {
                    "snapshot_sha256": "2d5a1c86c8a7513cdc1ad7181333b4612fb0b10716d2bf5b5c164ccdf55ac37c",
                    "risk_session": "2026-12-24",
                },
            }

        def get_frame(self, key):
            assert key == "market_cache:dataframe:yf:DX-Y.NYB"
            return pd.DataFrame(
                {"Close": [106.05999755859375]},
                index=pd.DatetimeIndex(["2026-12-24"]),
            )

    report = (
        "1. Gesamtmarkt und Marktregime\n"
        "Dollar, Liquidität und Volatilität: DXY bei 106.06; "
        "M2-Geldmenge: 23623.4000 Mrd. USD "
        "(Quelle: FRED M2SL, Datenstand: 2026-11-01); "
        "(Quelle: Yahoo Finance (DX-Y.NYB), Datenstichtag: 2026-12-24)\n"
        "2. Relative Stärke und Kapitalrotation\n"
        "- Zinsen / Dollar: DXY bei 106.06 (Quelle: Yahoo Finance (DX-Y.NYB), Datenstichtag: 2026-12-24).\n"
    )
    monkeypatch.setattr(registry_module, "get_registry", lambda: FakeRegistry())
    audit = build_dxy_validator_input_audit(report)
    binding = audit["canonical_registry_binding"]
    assert binding["status"] == "PASS"
    assert binding["matched_report_observations"] == 2
    assert binding["report_observation_count"] == 2


def test_conflict_gap_uses_its_own_snapshot_cutoff_not_market_regime_cutoff():
    report = """Datenstand UTC: 2026-12-28T06:00:00+00:00
Marktregime-Datenstichtag: 2026-12-24
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->
- Index S&P 500 (^GSPC): NICHT VERFÜGBAR; Status: SOURCE_CONFLICT; Grund: SOURCE_CONFLICT; YF_SOURCE_CLOSE_CONFLICT; Quelle: Yahoo Finance (^GSPC); Datenstichtag: 2026-12-28.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->
"""
    macro = (
        "S&P 500: NICHT VERFÜGBAR | STATUS=DATA_QUALITY_CONFLICT | "
        "SOURCE=^GSPC | REASON=YF_SOURCE_CLOSE_CONFLICT | DATES=unbekannt"
    )
    repaired, findings = suppress_market_index_quality_conflicts(report, macro)
    assert repaired == report
    assert findings == []


def test_conflict_gap_rejects_snapshot_dated_after_report_run():
    report = """Datenstand UTC: 2026-12-28T06:00:00+00:00
Marktregime-Datenstichtag: 2026-12-24
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->
- Index S&P 500 (^GSPC): NICHT VERFÜGBAR; Status: SOURCE_CONFLICT; Grund: SOURCE_CONFLICT; YF_SOURCE_CLOSE_CONFLICT; Quelle: Yahoo Finance (^GSPC); Datenstichtag: 2026-12-29.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->
"""
    macro = (
        "S&P 500: NICHT VERFÜGBAR | STATUS=DATA_QUALITY_CONFLICT | "
        "SOURCE=^GSPC | REASON=YF_SOURCE_CLOSE_CONFLICT | DATES=unbekannt"
    )
    _, findings = suppress_market_index_quality_conflicts(report, macro)
    assert len(findings) == 1
    assert "ohne prüfbaren DATES-Wert" in findings[0]
