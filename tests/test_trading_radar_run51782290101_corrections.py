"""Root-cause regressions for Run 51782290101 (OHLCV intentionally excluded)."""

from pathlib import Path

import Trading_Radar_Alleinauswertung as radar
from trading_radar_quality_repairs import (
    build_dxy_validator_input_audit,
    synchronize_authoritative_macro_indicator_claims,
    reconcile_sector_rs_evidence_polarity,
    suppress_market_index_quality_conflicts,
    synchronize_authoritative_tips_claims,
)
from trading_radar_neuauswertung import audit_market_first_content
from trading_radar_thesen import synchronize_report_versions


MACRO = """Fed Funds Effective Rate: 4.14 | Datenstand=2026-12-22 | STATUS=REAL | SOURCE=https://api.stlouisfed.org/fred/series/observations
M2: 23623.4000 | Datenstand=2026-11-01 | STATUS=REAL | SOURCE=https://api.stlouisfed.org/fred/series/observations
Chicago Fed NFCI: -0.4330 | Datenstand=2026-12-11 | STATUS=REAL | SOURCE=https://api.stlouisfed.org/fred/series/observations
"""


def test_dxy_audit_uses_public_headings_and_instrument_bound_source_metadata():
    report = """1. Gesamtmarkt und Marktregime
1. [NEU] This numbered delta row is not a section heading.
VIX: 14.82 (Quelle: Yahoo Finance (^VIX), Datenstichtag: 2026-12-24); DXY: 106.06.
DXY (DX-Y.NYB) 106.06 (Quelle: Yahoo Finance (DX-Y.NYB), Datenstichtag: 2026-12-24).
2. Relative Stärke und Kapitalrotation
US-Dollar-Index DXY (DX-Y.NYB): 106.06 (Quelle: Yahoo Finance (DX-Y.NYB), Datenstichtag: 2026-12-24).
3. Thesen, Szenarien und Vorschau
"""
    audit = build_dxy_validator_input_audit(report)
    rows = audit["dxy_observations"]
    assert len(rows) == 2
    assert [row["section"] for row in rows] == [
        "1. Gesamtmarkt und Marktregime",
        "2. Relative Stärke und Kapitalrotation",
    ]
    assert all(row["instrument"] == "DX-Y.NYB" for row in rows)
    assert all(row["source"] == "Yahoo Finance (DX-Y.NYB)" for row in rows)
    assert all(row["date"] == "2026-12-24" for row in rows)


def test_authoritative_macro_values_and_regime_date_are_bound_without_touching_history():
    report = """1. Gesamtmarkt und Marktregime
Wichtigste Veränderungen seit dem letzten Bericht:
1. [GEÄNDERT] Fed Funds Effective Rate (Vorher: 3.89% -> Nachher: 4.14%).
Stärkste Belege: aktuelle Daten.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->
- Gemeinsamer abgeschlossener Datenstichtag 2026-12-24.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->
Zinsen und Renditen: Fed Funds Effective Rate: 3.8900 % (Quelle: Federal Reserve, Datenstichtag: 2026-12-22).
Dollar, Liquidität und Volatilität: M2-Geldmenge: 23532.8000 Mrd. USD (Quelle: Federal Reserve, Datenstichtag: 2026-12-11); Chicago Fed NFCI: -0.4070 (Quelle: Chicago Fed, Datenstichtag: 2026-12-11).
Marktregime: Restriktiv (Datenstichtag: 2026-12-16).
2. Relative Stärke und Kapitalrotation
"""
    updated, findings = synchronize_authoritative_macro_indicator_claims(report, MACRO)
    assert findings == []
    assert "Fed Funds Effective Rate: 4.1400 % (Quelle: FRED DFF, Datenstand: 2026-12-22)" in updated
    assert "M2-Geldmenge: 23623.4000 Mrd. USD (Quelle: FRED M2SL, Datenstand: 2026-11-01)" in updated
    assert "Chicago Fed NFCI: -0.4330 (Quelle: FRED NFCI, Datenstand: 2026-12-11)" in updated
    assert "Marktregime: Restriktiv (Datenstichtag: 2026-12-24)" in updated
    # The predecessor comparison remains historical and untouched.
    assert "Vorher: 3.89% -> Nachher: 4.14%" in updated


