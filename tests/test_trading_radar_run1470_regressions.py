"""Regression coverage for the Run #1470 report-gate blockers."""


def test_duplicate_market_breadth_labels_collapse_to_one_snapshot_and_register_rs(tmp_path, monkeypatch):
    import pandas as pd
    from trading_radar_market_first import append_live_market_snapshot
    from trading_radar_data_registry import TradingRadarDataRegistry

    monkeypatch.setenv("TRADING_RADAR_DATA_REGISTRY_PATH", str(tmp_path / "registry.sqlite"))
    symbols = [
        "^GSPC", "^IXIC", "^RUT", "^VIX", "DX-Y.NYB", "^TNX", "TLT",
        "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY",
        "SPY", "VGK", "EEM", "EWJ", "GLD", "SLV", "USO", "UUP", "BTC-USD",
    ]
    index = pd.bdate_range("2026-08-01", "2026-12-15")
    columns = pd.MultiIndex.from_product([symbols, ["Close"]])
    data = pd.DataFrame({
        column: [100.0 + offset * 0.1 for offset in range(len(index))]
        for column in columns
    }, index=index)
    for symbol in symbols:
        data[(symbol, "Adj Close")] = data[(symbol, "Close")].copy()
    report = (
        "### 1. Trading-Radar\n"
        "Indizes und Marktbreite: veralteter doppelter Marktfeldblock.\n"
        "Indizes/Marktbreite: zweiter veralteter Marktfeldblock.\n"
        "Dollar/Liquidität/Volatilität: Liquiditätslage wird beobachtet.\n"
        "### 2. Thesen-Update\nThese.\n"
        "### 4. Assetklassenvergleich\nVergleich.\n"
        "### 5. Technische Kandidaten\nKeine Kandidaten.\n"
    )

    result, findings = append_live_market_snapshot(
        report,
        fetcher=lambda requested: data,
        as_of_time="2026-12-15T23:00:00+00:00",
    )

    assert findings == []
    assert result.count("Indizes/Marktbreite:") == 1
    assert result.count("TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START") == 1
    assert "Relative-Stärke-Matrix" in result
    registry = TradingRadarDataRegistry(tmp_path / "registry.sqlite")
    assert registry.get("trading_radar:canonical_market_snapshot") is not None
    assert registry.get("trading_radar:derived:rs_and_breadth") is not None


def test_macro_gate_accepts_canonical_block_at_end_of_section_without_snapshot_marker():
    import trading_radar_report_gate as gate

    report = """## 1. Gesamtmarkt und Marktregime
MAKROPHASE
Status: NICHT EINDEUTIG
Phase:
Sonderzustand: KEINER
Übergang nach:
Kurzbegründung: Die verfügbaren Konjunktur- und Marktdaten erlauben keine eindeutige Phasenzuordnung.
Stützende Evidenz: ISM Manufacturing PMI 55.4 (Quelle: ISM, Datenstand: Dezember 2026).
Gegenbelege: Restriktive Realzinsen (Quelle: FRED DFII10, Datenstand: 2026-12-22).
Datenlücken und Revisionen: Die Phasenzuordnung bleibt uneindeutig.
Makro-Datenpaket-Gate: FREIGEGEBEN
Makrophasen-Gate: GESPERRT

Indizes/Marktbreite: Snapshot-Zusammenfassung.
## 2. Relative Stärke und Kapitalrotation
Sektoren (SPY-relative Verhältnis-RS):
- Energie-ETF (XLE) 1M-RS +1.0%; 3M-RS +2.0%
"""

    assert gate._validate_five_part_macro_gate_coherence(report, require_macro=True) == []


