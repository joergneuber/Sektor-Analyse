"""Regression tests for the SPY-relative RS and A+C XNYS market-breadth contract."""
import pandas as pd
import pytest

from trading_radar_market_first import append_live_market_snapshot


SYMBOLS = ["^GSPC", "^IXIC", "^RUT", "^VIX", "DX-Y.NYB", "^TNX", "TLT",
           "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY", "SPY"]


def _with_adj_close(data):
    """Provide explicit adjusted-close fixtures; production must not substitute Close."""
    if isinstance(data.columns, pd.MultiIndex):
        for symbol in SYMBOLS:
            close_key = (symbol, "Close")
            adjusted_key = (symbol, "Adj Close")
            if close_key in data.columns and adjusted_key not in data.columns:
                data[adjusted_key] = data[close_key].copy()
    return data


def _data(periods):
    index = pd.date_range("2026-01-01", periods=periods, freq="B", tz="UTC")
    columns = pd.MultiIndex.from_product([SYMBOLS, ["Close"]])
    data = pd.DataFrame(
        {col: [100.0 + i * 0.25 for i in range(len(index))] for col in columns},
        index=index,
    )
    return _with_adj_close(data)


def _clock_for(data):
    return f"{pd.Timestamp(data.index[-1]).date().isoformat()}T23:00:00+00:00"


def test_market_breadth_a_plus_c_reports_sma50_coverage_and_xnys_cohorts():
    data = _data(125)
    result, findings = append_live_market_snapshot(
        "### 1. Trading-Radar\nIndizes/Marktbreite: Beobachtung.\n### 2. Thesen-Update\n",
        fetcher=lambda requested: data,
        as_of_time=_clock_for(data),
    )
    assert findings == []
    assert "Marktbreite Sektor-ETFs über eigenem SMA50: 11 von 11 gültigen ETFs über SMA50" in result
    assert "Coverage 11/11" in result
    assert "5S aktuell 11 von 11 gültigen Kohorten-ETFs" in result and "Δ +0/11" in result and "10S aktuell 11 von 11 gültigen Kohorten-ETFs" in result
    assert "XNYS-Referenzstichtag 2026-" in result
    assert "S&P-500-Trendstruktur" in result
    assert "S&P-500-/SMA50-Marktbreitenvergleich (deskriptiv, kein Signal;" in result


def test_short_history_still_computes_sma50_without_imputing_missing_data():
    data = _data(80)
    result, findings = append_live_market_snapshot(
        "### 1. Trading-Radar\nIndizes/Marktbreite: Beobachtung.\n### 2. Thesen-Update\n",
        fetcher=lambda requested: data,
        as_of_time=_clock_for(data),
    )
    assert findings == []
    assert "Coverage 11/11" in result
    assert "SMA50: 11/11" in result
    assert "5S" in result and "10S" in result


def test_breadth_decline_against_rising_sp500_is_reported_descriptively():
    index = pd.date_range("2026-01-01", periods=125, freq="B", tz="UTC")
    columns = pd.MultiIndex.from_product([SYMBOLS, ["Close"]])
    values = {}
    for symbol in SYMBOLS:
        if symbol == "^GSPC":
            values[(symbol, "Close")] = [100.0 + i * 0.3 for i in range(len(index))]
        elif symbol in {"^VIX", "DX-Y.NYB", "^TNX", "TLT", "SPY"}:
            values[(symbol, "Close")] = [100.0 + i * 0.1 for i in range(len(index))]
        else:
            values[(symbol, "Close")] = [100.0 + i * 0.1 for i in range(115)] + [80.0] * 10
    data = _with_adj_close(pd.DataFrame(values, index=index))
    result, findings = append_live_market_snapshot(
        "### 1. Trading-Radar\nIndizes/Marktbreite: Beobachtung.\n### 2. Thesen-Update\n",
        fetcher=lambda requested: data,
        as_of_time=_clock_for(data),
    )
    assert findings == []
    assert "S&P-500-/SMA50-Marktbreitenvergleich (deskriptiv, kein Signal;" in result
    assert "gegenläufig" in result


def test_current_breadth_uses_individual_valid_etfs_and_reports_coverage():
    symbols = ["^GSPC", "^IXIC", "^RUT", "^VIX", "DX-Y.NYB", "^TNX", "TLT",
               "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY", "SPY"]
    idx = pd.date_range("2026-01-05", periods=130, freq="B", tz="UTC")
    cols = pd.MultiIndex.from_product([symbols, ["Close"]])
    payload = {col: [100.0 + i for i in range(len(idx))] for col in cols}
    payload[("XLY", "Close")] = [float("nan")] * len(idx)
    data = _with_adj_close(pd.DataFrame(payload, index=idx))
    result, findings = append_live_market_snapshot(
        "1. Trading-Radar\nIndizes/Marktbreite: vorhanden.\n2. Thesen-Update\n",
        fetcher=lambda _: data, as_of_time=_clock_for(data),
    )
    assert not findings
    assert "Coverage 10/11" in result
    assert "10 von 10 gültigen ETFs über SMA50" in result
    assert "gemeinsamer abgeschlossener Datenstichtag" in result


