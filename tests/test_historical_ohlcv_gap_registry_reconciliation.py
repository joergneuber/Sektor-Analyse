import csv
from contextlib import closing
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import historical_ohlcv as history


def _write_registry(path: Path, rows):
    fields = ["ticker", "calendar", "missing_date", "timeframe", "usage_decision"]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def test_audit_dimensions_keep_valid_symbols_separate_from_session_gaps():
    result = history._build_audit_dimensions(
        {"VALID": 877, "MISSING": 0, "STALE": 0, "INVALID": 0, "TOTAL": 877},
        {
            "gap_tickers": ["AAA", "BBB"],
            "recent_gap_tickers": ["AAA"],
            "historical_only_gap_tickers": ["BBB"],
            "calendar_unverified_tickers": [],
            "calendar_coverage_incomplete_tickers": ["BBB"],
            "calendar_session_count": 12,
            "expected_session_count": 10,
            "observed_expected_session_count": 8,
            "missing_session_count": 2,
            "legitimate_excluded_session_count": 2,
        },
    )
    assert result["symbol_validity"] == {
        "status": "VALID",
        "counts": {"VALID": 877, "MISSING": 0, "STALE": 0, "INVALID": 0, "OTHER": 0, "TOTAL": 877},
    }
    assert result["session_coverage"] == {
        "status": "GAPS",
        "gap_ticker_count": 2,
        "recent_gap_ticker_count": 1,
        "historical_only_gap_ticker_count": 1,
        "calendar_unverified_ticker_count": 0,
        "calendar_coverage_incomplete_ticker_count": 1,
        "calendar_session_count": 12,
        "expected_session_count": 10,
        "observed_expected_session_count": 8,
        "unresolved_gap_session_count": 2,
        "legitimate_excluded_session_count": 2,
    }


def test_missing_database_does_not_claim_validity_or_complete_coverage(tmp_path):
    result = history.audit_snapshot(db_path=tmp_path / "missing.sqlite")
    assert result["status"] == "unavailable"
    assert result["symbol_validity"]["status"] == "UNAVAILABLE"
    assert result["session_coverage"]["status"] == "UNAVAILABLE"


def test_dynamic_gap_registry_reconciliation_separates_matched_new_and_registry_only(tmp_path):
    registry = tmp_path / "gaps.csv"
    _write_registry(registry, [
        {"ticker": "AAA", "calendar": "XNYS", "missing_date": "2026-01-02", "timeframe": "1d", "usage_decision": "TREAT_AS_MISSING_SESSION_IN_WINDOW"},
        {"ticker": "AAA", "calendar": "XNYS", "missing_date": "2026-01-03", "timeframe": "1d", "usage_decision": "TREAT_AS_MISSING_SESSION_IN_WINDOW"},
        {"ticker": "AAA", "calendar": "XNYS", "missing_date": "2025-12-30", "timeframe": "1d", "usage_decision": "TREAT_AS_MISSING_SESSION_IN_WINDOW"},
        {"ticker": "BBB", "calendar": "XNYS", "missing_date": "2026-01-04", "timeframe": "1d", "usage_decision": "TREAT_AS_MISSING_SESSION_IN_WINDOW"},
        {"ticker": "AAA", "calendar": "XNYS", "missing_date": "2026-01-02", "timeframe": "1d", "usage_decision": "DUPLICATE"},
        {"ticker": "AAA", "calendar": "XNYS", "missing_date": "2026-01-06", "timeframe": "1wk", "usage_decision": "IGNORE_NON_DAILY"},
    ])
    result = history._reconcile_dynamic_gaps_with_registry(
        {"AAA": ["2026-01-02", "2026-01-05"]},
        lookback_start="2026-01-01",
        lookback_end="2026-01-10",
        tickers=["AAA"],
        registry_path=registry,
        window_by_ticker={"AAA": {"start": "2026-01-01", "end": "2026-01-10"}},
    )
    assert result["status"] == "COMPLETE"
    assert result["dynamic_gap_sessions"] == 2
    assert result["registered_gap_sessions_in_window"] == 2
    assert result["matched_gap_sessions"] == 1
    assert result["new_dynamic_gap_sessions"] == 1
    assert result["registry_only_not_currently_detected_sessions"] == 1
    assert result["registry_outside_window_sessions"] == 1
    assert result["registry_not_scanned_sessions"] == 0
    assert result["duplicate_registry_rows"] == 1
    assert result["new_dynamic_gap_dates_by_ticker"] == {"AAA": ["2026-01-05"]}
    assert result["registry_only_not_currently_detected_dates_by_ticker"] == {"AAA": ["2026-01-03"]}