def test_authoritative_macro_sync_fails_closed_for_non_real_source_rows():
    report = "Fed Funds Effective Rate: 3.89 % (Quelle: Federal Reserve, Datenstichtag: 2026-12-22).\n"
    proxy = MACRO.replace("STATUS=REAL", "STATUS=PROXY", 1)
    updated, findings = synchronize_authoritative_macro_indicator_claims(report, proxy)
    assert updated == report
    assert any("EFFR-Synchronisierung gesperrt" in item for item in findings)


def test_tips_parser_accepts_series_qualified_plural_current_claim():
    claim = (
        "Die Realzinsen (10Y TIPS, Serie: FRED: DFII10) verzeichnen einen Wert von "
        "2.86 % (Quelle: FRED DFII10, Datenstand: 2026-12-22)."
    )
    assert radar._trading_radar_tips_real_yield_values(claim) == [2.86]
    assert radar._trading_radar_kennzahlwerte(claim, "US10Y_TIPS_REAL_YIELD") == [2.86]
    previous = "Zinsen und Renditen: Realzins 10Y TIPS bei 2.86 % (Quelle: FRED DFII10, Datenstand: 2026-12-22)."
    assert radar._trading_radar_numerik_in_vorbericht_belegt(
        claim, previous, "US10Y_TIPS_REAL_YIELD"
    )
    changed_previous = previous.replace("2.86 %", "2.80 %")
    assert not radar._trading_radar_numerik_in_vorbericht_belegt(
        claim, changed_previous, "US10Y_TIPS_REAL_YIELD"
    )


def test_tips_final_validator_accepts_balanced_outer_claim_parenthesis_before_fred_source():
    report = """1. Gesamtmarkt und Marktregime
Marktregime-Datenstichtag: 2026-12-24
- Risikotreiber: Fortgesetztes restriktives Zinsumfeld (Realzins bei 2.86 %) (Quelle: FRED DFII10, Datenstand: 2026-12-22) und Volatilität.
2. Relative Stärke und Kapitalrotation
"""
    macro = (
        "Realzins 10Y TIPS: 2.86 | Datenstand=2026-12-22 | STATUS=REAL_CACHED | "
        "SERIES_ID=DFII10 | SOURCE=https://api.stlouisfed.org/fred/series/observations"
    )
    assert radar._trading_radar_validate_tips_real_yield_against_macro_source(
        report, macro
    ) == []


def test_tips_macro_retry_parser_accepts_series_qualified_verzeichnen_phrase():
    claim = (
        "Kurzbegründung: Die Realzinsen (10Y TIPS, Serie: FRED: DFII10) "
        "verzeichnen einen Wert von 2.86 % (Quelle: FRED DFII10, Datenstand: 2026-12-22)."
    )
    source = (
        "Realzins 10Y TIPS: 2.86 | Datenstand=2026-12-22 | STATUS=REAL_CACHED | "
        "SERIES_ID=DFII10 | SOURCE=https://api.stlouisfed.org/fred/series/observations"
    )
    repaired, findings = radar._gemini_radar_macro_tips_provenance_repair(claim, source)
    assert findings == []
    assert "2.86 % (Quelle: FRED DFII10, Datenstand: 2026-12-22)" in repaired


def test_run1480_actual_report_tips_real_cached_source_is_accepted():
    report_path = (
        Path(__file__).parent / "fixtures" / "run1480"
        / "Trading_Radar_2026-12-28_NICHT_FINAL.txt"
    )
    report = report_path.read_text(encoding="utf-8")
    macro = (
        "Realzins 10Y TIPS: 2.86 | Datenstand=2026-12-22 | STATUS=REAL_CACHED | "
        "SOURCE=https://api.stlouisfed.org/fred/series/observations?series_id=DFII10"
    )
    assert radar._trading_radar_validate_tips_real_yield_against_macro_source(
        report, macro
    ) == []


