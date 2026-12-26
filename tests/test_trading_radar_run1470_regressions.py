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


def test_sparcero_xstu_history_is_isin_bound_and_keeps_adj_close_missing(monkeypatch):
    import requests
    import historical_ohlcv as ho

    monkeypatch.setenv("SPARCERO_API_KEY", "test-api-key")
    payload = {
        "EUR": {
            "2026-12-18": {"o": 37.92, "h": 38.21, "l": 37.49, "c": 37.99, "v": 23090, "n": 42},
            "2026-12-21": {"o": 38.19, "h": 38.25, "l": 37.27, "c": 37.30, "v": 29510, "n": 51},
            "2026-12-22": {"o": 36.99, "h": 36.99, "l": 36.25, "c": 36.76, "v": 18762, "n": 38},
            "2026-12-23": {"o": 36.37, "h": 37.38, "l": 36.31, "c": 37.38, "v": 28827, "n": 57},
            "2026-12-24": {"o": 37.38, "h": 37.38, "l": 37.38, "c": 37.38, "v": 0, "n": 0},
        }
    }
    calls = []

    class Response:
        def raise_for_status(self):
            return None

        def json(self):
            return payload

    def fake_get(url, *, params, timeout):
        calls.append((url, params, timeout))
        return Response()

    monkeypatch.setattr(requests, "get", fake_get)
    frame = ho._download_sparcero_xstu_history("PPFD.SG")

    assert list(frame.index.strftime("%Y-%m-%d")) == [
        "2026-12-18", "2026-12-21", "2026-12-22", "2026-12-23"
    ]
    assert frame.loc["2026-12-21", "Close"] == 37.30
    assert "2026-12-24" not in frame.index.strftime("%Y-%m-%d")
    assert frame["Adj Close"].isna().all()
    assert frame.attrs["ohlcv_source"] == "sparcero_xstu"
    assert frame.attrs["ohlcv_source_instrument_isin"] == "IE00B4NCWG09"
    assert frame.attrs["ohlcv_source_venue"] == "XSTU"
    assert calls == [(
        ho.SPARCERO_XSTU_EOD_URL,
        {"isin": "IE00B4NCWG09", "operatingVenue": "XSTU", "api_key": "test-api-key"},
        30,
    )]


def test_sparcero_xstu_is_used_instead_of_yahoo_for_ppfd_when_key_is_configured(monkeypatch):
    import sys
    import types
    import pandas as pd
    import historical_ohlcv as ho

    monkeypatch.setenv("SPARCERO_API_KEY", "test-api-key")
    yahoo_calls = []
    yahoo_frame = pd.DataFrame(
        {"Open": [10.0], "High": [11.0], "Low": [9.0], "Close": [10.5], "Adj Close": [10.5], "Volume": [100]},
        index=pd.to_datetime(["2026-12-23"]),
    )

    def fake_download(**kwargs):
        yahoo_calls.append(kwargs)
        return yahoo_frame

    monkeypatch.setitem(sys.modules, "yfinance", types.SimpleNamespace(download=fake_download))
    sparcero_frame = yahoo_frame.copy()
    sparcero_frame.attrs["ohlcv_source"] = "sparcero_xstu"
    monkeypatch.setattr(ho, "_download_sparcero_xstu_history", lambda ticker: sparcero_frame)

    frames = ho._download_batch(["PPFD.SG", "SPY"])

    assert list(frames) == ["SPY", "PPFD.SG"] or set(frames) == {"SPY", "PPFD.SG"}
    assert yahoo_calls and yahoo_calls[0]["tickers"] == "SPY"
    assert frames["PPFD.SG"].attrs["ohlcv_source"] == "sparcero_xstu"


def test_sparcero_source_is_persisted_per_bar_in_gap_repair_path(tmp_path):
    import pandas as pd
    import historical_ohlcv as ho

    db_path = tmp_path / "ohlcv.sqlite"
    ho.init_db(db_path)
    frame = pd.DataFrame(
        {
            "Open": [37.92, 38.19],
            "High": [38.21, 38.25],
            "Low": [37.49, 37.27],
            "Close": [37.99, 37.30],
            "Adj Close": [pd.NA, pd.NA],
            "Volume": [23090.0, 29510.0],
        },
        index=pd.to_datetime(["2026-12-18", "2026-12-21"]),
    )
    frame.attrs["ohlcv_source"] = "sparcero_xstu"
    with ho._connect(db_path) as conn:
        inserted = ho._insert_missing_frames(conn, {"PPFD.SG": frame})
        rows = conn.execute(
            "SELECT date, close, adj_close, source FROM bars WHERE ticker='PPFD.SG' ORDER BY date"
        ).fetchall()

    assert inserted == 2
    assert [(row[0], row[3]) for row in rows] == [
        ("2026-12-18", "sparcero_xstu"), ("2026-12-21", "sparcero_xstu")
    ]
    assert all(row[2] is None for row in rows)
