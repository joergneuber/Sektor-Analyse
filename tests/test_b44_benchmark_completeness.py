import datetime as dt
import importlib.util
import sys
import types
from pathlib import Path

import pandas as pd
import pytest

sys.modules.setdefault("yfinance", types.SimpleNamespace(download=lambda *args, **kwargs: pd.DataFrame()))
import performance_benchmark as benchmark
import trading_radar_report_gate as report_gate


def _base_row(**overrides):
    row = {
        "Ticker": "AAA", "Name": "Alpha", "Richtung": "Long",
        "Status": "Offen", "Einstiegsdatum": "10.08.2026",
        "Einstieg": "100", "Ausstiegsdatum": "", "Ausstiegskurs": "",
        "Aktueller_Kurs": "999", "Performance_Seit_Einstieg%": "",
        "Produkt_Typ": "", "OS_WKN": "", "OS_Einstiegskurs": "",
        "OS_Aktueller_Kurs": "", "OS_Performance%": "",
        "Ideen_Quelle": "Test",
    }
    row.update(overrides)
    return row


def _history(values=(100.0, 110.0), dates=("2026-08-10", "2026-11-30")):
    series = pd.Series(values, index=pd.to_datetime(list(dates)))
    series.attrs["ohlcv_quality"] = {"quality_status": "PASS", "reason_codes": []}
    return series


def _run(monkeypatch, tmp_path, rows, histories):
    import market_cache
    monkeypatch.setattr(market_cache, "get_yf_histories", lambda tickers: {})
    monkeypatch.setattr(benchmark, "_load_positions", lambda: pd.DataFrame(rows))
    calls = []
    def download(ticker, start, end):
        calls.append(ticker)
        return histories.get(ticker, pd.Series(dtype=float)).copy()
    monkeypatch.setattr(benchmark, "_download_close", download)
    monkeypatch.setattr(benchmark, "OUTPUT_FILE", tmp_path / "Benchmark_Live.txt")
    return benchmark.calculate_benchmark(), calls


def test_empty_market_data_source_has_explicit_quality_reason(monkeypatch):
    monkeypatch.setattr(benchmark.yf, "download", lambda *args, **kwargs: pd.DataFrame())
    series = benchmark._download_close("AAA", dt.date(2026, 8, 7), dt.date(2026, 12, 1))
    assert series.empty
    assert series.attrs["ohlcv_quality"]["quality_status"] == "UNAVAILABLE"
    assert series.attrs["ohlcv_quality"]["reason_codes"] == ["MARKET_DATA_EMPTY"]