def test_registry_rows_for_unscanned_tickers_are_not_called_resolved_or_new(tmp_path):
    registry = tmp_path / "gaps.csv"
    _write_registry(registry, [
        {"ticker": "AAA", "calendar": "XNYS", "missing_date": "2026-01-02", "timeframe": "1d", "usage_decision": "TREAT_AS_MISSING_SESSION_IN_WINDOW"},
        {"ticker": "BBB", "calendar": "XNYS", "missing_date": "2026-01-03", "timeframe": "1d", "usage_decision": "TREAT_AS_MISSING_SESSION_IN_WINDOW"},
    ])
    result = history._reconcile_dynamic_gaps_with_registry(
        {"AAA": ["2026-01-02"]},
        lookback_start="2026-01-01",
        lookback_end="2026-01-10",
        tickers=["AAA", "BBB"],
        registry_path=registry,
        window_by_ticker={"AAA": {"start": "2026-01-01", "end": "2026-01-10"}},
    )
    assert result["matched_gap_sessions"] == 1
    assert result["registry_only_not_currently_detected_sessions"] == 0
    assert result["registry_not_scanned_sessions"] == 1
    assert result["registry_not_scanned_dates_by_ticker"] == {"BBB": ["2026-01-03"]}


def test_missing_or_unbounded_registry_comparison_is_explicitly_unavailable(tmp_path):
    missing = history._reconcile_dynamic_gaps_with_registry(
        {}, lookback_start="2026-01-01", lookback_end="2026-01-10",
        registry_path=tmp_path / "missing.csv",
    )
    assert missing["status"] == "UNAVAILABLE"
    no_window = tmp_path / "gaps.csv"
    _write_registry(no_window, [])
    unbounded = history._reconcile_dynamic_gaps_with_registry(
        {}, lookback_start="2026-01-01", lookback_end=None, registry_path=no_window,
    )
    assert unbounded["status"] == "UNAVAILABLE"


def test_analyse_trading_day_gaps_counts_expected_observed_missing_and_legitimate_sessions(monkeypatch):
    monkeypatch.setattr(history, "_calendar_name_for_ticker", lambda ticker: "XNYS")
    monkeypatch.setattr(
        history, "_calendar_session_dates",
        lambda calendar, start, end: [
            "2026-01-02", "2026-01-05", "2026-01-06", "2026-01-07", "2026-01-08"
        ],
    )
    monkeypatch.setattr(history, "NON_TRADING_SESSIONS_BY_CALENDAR", {"XNYS": frozenset({"2026-01-05"})})
    monkeypatch.setattr(history, "NON_PUBLISHED_DAILY_BAR_SESSIONS", {"XNYS": frozenset({"2026-01-06"})})

    result = history._analyse_trading_day_gaps(
        {"AAA": {"2026-01-02", "2026-01-08"}},
        as_of_date="2026-01-10",
    )
    assert result["calendar_session_count"] == 5
    assert result["expected_session_count"] == 3
    assert result["observed_expected_session_count"] == 2
    assert result["missing_session_count"] == 1
    assert result["legitimate_excluded_session_count"] == 2
    assert result["trading_day_gap_details"]["AAA"]["observed_expected_sessions"] == 2
    assert result["trading_day_gap_details"]["AAA"]["legitimate_excluded_sessions"] == 2


def test_audit_snapshot_exposes_orthogonal_symbol_and_session_statuses(tmp_path, monkeypatch):
    import sqlite3

    db = tmp_path / "audit.sqlite"
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.execute("CREATE TABLE instruments (ticker TEXT PRIMARY KEY, row_count INTEGER)")
        conn.execute("""CREATE TABLE bars (
            ticker TEXT, date TEXT, open REAL, high REAL, low REAL, close REAL, volume REAL
        )""")
        conn.execute("INSERT INTO instruments VALUES ('AAA', 1)")
        conn.execute("INSERT INTO bars VALUES ('AAA','2026-01-08',100,102,99,101,1000)")

    monkeypatch.setattr(history, "discover_universe", lambda *args: ["AAA"])
    monkeypatch.setattr(history, "_calendar_name_for_ticker", lambda ticker: "XNYS")
    monkeypatch.setattr(history, "_previous_completed_session_date", lambda calendar, as_of: "2026-01-08")
    monkeypatch.setattr(history, "_load_bar_dates_by_ticker", lambda path: {"AAA": {"2026-01-02", "2026-01-08"}})
    monkeypatch.setattr(history, "_analyse_trading_day_gaps", lambda **kwargs: {
        "gap_tickers": ["AAA"],
        "recent_gap_tickers": ["AAA"],
        "historical_gap_tickers": [],
        "historical_only_gap_tickers": [],
        "calendar_unverified_tickers": [],
        "calendar_coverage_incomplete_tickers": [],
        "trading_day_gap_details": {"AAA": {"missing_sessions": 1}},
        "gap_session_count": 1,
        "calendar_session_count": 10,
        "expected_session_count": 9,
        "observed_expected_session_count": 8,
        "missing_session_count": 1,
        "legitimate_excluded_session_count": 1,
    })

    result = history.audit_snapshot(db_path=db, source_file=tmp_path / "unused.py", stale_after_days=365)
    assert result["status"] == "gaps"
    assert result["quality_status_counts"]["VALID"] == 1
    assert result["symbol_validity"]["status"] == "VALID"
    assert result["session_coverage"]["status"] == "GAPS"
    assert result["session_coverage"]["calendar_session_count"] == 10
    assert result["session_coverage"]["expected_session_count"] == 9
    assert result["session_coverage"]["observed_expected_session_count"] == 8
    assert result["session_coverage"]["unresolved_gap_session_count"] == 1
    assert result["session_coverage"]["legitimate_excluded_session_count"] == 1
