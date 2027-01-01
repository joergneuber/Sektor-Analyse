"""Shared-cache adapter for the production Trading Radar market snapshot.

The adapter uses the existing Yahoo market cache, not the optional OHLCV
SQLite store or its quality gate. Session freshness and adjusted-close rules
remain enforced by ``trading_radar_market_first.append_live_market_snapshot``.
"""
from __future__ import annotations

from typing import Callable


ALPACA_ADJUSTED_PANEL_SYMBOLS = (
    "SPY", "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP",
    "XLRE", "XLU", "XLV", "XLY",
)


def _normalize_daily_session_index(frame, *, symbol: str):
    """Normalize daily-bar labels before combining providers.

    Daily OHLCV indexes identify exchange sessions, not instants in time.
    Yahoo commonly returns timezone-naive session labels while Alpaca may
    return timezone-aware labels. Removing timezone metadata (without
    converting the wall-clock date) preserves the provider's session label;
    normalizing to midnight makes the indexes joinable. Invalid or colliding
    session labels fail closed instead of silently dropping/overwriting bars.
    """
    import pandas as pd

    if frame is None or frame.empty:
        return frame.copy() if isinstance(frame, pd.DataFrame) else pd.DataFrame()
    normalized = frame.copy()
    index = pd.DatetimeIndex(pd.to_datetime(normalized.index, errors="coerce"))
    if index.hasnans:
        raise ValueError(f"{symbol}: daily-bar index contains invalid session labels")
    if index.tz is not None:
        index = index.tz_localize(None)
    index = index.normalize()
    if index.has_duplicates:
        duplicates = sorted({value.date().isoformat() for value in index[index.duplicated(keep=False)]})
        raise ValueError(
            f"{symbol}: multiple bars collapse onto the same daily session: {duplicates}"
        )
    normalized.index = index
    return normalized.sort_index()