def test_current_breadth_does_not_forward_fill_missing_current_etf_close():
    symbols = ["^GSPC", "^IXIC", "^RUT", "^VIX", "DX-Y.NYB", "^TNX", "TLT",
               "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY", "SPY"]
    idx = pd.date_range("2026-01-05", periods=130, freq="B", tz="UTC")
    cols = pd.MultiIndex.from_product([symbols, ["Close"]])
    payload = {col: [100.0 + i * 0.1 for i in range(len(idx))] for col in cols}
    payload[("XLY", "Close")][-1] = float("nan")
    payload[("XLY", "Close")][-2] = float("nan")
    data = _with_adj_close(pd.DataFrame(payload, index=idx))
    result, findings = append_live_market_snapshot(
        "1. Trading-Radar\nIndizes/Marktbreite: vorhanden.\n2. Thesen-Update\n",
        fetcher=lambda _: data, as_of_time=_clock_for(data),
    )
    assert not findings
    assert "Coverage 10/11" in result
    assert "Adj-Close-Coverage 10/11" in result
    assert "gemeinsamer abgeschlossener Datenstichtag 2026-07-02" in result


def test_breadth_deltas_use_identical_valid_cohort_at_each_xnys_endpoint():
    data = _data(140)
    from trading_radar_market_first import _xnys_reference_session_dates
    cutoff = pd.Timestamp(data.index[-1]).date()
    refs = _xnys_reference_session_dates(cutoff, (5, 10))
    ref5 = pd.Timestamp(refs[5], tz="UTC")
    data.loc[ref5, ("XLY", "Adj Close")] = float("nan")
    data.loc[ref5, ("XLY", "Close")] = float("nan")
    result, findings = append_live_market_snapshot(
        "1. Trading-Radar\nIndizes/Marktbreite: vorhanden.\n2. Thesen-Update\n",
        fetcher=lambda _: data, as_of_time=_clock_for(data),
    )
    assert not findings
    breadth = next(line for line in result.splitlines() if "Marktbreite Sektor-ETFs über eigenem SMA50" in line)
    assert "5S aktuell 10 von 10 gültigen Kohorten-ETFs" in breadth and "Δ +0/10" in breadth
    assert "10S aktuell 11 von 11 gültigen Kohorten-ETFs" in breadth and "Δ +0/11" in breadth


def test_empty_historical_cohort_is_unknown_and_reports_zero_of_eleven():
    import exchange_calendars as xc
    from trading_radar_market_first import _xnys_reference_session_dates

    symbols = ["^GSPC", "^IXIC", "^RUT", "^VIX", "DX-Y.NYB", "^TNX", "TLT",
               "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY", "SPY"]
    index = pd.DatetimeIndex(
        xc.get_calendar("XNYS").sessions_in_range("2026-07-01", "2026-12-11")[-100:]
    )
    columns = pd.MultiIndex.from_product([symbols, ["Close", "Adj Close"]])
    data = pd.DataFrame(100.0, index=index, columns=columns)
    refs = _xnys_reference_session_dates(index[-1].date(), (5, 10))
    for symbol in symbols[7:18]:
        for lookback in (5, 10):
            data.loc[pd.Timestamp(refs[lookback]), (symbol, "Adj Close")] = float("nan")
            data.loc[pd.Timestamp(refs[lookback]), (symbol, "Close")] = float("nan")
    report = (
        "1. Trading-Radar\nIndizes/Marktbreite: vorhanden.\n"
        "2. Thesen-Update\n4. Assetklassenvergleich\n5. Technische Kandidaten\n"
    )
    result, findings = append_live_market_snapshot(
        report, fetcher=lambda _: data,
        as_of_time=f"{index[-1].date().isoformat()}T23:00:00+00:00",
    )
    assert findings == []
    breadth = next(line for line in result.splitlines() if "Marktbreite Sektor-ETFs über eigenem SMA50" in line)
    assert "5S NICHT VERFÜGBAR" in breadth and "Kohorte 0/11" in breadth
    assert "10S NICHT VERFÜGBAR" in breadth and "Kohorte 0/11" in breadth


def test_single_etf_historical_cohort_is_valid_without_minimum_size():
    import exchange_calendars as xc
    from trading_radar_market_first import _xnys_reference_session_dates

    symbols = ["^GSPC", "^IXIC", "^RUT", "^VIX", "DX-Y.NYB", "^TNX", "TLT",
               "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY", "SPY"]
    index = pd.DatetimeIndex(
        xc.get_calendar("XNYS").sessions_in_range("2026-07-01", "2026-12-11")[-100:]
    )
    columns = pd.MultiIndex.from_product([symbols, ["Close", "Adj Close"]])
    data = pd.DataFrame(100.0, index=index, columns=columns)
    refs = _xnys_reference_session_dates(index[-1].date(), (5, 10))
    for symbol in symbols[8:18]:
        for lookback in (5, 10):
            data.loc[pd.Timestamp(refs[lookback]), (symbol, "Adj Close")] = float("nan")
            data.loc[pd.Timestamp(refs[lookback]), (symbol, "Close")] = float("nan")
    report = (
        "1. Trading-Radar\nIndizes/Marktbreite: vorhanden.\n"
        "2. Thesen-Update\n4. Assetklassenvergleich\n5. Technische Kandidaten\n"
    )
    result, findings = append_live_market_snapshot(
        report, fetcher=lambda _: data,
        as_of_time=f"{index[-1].date().isoformat()}T23:00:00+00:00",
    )
    assert findings == []
    breadth = next(line for line in result.splitlines() if "Marktbreite Sektor-ETFs über eigenem SMA50" in line)
    assert "5S aktuell 0 von 1 gültigen Kohorten-ETFs" in breadth and "identische Kohorte 1/11" in breadth
    assert "10S aktuell 0 von 1 gültigen Kohorten-ETFs" in breadth and "identische Kohorte 1/11" in breadth


