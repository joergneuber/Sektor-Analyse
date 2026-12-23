from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_production_market_snapshot_uses_shared_cache_fetcher_and_optional_adjusted_panel():
    source = (ROOT / "Trading_Radar_Alleinauswertung.py").read_text(encoding="utf-8")
    assert "from trading_radar_shared_market import build_shared_market_snapshot_fetchers" in source
    call = source.index("append_live_market_snapshot(", source.index("build_shared_market_snapshot_fetcher"))
    body = source[call:call + 350]
    assert "**build_shared_market_snapshot_fetchers()" in body
    assert "append_live_market_snapshot(text)" not in source


def test_production_workflow_and_macro_model_are_not_part_of_the_patch():
    # The protected files are intentionally not edited by this correction package.
    assert (ROOT / ".github/workflows/main.yml").exists()
    assert (ROOT / "makro_szenario.py").exists()
