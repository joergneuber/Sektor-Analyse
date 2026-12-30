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


def test_market_first_package_is_captured_before_gemini_and_reused_without_second_pull(tmp_path, monkeypatch):
    import json
    import pytest
    import pandas as pd
    import Trading_Radar_Alleinauswertung as production
    from trading_radar_data_registry import TradingRadarDataRegistry

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(
        "TRADING_RADAR_DATA_REGISTRY_PATH", str(tmp_path / "registry.sqlite")
    )
    symbols = [
        "^GSPC", "^IXIC", "^RUT", "^VIX", "DX-Y.NYB", "^TNX", "TLT",
        "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU",
        "XLV", "XLY", "SPY", "VGK", "EEM", "EWJ", "GLD", "SLV", "USO",
        "UUP", "BTC-USD",
    ]
    index = pd.bdate_range("2026-08-01", "2026-12-24")
    columns = pd.MultiIndex.from_product([symbols, ["Close", "Adj Close"]])
    data = pd.DataFrame(
        {column: [100.0 + offset * 0.1 for offset in range(len(index))]
         for column in columns}, index=index,
    )
    source_meta = {
        symbol: {
            "provider": "Alpaca" if symbol in {"SPY", "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY"} else "Yahoo Finance",
            "observation_timestamp": index[-1].isoformat(),
            "retrieved_at_utc": "2026-12-24T22:00:00+00:00",
        }
        for symbol in symbols
    }
    data.attrs.update({
        "trading_radar_market_source": "Yahoo Finance + Alpaca Adjustment.ALL",
        "trading_radar_market_symbols_requested": symbols,
        "trading_radar_market_symbols_accepted": symbols,
        "trading_radar_market_symbols_rejected": [],
        "trading_radar_adjusted_panel_provider": "Alpaca",
        "trading_radar_adjusted_panel_adjustment": "ALL",
        "trading_radar_adjusted_panel_feed": "IEX",
        "trading_radar_adjusted_panel_symbols": [
            "SPY", "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP",
            "XLRE", "XLU", "XLV", "XLY",
        ],
        "trading_radar_source_metadata_by_symbol": source_meta,
        "trading_radar_feed_retrieved_at_utc": {
            "Yahoo Finance": "2026-12-24T22:00:00+00:00",
            "Alpaca": "2026-12-24T22:00:00+00:00",
        },
    })
    fetch_calls = []
    monkeypatch.setattr(
        production, "build_shared_market_snapshot_fetchers",
        lambda: {"fetcher": lambda requested: (fetch_calls.append(list(requested)) or data.copy(deep=True))},
    )

    # The fixture contains observations through 2026-12-24. Freeze the
    # validation cutoff to that same completed session; do not make current
    # wall-clock time silently turn a deterministic fixture into stale data.
    result = production._trading_radar_prepare_market_first_package(
        as_of_time="2026-12-24T22:00:00+00:00"
    )

    assert result["capture_status"] == "CAPTURED"
    assert result["package_path"] and result["evidence_path"]
    assert len(fetch_calls) == 1
    package = json.loads((tmp_path / "Trading_Radar_Market_First_Datenpaket.json").read_text())
    assert package["run_id"] == __import__("os").environ.get("GITHUB_RUN_ID")
    assert package["as_of_date"]
    assert package["source_metadata_by_symbol"]["XLE"]["provider"] == "Alpaca"
    assert package["package_validation"]["imputation"] == "NONE"
    assert package["package_validation"]["status"] == "VALIDATED"
    assert package["package_validation"]["feed_timestamp_spread_seconds"] == 0.0
    assert package["package_validation"]["feed_timestamp_ranges_by_provider"]
    assert package["raw_market_data_json"]
    assert package["snapshot_sha256"]
    assert package["package_content_sha256"] == result["package_sha256"]

    # The exact same closure is used by final report rendering; no new fetch.
    frozen = production._TRADING_RADAR_FROZEN_MARKET_FETCHER
    second = frozen(symbols)
    assert not second.empty
    # A subset of the captured universe reuses the same immutable provider
    # result; a symbol outside the captured universe must still fail closed.
    subset = frozen(symbols[:5])
    assert not subset.empty
    with pytest.raises(RuntimeError, match="nicht eingefrorene Symbole"):
        frozen([*symbols, "UNREQUESTED-TEST-SYMBOL"])
    assert len(fetch_calls) == 1
    registry = TradingRadarDataRegistry(tmp_path / "registry.sqlite")
    assert registry.get("trading_radar:canonical_market_snapshot") is not None
    assert registry.get("trading_radar:derived:rs_and_breadth") is not None