def test_breadth_delta_reports_count_and_percentage_points_without_thresholds():
    import exchange_calendars as xc

    symbols = ["^GSPC", "^IXIC", "^RUT", "^VIX", "DX-Y.NYB", "^TNX", "TLT",
               "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY", "SPY"]
    index = pd.DatetimeIndex(
        xc.get_calendar("XNYS").sessions_in_range("2026-07-01", "2026-12-11")[-100:]
    )
    columns = pd.MultiIndex.from_product([symbols, ["Close", "Adj Close"]])
    values = {}
    for symbol in symbols:
        if symbol == "^GSPC":
            prices = [100.0 + i * 0.1 for i in range(len(index))]
        elif symbol in {"^VIX", "DX-Y.NYB", "^TNX", "TLT", "SPY"}:
            prices = [100.0 + i * 0.05 for i in range(len(index))]
        else:
            prices = [100.0] * len(index)
            if symbol in {"XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE"}:
                for pos in range(len(prices) - 11, len(prices) - 1):
                    prices[pos] = 110.0
                prices[-1] = 90.0
        values[(symbol, "Close")] = prices
        values[(symbol, "Adj Close")] = prices
    data = pd.DataFrame(values, index=index, columns=columns)
    result, findings = append_live_market_snapshot(
        "1. Trading-Radar\nIndizes/Marktbreite: vorhanden.\n2. Thesen-Update\n",
        fetcher=lambda _: data,
        as_of_time=f"{index[-1].date().isoformat()}T23:00:00+00:00",
    )
    assert findings == []
    breadth = next(
        line for line in result.splitlines()
        if "Marktbreite Sektor-ETFs über eigenem SMA50" in line
    )
    assert "5S aktuell 0 von 11 gültigen Kohorten-ETFs (0.0%)" in breadth and "Referenz 8 von 11 (72.7%)" in breadth and "Δ -8/11 (-72.7 Prozentpunkte" in breadth
    assert "10S aktuell 0 von 11 gültigen Kohorten-ETFs (0.0%)" in breadth and "Referenz 8 von 11 (72.7%)" in breadth and "Δ -8/11 (-72.7 Prozentpunkte" in breadth
    divergence = next(
        line for line in result.splitlines()
        if "S&P-500-/SMA50-Marktbreitenvergleich" in line
    )
    assert "gegenläufig" in divergence
    assert "7/11" not in breadth and "Schwelle" not in breadth


def test_live_snapshot_repeat_keeps_one_canonical_breadth_fact_and_one_snapshot():
    data = _data(130)
    report = "1. Trading-Radar\nIndizes/Marktbreite: ALT.\n2. Thesen-Update\n"
    first, f1 = append_live_market_snapshot(
        report, fetcher=lambda _: data, as_of_time=_clock_for(data)
    )
    second, f2 = append_live_market_snapshot(
        first, fetcher=lambda _: data, as_of_time=_clock_for(data)
    )
    assert not f1 and not f2
    assert second.count("TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START") == 1
    assert second.count("TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END") == 1
    assert second.count("Quantitative Marktbreite:") == 1
    assert "Coverage 11/11" in second




def test_sector_rs_is_adj_close_ratio_to_spy_with_exact_21_and_63_common_sessions():
    import exchange_calendars as xc
    from trading_radar_market_first import append_live_market_snapshot

    symbols = ["^GSPC", "^IXIC", "^RUT", "^VIX", "DX-Y.NYB", "^TNX", "TLT",
               "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY", "SPY"]
    calendar = xc.get_calendar("XNYS")
    sessions = calendar.sessions_in_range("2026-07-01", "2026-12-11")[-100:]
    index = pd.DatetimeIndex(sessions)
    spy = [100.0 + i * 0.2 for i in range(len(index))]
    values = {}
    for symbol in symbols:
        values[(symbol, "Close")] = [900.0 + i for i in range(len(index))]
        values[(symbol, "Adj Close")] = list(spy)
    ratio = [1.0] * len(index)
    ratio[-22] = 1.0
    ratio[-64] = 0.9
    ratio[-1] = 1.1
    values[("XLB", "Adj Close")] = [p * r for p, r in zip(spy, ratio)]
    values[("XLE", "Adj Close")] = [float("nan")] * len(index)
    data = pd.DataFrame(values, index=index)
    report = (
        "1. Trading-Radar\nIndizes/Marktbreite: vorhanden.\n"
        "2. Thesen-Update\n4. Assetklassenvergleich\n5. Technische Kandidaten\n"
    )
    result, findings = append_live_market_snapshot(
        report, fetcher=lambda _: data,
        as_of_time=f"{index[-1].date().isoformat()}T23:00:00+00:00",
    )
    assert findings == []
    matrix = result.split("Relative-Stärke-Matrix", 1)[1].split("### 5.", 1)[0]
    assert "XLB) 1M-RS +10.00%; 3M-RS +22.22%" in matrix
    assert "XLE) 1M-RS NICHT VERFÜGBAR" in matrix
    assert "Adj Close fehlt" in matrix


