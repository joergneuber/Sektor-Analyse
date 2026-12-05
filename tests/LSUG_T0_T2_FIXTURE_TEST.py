#!/usr/bin/env python3
"""Isolated LSUG T0-T2 contract tests.

LSUG.MI appears only for 2026-12-02 through 2026-12-04.
Long history required by 252-session consumers is represented only by a
clearly synthetic control ticker (SYNTH_CTRL_ETC.MI).
All prices are synthetic test values, never market evidence.

Run:
  python LSUG_T0_T2_FIXTURE_TEST.py --project-root /path/to/Sektor-Analyse-main
"""
from __future__ import annotations
import argparse, hashlib, importlib, os, sys, tempfile, types, sqlite3
from pathlib import Path
from contextlib import closing
import numpy as np
import pandas as pd


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project-root", required=True, type=Path)
    project_root = parser.parse_args().project_root.resolve()
    if not (project_root / "historical_ohlcv.py").is_file():
        raise SystemExit("ERROR: --project-root must contain historical_ohlcv.py")
    os.chdir(project_root)
    sys.path.insert(0, str(project_root))

    tmp = Path(tempfile.mkdtemp(prefix="lsug_consumer_t0_t2_")).resolve()
    db_base = tmp / "fixture_only_historical_ohlcv.sqlite"
    db_control_valid = tmp / "synthetic_control_valid.sqlite"
    db_control_no_trade = tmp / "synthetic_control_missing_session.sqlite"

    # Explicit temp path protection before project imports.
    os.environ["NMM_USE_HISTORICAL_OHLCV"] = "1"
    os.environ["NMM_HISTORICAL_OHLCV_DB"] = str(db_base)
    os.environ["NMM_OHLCV_QUALITY_REGISTRY"] = str(project_root / "ohlcv_quality_registry.csv")
    os.environ["NMM_OHLCV_GAP_REGISTRY"] = str(project_root / "ohlcv_quality_gap_registry.csv")
    assert db_base.parent == tmp and db_base.name != "historical_ohlcv.sqlite"

    # Provider stub: all network-like calls return empty data.
    class EmptyTicker:
        def history(self, **kwargs):
            return pd.DataFrame()
    fake_yf = types.ModuleType("yfinance")
    fake_yf.Ticker = lambda ticker: EmptyTicker()
    fake_yf.download = lambda *a, **k: pd.DataFrame()
    sys.modules["yfinance"] = fake_yf

    import historical_ohlcv as ho
    import ohlcv_quality_gate as qg
    ho.init_db(db_base)

    # LSUG fixture contains only target dates. 02.12 has no bars row.
    lsug_rows = [
        ("LSUG.MI", "2026-12-03", 101.0, 103.0, 100.0, 102.0, None, 100.0, "SYNTHETIC_TEST_FIXTURE"),
        ("LSUG.MI", "2026-12-04", 102.0, 104.0, 101.0, 103.0, 102.5, 250.0, "SYNTHETIC_TEST_FIXTURE"),
    ]
    control_rows = []
    for ticker, base in (("SYNTH_CTRL_A.MI", 50.0), ("SYNTH_CTRL_B.MI", 200.0)):
        for date, offset in (("2026-12-02", 0.0), ("2026-12-03", 1.0), ("2026-12-04", 2.0)):
            close = base + offset
            control_rows.append((ticker, date, close, close + 1, close - 1, close + .5,
                                 close + .25, 10.0, "SYNTHETIC_TEST_FIXTURE"))
    with closing(sqlite3.connect(db_base)) as conn, conn:
        conn.executemany(
            "INSERT INTO bars(ticker,date,open,high,low,close,adj_close,volume,source) VALUES(?,?,?,?,?,?,?,?,?)",
            lsug_rows + control_rows,
        )
        for ticker in ("LSUG.MI", "SYNTH_CTRL_A.MI", "SYNTH_CTRL_B.MI"):
            dates = [r[1] for r in lsug_rows + control_rows if r[0] == ticker]
            conn.execute(
                "INSERT INTO instruments(ticker,first_date,last_date,row_count,source) VALUES(?,?,?,?,?)",
                (ticker, min(dates), max(dates), len(dates), "SYNTHETIC_TEST_FIXTURE"),
            )

    # Long history is exclusively a synthetic control ticker, never LSUG.
    import exchange_calendars as xc
    cal = xc.get_calendar("XMIL")
    dates = [pd.Timestamp(x).strftime("%Y-%m-%d")
             for x in cal.sessions_in_range("2025-06-01", "2026-12-03")][-360:]
    if len(dates) != 360 or "2026-12-02" not in dates or "2026-12-03" not in dates:
        raise SystemExit("ERROR: XMIL calendar fixture unavailable")

    def create_control_db(path: Path, include_dec2: bool) -> None:
        ho.init_db(path)
        data = []
        for i, date in enumerate(dates):
            if date == "2026-12-02" and not include_dec2:
                continue
            close = 100.0 + i * .01
            data.append(("SYNTH_CTRL_ETC.MI", date, close, close + 1, close - 1,
                         close + .2, close + .1, 100.0, "SYNTHETIC_TEST_FIXTURE"))
        with closing(sqlite3.connect(path)) as conn, conn:
            conn.executemany(
                "INSERT INTO bars(ticker,date,open,high,low,close,adj_close,volume,source) VALUES(?,?,?,?,?,?,?,?,?)",
                data,
            )
            conn.execute(
                "INSERT INTO instruments(ticker,first_date,last_date,row_count,source) VALUES(?,?,?,?,?)",
                ("SYNTH_CTRL_ETC.MI", data[0][1], data[-1][1], len(data), "SYNTHETIC_TEST_FIXTURE"),
            )

    create_control_db(db_control_valid, True)
    create_control_db(db_control_no_trade, False)

    # Ensure all WAL writes are checkpointed before baseline SHA.
    for path in (db_base, db_control_valid, db_control_no_trade):
        with closing(sqlite3.connect(path)) as conn:
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    baseline_hashes = {path: sha256(path) for path in (db_base, db_control_valid, db_control_no_trade)}

    checks = []
    def check(ok: bool, label: str):
        if not ok:
            raise AssertionError(label)
        checks.append(label)

    # T0: isolated path, schema, integrity, FK and row-count baseline.
    for path in (db_base, db_control_valid, db_control_no_trade):
        check(path.parent == tmp and path.is_file(), f"T0 isolated path: {path.name}")
        with closing(sqlite3.connect(path)) as conn:
            check(conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok", f"T0 integrity: {path.name}")
            check(conn.execute("PRAGMA foreign_key_check").fetchall() == [], f"T0 foreign keys: {path.name}")
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            check({"metadata", "instruments", "bars"}.issubset(tables), f"T0 schema: {path.name}")
            check(conn.execute("SELECT COUNT(*) FROM bars").fetchone()[0] > 0, f"T0 rows: {path.name}")
    with closing(sqlite3.connect(db_base)) as conn:
        lsug_dates = [r[0] for r in conn.execute("SELECT date FROM bars WHERE ticker='LSUG.MI' ORDER BY date")]
    check(lsug_dates == ["2026-12-03", "2026-12-04"], "T0 LSUG fixture restricted to 03./04.12; no 02.12 bar")

    # T1: explicit expected-session DataFrame, 02.12 kept as NaN; LSUG only dates 02-04.
    raw = pd.DataFrame(
        {"Open":[np.nan,101.,102.],"High":[np.nan,103.,104.],"Low":[np.nan,100.,101.],
         "Close":[np.nan,102.,103.],"Adj Close":[np.nan,np.nan,102.5],"Volume":[np.nan,100.,250.]},
        index=pd.to_datetime(["2026-12-02","2026-12-03","2026-12-04"]),
    )
    gated, quality = qg.apply_ohlcv_quality_gate(
        raw, "LSUG.MI", window_sessions=3, require_structure=True,
        preserve_expected_sessions=True, full_history=True,
        as_of=pd.Timestamp("2026-12-05T23:59:00Z"),
    )
    check(pd.Timestamp("2026-12-02") in gated.index, "T1 expected 02.12 session preserved")
    check(pd.isna(gated.loc[pd.Timestamp("2026-12-02"),"Close"]), "T1 02.12 remains missing, no synthetic bar")
    check(quality.quality_status == "INCOMPLETE" and not quality.last_3_bars_valid,
          "T1 no-trade fixture fails closed")

    # T1: N/A is not converted to zero; numeric zero is accepted by generic structure rules.
    one = pd.DataFrame(
        {"Open":[10.],"High":[11.],"Low":[9.],"Close":[10.],"Adj Close":[9.7],"Volume":[np.nan]},
        index=pd.to_datetime(["2026-12-03"]),
    )
    _, q_na = qg.apply_ohlcv_quality_gate(
        one,"LSUG.MI",window_sessions=1,full_history=True,
        as_of=pd.Timestamp("2026-12-03T23:59:00Z"),
    )
    one_zero = one.copy(); one_zero["Volume"] = 0.0
    _, q_zero = qg.apply_ohlcv_quality_gate(
        one_zero,"LSUG.MI",window_sessions=1,full_history=True,
        as_of=pd.Timestamp("2026-12-03T23:59:00Z"),
    )
    check(q_na.quality_status == "INCOMPLETE" and "VOLUME_NON_FINITE" in q_na.reason_codes,
          "T1 N/A volume remains missing/invalid")
    check(q_zero.quality_status == "PASS", "T1 zero volume passes generic gate; no-trade must not be encoded as zero-bar")

    # T2: LSUG DB loader reads only its two target-date rows; Adj Close remains separate.
    ho = importlib.reload(ho)
    lsug_loaded = ho.load_history("LSUG.MI", db_base)
    check(lsug_loaded["Close"].tolist() == [102.0,103.0], "T2 LSUG Close read unchanged")
    check(pd.isna(lsug_loaded["Adj Close"].iloc[0]) and lsug_loaded["Adj Close"].iloc[1] == 102.5,
          "T2 LSUG Adj Close remains separate from Close")
    check(lsug_loaded.index.min() == pd.Timestamp("2026-12-03"), "T2 fixture boundary does not invent pre-02 LSUG rows")

    # T2: open-position DB-first / ETF 48h grace tested only with synthetic control ticker.
    import offene_positionen_check as opc
    opc.yf = fake_yf
    original_check = opc._quality_is_current_and_usable
    def fixed_as_of_check(frame, ticker, **kwargs):
        return original_check(frame,ticker,as_of=pd.Timestamp("2026-12-05T14:48:00Z"),**kwargs)
    opc._quality_is_current_and_usable = fixed_as_of_check
    for name,path,should_pass in (
        ("valid_control",db_control_valid,True),("missing_02_control",db_control_no_trade,False)
    ):
        os.environ["NMM_HISTORICAL_OHLCV_DB"] = str(path)
        ho = importlib.reload(ho)
        result = opc.fetch_history(
            "SYNTH_CTRL_ETC.MI",instrument_type="ETF",instrument_name="Synthetic control ETC"
        )
        check((not result.empty) is should_pass, f"T2 offene_positionen DB/48h contract: {name}")
    os.environ["NMM_HISTORICAL_OHLCV_DB"] = str(db_base)
    ho = importlib.reload(ho)
    lsug_check = opc.fetch_history("LSUG.MI",instrument_type="ETF",instrument_name="Synthetic LSUG fixture")
    check(lsug_check.empty, "T2 LSUG two-row fixture fails closed at 60-bar minimum")

    # T2: Trendwende direct SQL and per-signal gate on synthetic control history.
    import trendwende_backtest as bt
    for name,path,should_pass in (
        ("valid_control",db_control_valid,True),("missing_02_control",db_control_no_trade,False)
    ):
        hist = bt.load_history(path,"SYNTH_CTRL_ETC.MI")
        check(bt._backtest_quality_window_ok(hist,len(hist)-1,252) is should_pass,
              f"T2 trendwende signal window: {name}")
    # quality_status is not a blanket veto; the per-position local rule is decisive.
    idx = pd.bdate_range("2025-12-01",periods=252)
    local = pd.DataFrame({"Open":100.,"High":102.,"Low":99.,"Close":101.,"Volume":100.},index=idx)
    local.iloc[100,local.columns.get_loc("Close")] = np.nan
    local.attrs["ohlcv_quality"] = {"quality_status":"INCOMPLETE","reason_codes":["TEST_MARKER"]}
    check(bt._backtest_quality_window_ok(local,251,252),
          "T2 trendwende local rule can pass despite INCOMPLETE metadata")

    # T2: market_cache default gate allows PASS_WITH_EXCLUSIONS despite last_3=False (control only).
    import market_cache as mc
    mc = importlib.reload(mc)
    mc.yf = fake_yf
    os.environ["NMM_HISTORICAL_OHLCV_DB"] = str(db_control_no_trade)
    original_market_gate = mc._quality_checked_frame
    def fixed_market_as_of(ticker,frame,**kwargs):
        kwargs.setdefault("as_of",pd.Timestamp("2026-12-05T14:48:00Z"))
        return original_market_gate(ticker,frame,**kwargs)
    mc._quality_checked_frame = fixed_market_as_of
    market_frame = mc.get_yf_history(
        "SYNTH_CTRL_ETC.MI",instrument_type="ETF",instrument_name="Synthetic control ETC"
    )
    mq = market_frame.attrs.get("ohlcv_quality",{})
    check(not market_frame.empty,"T2 market_cache returns control frame with exclusions")
    check(mq.get("quality_status")=="PASS_WITH_EXCLUSIONS" and mq.get("last_3_bars_valid") is False,
          "T2 synthetic control market_cache retains default last-3 policy")

    # T2: exporter is raw/read-only; LSUG has two bars and the missing expected session is reported.
    import export_portfolio_price_history as exporter
    positions = pd.DataFrame([{
        "Ticker":"LSUG.MI","Status":"Offen","Einstiegsdatum":"02.12.2026",
        "Richtung":"Long","Einstieg":"102","Produkt_Typ":"ETF","Name":"Synthetic LSUG fixture",
    }])
    out_dir = tmp / "export"
    summary = exporter.export(db_base,positions,pd.Timestamp("2026-12-02").date(),
                              pd.Timestamp("2026-12-04").date(),out_dir)
    coverage = next(x for x in summary["coverage"] if x["ticker"]=="LSUG.MI")
    check(coverage["status"]=="BARS_PRESENT_WITH_MISSING_SESSIONS" and coverage["bar_count"]==2,
          "T2 exporter identifies LSUG bars with missing expected sessions")
    check(coverage["missing_expected_dates"]==["2026-12-02"],
          "T2 exporter explicitly reports missing LSUG 2026-12-02 session")
    check(coverage["expected_sessions_assessed"] and not coverage["quality_gate_performed"],
          "T2 exporter distinguishes calendar assessment from OHLCV quality gate")

    # Final T0: exact pre-/post-SHA, integrity and FK after all consumers.
    for path in (db_base,db_control_valid,db_control_no_trade):
        with closing(sqlite3.connect(path)) as conn:
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            check(conn.execute("PRAGMA integrity_check").fetchone()[0]=="ok",f"T0 final integrity: {path.name}")
            check(conn.execute("PRAGMA foreign_key_check").fetchall()==[],f"T0 final FK: {path.name}")
        check(sha256(path)==baseline_hashes[path],f"T0 pre/post SHA unchanged: {path.name}")

    print(f"T0_T2_FIXTURE_ASSERTIONS={len(checks)}")
    for item in checks: print(f"PASS | {item}")
    print(f"FIXTURE_DIR={tmp}")
    for path in (db_base,db_control_valid,db_control_no_trade):
        print(f"DB_SHA256_BEFORE | {path.name} | {baseline_hashes[path]}")
        print(f"DB_SHA256_AFTER  | {path.name} | {sha256(path)}")
    print("SCOPE=LSUG only 02-04.12.2026; long history is SYNTH_CTRL_ETC.MI only; all prices synthetic")
    print("NO_PRODUCTION_DB=TRUE; NO_GITHUB_WRITE=TRUE; NO_NETWORK=TRUE")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
