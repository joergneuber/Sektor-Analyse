from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_production_market_snapshot_uses_only_the_canonical_shared_yahoo_fetcher():
    source = (ROOT / "Trading_Radar_Alleinauswertung.py").read_text(encoding="utf-8")
    assert "from trading_radar_shared_market import build_shared_market_snapshot_fetchers" in source
    call = source.index("append_live_market_snapshot(", source.index("build_shared_market_snapshot_fetcher"))
    body = source[call:call + 350]
    assert "**build_shared_market_snapshot_fetchers()" in body
    adapter = (ROOT / "trading_radar_shared_market.py").read_text(encoding="utf-8")
    assert 'return {"fetcher": build_shared_market_snapshot_fetcher()}' in adapter
    assert "recent_history_fetcher" not in adapter
    assert "adjusted_history_fetcher" not in adapter
    assert "alpaca_history_fetcher" not in adapter
    assert "period=\"5d\"" not in adapter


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