def test_sector_rs_keeps_1m_available_when_63_session_3m_comparison_is_missing():
    import exchange_calendars as xc

    symbols = ["^GSPC", "^IXIC", "^RUT", "^VIX", "DX-Y.NYB", "^TNX", "TLT",
               "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY", "SPY"]
    index = pd.DatetimeIndex(
        xc.get_calendar("XNYS").sessions_in_range("2026-09-01", "2026-12-11")[-63:]
    )
    columns = pd.MultiIndex.from_product([symbols, ["Close", "Adj Close"]])
    values = {}
    for symbol in symbols:
        prices = [100.0 + i * 0.1 for i in range(len(index))]
        values[(symbol, "Close")] = prices
        values[(symbol, "Adj Close")] = prices
    data = pd.DataFrame(values, index=index, columns=columns)
    report = (
        "1. Trading-Radar\nIndizes/Marktbreite: vorhanden.\n"
        "2. Thesen-Update\n4. Assetklassenvergleich\n5. Technische Kandidaten\n"
    )
    result, findings = append_live_market_snapshot(
        report, fetcher=lambda _: data,
        as_of_time=f"{index[-1].date().isoformat()}T23:00:00+00:00",
    )
    assert findings == []
    matrix = result.split("Relative-Stärke-Matrix", 1)[1].split("### 5.", 1)[0]
    assert "XLB) 1M-RS +0.00%; 3M-RS NICHT VERFÜGBAR" in matrix
    assert "weniger als 63 vorherige gemeinsame Sitzungen" in matrix


def test_sector_rs_requires_exact_current_adj_close_for_spy_and_sector():
    import exchange_calendars as xc

    symbols = ["^GSPC", "^IXIC", "^RUT", "^VIX", "DX-Y.NYB", "^TNX", "TLT",
               "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY", "SPY"]
    index = pd.DatetimeIndex(
        xc.get_calendar("XNYS").sessions_in_range("2026-07-01", "2026-12-11")[-100:]
    )
    columns = pd.MultiIndex.from_product([symbols, ["Close", "Adj Close"]])
    data = pd.DataFrame(100.0, index=index, columns=columns)
    data.loc[index[-1], ("SPY", "Adj Close")] = float("nan")
    report = (
        "1. Trading-Radar\nIndizes/Marktbreite: vorhanden.\n"
        "2. Thesen-Update\n4. Assetklassenvergleich\n5. Technische Kandidaten\n"
    )
    result, findings = append_live_market_snapshot(
        report, fetcher=lambda _: data,
        as_of_time=f"{index[-1].date().isoformat()}T23:00:00+00:00",
    )
    assert findings == []
    matrix = result.split("Relative-Stärke-Matrix", 1)[1].split("### 5.", 1)[0]
    assert "XLB) 1M-RS NICHT VERFÜGBAR; 3M-RS NICHT VERFÜGBAR" in matrix
    assert "kein aktueller gemeinsamer Adj-Close-Stichtag" in matrix
    assert "Coverage 11/11" in result


def test_sector_rs_does_not_fall_back_to_close_when_adj_close_is_missing():
    import exchange_calendars as xc
    from trading_radar_market_first import append_live_market_snapshot

    symbols = ["^GSPC", "^IXIC", "^RUT", "^VIX", "DX-Y.NYB", "^TNX", "TLT",
               "XLB", "XLC", "XLE", "XLF", "XLI", "XLP", "XLRE", "XLU", "XLV", "XLY", "SPY"]
    index = pd.DatetimeIndex(xc.get_calendar("XNYS").sessions_in_range("2026-07-01", "2026-12-11")[-100:])
    columns = pd.MultiIndex.from_product([symbols, ["Close", "Adj Close"]])
    data = pd.DataFrame(100.0, index=index, columns=columns)
    data[("XLB", "Close")] = 250.0
    data[("XLB", "Adj Close")] = float("nan")
    data.loc[index[-1], ("XLE", "Adj Close")] = 0.0
    report = (
        "1. Trading-Radar\nIndizes/Marktbreite: vorhanden.\n"
        "2. Thesen-Update\n4. Assetklassenvergleich\n5. Technische Kandidaten\n"
    )
    result, findings = append_live_market_snapshot(
        report, fetcher=lambda _: data,
        as_of_time=f"{index[-1].date().isoformat()}T23:00:00+00:00",
    )
    assert findings == []
    matrix = result.split("Relative-Stärke-Matrix", 1)[1].split("### 5.", 1)[0]
    assert "XLB) 1M-RS NICHT VERFÜGBAR" in matrix
    assert "Adj Close fehlt" in matrix
    assert "XLE) 1M-RS NICHT VERFÜGBAR" in matrix
    assert "kein aktueller gemeinsamer Adj-Close-Stichtag" in matrix


def test_current_new_york_date_is_excluded_before_regular_session_close():
    import pandas as pd

    now = pd.Timestamp("2026-06-05 15:59", tz="America/New_York")
    prior = pd.bdate_range(end="2026-06-04", periods=125).tz_localize("UTC")
    current_day = pd.DatetimeIndex([pd.Timestamp("2026-06-05", tz="UTC")])
    idx = prior.append(current_day)
    columns = pd.MultiIndex.from_product([SYMBOLS, ["Close"]])
    data = pd.DataFrame(
        {col: [100.0 + i * 0.2 for i in range(len(idx))] for col in columns},
        index=idx,
    )
    result, findings = append_live_market_snapshot(
        "### 1. Trading-Radar\nIndizes/Marktbreite: vorhanden.\n### 2. Thesen-Update\n",
        fetcher=lambda _: _with_adj_close(data), as_of_time=now,
    )
    assert not findings
    assert f"gemeinsamer abgeschlossener Datenstichtag; Veränderung" not in result or prior[-1].date().isoformat() in result
    assert f"Datenstichtag: {prior[-1].date().isoformat()}" in result
    assert f"Datenstichtag: {current_day[-1].date().isoformat()}" not in result