def test_early_workflow_cutoff_uses_current_utc_and_last_completed_session(monkeypatch):
    captured = {}
    class FixedDateTime(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            value = cls(2026, 12, 1, 4, 10, tzinfo=dt.timezone.utc)
            return value if tz else value.replace(tzinfo=None)

    quality = type("Quality", (), {"quality_status": "PASS", "to_dict": lambda self: {"quality_status": "PASS"}})()
    def last_completed(ticker, as_of):
        captured["calendar_as_of"] = as_of
        return "2026-11-30"
    def calendar_sessions(ticker, start, end):
        return ["2026-11-30"]
    def quality_gate(frame, ticker, **kwargs):
        captured["gate_as_of"] = kwargs["as_of"]
        completed = frame.loc[frame.index.date <= dt.date(2026, 11, 30)].copy()
        return completed, quality
    fake_gate = types.SimpleNamespace(
        _last_completed_session_date=last_completed,
        _calendar_sessions=calendar_sessions,
        apply_ohlcv_quality_gate=quality_gate,
    )
    monkeypatch.setattr(benchmark.dt, "datetime", FixedDateTime)
    monkeypatch.setitem(sys.modules, "ohlcv_quality_gate", fake_gate)
    raw = pd.DataFrame(
        {"Close": [110.0, 999.0]},
        index=pd.to_datetime(["2026-11-30", "2026-12-01"]),
    )
    monkeypatch.setattr(benchmark.yf, "download", lambda *args, **kwargs: raw.copy())

    series = benchmark._download_close(
        "AAA", dt.date(2026, 8, 7), dt.date(2026, 12, 1)
    )
    assert captured["calendar_as_of"] == dt.datetime(2026, 12, 1, 4, 10, tzinfo=dt.timezone.utc)
    assert captured["gate_as_of"] == captured["calendar_as_of"]
    assert list(series.index.date) == [dt.date(2026, 11, 30)]
    assert series.iloc[0] == 110.0


def test_weekend_valuation_uses_calendar_returned_friday_session(monkeypatch):
    captured = {}
    class WeekendDateTime(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            value = cls(2026, 12, 5, 4, 10, tzinfo=dt.timezone.utc)
            return value if tz else value.replace(tzinfo=None)

    quality = type("Quality", (), {"quality_status": "PASS", "to_dict": lambda self: {"quality_status": "PASS"}})()
    def last_completed(ticker, as_of):
        captured["as_of"] = as_of
        return "2026-12-04"
    def quality_gate(frame, ticker, **kwargs):
        return frame.loc[frame.index.date <= dt.date(2026, 12, 4)].copy(), quality
    fake_gate = types.SimpleNamespace(
        _last_completed_session_date=last_completed,
        _calendar_sessions=lambda ticker, start, end: ["2026-12-04"],
        apply_ohlcv_quality_gate=quality_gate,
    )
    monkeypatch.setattr(benchmark.dt, "datetime", WeekendDateTime)
    monkeypatch.setitem(sys.modules, "ohlcv_quality_gate", fake_gate)
    raw = pd.DataFrame(
        {"Close": [115.0, 999.0]},
        index=pd.to_datetime(["2026-12-04", "2026-12-05"]),
    )
    monkeypatch.setattr(benchmark.yf, "download", lambda *args, **kwargs: raw.copy())

    series = benchmark._download_close(
        "AAA", dt.date(2026, 8, 7), dt.date(2026, 12, 5)
    )
    assert captured["as_of"] == dt.datetime(2026, 12, 5, 4, 10, tzinfo=dt.timezone.utc)
    assert list(series.index.date) == [dt.date(2026, 12, 4)]
    assert series.iloc[0] == 115.0


def test_fully_complete_nonempty_basis_is_ok_and_uses_actual_completed_close(monkeypatch, tmp_path):
    histories = {
        "AAA": _history(),
        "EUNL.DE": _history((200.0, 220.0)),
    }
    result, _ = _run(monkeypatch, tmp_path, [_base_row()], histories)
    assert result["status"] == "fully"
    assert result["ok"] is True
    assert (result["expected_count"], result["calculated_count"], result["excluded_count"]) == (1, 1, 0)
    assert result["records"][0]["system_end_date"] == "2026-11-30"
    assert result["valuation_date"] == dt.date.today().isoformat()
    assert "system_end_date=2026-11-30" in result["text"]
    assert "Benchmark-Bewertungsstichtag:" in result["text"]
    assert "Benchmark-Ende:" in result["text"]
    assert "Benchmark-Zeitraum:" in result["text"]
    assert (tmp_path / "Benchmark_Live.txt").exists()


def test_benchmark_prefers_validated_sqlite_history_before_direct_yahoo(monkeypatch, tmp_path):
    db_path = tmp_path / "historical_ohlcv.sqlite"
    db_path.write_bytes(b"test-db-placeholder")
    monkeypatch.setenv("NMM_HISTORICAL_OHLCV_DB", str(db_path))
    cached = pd.DataFrame(
        {
            "Open": [199.0, 219.0], "High": [201.0, 221.0],
            "Low": [198.0, 218.0], "Close": [200.0, 220.0],
            "Adj Close": [200.0, 220.0], "Volume": [1000.0, 1000.0],
        },
        index=pd.to_datetime(["2026-08-10", "2026-11-30"]),
    )
    cached.attrs["ohlcv_quality"] = {
        "quality_status": "PASS", "reason_codes": [],
    }
    cached.attrs["history_sources"] = {
        "2026-08-10": "Yahoo:yfinance:EUNL.DE",
        "2026-11-30": "Yahoo:yfinance:EUNL.DE",
    }
    monkeypatch.setattr(
        "historical_ohlcv.load_recent_history",
        lambda ticker, db_path, window_sessions: cached.copy(),
    )
    monkeypatch.setattr(
        "ohlcv_quality_gate.apply_ohlcv_quality_gate",
        lambda frame, ticker, **kwargs: (
            frame.copy(),
            type("Quality", (), {
                "quality_status": "PASS",
                "to_dict": lambda self: {"quality_status": "PASS", "reason_codes": []},
            })(),
        ),
    )
    monkeypatch.setattr(
        "ohlcv_quality_gate.historical_frame_as_of",
        lambda frame, ticker: pd.Timestamp("2026-12-01T00:00:00Z"),
    )
    monkeypatch.setattr(
        benchmark.yf, "download",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("Yahoo direct must not replace a validated SQLite history")
        ),
    )
    result = benchmark._download_close(
        "EUNL.DE", dt.date(2026, 8, 7), dt.date(2026, 11, 30)
    )
    assert result.tolist() == [200.0, 220.0]
    assert result.attrs["benchmark_history_source"] == "SQLite:historical_ohlcv.sqlite"
    assert result.attrs["ohlcv_quality"]["quality_status"] == "PASS"


def test_eunl_reference_position_is_counted_but_not_a_system_trade(monkeypatch, tmp_path):
    result, _ = _run(
        monkeypatch, tmp_path,
        [_base_row(), _base_row(Ticker="EUNL.DE", Name="MSCI World")],
        {"AAA": _history(), "EUNL.DE": _history((200.0, 220.0))},
    )
    assert result["expected_count"] == 1
    assert result["calculated_count"] == 1
    assert result["benchmark_excluded_count"] == 1
    assert "Benchmark-Referenzposition: ticker=EUNL.DE;" in result["text"]
    errors = []
    report_gate._validate_live_benchmark_completeness(result["text"], errors)
    assert errors == []


def test_missing_system_start_and_end_prices_are_separately_reported(monkeypatch, tmp_path):
    result, _ = _run(
        monkeypatch, tmp_path, [_base_row(Einstiegsdatum="01.07.2026", Einstieg="")],
        {"AAA": pd.Series(dtype=float), "EUNL.DE": pd.Series(dtype=float)},
    )
    assert result["status"] == "failed"
    assert result["ok"] is False
    excluded = result["excluded_positions"][0]
    assert "missing_system_start_price" in excluded["reasons"]
    assert "missing_system_end_price" in excluded["reasons"]
    assert result["missing_system_start_prices"] == [excluded["identity"]]
    assert result["missing_system_end_prices"] == [excluded["identity"]]


def test_missing_benchmark_start_and_end_prices_are_separately_reported(monkeypatch, tmp_path):
    result, _ = _run(
        monkeypatch, tmp_path, [_base_row()],
        {"AAA": _history(), "EUNL.DE": pd.Series(dtype=float)},
    )
    assert result["status"] == "failed"
    excluded = result["excluded_positions"][0]
    assert "missing_benchmark_start_price" in excluded["reasons"]
    assert "missing_benchmark_end_price" in excluded["reasons"]
    assert result["missing_benchmark_start_prices"] == [excluded["identity"]]
    assert result["missing_benchmark_end_prices"] == [excluded["identity"]]


def test_missing_benchmark_start_price_is_separate_from_benchmark_end(monkeypatch, tmp_path):
    benchmark_history = _history((float("nan"), 220.0))
    result, _ = _run(
        monkeypatch, tmp_path, [_base_row()],
        {"AAA": _history(), "EUNL.DE": benchmark_history},
    )
    excluded = result["excluded_positions"][0]
    assert "missing_benchmark_start_price" in excluded["reasons"]
    assert "missing_benchmark_end_price" not in excluded["reasons"]
    assert result["missing_benchmark_start_prices"] == [excluded["identity"]]
    assert result["missing_benchmark_end_prices"] == []


def test_missing_benchmark_end_price_is_separate_from_benchmark_start(monkeypatch, tmp_path):
    benchmark_history = _history((200.0, float("nan")))
    result, _ = _run(
        monkeypatch, tmp_path, [_base_row()],
        {"AAA": _history(), "EUNL.DE": benchmark_history},
    )
    excluded = result["excluded_positions"][0]
    assert "missing_benchmark_start_price" not in excluded["reasons"]
    assert "missing_benchmark_end_price" in excluded["reasons"]
    assert result["missing_benchmark_start_prices"] == []
    assert result["missing_benchmark_end_prices"] == [excluded["identity"]]


def test_incomplete_ohlcv_quality_gate_is_reported_as_exclusion_reason(monkeypatch, tmp_path):
    incomplete = pd.Series(dtype=float)
    incomplete.attrs["ohlcv_quality"] = {
        "quality_status": "INCOMPLETE",
        "reason_codes": ["LATEST_EXPECTED_BAR_INVALID", "VALID_RATIO_BELOW_95_PERCENT"],
    }
    result, _ = _run(
        monkeypatch, tmp_path, [_base_row()],
        {"AAA": _history(), "EUNL.DE": incomplete},
    )
    reasons = result["excluded_positions"][0]["reasons"]
    assert "benchmark_quality_incomplete" in reasons
    assert "benchmark_quality_latest_expected_bar_invalid" in reasons
    assert "benchmark_quality_valid_ratio_below_95_percent" in reasons
    assert "Benchmark-Berechnung wegen fehlender aktueller, zeitlich kompatibler Kursdaten nicht möglich." in result["text"]
    errors = []
    report_gate._validate_live_benchmark_completeness(result["text"], errors)
    assert errors == []


def test_existing_etf_etc_freshness_grace_is_visible_not_replaced_by_new_threshold(monkeypatch, tmp_path):
    benchmark_history = _history((200.0, 220.0))
    benchmark_history.attrs["ohlcv_quality"] = {
        "quality_status": "PASS_WITH_EXCLUSIONS",
        "reason_codes": ["ETF_ETC_FRESHNESS_GRACE_48H"],
    }
    result, _ = _run(
        monkeypatch, tmp_path, [_base_row()],
        {"AAA": _history(), "EUNL.DE": benchmark_history},
    )
    assert result["status"] == "fully"
    assert "benchmark_quality_status=PASS_WITH_EXCLUSIONS" in result["text"]
    assert "benchmark_quality_reasons=ETF_ETC_FRESHNESS_GRACE_48H" in result["text"]
    errors = []
    report_gate._validate_live_benchmark_completeness(result["text"], errors)
    assert errors == []


def test_pre_benchmark_closed_position_is_audited_but_not_part_of_expected_population(monkeypatch, tmp_path):
    old_trade = _base_row(
        Ticker="OLD", Status="Verkauft", Einstiegsdatum="01.01.2026",
        Ausstiegsdatum="31.07.2026", Ausstiegskurs="95",
    )
    result, calls = _run(
        monkeypatch, tmp_path, [_base_row(), old_trade],
        {"AAA": _history(), "EUNL.DE": _history((200.0, 220.0))},
    )
    assert result["status"] == "fully"
    assert result["ok"] is True
    assert (result["expected_count"], result["calculated_count"], result["excluded_count"]) == (1, 1, 0)
    assert result["out_of_scope_count"] == 1
    assert "OLD" not in calls
    assert "status=out_of_scope; reason=position_closed_before_benchmark_start" in result["text"]
    assert "invalid_position_date_order" not in result["out_of_scope_positions"][0]["reasons"]
    errors = []
    report_gate._validate_live_benchmark_completeness(result["text"], errors)
    assert errors == []


def test_invalid_position_rows_are_counted_and_have_explicit_reasons(monkeypatch, tmp_path):
    rows = [
        _base_row(Ticker="", Einstiegsdatum="kein Datum"),
        _base_row(Ticker="BBB", Richtung="", Einstiegsdatum="10.08.2026"),
        _base_row(Ticker="CCC", Status="unbekannt"),
    ]
    result, calls = _run(monkeypatch, tmp_path, rows, {})
    assert result["status"] == "failed"
    assert result["expected_count"] == 3
    assert result["calculated_count"] == 0
    assert result["excluded_count"] == 3
    assert calls == ["EUNL.DE"]
    all_reasons = [reason for item in result["excluded_positions"] for reason in item["reasons"]]
    assert "missing_or_invalid_ticker" in all_reasons
    assert "missing_or_invalid_entry_date" in all_reasons
    assert "missing_or_invalid_direction" in all_reasons
    assert "missing_or_invalid_position_status" in all_reasons


def test_optionsschein_is_excluded_and_underlying_is_never_downloaded(monkeypatch, tmp_path):
    option = _base_row(
        Ticker="FCX", Produkt_Typ="Optionsschein", OS_WKN="PK9UHB",
        OS_Einstiegskurs="1.19", OS_Aktueller_Kurs="1.29",
    )
    option["OS_Performance%"] = "8.4"
    result, calls = _run(
        monkeypatch, tmp_path, [option],
        {"FCX": _history(), "EUNL.DE": _history((200, 220))},
    )
    assert result["status"] == "failed"
    assert result["ok"] is False
    assert "optionsschein_without_time_compatible_own_close_series" in result["excluded_positions"][0]["reasons"]
    assert "FCX" not in calls
    assert result["benchmark_excluded_count"] == 0


def test_blank_product_type_with_os_wkn_is_also_detected_as_option(monkeypatch, tmp_path):
    option = _base_row(Ticker="FCX", OS_WKN="PK9UHB", OS_Einstiegskurs="1.19")
    result, calls = _run(monkeypatch, tmp_path, [option], {"FCX": _history(), "EUNL.DE": _history()})
    assert result["status"] == "failed"
    assert "FCX" not in calls
    assert "optionsschein_without_time_compatible_own_close_series" in result["excluded_positions"][0]["reasons"]


def test_os_wkn_overrides_nan_product_type_and_never_uses_underlying(monkeypatch, tmp_path):
    option = _base_row(
        Ticker="FCX", Produkt_Typ=float("nan"), OS_WKN="PK9UHB",
        OS_Einstiegskurs="1.19", OS_Aktueller_Kurs="1.29",
    )
    result, calls = _run(
        monkeypatch, tmp_path, [option],
        {"FCX": _history(), "EUNL.DE": _history((200.0, 220.0))},
    )
    assert result["status"] == "failed"
    assert "FCX" not in calls
    assert "optionsschein_without_time_compatible_own_close_series" in result["excluded_positions"][0]["reasons"]


def test_os_wkn_overrides_conflicting_product_type_and_never_uses_underlying(monkeypatch, tmp_path):
    option = _base_row(
        Ticker="FCX", Produkt_Typ="Aktie", OS_WKN="PK9UHB",
        OS_Einstiegskurs="1.19", OS_Aktueller_Kurs="1.29",
    )
    result, calls = _run(
        monkeypatch, tmp_path, [option],
        {"FCX": _history(), "EUNL.DE": _history((200.0, 220.0))},
    )
    assert result["status"] == "failed"
    assert "FCX" not in calls
    assert "optionsschein_without_time_compatible_own_close_series" in result["excluded_positions"][0]["reasons"]


def test_nan_optional_os_fields_do_not_turn_normal_position_into_option(monkeypatch, tmp_path):
    normal = _base_row(Produkt_Typ=float("nan"), OS_WKN=float("nan"))
    result, calls = _run(
        monkeypatch, tmp_path, [normal],
        {"AAA": _history(), "EUNL.DE": _history((200.0, 220.0))},
    )
    assert result["status"] == "fully"
    assert result["calculated_count"] == 1
    assert "AAA" in calls


def test_empty_basis_is_failed_not_success(monkeypatch, tmp_path):
    result, calls = _run(monkeypatch, tmp_path, [], {})
    assert result["status"] == "failed"
    assert result["ok"] is False
    assert result["expected_count"] == 0
    assert result["calculated_count"] == 0
    assert result["excluded_count"] == 0
    assert calls == ["EUNL.DE"]


@pytest.mark.parametrize("bad_entry", ["0", "-1", "nan", "not-a-price"])
def test_explicit_invalid_entry_price_is_not_replaced_by_underlying_history(monkeypatch, tmp_path, bad_entry):
    result, calls = _run(
        monkeypatch, tmp_path, [_base_row(Einstieg=bad_entry)],
        {"AAA": _history(), "EUNL.DE": _history((200, 220))},
    )
    assert result["status"] == "failed"
    assert result["calculated_count"] == 0
    assert "invalid_entry_price" in result["excluded_positions"][0]["reasons"]
    assert "AAA" not in calls


def test_duplicate_position_is_counted_and_excluded_with_reason(monkeypatch, tmp_path):
    row = _base_row()
    result, _ = _run(monkeypatch, tmp_path, [row, row.copy()], {
        "AAA": _history(), "EUNL.DE": _history((200, 220)),
    })
    assert result["status"] == "partial"
    assert result["ok"] is False
    assert result["expected_count"] == 2
    assert result["calculated_count"] == 1
    assert result["excluded_count"] == 1
    assert "duplicate_position_identity" in result["excluded_positions"][0]["reasons"]
    assert len({x["identity"] for x in result["excluded_positions"]} | {x["identity"] for x in result["records"]}) == 2


@pytest.mark.parametrize("value", [None, float("nan"), 0, -1, float("inf"), float("-inf"), "not-a-number"])
def test_invalid_prices_and_returns_fail_closed(value):
    if value in (0, -1):
        assert benchmark._norm_num(value) == float(value)
    else:
        assert benchmark._norm_num(value) is None
    assert not benchmark._valid_price(value)
    assert benchmark._system_return(value, 100) is None
    assert benchmark._system_return(100, value) is None


def test_equal_weighted_long_and_short_formulas_are_unchanged():
    assert benchmark._system_return(100, 110, short=False) == pytest.approx(10.0)
    assert benchmark._system_return(100, 80, short=True) == pytest.approx(25.0)




def test_missing_system_start_price_is_not_conflated_with_missing_end_price(monkeypatch, tmp_path):
    system = _history((float("nan"), 110.0), ("2026-08-10", "2026-11-30"))
    benchmark_history = _history((200.0, 220.0))
    result, _ = _run(
        monkeypatch, tmp_path,
        [_base_row(Einstiegsdatum="01.07.2026", Einstieg="")],
        {"AAA": system, "EUNL.DE": benchmark_history},
    )
    excluded = result["excluded_positions"][0]
    assert "missing_system_start_price" in excluded["reasons"]
    assert "missing_system_end_price" not in excluded["reasons"]
    assert result["missing_system_start_prices"] == [excluded["identity"]]
    assert result["missing_system_end_prices"] == []


def test_missing_system_end_price_is_reported_without_marking_start_missing(monkeypatch, tmp_path):
    row = _base_row(
        Status="Verkauft", Ausstiegsdatum="20.08.2026", Ausstiegskurs="",
    )
    system = _history((100.0, float("nan")), ("2026-08-10", "2026-08-20"))
    benchmark_history = _history((200.0, 220.0), ("2026-08-10", "2026-08-20"))
    result, _ = _run(monkeypatch, tmp_path, [row], {"AAA": system, "EUNL.DE": benchmark_history})
    excluded = result["excluded_positions"][0]
    assert "missing_system_start_price" not in excluded["reasons"]
    assert "missing_system_end_price" in excluded["reasons"]
    assert result["missing_system_start_prices"] == []
    assert result["missing_system_end_prices"] == [excluded["identity"]]


def test_benchmark_start_and_end_gaps_are_independent(monkeypatch, tmp_path):
    system = _history()
    benchmark_history = _history((float("nan"), float("nan")))
    result, _ = _run(monkeypatch, tmp_path, [_base_row()], {"AAA": system, "EUNL.DE": benchmark_history})
    excluded = result["excluded_positions"][0]
    assert "missing_benchmark_start_price" in excluded["reasons"]
    assert "missing_benchmark_end_price" in excluded["reasons"]
    assert result["missing_benchmark_start_prices"] == [excluded["identity"]]
    assert result["missing_benchmark_end_prices"] == [excluded["identity"]]


def test_report_gate_is_integrated_into_report_validation():
    fixture_path = Path(__file__).with_name("test_trading_radar_report_gate.py")
    spec = importlib.util.spec_from_file_location("b44_report_gate_fixture", fixture_path)
    fixture_module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fixture_module)
    base = fixture_module.report_fixture()
    evidence = _valid_evidence()
    marker = "Portfolio-Gesamtperformance: NICHT VERFÜGBAR; Ø Positionsperformance: NICHT VERFÜGBAR."
    report = base.replace(marker, marker + "\n" + evidence)
    errors = report_gate.validate_report(report)
    assert not any(error.startswith("B44:") for error in errors), errors