def test_sp500_source_conflict_replaces_delta_current_value_but_preserves_predecessor():
    from trading_radar_quality_repairs import suppress_market_index_quality_conflicts

    report = """Marktregime-Datenstichtag: 2026-12-24
Wichtigste Veränderungen seit dem letzten Bericht:
1. [GEÄNDERT] S&P 500 Index (^GSPC) Schlusskurs 6974.08 Punkte (Vorher: 6984.58 → Nachher: 6974.08).
Stärkste Belege:
- Marktdaten werden ausschließlich aus dem gemeinsamen Snapshot übernommen.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->
- Index S&P 500 (^GSPC): NICHT VERFÜGBAR; 1M NICHT VERFÜGBAR (Grund=YF_SOURCE_CLOSE_CONFLICT); 3M NICHT VERFÜGBAR (Grund=YF_SOURCE_CLOSE_CONFLICT); Datenstichtag: 2026-12-24; Quelle: Yahoo Finance (^GSPC); Status: SOURCE_CONFLICT; Grund: SOURCE_CONFLICT; YF_SOURCE_CLOSE_CONFLICT.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->
"""
    macro = (
        "S&P 500: NICHT VERFÜGBAR | SOURCE=^GSPC | STATUS=DATA_QUALITY_CONFLICT | "
        "REASON=YF_SOURCE_CLOSE_CONFLICT | DATES=NICHT VERFÜGBAR\n"
    )

    updated, findings = suppress_market_index_quality_conflicts(report, macro)
    delta = next(line for line in updated.splitlines() if "S&P 500 Index (^GSPC)" in line)
    assert findings == []
    assert "Vorher: 6984.58" in delta
    assert "Nachher: NICHT VERFÜGBAR (DATA_QUALITY_CONFLICT)" in delta
    assert "Schlusskurs 6974.08" not in delta


def test_five_part_live_sync_removes_duplicate_tnx_snapshot_from_rates_line():
    import Trading_Radar_Alleinauswertung as production
    from trading_radar_report_gate import extract_us10y_observations

    report = """1. Gesamtmarkt und Marktregime
Wichtigste Veränderungen seit dem letzten Bericht:
1. Keine neue Veränderung.
Stärkste Belege:
Zinsen/Renditen: US-10J-Rendite (US 10Y Treasury Yield (^TNX)): 4.89% (Quelle: Yahoo Finance (^TNX), Datenstichtag: 2026-12-16) | Live-Snapshot (^TNX): US-10J-Rendite (^TNX): 4.89% | Quelle: Yahoo Finance (^TNX); Datenstichtag: 2026-12-16.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->
- US-10J-Rendite (^TNX): 5.03% | Quelle: Yahoo Finance (^TNX); Abrufzeit: 2026-12-25T21:42:20+00:00; Datenstichtag: 2026-12-24; Einheit: %.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->
2. Relative Stärke und Kapitalrotation
Zinsen / Dollar: unverändert.
"""

    updated, findings = production._trading_radar_five_part_live_market_summary_synchronisieren(report)
    rates_line = next(line for line in updated.splitlines() if line.startswith("Zinsen/Renditen:"))
    assert findings == []
    assert "5.03%" in rates_line
    assert "Datenstichtag: 2026-12-24" in rates_line
    assert "Live-Snapshot (^TNX)" not in rates_line
    assert len(extract_us10y_observations(rates_line)) == 1


def test_five_part_gate_accepts_only_explicit_non_numeric_sp500_conflict_delta():
    from trading_radar_report_gate import _validate_five_part_live_market_delta_consistency

    report = """1. Gesamtmarkt und Marktregime
Wichtigste Veränderungen seit dem letzten Bericht:
1. [GEÄNDERT] S&P 500 Index (^GSPC) Schlusskurs NICHT VERFÜGBAR (DATA_QUALITY_CONFLICT) Punkte (Vorher: 6984.58 → Nachher: NICHT VERFÜGBAR (DATA_QUALITY_CONFLICT)).
Stärkste Belege:
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->
- Index S&P 500 (^GSPC): NICHT VERFÜGBAR; 1M NICHT VERFÜGBAR (Grund=YF_SOURCE_CLOSE_CONFLICT); 3M NICHT VERFÜGBAR (Grund=YF_SOURCE_CLOSE_CONFLICT); Datenstichtag: 2026-12-24; Quelle: Yahoo Finance (^GSPC); Status: SOURCE_CONFLICT; Grund: SOURCE_CONFLICT.
- Dollar-Proxy DXY (DX-Y.NYB): 106.06 | Datenstichtag: 2026-12-24
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->
2. Relative Stärke und Kapitalrotation
"""

    findings = _validate_five_part_live_market_delta_consistency(report)
    assert not any("[GEÄNDERT]-Delta für S&P 500" in item for item in findings), findings
    assert not any("numerischer aktueller Delta-/Nachher-Wert ist unzulässig" in item for item in findings), findings