def test_fully_completed_current_new_york_date_is_included_after_close_buffer():
    import pandas as pd

    now = pd.Timestamp("2026-06-05 23:15", tz="America/New_York")
    prior = pd.bdate_range(end="2026-06-04", periods=125).tz_localize("UTC")
    current_day = pd.DatetimeIndex([pd.Timestamp("2026-06-05", tz="UTC")])
    idx = prior.append(current_day)
    columns = pd.MultiIndex.from_product([SYMBOLS, ["Close"]])
    data = pd.DataFrame(
        {col: [100.0 + i * 0.2 for i in range(len(idx))] for col in columns},
        index=idx,
    )
    result, findings = append_live_market_snapshot(
        "### 1. Trading-Radar\nIndizes/Marktbreite: vorhanden.\n### 2. Thesen-Update\n",
        fetcher=lambda _: _with_adj_close(data), as_of_time=now,
    )
    assert not findings
    assert f"Datenstichtag: {current_day[-1].date().isoformat()}" in result
    assert f"Datenstichtag: {prior[-1].date().isoformat()}" not in result


def test_materially_stale_common_sector_cutoff_is_explicitly_warned():
    import pandas as pd

    idx = pd.bdate_range(end="2026-05-20", periods=125).tz_localize("UTC")
    columns = pd.MultiIndex.from_product([SYMBOLS, ["Close"]])
    data = pd.DataFrame(
        {col: [100.0 + i * 0.2 for i in range(len(idx))] for col in columns},
        index=idx,
    )
    result, findings = append_live_market_snapshot(
        "### 1. Trading-Radar\nIndizes/Marktbreite: vorhanden.\n### 2. Thesen-Update\n",
        fetcher=lambda _: _with_adj_close(data),
        as_of_time=pd.Timestamp("2026-06-05 23:15", tz="America/New_York"),
    )
    assert not findings
    assert "WARNUNG Marktbreite" in result
    assert "mehr als 7 Kalendertage" in result


def _data_with_current_session(session_date, periods=125):
    prior = pd.bdate_range(end=pd.Timestamp(session_date) - pd.Timedelta(days=1),
                            periods=periods).tz_localize("UTC")
    current = pd.DatetimeIndex([pd.Timestamp(session_date, tz="UTC")])
    idx = prior.append(current)
    columns = pd.MultiIndex.from_product([SYMBOLS, ["Close"]])
    data = pd.DataFrame(
        {col: [100.0 + i * 0.2 for i in range(len(idx))] for col in columns},
        index=idx,
    )
    return _with_adj_close(data), prior[-1], current[-1]


def test_nyse_close_buffer_boundary_16_14_excludes_current_session():
    data, prior_last, current = _data_with_current_session("2026-06-05")
    result, findings = append_live_market_snapshot(
        "1. Trading-Radar\nIndizes/Marktbreite: vorhanden.\n2. Thesen-Update\n",
        fetcher=lambda _: _with_adj_close(data),
        as_of_time=pd.Timestamp("2026-06-05 16:14", tz="America/New_York"),
    )
    assert not findings
    assert f"Stichtag {prior_last.date().isoformat()}" in result
    assert f"Stichtag {current.date().isoformat()}" not in result


def test_nyse_breadth_and_vix_dxy_keep_independent_completed_cutoffs():
    data, prior_last, current = _data_with_current_session("2026-06-05")
    report = (
        "1. Trading-Radar\n"
        "Marktregime: neutral.\n"
        "Dollar/Liquidität/Volatilität: bestehender Text.\n"
        "Indizes/Marktbreite: vorhanden.\n"
        "2. Thesen-Update\n"
    )
    result, findings = append_live_market_snapshot(
        report,
        fetcher=lambda _: _with_adj_close(data),
        as_of_time=pd.Timestamp("2026-06-05 16:15", tz="America/New_York"),
    )

    assert findings == []
    # XNYS has completed its close plus the 15-minute publication buffer.
    assert (
        f"gemeinsamer abgeschlossener Datenstichtag {current.date().isoformat()}"
        in result
    )
    # VIX/DXY use their own later common close boundary; at 16:15 ET the
    # current DXY daily bar is not complete, so both risk observations stay
    # anchored to the prior common session.
    assert f"Volatilität VIX:" in result
    assert f"Datenstichtag: {prior_last.date().isoformat()}" in next(
        line for line in result.splitlines() if line.startswith("- Volatilität VIX:")
    )
    assert f"Datenstichtag: {prior_last.date().isoformat()}" in next(
        line for line in result.splitlines() if line.startswith("- Dollar-Proxy")
    )
    assert (
        f"Marktregime-Datenstichtag: {prior_last.date().isoformat()}"
        in result
    )


def test_nyse_close_buffer_boundary_16_15_includes_current_session():
    data, prior_last, current = _data_with_current_session("2026-06-05")
    result, findings = append_live_market_snapshot(
        "1. Trading-Radar\nIndizes/Marktbreite: vorhanden.\n2. Thesen-Update\n",
        fetcher=lambda _: _with_adj_close(data),
        as_of_time=pd.Timestamp("2026-06-05 16:15", tz="America/New_York"),
    )
    assert not findings
    assert f"Stichtag {current.date().isoformat()}" in result
    assert f"Stichtag {prior_last.date().isoformat()}" not in result