def _fetch_alpaca_adjusted_panel(symbols, *, client=None, request_factory=None):
    """Fetch one complete, corporate-action-adjusted daily panel from Alpaca.

    Adjustment.ALL is mandatory. A partial response is returned per symbol as
    missing; no Yahoo Close/Adj Close value is substituted for this panel.
    """
    import os
    from datetime import datetime, timedelta, timezone
    import pandas as pd

    requested = list(dict.fromkeys(str(x).strip().upper() for x in symbols if str(x).strip()))
    if not requested:
        return {}, [(x, "NO_SYMBOL") for x in requested]
    registry = None
    registered = {}
    try:
        from trading_radar_data_registry import get_registry
        registry = get_registry()
        if registry is not None:
            for symbol in requested:
                frame = registry.get_frame(f"trading_radar:alpaca_adjusted:{symbol}:ALL:IEX")
                if frame is not None and not frame.empty:
                    record_meta = (frame.attrs.get("registry_record", {}) or {}).get("metadata", {}) or {}
                    if record_meta.get("run_id") != os.environ.get("GITHUB_RUN_ID"):
                        raise RuntimeError(
                            f"Alpaca-Registry-Datensatz {symbol} gehört nicht zu diesem Workflow-Run."
                        )
                    frame.attrs.update({
                        "source_provider": "Alpaca",
                        "source_retrieved_at_utc": record_meta.get("source_retrieved_at_utc"),
                        "source_observation_timestamp": record_meta.get("source_observation_timestamp"),
                        "adjustment": record_meta.get("adjustment", "ALL"),
                        "feed": record_meta.get("feed", "IEX"),
                        "request_start_utc": record_meta.get("request_start_utc"),
                        "request_end_utc": record_meta.get("request_end_utc"),
                    })
                    registered[symbol] = frame
    except RuntimeError as exc:
        if "gehört nicht zu diesem Workflow-Run" in str(exc):
            raise
        print(f"WARNUNG-DATA-REGISTRY: Alpaca-Panel-Lookup fehlgeschlagen: {type(exc).__name__}: {exc}")
    except Exception as exc:
        print(f"WARNUNG-DATA-REGISTRY: Alpaca-Panel-Lookup fehlgeschlagen: {type(exc).__name__}: {exc}")
    if len(registered) == len(requested):
        return registered, []
    requested = [symbol for symbol in requested if symbol not in registered]
    key = os.environ.get("ALPACA_KEY")
    secret = os.environ.get("ALPACA_SECRET")
    if client is None:
        if not key or not secret:
            return {}, [(symbol, "ALPACA_CREDENTIALS_MISSING") for symbol in requested]
        try:
            from alpaca.data.historical import StockHistoricalDataClient
            client = StockHistoricalDataClient(key, secret)
        except Exception as exc:
            return {}, [(symbol, f"ALPACA_CLIENT_UNAVAILABLE:{type(exc).__name__}") for symbol in requested]
    if request_factory is None:
        try:
            from alpaca.data.enums import Adjustment, DataFeed
            from alpaca.data.requests import StockBarsRequest
            from alpaca.data.timeframe import TimeFrame
            request_factory = lambda **kwargs: StockBarsRequest(
                **kwargs, timeframe=TimeFrame.Day, adjustment=Adjustment.ALL,
                feed=DataFeed.IEX,
            )
        except Exception as exc:
            return {}, [(symbol, f"ALPACA_SDK_UNAVAILABLE:{type(exc).__name__}") for symbol in requested]
    end = datetime.now(timezone.utc)
    start = end - timedelta(days=420)
    try:
        request = request_factory(symbol_or_symbols=requested, start=start, end=end)
        response = client.get_stock_bars(request)
        bars = getattr(response, "df", None)
        if not isinstance(bars, pd.DataFrame) or bars.empty:
            return {}, [(symbol, "ALPACA_PANEL_EMPTY") for symbol in requested]
        retrieved_at_utc = datetime.now(timezone.utc).isoformat()
        request_start_utc = start.isoformat()
        request_end_utc = end.isoformat()
    except Exception as exc:
        return {}, [(symbol, f"ALPACA_PANEL_REQUEST_FAILED:{type(exc).__name__}") for symbol in requested]

    accepted = {}
    rejected = []
    for symbol in requested:
        try:
            if isinstance(bars.index, pd.MultiIndex):
                symbol_level = next((name for name in bars.index.names if str(name).lower() in {"symbol", "ticker"}), 0)
                part = bars.xs(symbol, level=symbol_level).copy()
            elif len(requested) == 1:
                part = bars.copy()
            else:
                part = pd.DataFrame()
            close_column = next((name for name in ("close", "Close") if name in part.columns), None)
            if part.empty or close_column is None:
                rejected.append((symbol, "ALPACA_SYMBOL_MISSING"))
                continue
            adjusted = pd.to_numeric(part[close_column], errors="coerce").dropna()
            adjusted = adjusted[adjusted.map(lambda value: pd.notna(value) and float(value) > 0 and __import__("math").isfinite(float(value)))]
            if adjusted.empty:
                rejected.append((symbol, "ALPACA_ADJUSTED_CLOSE_MISSING"))
                continue
            accepted[symbol] = pd.DataFrame({"Adj Close": adjusted}, index=adjusted.index)
            accepted[symbol].attrs.update({
                "source_provider": "Alpaca",
                "source_retrieved_at_utc": retrieved_at_utc,
                "source_observation_timestamp": pd.Timestamp(adjusted.index.max()).isoformat(),
                "adjustment": "ALL",
                "feed": "IEX",
                "request_start_utc": request_start_utc,
                "request_end_utc": request_end_utc,
            })
            if registry is not None:
                stored = registry.record_frame(
                    f"trading_radar:alpaca_adjusted:{symbol}:ALL:IEX",
                    accepted[symbol], source="Alpaca Adjustment.ALL IEX",
                    series_id=symbol, status="REAL",
                    unit="USD/share",
                    metadata={"run_id": os.environ.get("GITHUB_RUN_ID"),
                              "adjustment": "ALL", "feed": "IEX",
                              "source_retrieved_at_utc": retrieved_at_utc,
                              "source_observation_timestamp": pd.Timestamp(adjusted.index.max()).isoformat(),
                              "request_start_utc": request_start_utc,
                              "request_end_utc": request_end_utc,
                              "request_symbols": requested},
                )
                if stored.get("status") == "CONFLICT":
                    raise RuntimeError(f"Canonical Alpaca registry conflict for {symbol}: {stored}")
        except (KeyError, TypeError, ValueError, AttributeError):
            rejected.append((symbol, "ALPACA_SYMBOL_PARSE_FAILED"))
    accepted = {**registered, **accepted}
    rejected = [item for item in rejected if item[0] not in registered]
    return accepted, rejected