def test_legacy_live_benchmark_without_b44_markers_remains_compatible():
    legacy = "\\n".join([
        "LIVE-BENCHMARK vs. MSCI WORLD",
        "Benchmark: MSCI World | Ticker: EUNL.DE",
        "Methode: gleichgewichteter Trade-/Signalvergleich; kein Backtest.",
        "Ø System-Performance: +10,00 %",
    ])
    errors = []
    report_gate._validate_live_benchmark_completeness(legacy, errors)
    assert errors == []


def test_partial_b44_marker_without_live_benchmark_heading_fails_closed():
    errors = []
    report_gate._validate_live_benchmark_completeness("Benchmark-ok: true\\n", errors)
    assert any("außerhalb des erwarteten" in error for error in errors)


def _valid_evidence(status="fully", expected=1, calculated=1, excluded=0, position_status="calculated", reason="none"):
    identity = "0123456789abcdef"
    position = (
        f"Benchmark-Position: ticker=AAA; entry=2026-08-10; exit=n/a; position_status=offen; source_row=0; identity={identity}; "
        f"status={position_status}; reason={reason}; system_start_date=2026-08-10; "
        "system_end_date=2026-11-30; benchmark_start_date=2026-08-10; benchmark_end_date=2026-11-30; "
        "direction=LONG; system_start_price=100.0000000000; system_end_price=110.0000000000; "
        "system_quality_status=PASS; system_quality_reasons=none; "
        "benchmark_quality_status=PASS; benchmark_quality_reasons=none; "
        "benchmark_start_price=200.0000000000; benchmark_end_price=220.0000000000; "
        "system_return=10.0000000000; benchmark_return=10.0000000000; delta=0.0000000000"
    )
    return "\n".join([
        "LIVE-BENCHMARK vs. MSCI WORLD",
        "Benchmark: MSCI World | Ticker: EUNL.DE",
        "Methode: gleichgewichteter Trade-/Signalvergleich; arithmetischer Mittelwert der Einzelrenditen; kein Backtest.",
        f"Benchmark-Vollständigkeit: status={status}; expected={expected}; calculated={calculated}; excluded={excluded}; out_of_scope=0",
        f"Benchmark-Status: {status}",
        f"Benchmark-ok: {'true' if status == 'fully' else 'false'}",
        f"Benchmark-Positionen: expected={expected}; calculated={calculated}; excluded={excluded}; out_of_scope=0",
        "Benchmark-Start: 2026-08-07",
        "Berichtstag: 2026-12-01",
        "Benchmark-Bewertungsstichtag: 2026-12-01",
        "Letzter verfügbarer Börsenschluss (EUNL.DE): 2026-11-30",
        "Benchmark-Außerhalb-Bewertungszeitraum: 0",
        "Ø System-Performance: +10,00 %",
        "Ø MSCI-World-Performance im jeweils gleichen Zeitraum: +10,00 %",
        "Out-/Underperformance: +0,00 %",
        f"Benchmark-Referenzpositionen ausgeschlossen: 1 (EUNL.DE bleibt ausschließlich Benchmark)",
        "Benchmark-Referenzposition: ticker=EUNL.DE; source_row=1; status=excluded; reason=benchmark_reference_not_system_trade",
        "Benchmark-Fehlende-Startpreise: KEINE",
        "Benchmark-Fehlende-Endpreise: KEINE",
        "Benchmark-Fehlende-Benchmark-Startpreise: KEINE",
        "Benchmark-Fehlende-Benchmark-Endpreise: KEINE",
        position,
    ])