def test_nyse_close_buffer_boundary_16_16_includes_current_session():
    data, _, current = _data_with_current_session("2026-06-05")
    result, findings = append_live_market_snapshot(
        "1. Trading-Radar\nIndizes/Marktbreite: vorhanden.\n2. Thesen-Update\n",
        fetcher=lambda _: _with_adj_close(data),
        as_of_time=pd.Timestamp("2026-06-05 16:16", tz="America/New_York"),
    )
    assert not findings
    assert f"Stichtag {current.date().isoformat()}" in result


def test_nyse_early_close_uses_actual_session_close_plus_publication_buffer():
    data, prior_last, current = _data_with_current_session("2026-11-27")
    before_buffer, findings_before = append_live_market_snapshot(
        "1. Trading-Radar\nIndizes/Marktbreite: vorhanden.\n2. Thesen-Update\n",
        fetcher=lambda _: _with_adj_close(data),
        as_of_time=pd.Timestamp("2026-11-27 13:14", tz="America/New_York"),
    )
    after_buffer, findings_after = append_live_market_snapshot(
        "1. Trading-Radar\nIndizes/Marktbreite: vorhanden.\n2. Thesen-Update\n",
        fetcher=lambda _: _with_adj_close(data),
        as_of_time=pd.Timestamp("2026-11-27 13:15", tz="America/New_York"),
    )
    assert not findings_before and not findings_after
    assert f"Stichtag {current.date().isoformat()}" not in before_buffer
    assert f"Stichtag {current.date().isoformat()}" in after_buffer
    assert f"Stichtag {prior_last.date().isoformat()}" not in after_buffer


def test_snapshot_clock_is_captured_exactly_once_and_reused_for_report_stamp(monkeypatch):
    original_now = pd.Timestamp.now
    calls = []

    def counted_now(*args, **kwargs):
        calls.append((args, kwargs))
        return pd.Timestamp("2026-06-05 23:15", tz="America/New_York")

    monkeypatch.setattr(pd.Timestamp, "now", counted_now)
    data = _data(125)
    result, findings = append_live_market_snapshot(
        "1. Trading-Radar\nIndizes/Marktbreite: vorhanden.\n2. Thesen-Update\n",
        fetcher=lambda _: _with_adj_close(data),
    )
    monkeypatch.setattr(pd.Timestamp, "now", original_now)
    assert not findings
    assert len(calls) == 1
    assert "- Datenstand UTC: 2026-06-06T03:15:00+00:00" in result


# M-09 time-control coverage: exchange sessions, conservative fallback and DST.
def _time_test_data_with_current_session(session_date, *, prior_end=None, periods=125):
    prior_end = prior_end or (pd.Timestamp(session_date) - pd.Timedelta(days=1)).date().isoformat()
    prior = pd.bdate_range(end=prior_end, periods=periods).tz_localize("UTC")
    current = pd.DatetimeIndex([pd.Timestamp(session_date, tz="UTC")])
    idx = prior.append(current)
    columns = pd.MultiIndex.from_product([SYMBOLS, ["Close"]])
    data = pd.DataFrame(
        {col: [100.0 + i * 0.2 for i in range(len(idx))] for col in columns},
        index=idx,
    )
    return _with_adj_close(data)


def _assert_common_cutoff(result, expected_date):
    assert f"gemeinsamer abgeschlossener Datenstichtag {expected_date}" in result


