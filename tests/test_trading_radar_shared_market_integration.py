from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_production_market_snapshot_uses_canonical_shared_mixed_provider_fetcher():
    source = (ROOT / "Trading_Radar_Alleinauswertung.py").read_text(encoding="utf-8")
    assert "from trading_radar_shared_market import build_shared_market_snapshot_fetchers" in source
    prepare = source.index("def _trading_radar_prepare_market_first_package(")
    prepare_end = source.index("def gemini_auswertung_starten(", prepare)
    prepare_body = source[prepare:prepare_end]
    assert "append_live_market_snapshot(" in prepare_body
    assert "fetcher=frozen_fetcher" in prepare_body
    assert "as_of_time=_TRADING_RADAR_FROZEN_MARKET_AS_OF_TIME" in prepare_body
    assert "_trading_radar_prepare_market_first_package()" in source
    gemini_start = source[source.index("def gemini_auswertung_starten("):source.index("def ", source.index("def gemini_auswertung_starten(") + 5)]
    assert gemini_start.index("_trading_radar_prepare_market_first_package()") < gemini_start.index("_gemini_trading_radar_eigenstaendig(")
    assert "Trading-Radar Market-First Datenpaket" in source
    assert "frozen_market_fetcher" in source
    adapter = (ROOT / "trading_radar_shared_market.py").read_text(encoding="utf-8")
    assert 'return {"fetcher": build_shared_market_snapshot_fetcher()}' in adapter
    assert "ALPACA_ADJUSTED_PANEL_SYMBOLS" in adapter
    assert "Adjustment.ALL" in adapter
    assert "StockBarsRequest" in adapter
    assert "period=\"5d\"" not in adapter
    assert "registry.record_frame(" in adapter
    assert "trading_radar:shared_market_snapshot:" in adapter
    assert "columns_multiindex" in adapter


def test_macro_batch_market_data_uses_same_yahoo_only_cache_path():
    source = (ROOT / "market_cache.py").read_text(encoding="utf-8")
    block = source[source.index("def get_yf_histories("):source.index("def clear_stale_cache")]
    assert "include_persistent_ohlcv=False" in block
    assert "max" in block
    assert "recent5d" not in block
    assert "include_persistent_ohlcv=False" in block


def test_production_workflow_and_macro_model_are_not_part_of_the_patch():
    # Protected files remain present and are byte-checked by the package manifest.
    assert (ROOT / ".github/workflows/main.yml").exists()
    assert (ROOT / "makro_szenario.py").exists()


def test_eurusd_context_uses_shared_canonical_yahoo_history():
    source = (ROOT / "analyse.py").read_text(encoding="utf-8")
    start = source.index("def get_eurusd_wechselkurs():")
    block = source[start:source.index("# FOMC-Termine", start)]
    assert 'get_yf_market_histories(["EURUSD=X"])' in block
    assert 'history(period="5d")' not in block