def test_report_gate_accepts_unavailable_partial_benchmark_but_rejects_tampered_ok_flag():
    full = _valid_evidence()
    identity = "1111111111111111"
    excluded = (
        f"Benchmark-Position: ticker=BBB; entry=2026-08-11; exit=n/a; position_status=offen; source_row=2; identity={identity}; "
        "status=excluded; reason=missing_system_start_price; system_start_date=n/a; "
        "system_end_date=2026-11-30; benchmark_start_date=2026-08-11; "
        "benchmark_end_date=2026-11-30"
    )
    partial = full.replace(
        "status=fully; expected=1; calculated=1; excluded=0; out_of_scope=0",
        "status=partial; expected=2; calculated=1; excluded=1; out_of_scope=0",
    ).replace("Benchmark-Status: fully", "Benchmark-Status: partial")
    partial = partial.replace("Benchmark-ok: true", "Benchmark-ok: false")
    partial = partial.replace(
        "Benchmark-Positionen: expected=1; calculated=1; excluded=0; out_of_scope=0",
        "Benchmark-Positionen: expected=2; calculated=1; excluded=1; out_of_scope=0",
    )
    partial = partial.replace(
        "Ø System-Performance: +10,00 %", "Ø System-Performance: NICHT VERFÜGBAR"
    ).replace(
        "Ø MSCI-World-Performance im jeweils gleichen Zeitraum: +10,00 %",
        "Ø MSCI-World-Performance im jeweils gleichen Zeitraum: NICHT VERFÜGBAR",
    ).replace("Out-/Underperformance: +0,00 %", "Out-/Underperformance: NICHT VERFÜGBAR")
    partial = partial.replace(
        "Benchmark-Fehlende-Startpreise: KEINE",
        f"Benchmark-Fehlende-Startpreise: {identity}",
    )
    partial = partial.replace("LIVE-BENCHMARK vs. MSCI WORLD\n",
        "LIVE-BENCHMARK vs. MSCI WORLD\n"
        "Benchmark-Hinweis: Benchmark-Berechnung wegen fehlender aktueller, zeitlich kompatibler Kursdaten nicht möglich.\n")
    partial = partial.replace(
        "; system_start_price=100.0000000000; system_end_price=110.0000000000; "
        "system_quality_status=PASS; system_quality_reasons=none; "
        "benchmark_quality_status=PASS; benchmark_quality_reasons=none; "
        "benchmark_start_price=200.0000000000; benchmark_end_price=220.0000000000; "
        "system_return=10.0000000000; benchmark_return=10.0000000000; delta=0.0000000000",
        "; system_quality_status=PASS; system_quality_reasons=none; "
        "benchmark_quality_status=PASS; benchmark_quality_reasons=none",
    ) + "\n" + excluded
    errors = []
    report_gate._validate_live_benchmark_completeness(partial, errors)
    assert errors == [], errors

    tampered = partial.replace("Benchmark-ok: false", "Benchmark-ok: true")
    errors = []
    report_gate._validate_live_benchmark_completeness(tampered, errors)
    assert any("ok darf nur" in error for error in errors)


