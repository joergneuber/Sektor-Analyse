import sys
import types
import datetime as dt

import pandas as pd

sys.modules.setdefault("yfinance", types.SimpleNamespace(download=lambda *args, **kwargs: pd.DataFrame()))
import performance_benchmark as benchmark


def _history(values=(100.0, 110.0), dates=("2026-08-10", "2026-11-30")):
    series = pd.Series(values, index=pd.to_datetime(list(dates)))
    series.attrs["ohlcv_quality"] = {"quality_status": "PASS", "reason_codes": []}
    return series


def test_validated_sqlite_histories_skip_shared_yahoo_batch(monkeypatch, tmp_path, capsys):
    positions = pd.DataFrame([{
        "Ticker": "AAA", "Name": "Alpha", "Richtung": "Long",
        "Status": "Offen", "Einstiegsdatum": "10.08.2026", "Einstieg": "100",
        "Ausstiegsdatum": "", "Ausstiegskurs": "", "Aktueller_Kurs": "110",
        "Performance_Seit_Einstieg%": "", "Produkt_Typ": "", "OS_WKN": "",
        "OS_Einstiegskurs": "", "OS_Aktueller_Kurs": "", "OS_Performance%": "",
        "Ideen_Quelle": "Test",
    }])
    histories = {"AAA": _history(), "EUNL.DE": _history((200.0, 220.0))}
    monkeypatch.setattr(benchmark, "_load_positions", lambda: positions)
    monkeypatch.setattr(
        benchmark, "_load_sqlite_close",
        lambda ticker, start, end: histories[ticker].copy(),
    )
    monkeypatch.setattr(
        benchmark, "_download_close",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("validated SQLite history must avoid further Yahoo downloads")
        ),
    )
    import market_cache
    monkeypatch.setattr(
        market_cache, "get_yf_histories",
        lambda tickers: (_ for _ in ()).throw(
            AssertionError("shared Yahoo batch must be skipped when SQLite covers every symbol")
        ),
    )
    monkeypatch.setattr(benchmark, "OUTPUT_FILE", tmp_path / "Benchmark_Live.txt")

    result = benchmark.calculate_benchmark()

    assert result["ok"] is True
    assert result["calculated_count"] == 1
    assert "BENCHMARK-SQLITE-PREFLIGHT | requested=2 | hits=2 | unresolved=0" in capsys.readouterr().out
    assert (tmp_path / "Benchmark_Live.txt").exists()


def test_shared_yahoo_batch_receives_only_symbols_missing_validated_sqlite_history(
    monkeypatch, tmp_path
):
    positions = pd.DataFrame([{
        "Ticker": "AAA", "Name": "Alpha", "Richtung": "Long",
        "Status": "Offen", "Einstiegsdatum": "10.08.2026", "Einstieg": "100",
        "Ausstiegsdatum": "", "Ausstiegskurs": "", "Aktueller_Kurs": "110",
        "Performance_Seit_Einstieg%": "", "Produkt_Typ": "", "OS_WKN": "",
        "OS_Einstiegskurs": "", "OS_Aktueller_Kurs": "", "OS_Performance%": "",
        "Ideen_Quelle": "Test",
    }])
    histories = {"AAA": _history(), "EUNL.DE": _history((200.0, 220.0))}
    batch_calls = []
    download_calls = []
    monkeypatch.setattr(benchmark, "_load_positions", lambda: positions)
    monkeypatch.setattr(
        benchmark, "_load_sqlite_close",
        lambda ticker, start, end: histories[ticker].copy() if ticker == "AAA" else None,
    )

    import market_cache

    def fake_batch(tickers):
        batch_calls.append(list(tickers))
        return {"EUNL.DE": pd.DataFrame({"Close": [200.0, 220.0]})}

    def fake_download(ticker, start, end):
        download_calls.append(ticker)
        return histories[ticker].copy()

    monkeypatch.setattr(market_cache, "get_yf_histories", fake_batch)
    monkeypatch.setattr(benchmark, "_download_close", fake_download)
    monkeypatch.setattr(benchmark, "OUTPUT_FILE", tmp_path / "Benchmark_Live.txt")

    result = benchmark.calculate_benchmark()

    assert result["ok"] is True
    assert batch_calls == [["EUNL.DE"]]
    assert download_calls == ["EUNL.DE"]


def test_sqlite_benchmark_uses_recent_history_and_runs_same_strict_quality_policy(
    monkeypatch, tmp_path, capsys
):
    from types import SimpleNamespace
    import historical_ohlcv
    import ohlcv_quality_gate

    db_path = tmp_path / "historical_ohlcv.sqlite"
    db_path.touch()
    monkeypatch.setenv("NMM_HISTORICAL_OHLCV_DB", str(db_path))
    recent = pd.DataFrame(
        {"Open": [100.0, 101.0], "High": [102.0, 103.0],
         "Low": [99.0, 100.0], "Close": [101.0, 102.0],
         "Adj Close": [101.0, 102.0], "Volume": [1000, 1100]},
        index=pd.to_datetime(["2026-11-27", "2026-11-30"]),
    )
    recent.attrs["history_sources"] = {
        "2026-11-27": "Yahoo Finance", "2026-11-30": "Yahoo Finance"
    }
    calls = {}

    def fake_recent(ticker, db_path, *, window_sessions):
        calls["recent"] = (ticker, db_path, window_sessions)
        return recent.copy()

    def fake_as_of(frame, ticker):
        calls["as_of"] = ticker
        return pd.Timestamp("2026-12-01T00:00:00Z")

    def fake_gate(frame, ticker, **kwargs):
        calls["gate"] = (ticker, kwargs)
        result = SimpleNamespace(
            quality_status="PASS",
            to_dict=lambda: {"ticker": ticker, "quality_status": "PASS", "reason_codes": []},
        )
        return frame.copy(), result

    monkeypatch.setattr(historical_ohlcv, "load_recent_history", fake_recent)
    monkeypatch.setattr(ohlcv_quality_gate, "historical_frame_as_of", fake_as_of)
    monkeypatch.setattr(ohlcv_quality_gate, "apply_ohlcv_quality_gate", fake_gate)

    series = benchmark._load_sqlite_close(
        "AAA", dt.date(2026, 8, 7), dt.date(2026, 12, 1)
    )

    assert series is not None
    assert list(series) == [101.0, 102.0]
    assert calls["recent"][0] == "AAA"
    assert calls["recent"][2] == 252
    assert calls["gate"][1] == {
        "window_sessions": 252, "require_structure": False,
        "preserve_expected_sessions": True, "full_history": False,
        "as_of": pd.Timestamp("2026-12-01T00:00:00Z"),
    }
    assert series.attrs["ohlcv_quality"]["quality_status"] == "PASS"
    output = capsys.readouterr().out
    assert "BENCHMARK-SQLITE-LOAD | ticker=AAA" in output
    assert "sql_seconds=" in output and "quality_gate_seconds=" in output