def _fetch_fred_sp500_close():
    """Best-effort independent FRED close series; never required for a run."""
    import io
    import urllib.request
    import pandas as pd

    url = "https://fred.stlouisfed.org/graph/fredgraph.csv?id=SP500"
    request = urllib.request.Request(
        url, headers={"User-Agent": "NeuberMacroMarkets-TradingRadar/1.0"}
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            payload = response.read().decode("utf-8-sig")
        frame = pd.read_csv(io.StringIO(payload))
        if frame.empty or len(frame.columns) < 2:
            return pd.Series(dtype="float64")
        date_column = "observation_date" if "observation_date" in frame.columns else frame.columns[0]
        value_column = "SP500" if "SP500" in frame.columns else frame.columns[1]
        dates = pd.to_datetime(frame[date_column], errors="coerce")
        values = pd.to_numeric(frame[value_column].replace(".", pd.NA), errors="coerce")
        series = pd.Series(values.to_numpy(), index=dates).dropna()
        series = series[~series.index.isna()]
        series.index = pd.DatetimeIndex(series.index).normalize()
        return series[~series.index.duplicated(keep="last")].sort_index()
    except Exception as exc:
        print(f"INFO: FRED-SP500-Kontrolle nicht verfügbar ({type(exc).__name__}: {exc}); Yahoo-Datenprüfung läuft ohne FRED.")
        return pd.Series(dtype="float64")


def _valid_sp500_daily_row(row) -> bool:
    """Check one Yahoo daily bar for finite, positive and internally coherent OHLC."""
    import math
    import pandas as pd

    try:
        close = float(row.get("Close"))
        if not math.isfinite(close) or close <= 0:
            return False
        values = {}
        for field in ("Open", "High", "Low"):
            value = row.get(field)
            if value is not None and pd.notna(value):
                values[field] = float(value)
                if not math.isfinite(values[field]) or values[field] <= 0:
                    return False
        if {"Open", "High", "Low"}.issubset(values):
            if values["High"] < max(values["Open"], values["Low"], close):
                return False
            if values["Low"] > min(values["Open"], values["High"], close):
                return False
        return True
    except (TypeError, ValueError, OverflowError):
        return False


def _resolve_sp500_daily_history(primary, fallback, *, fred_close=None):
    """Select one valid S&P 500 bar per session, preferring ^GSPC over ^SPX.

    If both Yahoo tickers disagree, FRED may resolve the date when its close
    matches exactly one candidate within two cents. Without that independent
    confirmation the disputed session is excluded, never guessed.
    """
    import pandas as pd

    fred_close = fred_close if isinstance(fred_close, pd.Series) else pd.Series(dtype="float64")

    def normalize(frame, symbol):
        if not isinstance(frame, pd.DataFrame):
            return pd.DataFrame()
        if frame.empty:
            return frame.copy()
        if "Close" not in frame.columns:
            return pd.DataFrame()
        clean = _normalize_daily_session_index(frame, symbol=symbol)
        for field in ("Open", "High", "Low", "Close", "Adj Close", "Volume"):
            if field in clean.columns:
                clean[field] = pd.to_numeric(clean[field], errors="coerce")
        return clean

    primary = normalize(primary, "^GSPC")
    fallback = normalize(fallback, "^SPX")
    if not fred_close.empty:
        fred_close = pd.to_numeric(fred_close, errors="coerce")
        fred_close.index = pd.DatetimeIndex(pd.to_datetime(fred_close.index)).normalize()

    dates = sorted(set(primary.index) | set(fallback.index))
    selected_rows = []
    selected_dates = []
    source_by_date = {}
    unresolved = []
    fred_checks = {}
    tolerance = 0.02
    for day in dates:
        p_row = primary.loc[day] if day in primary.index else None
        f_row = fallback.loc[day] if day in fallback.index else None
        p_valid = p_row is not None and _valid_sp500_daily_row(p_row)
        f_valid = f_row is not None and _valid_sp500_daily_row(f_row)
        chosen = None
        source = None
        if p_valid and f_valid:
            p_close = float(p_row["Close"])
            f_close = float(f_row["Close"])
            if abs(p_close - f_close) <= tolerance:
                chosen, source = p_row, "^GSPC"
            else:
                fred_value = fred_close.get(day)
                if pd.notna(fred_value):
                    p_match = abs(p_close - float(fred_value)) <= tolerance
                    f_match = abs(f_close - float(fred_value)) <= tolerance
                    if p_match != f_match:
                        chosen, source = (p_row, "^GSPC") if p_match else (f_row, "^SPX")
                        fred_checks[day.date().isoformat()] = "RESOLVED"
                    else:
                        unresolved.append(day.date().isoformat())
                else:
                    unresolved.append(day.date().isoformat())
        elif p_valid:
            chosen, source = p_row, "^GSPC"
        elif f_valid:
            chosen, source = f_row, "^SPX"
        if chosen is not None:
            selected_rows.append(chosen.copy())
            selected_dates.append(day)
            source_by_date[day.date().isoformat()] = source
            if day in fred_close.index:
                fred_checks.setdefault(day.date().isoformat(), (
                    "MATCH" if abs(float(chosen["Close"]) - float(fred_close.loc[day])) <= tolerance else "MISMATCH"
                ))

    if selected_rows:
        result = pd.DataFrame(selected_rows, index=pd.DatetimeIndex(selected_dates)).sort_index()
    else:
        result = pd.DataFrame(columns=list(primary.columns) or list(fallback.columns))
    inherited_conflicts = []
    inherited_reasons = []
    for source_frame in (primary, fallback):
        inherited_conflicts.extend(list(getattr(source_frame, "attrs", {}).get("market_data_conflicts", []) or []))
        quality = getattr(source_frame, "attrs", {}).get("ohlcv_quality", {}) or {}
        inherited_reasons.extend(list(quality.get("reason_codes", []) or []))
    if inherited_conflicts or unresolved:
        result.attrs["market_data_conflicts"] = inherited_conflicts or [
            {"date": day, "reason_code": "YF_SOURCE_CLOSE_CONFLICT", "status": "UNRESOLVED"}
            for day in unresolved
        ]
        result.attrs["ohlcv_quality"] = {
            "quality_status": "INCOMPLETE",
            "reason_codes": inherited_reasons or ["YF_SOURCE_CLOSE_CONFLICT"],
        }
    result.attrs.update({
        "sp500_selection_policy": "^GSPC_PRIMARY_^SPX_FALLBACK_DAILY",
        "sp500_source_by_date": source_by_date,
        "sp500_fallback_dates": [day for day, source in source_by_date.items() if source == "^SPX"],
        "sp500_unresolved_conflict_dates": unresolved,
        "sp500_fred_control": "AVAILABLE" if not fred_close.empty else "UNAVAILABLE_OPTIONAL",
        "sp500_fred_checks": fred_checks,
        "sp500_fred_mismatch_dates": [day for day, status in fred_checks.items() if status == "MISMATCH"],
        "source_provider": "Yahoo Finance (^GSPC/^SPX) with optional FRED control",
        "source_ticker": "^GSPC/^SPX",
    })
    return result

def build_shared_market_snapshot_fetcher(*, alpaca_client=None, alpaca_request_factory=None) -> Callable:
    """Combine Yahoo index/risk observations with one Alpaca ALL-adjusted ETF panel.

    Alpaca supplies SPY plus all eleven sector ETFs in one request. Yahoo is
    restricted to index/risk/other instruments and is never an adjusted-close
    substitute for the ETF panel.
    """
    def fetcher(symbols):
        import os
        import pandas as pd
        import market_cache

        requested = list(dict.fromkeys(str(symbol).strip() for symbol in symbols if str(symbol).strip()))
        registry = None
        registry_key = "trading_radar:shared_market_snapshot:" + ",".join(sorted(requested))
        try:
            from trading_radar_data_registry import get_registry
            registry = get_registry()
            if registry is not None:
                prior = registry.get_frame(registry_key)
                if prior is not None:
                    record_meta = (prior.attrs.get("registry_record", {}) or {}).get("metadata", {}) or {}
                    if record_meta.get("run_id") != os.environ.get("GITHUB_RUN_ID"):
                        raise RuntimeError(
                            "Shared-Market-Registry-Datensatz gehört nicht zu diesem Workflow-Run."
                        )
                    if record_meta.get("columns_multiindex"):
                        prior.columns = pd.MultiIndex.from_tuples(
                            [tuple(column) for column in record_meta.get("columns", [])]
                        )
                    prior.attrs["trading_radar_market_source"] = "canonical_registry"
                    prior.attrs["trading_radar_market_symbols_requested"] = record_meta.get("requested_symbols", requested)
                    prior.attrs["trading_radar_market_symbols_accepted"] = record_meta.get("accepted_symbols", [])
                    prior.attrs["trading_radar_market_symbols_rejected"] = record_meta.get("rejected_symbols", [])
                    prior.attrs["trading_radar_adjusted_panel_provider"] = "Alpaca"
                    prior.attrs["trading_radar_adjusted_panel_adjustment"] = "ALL"
                    prior.attrs["trading_radar_adjusted_panel_feed"] = "IEX"
                    prior.attrs["trading_radar_adjusted_panel_symbols"] = list(ALPACA_ADJUSTED_PANEL_SYMBOLS)
                    prior.attrs["trading_radar_source_metadata_by_symbol"] = record_meta.get("source_metadata_by_symbol", {})
                    prior.attrs["trading_radar_feed_retrieved_at_utc"] = record_meta.get("feed_retrieved_at_utc", {})
                    return prior
        except RuntimeError as exc:
            if "gehört nicht zu diesem Workflow-Run" in str(exc):
                raise
            print(f"WARNUNG-DATA-REGISTRY: Shared-Snapshot-Lookup fehlgeschlagen: {type(exc).__name__}: {exc}")
        except Exception as exc:
            print(f"WARNUNG-DATA-REGISTRY: Shared-Snapshot-Lookup fehlgeschlagen: {type(exc).__name__}: {exc}")
        panel_symbols = [symbol for symbol in ALPACA_ADJUSTED_PANEL_SYMBOLS if symbol in requested]
        yahoo_symbols = [symbol for symbol in requested if symbol not in panel_symbols]
        yahoo_fetch_symbols = list(yahoo_symbols)
        if "^GSPC" in yahoo_symbols and "^SPX" not in yahoo_fetch_symbols:
            yahoo_fetch_symbols.append("^SPX")
        histories = market_cache.get_yf_market_histories(yahoo_fetch_symbols) if yahoo_fetch_symbols else {}
        sp500_selection = None
        if "^GSPC" in yahoo_symbols:
            fred_close = _fetch_fred_sp500_close()
            sp500_selection = _resolve_sp500_daily_history(
                histories.get("^GSPC"), histories.get("^SPX"), fred_close=fred_close
            )
        accepted = {}
        rejected = []
        for symbol in yahoo_symbols:
            frame = sp500_selection if symbol == "^GSPC" and sp500_selection is not None else histories.get(symbol)
            if frame is None or not isinstance(frame, pd.DataFrame):
                rejected.append((symbol, "NO_DATA"))
                continue
            conflicts = list(frame.attrs.get("market_data_conflicts", []) or [])
            if conflicts and symbol != "^GSPC":
                quality = frame.attrs.get("ohlcv_quality", {}) or {}
                reason_codes = quality.get("reason_codes", []) if isinstance(quality, dict) else []
                reason = (
                    "YF_SOURCE_CLOSE_CONFLICT"
                    if "YF_SOURCE_CLOSE_CONFLICT" in reason_codes
                    else "SOURCE_CONFLICT"
                )
                rejected.append((symbol, reason))
                continue
            if frame.empty:
                quality = frame.attrs.get("ohlcv_quality", {}) or {}
                reason_codes = quality.get("reason_codes", []) if isinstance(quality, dict) else []
                reason = (
                    "YF_SOURCE_CLOSE_CONFLICT"
                    if "YF_SOURCE_CLOSE_CONFLICT" in reason_codes or conflicts
                    else "NO_DATA"
                )
                rejected.append((symbol, reason))
                continue
            if "Close" not in frame.columns:
                rejected.append((symbol, "CLOSE_MISSING"))
                continue
            clean = frame.copy()
            for field in ("Close", "Adj Close"):
                if field in clean.columns:
                    clean[field] = pd.to_numeric(clean[field], errors="coerce")
            if not clean["Close"].notna().any():
                rejected.append((symbol, "CLOSE_INVALID"))
                continue
            try:
                accepted[symbol] = _normalize_daily_session_index(clean, symbol=symbol)
            except (TypeError, ValueError) as exc:
                rejected.append((symbol, f"INVALID_DAILY_SESSION_INDEX:{type(exc).__name__}"))

        alpaca_accepted, alpaca_rejected = _fetch_alpaca_adjusted_panel(
            panel_symbols, client=alpaca_client, request_factory=alpaca_request_factory
        )
        rejected.extend(alpaca_rejected)
        for symbol, frame in alpaca_accepted.items():
            try:
                accepted[symbol] = _normalize_daily_session_index(frame, symbol=symbol)
            except (TypeError, ValueError) as exc:
                rejected.append((symbol, f"INVALID_DAILY_SESSION_INDEX:{type(exc).__name__}"))
        result = pd.concat(accepted, axis=1).sort_index() if accepted else pd.DataFrame()
        result.attrs["trading_radar_market_source"] = "Yahoo Finance + Alpaca Adjustment.ALL"
        result.attrs["trading_radar_market_symbols_requested"] = requested
        result.attrs["trading_radar_market_symbols_accepted"] = sorted(accepted)
        result.attrs["trading_radar_market_symbols_rejected"] = rejected
        result.attrs["trading_radar_adjusted_panel_provider"] = "Alpaca"
        result.attrs["trading_radar_adjusted_panel_adjustment"] = "ALL"
        result.attrs["trading_radar_adjusted_panel_feed"] = "IEX"
        result.attrs["trading_radar_adjusted_panel_symbols"] = panel_symbols
        source_metadata_by_symbol = {}
        feed_retrieved_at_utc = {}
        for symbol, frame in accepted.items():
            provider = "Alpaca" if symbol in panel_symbols else "Yahoo Finance"
            attrs = dict(getattr(frame, "attrs", {}) or {})
            observation_timestamp = attrs.get("source_observation_timestamp")
            if not observation_timestamp and not frame.empty:
                try:
                    observation_timestamp = pd.Timestamp(frame.index.max()).isoformat()
                except Exception:
                    observation_timestamp = None
            retrieved_at = attrs.get("source_retrieved_at_utc")
            if not retrieved_at and provider == "Yahoo Finance":
                retrieved_at = attrs.get("market_cache_saved_at")
            if isinstance(retrieved_at, (int, float)):
                try:
                    retrieved_at = pd.Timestamp(retrieved_at, unit="s", tz="UTC").isoformat()
                except (TypeError, ValueError, OverflowError):
                    retrieved_at = None
            elif retrieved_at is not None:
                try:
                    parsed_retrieved_at = pd.Timestamp(retrieved_at)
                    if parsed_retrieved_at.tzinfo is None:
                        parsed_retrieved_at = parsed_retrieved_at.tz_localize("UTC")
                    retrieved_at = parsed_retrieved_at.tz_convert("UTC").isoformat()
                except (TypeError, ValueError, OverflowError):
                    retrieved_at = str(retrieved_at)
            source_metadata_by_symbol[symbol] = {
                "provider": provider,
                "observation_timestamp": observation_timestamp,
                "retrieved_at_utc": retrieved_at,
                "cache_key": attrs.get("market_cache_key"),
                "cache_source": attrs.get("market_cache_source"),
                "adjustment": attrs.get("adjustment", "ALL" if provider == "Alpaca" else None),
                "feed": attrs.get("feed", "IEX" if provider == "Alpaca" else None),
                "request_start_utc": attrs.get("request_start_utc"),
                "request_end_utc": attrs.get("request_end_utc"),
                "sp500_selection_policy": attrs.get("sp500_selection_policy"),
                "sp500_source_by_date": attrs.get("sp500_source_by_date"),
                "sp500_fallback_dates": attrs.get("sp500_fallback_dates"),
                "sp500_unresolved_conflict_dates": attrs.get("sp500_unresolved_conflict_dates"),
                "sp500_fred_control": attrs.get("sp500_fred_control"),
                "sp500_fred_checks": attrs.get("sp500_fred_checks"),
                "sp500_fred_mismatch_dates": attrs.get("sp500_fred_mismatch_dates"),
            }
            if retrieved_at:
                feed_retrieved_at_utc.setdefault(provider, []).append(retrieved_at)
        feed_retrieved_at_utc = {
            provider: sorted(set(values))
            for provider, values in feed_retrieved_at_utc.items()
        }
        result.attrs["trading_radar_source_metadata_by_symbol"] = source_metadata_by_symbol
        result.attrs["trading_radar_feed_retrieved_at_utc"] = feed_retrieved_at_utc
        if registry is not None:
            stored = registry.record_frame(
                registry_key, result, source="Yahoo Finance + Alpaca Adjustment.ALL",
                series_id="TRADING_RADAR_SHARED_MARKET_PANEL", status="REAL",
                metadata={
                    "run_id": os.environ.get("GITHUB_RUN_ID"),
                    "requested_symbols": requested,
                    "accepted_symbols": sorted(accepted),
                    "rejected_symbols": rejected,
                    "source_metadata_by_symbol": source_metadata_by_symbol,
                    "feed_retrieved_at_utc": feed_retrieved_at_utc,
                    "columns_multiindex": isinstance(result.columns, pd.MultiIndex),
                    "columns": [list(column) if isinstance(column, tuple) else str(column) for column in result.columns],
                    "adjustment": "ALL",
                    "feed": "IEX",
                },
            )
            if stored.get("status") == "CONFLICT":
                raise RuntimeError(f"Frozen shared market panel registry conflict: {stored}")
        return result
    return fetcher


def build_shared_market_snapshot_fetchers() -> dict[str, Callable]:
    """Expose the canonical mixed-source fetcher with one Alpaca adjusted panel."""
    return {"fetcher": build_shared_market_snapshot_fetcher()}

