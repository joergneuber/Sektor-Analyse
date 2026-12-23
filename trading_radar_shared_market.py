"""Shared-cache adapter for the production Trading Radar market snapshot.

The adapter uses the existing Yahoo market cache, not the optional OHLCV
SQLite store or its quality gate. Session freshness and adjusted-close rules
remain enforced by ``trading_radar_market_first.append_live_market_snapshot``.
"""
from __future__ import annotations

from typing import Callable


def build_shared_market_snapshot_fetcher() -> Callable:
    """Return a fetcher compatible with ``append_live_market_snapshot``.

    A symbol carrying a Yahoo max/5d source-conflict marker is omitted rather
    than silently selected. Missing/invalid symbols remain missing and are
    rejected by the downstream exact-session and coverage gates.
    """
    def fetcher(symbols):
        import pandas as pd
        import market_cache

        requested = list(dict.fromkeys(str(symbol).strip() for symbol in symbols if str(symbol).strip()))
        histories = market_cache.get_yf_market_histories(requested)
        accepted = {}
        rejected = []
        for symbol in requested:
            frame = histories.get(symbol)
            if frame is None or not isinstance(frame, pd.DataFrame) or frame.empty:
                rejected.append((symbol, "NO_DATA"))
                continue
            conflicts = list(frame.attrs.get("market_data_conflicts", []) or [])
            if conflicts:
                rejected.append((symbol, "SOURCE_CONFLICT"))
                continue
            if "Close" not in frame.columns:
                rejected.append((symbol, "CLOSE_MISSING"))
                continue
            # Keep provider fields intact. In particular Adj Close must never
            # be synthesized from an unadjusted Close value.
            clean = frame.copy()
            for field in ("Close", "Adj Close"):
                if field in clean.columns:
                    clean[field] = pd.to_numeric(clean[field], errors="coerce")
            if not clean["Close"].notna().any():
                rejected.append((symbol, "CLOSE_INVALID"))
                continue
            accepted[symbol] = clean
        if accepted:
            result = pd.concat(accepted, axis=1).sort_index()
        else:
            result = pd.DataFrame()
        result.attrs["trading_radar_market_source"] = "Yahoo Finance shared market_cache"
        result.attrs["trading_radar_market_symbols_requested"] = requested
        result.attrs["trading_radar_market_symbols_accepted"] = sorted(accepted)
        result.attrs["trading_radar_market_symbols_rejected"] = rejected
        return result
    return fetcher


def build_shared_market_snapshot_fetchers() -> dict[str, Callable]:
    """Build all cache-backed Yahoo fetchers accepted by the Market-First API."""
    def history_fetcher(symbol):
        import market_cache
        return market_cache.get_yf_market_histories([symbol]).get(symbol)

    def recent_history_fetcher(symbol):
        import market_cache
        return market_cache.get_yf_recent_market_history(symbol)

    def adjusted_history_fetcher(symbol):
        import market_cache
        return market_cache.get_yf_adjusted_market_history(symbol)

    return {
        "fetcher": build_shared_market_snapshot_fetcher(),
        "history_fetcher": history_fetcher,
        "recent_history_fetcher": recent_history_fetcher,
        "adjusted_history_fetcher": adjusted_history_fetcher,
        "alpaca_history_fetcher": build_alpaca_adjusted_panel_fetcher(),
    }


def build_alpaca_adjusted_panel_fetcher() -> Callable:
    """Return the existing optional, complete-panel Alpaca Adjustment.ALL fetcher."""
    def fetcher(requested_symbols, start, end):
        import os
        from alpaca.data.enums import Adjustment
        from alpaca.data.historical import StockHistoricalDataClient
        from alpaca.data.requests import StockBarsRequest
        from alpaca.data.timeframe import TimeFrame

        api_key = os.getenv("ALPACA_KEY") or os.getenv("APCA_API_KEY_ID")
        api_secret = os.getenv("ALPACA_SECRET") or os.getenv("APCA_API_SECRET_KEY")
        if not api_key or not api_secret:
            raise RuntimeError("Alpaca-Zugangsdaten fehlen")
        client = StockHistoricalDataClient(api_key, api_secret)
        request = StockBarsRequest(
            symbol_or_symbols=list(requested_symbols), start=start, end=end,
            timeframe=TimeFrame.Day, adjustment=Adjustment.ALL,
        )
        bars = client.get_stock_bars(request)
        return getattr(bars, "df", None)
    return fetcher
