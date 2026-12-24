"""Shared-cache adapter for the production Trading Radar market snapshot.

The adapter uses the existing Yahoo market cache, not the optional OHLCV
SQLite store or its quality gate. Session freshness and adjusted-close rules
remain enforced by ``trading_radar_market_first.append_live_market_snapshot``.
"""
from __future__ import annotations

from typing import Callable


def build_shared_market_snapshot_fetcher() -> Callable:
    """Return a fetcher compatible with ``append_live_market_snapshot``.

    Every symbol is supplied by the single canonical Yahoo max-history
    snapshot. No 5d, auto-adjusted, individual-history, or Alpaca fallback is
    wired into the production Trading Radar. Missing/invalid symbols remain missing and are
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
    """Expose only the canonical shared Yahoo snapshot fetcher.

    The legacy Market-First API accepts several optional provider callbacks.
    They are intentionally not supplied: doing so previously enabled separate
    Yahoo 5d/auto-adjusted requests and an Alpaca adjusted-panel fallback,
    creating multiple competing observations for the same report run.
    """
    return {"fetcher": build_shared_market_snapshot_fetcher()}