def test_report_gate_accepts_complete_b44_evidence():
    errors = []
    report_gate._validate_live_benchmark_completeness(_valid_evidence(), errors)
    assert errors == []


def test_partial_calculation_is_explicit_unavailable_and_does_not_block_report_finality(monkeypatch, tmp_path):
    option = _base_row(
        Ticker="FCX", Produkt_Typ="Optionsschein", OS_WKN="PK9UHB",
        OS_Einstiegskurs="1.19", OS_Aktueller_Kurs="1.29",
    )
    result, _ = _run(
        monkeypatch, tmp_path, [_base_row(), option],
        {"AAA": _history(), "FCX": _history(), "EUNL.DE": _history((200, 220))},
    )
    assert result["status"] == "partial"
    assert result["ok"] is False
    assert (result["expected_count"], result["calculated_count"], result["excluded_count"]) == (2, 1, 1)
    assert "Benchmark-Berechnung wegen fehlender aktueller, zeitlich kompatibler Kursdaten nicht möglich." in result["text"]
    assert "Ø System-Performance: NICHT VERFÜGBAR" in result["text"]
    assert "Ø MSCI-World-Performance im jeweils gleichen Zeitraum: NICHT VERFÜGBAR" in result["text"]
    assert "TRADE-DETAILS" not in result["text"]
    errors = []
    report_gate._validate_live_benchmark_completeness(result["text"], errors)
    assert errors == []