def test_source_conflict_enum_survives_final_entity_name_normalization():
    report = (
        "- Index S&P 500 (^GSPC): NICHT VERFÜGBAR; "
        "Status: SOURCE_CONFLICT; Grund: YF_SOURCE_CLOSE_CONFLICT.\n"
    )
    normalized = radar._trading_radar_name_ticker_normalisieren(report, {})
    assert "Status: SOURCE_CONFLICT" in normalized
    assert "Grund: YF_SOURCE_CLOSE_CONFLICT" in normalized
    assert "Name nicht aufgelöst (SOURCE_CONFLICT)" not in normalized


def test_final_public_dxy_sync_rebinds_stale_section_two_and_portfolio_provenance():
    report = """1. Gesamtmarkt und Marktregime
Wichtigste Veränderungen seit dem letzten Bericht:
Stärkste Belege: keine.
DXY: 106.06 (Quelle: Yahoo Finance (DX-Y.NYB), Datenstichtag: 2026-12-22).
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->
- Gemeinsamer abgeschlossener Datenstichtag 2026-12-24.
- Volatilität VIX: 14.82 | Datenstichtag: 2026-12-24
- Dollar-Proxy DXY (DX-Y.NYB): 106.06 | Datenstichtag: 2026-12-24
- US-10J-Rendite (^TNX): 5.03% | Datenstichtag: 2026-12-24
- Marktbreite Sektor-ETFs SMA50: 7/11
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->
2. Relative Stärke und Kapitalrotation
Zinsen / Dollar: Fed Funds Rate bei 3.8900 % (Quelle: Federal Reserve, Datenstichtag: 2026-12-22), DXY bei 106.06 (Quelle: Yahoo Finance, Datenstichtag: 2026-12-22). (Quelle: Yahoo Finance (DX-Y.NYB), Datenstichtag: 2026-12-22)
3. Thesen, Szenarien und Vorschau
Thesen.
4. Technische Kandidaten und Trading
Keine Kandidaten.
5. Portfolio-Auswirkung
DXY bei 106.06 (Quelle: Yahoo Finance, Datenstichtag: 2026-12-22).
"""
    updated, findings = radar._trading_radar_five_part_live_market_summary_synchronisieren(report)
    assert findings == []
    assert "DXY bei 106.06 (Quelle: Yahoo Finance (DX-Y.NYB), Datenstichtag: 2026-12-24)" in updated
    assert "DXY bei 106.06 (Quelle: Yahoo Finance, Datenstichtag: 2026-12-22)" not in updated
    audit = build_dxy_validator_input_audit(updated)
    assert audit["dxy_observations"]
    assert all(item["date"] == "2026-12-24" for item in audit["dxy_observations"])


def test_market_first_accepts_measured_breadth_when_sp500_gap_is_explicit():
    # The S&P gap and measured breadth are separate facts in one combined field.
    from tests.test_trading_radar_market_first import _five_part_market_first_report

    report = _five_part_market_first_report().replace(
        "Indizes und Marktbreite: S&P 500 1M +1,0%; Marktbreite 5/11.",
        "Indizes/Marktbreite: S&P 500 NICHT VERFÜGBAR (DATA_QUALITY_CONFLICT); "
        "Marktbreite SMA50 7/11 (63,6%; Coverage 11/11; Status REAL).",
    )
    findings = audit_market_first_content(report)
    assert not any("Indizes/Marktbreite" in item for item in findings)


def test_dxy_evidence_audit_is_written_after_public_readback_not_legacy_gate():
    source = Path("Trading_Radar_Alleinauswertung.py").read_text(encoding="utf-8")
    legacy_gate = source.index("final_report_gate_findings = validate_trading_radar_report(")
    final_audit = source.index("_trading_radar_persist_dxy_validator_input_audit(persisted_report_text)")
    assert legacy_gate < final_audit
    assert "build_dxy_validator_input_audit(report_text)" in source