def test_market_first_package_marks_missing_symbols_without_imputation(tmp_path, monkeypatch):
    import json
    import pandas as pd
    import Trading_Radar_Alleinauswertung as production

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(
        "TRADING_RADAR_DATA_REGISTRY_PATH", str(tmp_path / "registry.sqlite")
    )
    symbols = ["^GSPC", "^IXIC", "^RUT", "^VIX", "DX-Y.NYB", "^TNX", "TLT",
               "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY",
               "SPY", "VGK", "EEM", "EWJ", "GLD", "SLV", "USO", "UUP", "BTC-USD"]
    index = pd.bdate_range("2026-08-01", "2026-12-24")
    data = pd.DataFrame(
        {(symbol, field): [100.0 + i * 0.1 for i in range(len(index))]
         for symbol in symbols if symbol != "XLE" for field in ("Close", "Adj Close")},
        index=index,
    )
    data.columns = pd.MultiIndex.from_tuples(data.columns)
    data.attrs.update({
        "trading_radar_market_source": "Yahoo Finance + Alpaca Adjustment.ALL",
        "trading_radar_market_symbols_requested": symbols,
        "trading_radar_market_symbols_accepted": [x for x in symbols if x != "XLE"],
        "trading_radar_market_symbols_rejected": [("XLE", "NO_DATA")],
        "trading_radar_adjusted_panel_provider": "Alpaca",
        "trading_radar_adjusted_panel_adjustment": "ALL",
        "trading_radar_adjusted_panel_feed": "IEX",
        "trading_radar_adjusted_panel_symbols": ["SPY", "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY"],
        "trading_radar_source_metadata_by_symbol": {},
        "trading_radar_feed_retrieved_at_utc": {},
    })
    monkeypatch.setattr(production, "build_shared_market_snapshot_fetchers", lambda: {"fetcher": lambda requested: data.copy(deep=True)})

    result = production._trading_radar_prepare_market_first_package()
    package = json.loads((tmp_path / "Trading_Radar_Market_First_Datenpaket.json").read_text())
    assert result["capture_status"] == "CAPTURED"
    assert "XLE" in package["package_validation"]["missing_symbols"]
    assert package["package_validation"]["imputation"] == "NONE"
    assert package["package_validation"]["status"] == "PARTIAL"


def test_failed_market_first_pull_is_not_retried_after_gemini_boundary(tmp_path, monkeypatch):
    import pytest
    import Trading_Radar_Alleinauswertung as production

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(
        "TRADING_RADAR_DATA_REGISTRY_PATH", str(tmp_path / "registry.sqlite")
    )
    calls = []

    def fail_once(_symbols):
        calls.append("pull")
        raise RuntimeError("provider unavailable")

    monkeypatch.setattr(
        production, "build_shared_market_snapshot_fetchers",
        lambda: {"fetcher": fail_once},
    )
    result = production._trading_radar_prepare_market_first_package()
    assert result["capture_status"] == "FAILED"
    assert calls == ["pull"]
    with pytest.raises(RuntimeError, match="erneuter Pull ist im selben Lauf verboten"):
        production._TRADING_RADAR_FROZEN_MARKET_FETCHER([
            "^GSPC", "^IXIC", "^RUT", "^VIX", "DX-Y.NYB", "^TNX", "TLT",
            "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY",
            "SPY", "VGK", "EEM", "EWJ", "GLD", "SLV", "USO", "UUP", "BTC-USD",
        ])
    assert calls == ["pull"]


def test_market_first_package_marks_missing_session_rows_as_gaps(tmp_path, monkeypatch):
    import json
    import pandas as pd
    import Trading_Radar_Alleinauswertung as production

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv(
        "TRADING_RADAR_DATA_REGISTRY_PATH", str(tmp_path / "registry.sqlite")
    )
    symbols = [
        "^GSPC", "^IXIC", "^RUT", "^VIX", "DX-Y.NYB", "^TNX", "TLT",
        "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY",
        "SPY", "VGK", "EEM", "EWJ", "GLD", "SLV", "USO", "UUP", "BTC-USD",
    ]
    index = pd.bdate_range("2026-08-01", "2026-12-24")
    columns = pd.MultiIndex.from_product([symbols, ["Close", "Adj Close"]])
    data = pd.DataFrame(
        {column: [100.0 + offset * 0.1 for offset in range(len(index))]
         for column in columns}, index=index,
    )
    data.loc[pd.Timestamp("2026-12-23"), ("XLE", "Adj Close")] = float("nan")
    source_meta = {
        symbol: {
            "provider": "Alpaca" if symbol in {"SPY", "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY"} else "Yahoo Finance",
            "observation_timestamp": index[-1].isoformat(),
            "retrieved_at_utc": "2026-12-24T22:00:00+00:00",
        }
        for symbol in symbols
    }
    data.attrs.update({
        "trading_radar_market_source": "Yahoo Finance + Alpaca Adjustment.ALL",
        "trading_radar_market_symbols_requested": symbols,
        "trading_radar_market_symbols_accepted": symbols,
        "trading_radar_market_symbols_rejected": [],
        "trading_radar_adjusted_panel_provider": "Alpaca",
        "trading_radar_adjusted_panel_adjustment": "ALL",
        "trading_radar_adjusted_panel_feed": "IEX",
        "trading_radar_adjusted_panel_symbols": [
            "SPY", "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP",
            "XLRE", "XLU", "XLV", "XLY",
        ],
        "trading_radar_source_metadata_by_symbol": source_meta,
        "trading_radar_feed_retrieved_at_utc": {
            "Yahoo Finance": ["2026-12-24T22:00:00+00:00"],
            "Alpaca": ["2026-12-24T22:00:00+00:00"],
        },
    })
    monkeypatch.setattr(
        production, "build_shared_market_snapshot_fetchers",
        lambda: {"fetcher": lambda _requested: data.copy(deep=True)},
    )

    production._trading_radar_prepare_market_first_package()
    package = json.loads((tmp_path / "Trading_Radar_Market_First_Datenpaket.json").read_text())
    xle = package["package_validation"]["symbol_freshness"]["XLE"]
    assert xle["gap_status"] == "GAP"
    assert xle["missing_session_count"] >= 1
    assert "2026-12-23" in xle["missing_session_dates"]
    assert package["package_validation"]["imputation"] == "NONE"