def test_partial_benchmark_does_not_block_overall_report_gate_when_other_sections_pass(
    monkeypatch, tmp_path,
):
    option = _base_row(
        Ticker="FCX", Produkt_Typ="Optionsschein", OS_WKN="PK9UHB",
        OS_Einstiegskurs="1.19", OS_Aktueller_Kurs="1.29",
    )
    result, _ = _run(
        monkeypatch, tmp_path, [_base_row(), option],
        {"AAA": _history(), "FCX": _history(), "EUNL.DE": _history((200, 220))},
    )
    fixture_path = Path(__file__).with_name("test_trading_radar_report_gate.py")
    spec = importlib.util.spec_from_file_location("b44_partial_finality_fixture", fixture_path)
    fixture_module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(fixture_module)
    report = fixture_module.report_fixture(ohlcv_warning=True)
    marker = (
        "Portfolio-Gesamtperformance: NICHT VERFÜGBAR; "
        "Ø Positionsperformance: NICHT VERFÜGBAR."
    )
    assert marker in report
    report = report.replace(marker, marker + "\n" + result["text"])
    errors = report_gate.validate_report(report)
    assert not any(error.startswith("B44:") for error in errors), errors


def test_failed_empty_calculation_is_validly_reported_but_never_ok(monkeypatch, tmp_path):
    result, _ = _run(monkeypatch, tmp_path, [], {})
    assert result["status"] == "failed"
    assert result["ok"] is False
    assert "Benchmark-Berechnung wegen fehlender aktueller, zeitlich kompatibler Kursdaten nicht möglich." in result["text"]
    errors = []
    report_gate._validate_live_benchmark_completeness(result["text"], errors)
    assert errors == []


