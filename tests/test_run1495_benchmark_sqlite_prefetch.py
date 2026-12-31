import sys
import types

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