def _block_exchange_calendars_import(monkeypatch):
    import builtins

    original_import = builtins.__import__
    blocked = []

    def import_without_exchange_calendars(name, globals=None, locals=None, fromlist=(), level=0):
        if name == "exchange_calendars":
            blocked.append(name)
            raise ImportError("exchange_calendars intentionally blocked by test")
        return original_import(name, globals, locals, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", import_without_exchange_calendars)
    return blocked


def test_xnys_holiday_uses_last_completed_real_session_not_holiday_date():
    import pytest
    pytest.importorskip("exchange_calendars")

    # 2026-07-03 is the observed Independence Day NYSE holiday.
    data = _time_test_data_with_current_session("2026-07-03", prior_end="2026-07-02")
    result, findings = append_live_market_snapshot(
        "1. Trading-Radar\nIndizes/Marktbreite: vorhanden.\n2. Thesen-Update\n",
        fetcher=lambda _: _with_adj_close(data),
        as_of_time=pd.Timestamp("2026-07-03 16:15", tz="America/New_York"),
    )
    assert not findings
    _assert_common_cutoff(result, "2026-07-02")
    assert "gemeinsamer abgeschlossener Datenstichtag 2026-07-03" not in result


@pytest.mark.parametrize("weekend_date", ["2026-06-06", "2026-06-07"])
def test_xnys_weekend_uses_friday_as_last_completed_session(weekend_date):
    import pytest
    pytest.importorskip("exchange_calendars")

    data = _time_test_data_with_current_session(weekend_date, prior_end="2026-06-05")
    result, findings = append_live_market_snapshot(
        "1. Trading-Radar\nIndizes/Marktbreite: vorhanden.\n2. Thesen-Update\n",
        fetcher=lambda _: _with_adj_close(data),
        as_of_time=pd.Timestamp(f"{weekend_date} 16:15", tz="America/New_York"),
    )
    assert not findings
    _assert_common_cutoff(result, "2026-06-05")
    assert f"gemeinsamer abgeschlossener Datenstichtag {weekend_date}" not in result


@pytest.mark.parametrize("clock", ["2026-06-05 16:14", "2026-06-05 16:15"])
def test_missing_exchange_calendars_fails_closed_on_regular_day(monkeypatch, clock):
    blocked = _block_exchange_calendars_import(monkeypatch)
    fetch_calls = []
    report = "1. Trading-Radar\nIndizes/Marktbreite: vorhanden.\n2. Thesen-Update\n"

    result, findings = append_live_market_snapshot(
        report,
        fetcher=lambda _: fetch_calls.append(True),
        as_of_time=pd.Timestamp(clock, tz="America/New_York"),
    )

    assert result == report
    assert blocked == ["exchange_calendars"]
    assert fetch_calls == []
    assert len(findings) == 1
    assert "NYSE-Kalenderfehler" in findings[0]


def test_xnys_early_close_is_recognized_at_1315_with_publication_buffer():
    """The installed XNYS calendar recognizes the 13:00 early close + 15 min."""
    pytest.importorskip("exchange_calendars")
    data = _time_test_data_with_current_session("2026-11-27", prior_end="2026-11-25")
    regular_result, regular_findings = append_live_market_snapshot(
        "1. Trading-Radar\nIndizes/Marktbreite: vorhanden.\n2. Thesen-Update\n",
        fetcher=lambda _: _with_adj_close(data),
        as_of_time=pd.Timestamp("2026-11-27 13:15", tz="America/New_York"),
    )
    assert not regular_findings
    _assert_common_cutoff(regular_result, "2026-11-27")


def test_missing_exchange_calendars_fails_closed_on_early_close_day(monkeypatch):
    """No guessed regular close may replace the missing XNYS calendar."""
    blocked = _block_exchange_calendars_import(monkeypatch)
    fetch_calls = []
    report = "1. Trading-Radar\nIndizes/Marktbreite: vorhanden.\n2. Thesen-Update\n"

    result, findings = append_live_market_snapshot(
        report,
        fetcher=lambda _: fetch_calls.append(True),
        as_of_time=pd.Timestamp("2026-11-27 13:15", tz="America/New_York"),
    )

    assert result == report
    assert blocked == ["exchange_calendars"]
    assert fetch_calls == []
    assert len(findings) == 1
    assert "NYSE-Kalenderfehler" in findings[0]


def test_naive_new_york_and_equivalent_utc_aware_timestamp_have_same_cutoff():
    data = _time_test_data_with_current_session("2026-06-05", prior_end="2026-06-04")
    report = "1. Trading-Radar\nIndizes/Marktbreite: vorhanden.\n2. Thesen-Update\n"
    naive_result, naive_findings = append_live_market_snapshot(
        report, fetcher=lambda _: _with_adj_close(data),
        as_of_time=pd.Timestamp("2026-06-05 16:15"),
    )
    utc_result, utc_findings = append_live_market_snapshot(
        report, fetcher=lambda _: _with_adj_close(data),
        as_of_time=pd.Timestamp("2026-06-05 20:15", tz="UTC"),
    )
    assert not naive_findings and not utc_findings
    _assert_common_cutoff(naive_result, "2026-06-05")
    _assert_common_cutoff(utc_result, "2026-06-05")
    assert "- Datenstand UTC: 2026-06-05T20:15:00+00:00" in naive_result
    assert "- Datenstand UTC: 2026-06-05T20:15:00+00:00" in utc_result


@pytest.mark.parametrize(
    ("local_time", "utc_time", "session_date"),
    [
        ("2026-03-08 03:30", "2026-03-08 07:30", "2026-03-08"),
        ("2026-11-01 02:30", "2026-11-01 07:30", "2026-11-01"),
    ],
)
def test_dst_transition_naive_and_utc_aware_times_remain_equivalent(
    local_time, utc_time, session_date
):
    data = _time_test_data_with_current_session(session_date, prior_end="2026-03-06" if "03-08" in session_date else "2026-10-30")
    report = "1. Trading-Radar\nIndizes/Marktbreite: vorhanden.\n2. Thesen-Update\n"
    naive_result, naive_findings = append_live_market_snapshot(
        report, fetcher=lambda _: _with_adj_close(data), as_of_time=pd.Timestamp(local_time),
    )
    utc_result, utc_findings = append_live_market_snapshot(
        report, fetcher=lambda _: _with_adj_close(data), as_of_time=pd.Timestamp(utc_time, tz="UTC"),
    )
    assert not naive_findings and not utc_findings
    expected_utc = pd.Timestamp(utc_time, tz="UTC").isoformat()
    assert f"- Datenstand UTC: {expected_utc}" in naive_result
    assert f"- Datenstand UTC: {expected_utc}" in utc_result
    expected_prior_session = "2026-03-06" if "03-08" in session_date else "2026-10-30"
    _assert_common_cutoff(naive_result, expected_prior_session)
    _assert_common_cutoff(utc_result, expected_prior_session)


@pytest.mark.parametrize(
    ("naive_time", "expected_exception"),
    [
        ("2026-03-08 02:30", "NonExistentTimeError"),
        ("2026-11-01 01:30", "AmbiguousTimeError"),
    ],
)
def test_nonexistent_or_ambiguous_naive_dst_time_is_not_silently_reinterpreted(
    naive_time, expected_exception
):
    data = _data(125)
    with pytest.raises(Exception) as exc_info:
        append_live_market_snapshot(
            "1. Trading-Radar\nIndizes/Marktbreite: vorhanden.\n2. Thesen-Update\n",
            fetcher=lambda _: _with_adj_close(data),
            as_of_time=pd.Timestamp(naive_time),
        )
    # pandas 2.x (pytz) raises NonExistentTimeError/AmbiguousTimeError;
    # pandas 3.x (zoneinfo) may expose the same localization rejection as ValueError.
    # The contract is that the invalid local wall-clock time is rejected, not the
    # concrete exception class chosen by the pandas timezone backend.
    assert (
        type(exc_info.value).__name__ == expected_exception
        or isinstance(exc_info.value, ValueError)
    )
    assert naive_time in str(exc_info.value)


def test_sector_rs_inner_join_uses_only_identical_valid_timestamps_without_filling():
    import exchange_calendars as xc

    symbols = ["^GSPC", "^IXIC", "^RUT", "^VIX", "DX-Y.NYB", "^TNX", "TLT",
               "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY", "SPY"]
    index = pd.DatetimeIndex(
        xc.get_calendar("XNYS").sessions_in_range("2026-07-01", "2026-12-11")[-100:]
    )
    columns = pd.MultiIndex.from_product([symbols, ["Close", "Adj Close"]])
    data = pd.DataFrame(100.0, index=index, columns=columns)
    ratio = pd.Series(1.0, index=index)
    # Independent gaps create non-identical timestamp sets. A valid inner
    # join must remove both dates, not forward-fill either instrument.
    data.loc[index[-30], ("XLB", "Adj Close")] = float("nan")
    data.loc[index[-40], ("SPY", "Adj Close")] = float("nan")
    common = index.difference([index[-30], index[-40]])
    ratio.loc[common[-22]] = 1.0
    ratio.loc[common[-64]] = 0.9
    ratio.loc[common[-1]] = 1.1
    data[("XLB", "Adj Close")] = 100.0 * ratio
    data.loc[index[-30], ("XLB", "Adj Close")] = float("nan")
    data.loc[index[-40], ("SPY", "Adj Close")] = float("nan")

    report = (
        "### 1. Trading-Radar\nIndizes/Marktbreite: vorhanden.\n"
        "### 2. Thesen-Update\n### 4. Assetklassenvergleich\n### 5. Technische Kandidaten\n"
    )
    result, findings = append_live_market_snapshot(
        report, fetcher=lambda _: data,
        as_of_time=f"{index[-1].date().isoformat()}T23:00:00+00:00",
    )
    assert findings == []
    matrix = result.split("Relative-Stärke-Matrix", 1)[1].split("### 5.", 1)[0]
    assert "XLB) 1M-RS +10.00%; 3M-RS +22.22%" in matrix


def test_positive_infinity_is_excluded_from_rs_and_breadth_valid_cohorts():
    import exchange_calendars as xc

    symbols = ["^GSPC", "^IXIC", "^RUT", "^VIX", "DX-Y.NYB", "^TNX", "TLT",
               "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY", "SPY"]
    index = pd.DatetimeIndex(
        xc.get_calendar("XNYS").sessions_in_range("2026-07-01", "2026-12-11")[-100:]
    )
    columns = pd.MultiIndex.from_product([symbols, ["Close", "Adj Close"]])
    data = pd.DataFrame(100.0, index=index, columns=columns)
    data.loc[index[-30], ("XLB", "Adj Close")] = float("inf")
    data.loc[index[-1], ("XLY", "Adj Close")] = float("inf")
    report = (
        "### 1. Trading-Radar\nIndizes/Marktbreite: vorhanden.\n"
        "### 2. Thesen-Update\n### 4. Assetklassenvergleich\n### 5. Technische Kandidaten\n"
    )
    result, findings = append_live_market_snapshot(
        report, fetcher=lambda _: data,
        as_of_time=f"{index[-1].date().isoformat()}T23:00:00+00:00",
    )
    assert findings == []
    matrix = result.split("Relative-Stärke-Matrix", 1)[1].split("### 5.", 1)[0]
    assert "XLB) 1M-RS +0.00%; 3M-RS +0.00%" in matrix
    assert "Coverage 10/11" in result
    assert "0 von 10 gültigen Sektor-ETFs über eigenem SMA50" in result


def test_breadth_summary_labels_current_coverage_and_reference_cutoffs_explicitly():
    data, prior_last, current = _data_with_current_session("2026-06-05")
    result, findings = append_live_market_snapshot(
        "1. Trading-Radar\nIndizes/Marktbreite: vorhanden.\n2. Thesen-Update\n",
        fetcher=lambda _: _with_adj_close(data),
        as_of_time=pd.Timestamp("2026-06-05 23:15", tz="America/New_York"),
    )
    assert findings == []
    assert "11 von 11 gültigen ETFs über SMA50" in result
    assert "Coverage 11/11" in result
    assert f"am XNYS-Stichtag {current.date().isoformat()}" in result
    from trading_radar_market_first import _xnys_reference_session_dates
    references = _xnys_reference_session_dates(current.date(), (5, 10))
    assert f"am XNYS-Referenzstichtag {references[5].isoformat()}" in result
    assert f"am XNYS-Referenzstichtag {references[10].isoformat()}" in result
    assert "identische Kohorte 11/11" in result
    assert "11/11 gültige Sektor-ETFs" not in result