def test_positive_xle_rs_is_moved_from_counter_to_supporting_evidence_for_energy_thesis():
    report = """1. Gesamtmarkt und Marktregime
Stärkste Belege: ISM PMI bei 55.4.
Wichtigste Gegenbelege: Schwäche bei Edelmetallen sowie positive 3M-Relative-Stärke im Energie-ETF (XLE) bei +4.63 % (Quelle: Alpaca Adjustment.ALL, Datenstichtag: 2026-12-24).
2. Relative Stärke und Kapitalrotation
Relative-Stärke-Matrix
Gemeinsamer Datenstichtag: 2026-12-24
- Energie-ETF (XLE) 1M-RS +0.11%; 3M-RS +4.63% (Quelle: Alpaca Adjustment.ALL; Datenstichtag: 2026-12-24)
3. Thesen, Szenarien und Vorschau
Thesis ID: energy_infrastructure
Thesen-Name: Energie und Infrastruktur
These: Anhaltend robuste Energiepreise stützen physische Infrastruktur und Grundstoffe.
Belege: ISM PMI bei 55.4.
Gegenbelege: Schwäche bei Edelmetallen; Energie-ETF (XLE) 3M-Relative-Stärke bei +4.63 % (Quelle: Alpaca Adjustment.ALL, Datenstichtag: 2026-12-24)
```TRADING_RADAR_THESEN_JSON
{
  "data_cutoff": "2026-12-24T00:00:00+00:00",
  "theses": [
    {
      "thesis_id": "energy_infrastructure",
      "version": 1,
      "status": "BESTÄTIGT",
      "thesis": "Anhaltend robuste Energiepreise stützen physische Infrastruktur und Grundstoffe.",
      "evidence": ["ISM PMI bei 55.4"],
      "counter_evidence": ["Schwäche bei Edelmetallen", "Energie-ETF (XLE) 3M-Relative-Stärke bei +4.63 % (Quelle: Alpaca Adjustment.ALL, Datenstichtag: 2026-12-24)"]
    }
  ]
}
```
Thesenregister – kompakte Übersicht:
- Thesen-ID: energy_infrastructure | Version: 1 | Status: BESTÄTIGT | Konfidenz: mittel
  - These: Anhaltend robuste Energiepreise stützen physische Infrastruktur und Grundstoffe.
  - Belege: ISM PMI bei 55.4
  - Gegenbelege: Schwäche bei Edelmetallen; Energie-ETF (XLE) 3M-Relative-Stärke bei +4.63 %
4. Technische Kandidaten und Trading
5. Portfolio-Auswirkung
"""
    updated = reconcile_sector_rs_evidence_polarity(report)
    assert updated != report
    import json
    import re
    block = re.search(r"(?is)```TRADING_RADAR_THESEN_JSON\s*\n(.*?)\n```", updated)
    payload = json.loads(block.group(1))
    thesis = payload["theses"][0]
    assert any("XLE" in item for item in thesis["evidence"])
    assert not any("XLE" in item for item in thesis["counter_evidence"])
    assert "XLE" in next(line for line in updated.splitlines() if line.startswith("Stärkste Belege:"))
    assert "XLE" not in next(line for line in updated.splitlines() if line.startswith("Wichtigste Gegenbelege:"))
    synchronized = synchronize_report_versions(
        updated, {"thesis_versions": [{"thesis_id": "energy_infrastructure", "version": 1}]}
    )
    synchronized = radar.synchronize_authoritative_sector_rs_claims(synchronized)
    assert "Belege: ISM PMI bei 55.4; Energie-ETF (XLE)" in synchronized
    assert "Gegenbelege: Schwäche bei Edelmetallen" in synchronized
    assert "Gegenbelege: Schwäche bei Edelmetallen; Energie-ETF (XLE)" not in synchronized
    compact = synchronized.split("Thesenregister – kompakte Übersicht:", 1)[1]
    assert "- Belege: ISM PMI bei 55.4; Energie-ETF (XLE)" in compact
    assert "- Gegenbelege: Schwäche bei Edelmetallen; Energie-ETF (XLE)" not in compact
    assert "Sektor-RS-Belege:" not in compact


def test_xle_polarity_reconciliation_does_not_infer_when_thesis_direction_is_ambiguous():
    report = """1. Gesamtmarkt und Marktregime
2. Relative Stärke und Kapitalrotation
Relative-Stärke-Matrix
Gemeinsamer Datenstichtag: 2026-12-24
- Energie-ETF (XLE) 1M-RS +0.11%; 3M-RS +4.63% (Quelle: Alpaca Adjustment.ALL; Datenstichtag: 2026-12-24)
3. Thesen, Szenarien und Vorschau
Thesis ID: energy_neutral
Thesen-Name: Energiebeobachtung
These: Energiepreise entwickeln sich uneinheitlich.
```TRADING_RADAR_THESEN_JSON
{"theses":[{"thesis_id":"energy_neutral","status":"BESTÄTIGT","thesis":"Energiepreise entwickeln sich uneinheitlich.","evidence":[],"counter_evidence":["Energie-ETF (XLE) 3M-Relative-Stärke bei +4.63 %"]}]}
```
4. Technische Kandidaten und Trading
5. Portfolio-Auswirkung
"""
    assert reconcile_sector_rs_evidence_polarity(report) == report