def test_report_gate_rejects_count_mismatch_and_missing_exclusion_reason():
    evidence = _valid_evidence("partial", 2, 1, 1, "excluded", "none")
    errors = []
    report_gate._validate_live_benchmark_completeness(evidence, errors)
    assert any("Anzahl der Positionsnachweise" in e for e in errors)
    assert any("keinen konkreten Grund" in e for e in errors)


def test_report_gate_rejects_tampered_position_return_and_out_of_window_benchmark_date():
    evidence = _valid_evidence().replace(
        "system_return=10.0000000000", "system_return=99.0000000000"
    ).replace(
        "benchmark_start_date=2026-08-10", "benchmark_start_date=2026-08-09"
    )
    errors = []
    report_gate._validate_live_benchmark_completeness(evidence, errors)
    assert any("Benchmark-Kursdatum liegt außerhalb" in e for e in errors)
    assert any("Systemrendite stimmt nicht" in e for e in errors)


def test_report_gate_rejects_system_start_before_trade_entry():
    evidence = _valid_evidence().replace(
        "system_start_date=2026-08-10", "system_start_date=2026-08-09"
    )
    errors = []
    report_gate._validate_live_benchmark_completeness(evidence, errors)
    assert any("System-Startkurs liegt vor Einstieg" in error for error in errors)


def test_report_gate_rejects_system_end_after_closed_trade_exit():
    evidence = _valid_evidence().replace(
        "exit=n/a; position_status=offen", "exit=2026-11-29; position_status=verkauft"
    )
    errors = []
    report_gate._validate_live_benchmark_completeness(evidence, errors)
    assert any("System-Endkurs liegt nach" in error for error in errors)


def test_report_gate_rejects_missing_price_list_not_matching_position_reason():
    evidence = _valid_evidence().replace("Benchmark-Fehlende-Startpreise: KEINE",
                                          "Benchmark-Fehlende-Startpreise: 0123456789abcdef")
    errors = []
    report_gate._validate_live_benchmark_completeness(evidence, errors)
    assert any("Ausschlussgründen" in e for e in errors)