def test_sp500_unknown_conflict_dates_are_accepted_only_with_exact_dated_source_conflict_gap():
    report = """1. Gesamtmarkt und Marktregime
Marktregime-Datenstichtag: 2026-12-24
Indizes/Marktbreite: S&P 500 NICHT VERFÜGBAR (YF_SOURCE_CLOSE_CONFLICT); Marktbreite SMA50 7/11.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->
- Index S&P 500 (^GSPC): letzter Schluss NICHT VERFÜGBAR; 1M NICHT VERFÜGBAR (Grund=YF_SOURCE_CLOSE_CONFLICT); 3M NICHT VERFÜGBAR (Grund=YF_SOURCE_CLOSE_CONFLICT); Datenstichtag: 2026-12-24; Quelle: Yahoo Finance (^GSPC); Status: SOURCE_CONFLICT; Grund: SOURCE_CONFLICT; Datenlücke: widersprüchliche Yahoo-Beobachtungen.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->
2. Relative Stärke und Kapitalrotation
"""
    macro = (
        "S&P 500: NICHT VERFÜGBAR | STATUS=DATA_QUALITY_CONFLICT | SOURCE=^GSPC | "
        "REASON=YF_SOURCE_CLOSE_CONFLICT | DATES=unbekannt\n"
    )
    assert suppress_market_index_quality_conflicts(report, macro) == (report, [])
    stale_numeric = report.replace(
        "Indizes/Marktbreite: S&P 500 NICHT VERFÜGBAR",
        "Indizes/Marktbreite: S&P 500 (^GSPC) bei 6930.00 Punkte",
    )
    updated, findings = suppress_market_index_quality_conflicts(stale_numeric, macro)
    assert updated == stale_numeric
    assert any("ohne prüfbaren DATES-Wert" in item for item in findings)


def test_name_ticker_normalizer_preserves_source_authored_live_snapshot_byte_for_byte(tmp_path):
    source_csv = tmp_path / "candidates.csv"
    source_csv.write_text("Ticker,Name\nNUE,Nucor Corporation\n", encoding="utf-8")
    snapshot = """<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->
- Index S&P 500 (^GSPC): NICHT VERFÜGBAR; 1M NICHT VERFÜGBAR (Grund=YF_SOURCE_CLOSE_CONFLICT); 3M NICHT VERFÜGBAR (Grund=YF_SOURCE_CLOSE_CONFLICT); Datenstichtag: 2026-12-24; Quelle: Yahoo Finance (^GSPC); Status: SOURCE_CONFLICT; Grund: SOURCE_CONFLICT.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->"""
    report = snapshot + "\nPortfolio evidence: NUE outperformed.\n"
    normalized = radar._trading_radar_name_ticker_normalisieren(
        report, {"candidates": str(source_csv)}
    )
    assert snapshot in normalized
    assert "Nucor Corporation (NUE) outperformed" in normalized


def test_tips_synchronizer_does_not_overwrite_dxy_date_on_shared_current_line():
    macro = (
        "Realzins 10Y TIPS: 2.86 | Datenstand=2026-12-22 | STATUS=REAL | "
        "SOURCE=https://api.stlouisfed.org/fred/series/observations\n"
    )
    report = """Marktregime-Datenstichtag: 2026-12-24
Die Realzinsen (10Y TIPS, Serie: FRED: DFII10) verzeichnen einen Wert von 2.86 % (Quelle: FRED DFII10, Datenstand: 2026-12-22), DXY bei 106.06 (Quelle: Yahoo Finance (DX-Y.NYB), Datenstichtag: 2026-12-24).
"""
    updated, findings = synchronize_authoritative_tips_claims(report, macro)
    assert findings == []
    assert "FRED DFII10, Datenstand: 2026-12-22" in updated
    assert "verzeichnen einen Wert von 2.86 %" in updated
    assert "DXY bei 106.06 (Quelle: Yahoo Finance (DX-Y.NYB), Datenstichtag: 2026-12-24)" in updated