def test_weekend_report_separates_report_valuation_and_last_available_market_close(monkeypatch, tmp_path):
    class SundayDateTime(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            value = cls(2026, 12, 6, 7, 0)
            return value.replace(tzinfo=tz) if tz else value

    monkeypatch.setattr(benchmark.dt, "datetime", SundayDateTime)
    histories = {
        "AAA": _history((100.0, 115.0), ("2026-08-10", "2026-12-04")),
        "EUNL.DE": _history((200.0, 220.0), ("2026-08-10", "2026-12-04")),
    }
    result, calls = _run(monkeypatch, tmp_path, [_base_row()], histories)

    assert result["report_date"] == "2026-12-06"
    assert result["valuation_date"] == "2026-12-06"
    assert result["benchmark_last_close_date"] == "2026-12-04"
    assert "Berichtstag: 2026-12-06" in result["text"]
    assert "Bewertungsstichtag: 2026-12-06" in result["text"]
    assert "Letzter verfügbarer Börsenschluss (EUNL.DE): 2026-12-04" in result["text"]
    assert "Benchmark-Start: 2026-08-07" in result["text"]
    assert "Benchmark-Ende: 2026-12-06" in result["text"]
    assert "Benchmark-Zeitraum: 2026-08-07 bis 2026-12-06" in result["text"]
    errors = []
    report_gate._validate_live_benchmark_completeness(result["text"], errors)
    assert errors == []


def test_benchmark_reference_close_is_loaded_even_without_eligible_system_positions(monkeypatch, tmp_path):
    class SundayDateTime(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            value = cls(2026, 12, 6, 7, 0)
            return value.replace(tzinfo=tz) if tz else value

    monkeypatch.setattr(benchmark.dt, "datetime", SundayDateTime)
    histories = {
        "EUNL.DE": _history((200.0, 220.0), ("2026-08-10", "2026-12-04")),
    }
    result, calls = _run(monkeypatch, tmp_path, [], histories)
    assert "EUNL.DE" in calls
    assert result["benchmark_last_close_date"] == "2026-12-04"
    assert "Letzter verfügbarer Börsenschluss (EUNL.DE): 2026-12-04" in result["text"]


def test_calculate_benchmark_prefetches_unique_tickers_once_through_shared_cache(monkeypatch, tmp_path):
    import market_cache
    monkeypatch.setattr(benchmark, "_load_positions", lambda: pd.DataFrame([
        _base_row(Ticker="AAA"),
        _base_row(Ticker="AAA", Einstiegsdatum="11.08.2026", Einstieg="101"),
        _base_row(Ticker="BBB", Einstiegsdatum="12.08.2026", Einstieg="102"),
    ]))
    prefetch_calls = []
    prefetched = {ticker: pd.DataFrame({"Close": [100.0, 110.0]})
                  for ticker in ("AAA", "BBB", "EUNL.DE")}
    def fake_prefetch(tickers):
        prefetch_calls.append(list(tickers))
        return prefetched
    monkeypatch.setattr(market_cache, "get_yf_histories", fake_prefetch)
    def download_from_prefetch(ticker, start, end):
        assert ticker in benchmark._BENCHMARK_SHARED_HISTORY_PREFETCH
        assert benchmark._BENCHMARK_SHARED_HISTORY_PREFETCH[ticker] is prefetched[ticker]
        return _history((100.0, 110.0))
    monkeypatch.setattr(benchmark, "_download_close", download_from_prefetch)
    monkeypatch.setattr(benchmark, "OUTPUT_FILE", tmp_path / "Benchmark_Live.txt")

    benchmark.calculate_benchmark()

    assert prefetch_calls == [["AAA", "BBB", "EUNL.DE"]]


def test_download_close_consumes_shared_prefetch_without_second_yahoo_pull(monkeypatch, tmp_path):
    import ohlcv_quality_gate

    start = dt.date(2026, 8, 7)
    end = dt.date(2026, 12, 1)
    idx = pd.date_range(start, end, freq="B")
    frame = pd.DataFrame({
        "Open": [100.0] * len(idx),
        "High": [102.0] * len(idx),
        "Low": [99.0] * len(idx),
        "Close": [101.0] * len(idx),
        "Volume": [1000] * len(idx),
    }, index=idx)

    class Quality:
        quality_status = "PASS"
        def to_dict(self):
            return {"quality_status": "PASS", "reason_codes": []}

    monkeypatch.setenv("NMM_HISTORICAL_OHLCV_DB", str(tmp_path / "missing.sqlite"))
    monkeypatch.setattr(benchmark.yf, "download", lambda *a, **k: (_ for _ in ()).throw(AssertionError("direct Yahoo called")))
    monkeypatch.setattr(ohlcv_quality_gate, "_last_completed_session_date", lambda *a, **k: end.isoformat())
    monkeypatch.setattr(ohlcv_quality_gate, "_calendar_sessions", lambda *a, **k: [end.isoformat()])
    monkeypatch.setattr(
        ohlcv_quality_gate, "apply_ohlcv_quality_gate",
        lambda source, ticker, **kwargs: (source.copy(), Quality()),
    )
    previous = benchmark._BENCHMARK_SHARED_HISTORY_PREFETCH
    try:
        benchmark._BENCHMARK_SHARED_HISTORY_PREFETCH = {"AAA": frame}
        series = benchmark._download_close("AAA", start, end)
    finally:
        benchmark._BENCHMARK_SHARED_HISTORY_PREFETCH = previous

    assert not series.empty
    assert series.attrs["benchmark_history_source"] == "Yahoo Finance shared market_cache"


def test_download_close_does_not_bypass_a_blocked_shared_cache_record(monkeypatch, tmp_path):
    monkeypatch.setenv("NMM_HISTORICAL_OHLCV_DB", str(tmp_path / "missing.sqlite"))
    monkeypatch.setattr(
        benchmark.yf, "download",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("blocked cache must not fall back")),
    )
    blocked = pd.DataFrame()
    blocked.attrs["ohlcv_quality"] = {
        "quality_status": "INCOMPLETE",
        "reason_codes": ["YF_SOURCE_CLOSE_CONFLICT"],
    }
    previous = benchmark._BENCHMARK_SHARED_HISTORY_PREFETCH
    try:
        benchmark._BENCHMARK_SHARED_HISTORY_PREFETCH = {"AAA": blocked}
        series = benchmark._download_close(
            "AAA", dt.date(2026, 8, 7), dt.date(2026, 12, 1)
        )
    finally:
        benchmark._BENCHMARK_SHARED_HISTORY_PREFETCH = previous

    assert series.empty
    assert series.attrs["ohlcv_quality"]["reason_codes"] == ["YF_SOURCE_CLOSE_CONFLICT"]