def test_dxy_sync_does_not_rewrite_a_distinct_vix_yahoo_annotation_on_same_line():
    report = """1. Gesamtmarkt und Marktregime
Wichtigste Veränderungen seit dem letzten Bericht:
Stärkste Belege: keine.
DXY: 106.06 (Quelle: Yahoo Finance (DX-Y.NYB), Datenstichtag: 2026-12-24).
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->
- Gemeinsamer abgeschlossener Datenstichtag 2026-12-24.
- Volatilität VIX: 14.82 | Datenstichtag: 2026-12-24
- Dollar-Proxy DXY (DX-Y.NYB): 106.06 | Datenstichtag: 2026-12-24
- US-10J-Rendite (^TNX): 5.03% | Datenstichtag: 2026-12-24
- Marktbreite Sektor-ETFs SMA50: 7/11
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->
2. Relative Stärke und Kapitalrotation
DXY bei 106.06 (Quelle: Yahoo Finance, Datenstichtag: 2026-12-22); VIX bei 14.82 (Quelle: Yahoo Finance (^VIX), Datenstichtag: 2026-12-22).
3. Thesen, Szenarien und Vorschau
Thesen.
4. Technische Kandidaten und Trading
Keine Kandidaten.
5. Portfolio-Auswirkung
DXY bei 106.06 (Quelle: Yahoo Finance, Datenstichtag: 2026-12-22).
"""
    updated, findings = radar._trading_radar_five_part_live_market_summary_synchronisieren(report)
    assert findings == []
    assert "DXY bei 106.06 (Quelle: Yahoo Finance (DX-Y.NYB), Datenstichtag: 2026-12-24)" in updated
    assert "VIX bei 14.82 (Quelle: Yahoo Finance (^VIX), Datenstichtag: 2026-12-22)" in updated


def test_macro_sync_does_not_borrow_tips_source_when_effr_citation_is_missing():
    report = """1. Gesamtmarkt und Marktregime
Stärkste Belege: aktuelle Daten.
Fed Funds Effective Rate: 3.8900 % Realzins 10Y TIPS bei 2.86 % (Quelle: FRED DFII10, Datenstand: 2026-12-22).
"""
    updated, findings = synchronize_authoritative_macro_indicator_claims(report, MACRO)
    assert findings == []
    assert (
        "Fed Funds Effective Rate: 4.1400 % "
        "(Quelle: FRED DFF, Datenstand: 2026-12-22) Realzins"
    ) in updated
    assert "Realzins 10Y TIPS bei 2.86 % (Quelle: FRED DFII10, Datenstand: 2026-12-22)" in updated


def test_structured_thesis_evidence_keeps_tips_and_sector_rs_provenance_separate():
    report = """2. Relative Stärke und Kapitalrotation
Gemeinsamer Datenstichtag: 2026-12-24
Relative-Stärke-Matrix
- Energie-ETF (XLE) 1M-RS +0.11%; 3M-RS +4.63% (Quelle: Alpaca Adjustment.ALL; Datenstichtag: 2026-12-24)
3. Thesen, Szenarien und Vorschau
Belege: Realzins 10Y TIPS bei 2.86 % (Quelle: FRED DFII10, Datenstand: 2026-12-22); Energie-ETF (XLE) 3M-Relative-Stärke bei +4.00 % (Quelle: Alpaca, Datenstichtag: 2026-12-22)
"""
    updated = radar.synchronize_authoritative_sector_rs_claims(report)
    evidence = next(line for line in updated.splitlines() if line.startswith("Belege:"))
    assert "FRED DFII10, Datenstand: 2026-12-22" in evidence
    assert "XLE) 3M-Relative-Stärke bei +4.63 %" in evidence
    assert "Quelle: Alpaca Adjustment.ALL, Datenstichtag: 2026-12-24" in evidence
    assert "Sektor-RS-Belege:" not in updated
