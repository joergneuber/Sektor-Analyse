from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pandas as pd
import requests
import pytest

import diagnose_lsug_ohlcv as diag


def make_db(path: Path) -> None:
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE instruments (
            ticker TEXT PRIMARY KEY, first_date TEXT, last_date TEXT,
            row_count INTEGER, last_update_utc TEXT, source TEXT
        );
        CREATE TABLE bars (
            ticker TEXT NOT NULL, date TEXT NOT NULL, open REAL, high REAL,
            low REAL, close REAL, adj_close REAL, volume REAL, source TEXT,
            PRIMARY KEY(ticker,date)
        );
        INSERT INTO instruments VALUES(
            'LSUG.MI','2008-03-11','2026-12-03',1,'2026-12-04T06:00:00Z','yfinance'
        );
        INSERT INTO bars VALUES(
            'LSUG.MI','2026-12-02',2.456,2.456,2.460,2.412,2.412,1000,'yfinance'
        );
        INSERT INTO bars VALUES(
            'LSUG.MI','2026-12-03',2.430,2.429,2.431,2.429,2.429,1000,'yfinance'
        );
        """
    )
    conn.commit()
    conn.close()


def test_database_read_only_extracts_exact_target_bars_and_preserves_file(tmp_path):
    db = tmp_path / "historical.sqlite"
    make_db(db)
    before = hashlib.sha256(db.read_bytes()).hexdigest()

    result = diag.read_database_read_only(db)

    after = hashlib.sha256(db.read_bytes()).hexdigest()
    assert result["access_mode"].startswith("sqlite mode=ro")
    assert result["integrity_check"] == "ok"
    assert result["instrument_identity"]["status"] == "NOT_STORED_IN_SCHEMA"
    assert result["instrument_identity"]["database_isin"] is None
    assert "kein ISIN-Feld" in result["instrument_identity"]["limitation"]
    assert result["source_unchanged"] is True
    assert result["file_before"]["sha256_before"] == before == after
    assert [row["date"] for row in result["target_date_bars"]] == [
        "2026-12-02", "2026-12-03"
    ]
    assert result["target_date_bars"][0]["low"] == 2.460
    assert result["target_date_bars"][0]["close"] == 2.412


def test_database_reader_fails_closed_when_db_missing(tmp_path):
    try:
        diag.read_database_read_only(tmp_path / "missing.sqlite")
    except FileNotFoundError:
        pass
    else:
        raise AssertionError("missing DB must fail closed")


def test_database_reader_fails_closed_when_lsug_instrument_is_absent(tmp_path):
    db = tmp_path / "historical.sqlite"
    make_db(db)
    with closing(sqlite3.connect(db)) as conn:
        with conn:
            conn.execute("DELETE FROM instruments WHERE ticker='LSUG.MI'")
    try:
        diag.read_database_read_only(db)
    except RuntimeError as exc:
        assert "LSUG.MI" in str(exc)
    else:
        raise AssertionError("missing LSUG instrument must fail closed")


def test_database_reader_confirms_matching_stored_isin(tmp_path):
    db = tmp_path / "historical.sqlite"
    make_db(db)
    with closing(sqlite3.connect(db)) as conn:
        with conn:
            conn.execute("ALTER TABLE instruments ADD COLUMN isin TEXT")
            conn.execute(
                "UPDATE instruments SET isin=? WHERE ticker='LSUG.MI'", (diag.ISIN,)
            )
    result = diag.read_database_read_only(db)
    assert result["instrument_identity"]["status"] == "MATCH"
    assert result["instrument_identity"]["database_isin"] == diag.ISIN


def test_database_reader_fails_closed_when_stored_isin_conflicts_with_lsug(tmp_path):
    db = tmp_path / "historical.sqlite"
    make_db(db)
    with closing(sqlite3.connect(db)) as conn:
        with conn:
            conn.execute("ALTER TABLE instruments ADD COLUMN isin TEXT")
            conn.execute(
                "UPDATE instruments SET isin='IE00B2NFTW01' WHERE ticker='LSUG.MI'"
            )
    try:
        diag.read_database_read_only(db)
    except RuntimeError as exc:
        assert "Instrumentenidentitaet stimmt nicht" in str(exc)
        assert "IE00B2NFTW01" in str(exc)
        assert diag.ISIN in str(exc)
    else:
        raise AssertionError("conflicting database ISIN must fail closed")


def test_stooq_identity_requires_isin_and_explicit_exchange_name():
    assert not diag.identity_verified_from_stooq_page(
        f"<p>{diag.ISIN} Italy market</p>".encode()
    )
    assert not diag.identity_verified_from_stooq_page(
        f"<p>{diag.ISIN} Milan</p>".encode()
    )
    assert not diag.identity_verified_from_stooq_page(
        f"<p>{diag.ISIN}</p>".encode()
    )
    assert diag.identity_verified_from_stooq_page(
        f"<p>{diag.ISIN} Borsa Italiana</p>".encode()
    )
    assert diag.identity_verified_from_stooq_page(
        f"<p>{diag.ISIN} Milan Stock Exchange</p>".encode()
    )


def test_capture_response_distinguishes_transport_error_from_provider_body(tmp_path):
    class BrokenSession:
        def get(self, *args, **kwargs):
            raise requests.ConnectionError("offline")

    raw_path = tmp_path / "response.bin"
    result = diag.capture_response(
        BrokenSession(), "https://example.invalid", timeout=1, raw_path=raw_path
    )
    assert result["body_saved"] is True
    assert result["body_kind"] == "transport_error_text"
    assert result["body_is_provider_response"] is False
    assert result["http_ok"] is False
    assert b"ConnectionError" in raw_path.read_bytes()


def test_stooq_csv_parsing_keeps_values_and_dates():
    rows = diag.parse_stooq_csv(
        b"Date,Open,High,Low,Close,Volume\n"
        b"2026-12-02,2.456,2.456,2.412,2.412,1000\n"
    )
    assert rows["2026-12-02"]["low"] == "2.412"
    assert rows["2026-12-02"]["close"] == "2.412"


def test_validate_ohlc_rejects_low_above_close():
    valid, reasons = diag.validate_ohlc(
        {"open": 2.4, "high": 2.5, "low": 2.46, "close": 2.412}
    )
    assert valid is False
    assert "low_above_open_close_or_high" in reasons


def test_validate_ohlc_accepts_complete_valid_bar():
    valid, reasons = diag.validate_ohlc(
        {"open": 2.456, "high": 2.456, "low": 2.412, "close": 2.412}
    )
    assert valid is True
    assert reasons == []


def test_validate_ohlcv_rejects_missing_volume():
    valid, reasons = diag.validate_ohlcv(
        {"open": 2.4, "high": 2.5, "low": 2.3, "close": 2.45}
    )
    assert valid is False
    assert "volume_missing_or_non_numeric" in reasons


def test_validate_ohlcv_rejects_negative_or_non_finite_volume():
    for volume in (-1, float("inf"), float("nan")):
        valid, reasons = diag.validate_ohlcv(
            {"open": 2.4, "high": 2.5, "low": 2.3, "close": 2.45, "volume": volume}
        )
        assert valid is False
        assert "volume_not_non_negative_finite" in reasons


def test_validate_ohlcv_accepts_complete_bar_with_zero_volume():
    valid, reasons = diag.validate_ohlcv(
        {"open": 2.4, "high": 2.5, "low": 2.3, "close": 2.45, "volume": 0}
    )
    assert valid is True
    assert reasons == []


def test_yahoo_repair_candidate_is_not_independent_confirmation():
    db = [{
        "date": "2026-12-02", "open": 2.456, "high": 2.456,
        "low": 2.460, "close": 2.412, "volume": 1000,
    }]
    yahoo = {
        "repair_false": {"frame": {"rows": []}},
        "repair_true": {"frame": {"rows": [{
            "index_as_returned": "2026-12-02 00:00:00+01:00",
            "epoch_seconds": 1796166000,
            "values": {"Open": 2.456, "High": 2.456, "Low": 2.412, "Close": 2.412, "Volume": 1000},
        }]}},
    }
    result = diag.classify_evidence(db, yahoo, {}, False)
    assert result[0]["classification"] == "YAHOO_REPAIR_KANDIDAT_NICHT_UNABHAENGIG"


def test_valid_yahoo_ohlc_without_volume_is_not_classified_as_valid_ohlcv():
    db = [{
        "date": "2026-12-02", "open": 2.456, "high": 2.456,
        "low": 2.460, "close": 2.412, "volume": 1000,
    }]
    yahoo = {
        "repair_false": {"frame": {"rows": []}},
        "repair_true": {"frame": {"rows": [{
            "index_as_returned": "2026-12-02 00:00:00+01:00",
            "epoch_seconds": 1796166000,
            "values": {"Open": 2.456, "High": 2.456, "Low": 2.412, "Close": 2.412},
        }]}},
    }
    result = diag.classify_evidence(db, yahoo, {}, False)
    assert result[0]["yahoo_repair_true"]["valid"] is False
    assert "volume_missing_or_non_numeric" in result[0]["yahoo_repair_true"]["reasons"]
    assert result[0]["classification"] == "UNGEKLAERT"


def test_volume_comparison_is_exact_not_price_tolerance_based():
    db = [{
        "date": "2026-12-02", "open": 2.456, "high": 2.456,
        "low": 2.460, "close": 2.412, "volume": 1000,
    }]
    yahoo = {
        "repair_false": {"frame": {"rows": []}},
        "repair_true": {"frame": {"rows": [{
            "index_as_returned": "2026-12-02 00:00:00+01:00",
            "epoch_seconds": 1796166000,
            "values": {
                "Open": 2.456, "High": 2.456, "Low": 2.412,
                "Close": 2.412, "Volume": 1000.1,
            },
        }]}},
    }
    result = diag.classify_evidence(db, yahoo, {}, False)
    volume_comparison = result[0]["source_comparison"]["yahoo_repair_true"]["volume"]
    assert volume_comparison["matches_within_tolerance"] is False
    assert volume_comparison["tolerance"] == 0.0


def test_stooq_candidate_without_volume_is_not_valid_ohlcv():
    db = [{
        "date": "2026-12-02", "open": 2.456, "high": 2.456,
        "low": 2.460, "close": 2.412, "volume": 1000,
    }]
    yahoo = {
        "repair_false": {"frame": {"rows": []}},
        "repair_true": {"frame": {"rows": []}},
    }
    stooq = {
        "2026-12-02": {
            "open": "2.456", "high": "2.456", "low": "2.412", "close": "2.412"
        }
    }
    result = diag.classify_evidence(db, yahoo, stooq, True)
    assert result[0]["stooq_candidate_valid"] is False
    assert "volume_missing_or_non_numeric" in result[0]["stooq_candidate_reasons"]
    assert result[0]["classification"] == "UNGEKLAERT"


def test_unverified_stooq_mapping_is_not_promoted_to_confirmation():
    db = [{
        "date": "2026-12-02", "open": 2.456, "high": 2.456,
        "low": 2.460, "close": 2.412, "volume": 1000,
    }]
    yahoo = {
        "repair_false": {"frame": {"rows": []}},
        "repair_true": {"frame": {"rows": []}},
    }
    stooq = {
        "2026-12-02": {
            "open": "2.456", "high": "2.456", "low": "2.412", "close": "2.412", "volume": "1000"
        }
    }
    result = diag.classify_evidence(db, yahoo, stooq, False)
    assert result[0]["classification"] == "UNGEKLAERT"
    assert result[0]["stooq_candidate_valid"] is True
    assert result[0]["stooq_identity_verified"] is False


def test_frame_snapshot_keeps_timestamp_and_all_columns():
    frame = pd.DataFrame(
        {"Open": [2.4], "High": [2.5], "Low": [2.3], "Close": [2.45], "Volume": [1000]},
        index=pd.DatetimeIndex(["2026-12-02 17:55:00+01:00"]),
    )
    snapshot = diag.frame_snapshot(frame)
    assert snapshot["rows"][0]["index_as_returned"] == "2026-12-02 17:55:00+01:00"
    assert snapshot["rows"][0]["values"]["Close"] == 2.45
    assert snapshot["rows"][0]["epoch_seconds"] is not None


def test_run_writes_evidence_bundle_and_keeps_database_unchanged(tmp_path, monkeypatch):
    db = tmp_path / "historical.sqlite"
    make_db(db)
    out = tmp_path / "out"
    yahoo = {
        "library": "yfinance", "library_version": "test",
        "repair_false": {"status": "returned", "frame": {"rows": []}},
        "repair_true": {"status": "returned", "frame": {"rows": []}},
    }

    def fake_capture(session, url, *, params=None, timeout=25, raw_path):
        raw_path.parent.mkdir(parents=True, exist_ok=True)
        raw_path.write_bytes(b"fixture response")
        return {
            "status": "http_response", "captured_at_utc": "2026-12-05T00:00:00+00:00",
            "request_url": url, "http_status": 200, "response_headers": {},
            "body_path": str(raw_path), "body_size_bytes": len(b"fixture response"),
            "body_sha256": hashlib.sha256(b"fixture response").hexdigest(),
            "body_saved": True, "http_ok": True, "error": None,
        }

    monkeypatch.setattr(diag, "capture_response", fake_capture)
    monkeypatch.setattr(diag, "fetch_yfinance_histories", lambda raw_dir: yahoo)
    result = diag.run(out, db, timeout=1)

    assert result["database"]["source_unchanged"] is True
    assert (out / "lsug_ohlcv_diagnostic.json").is_file()
    assert (out / "lsug_ohlcv_diagnostic.md").is_file()
    assert (out / "lsug_ohlcv_comparison.csv").is_file()
    manifest = json.loads((out / "sha256_manifest.json").read_text())
    assert "raw/yahoo_chart_raw_response.bin" in manifest["files"]
    assert result["providers"]["stooq_candidate"]["identity_verified"] is False


def test_run_does_not_parse_stooq_csv_after_http_failure(tmp_path, monkeypatch):
    db = tmp_path / "historical.sqlite"
    make_db(db)
    out = tmp_path / "out"
    yahoo = {
        "library": "yfinance", "library_version": "test",
        "repair_false": {"status": "returned", "frame": {"rows": []}},
        "repair_true": {"status": "returned", "frame": {"rows": []}},
    }
    valid_csv = (
        b"Date,Open,High,Low,Close,Volume\\n"
        b"2026-12-02,2.456,2.456,2.412,2.412,1000\\n"
    )

    def fake_capture(session, url, *, params=None, timeout=25, raw_path):
        raw_path.parent.mkdir(parents=True, exist_ok=True)
        if "stooq.com/q/?s=" in url:
            body, status, ok = (
                f"<p>{diag.ISIN} Borsa Italiana</p>".encode(), 200, True
            )
        elif "stooq.com/q/d/l/" in url:
            body, status, ok = valid_csv, 403, False
        else:
            body, status, ok = b"fixture", 200, True
        raw_path.write_bytes(body)
        return {
            "status": "http_response", "captured_at_utc": "2026-12-05T00:00:00+00:00",
            "request_url": url, "http_status": status, "response_headers": {},
            "body_path": str(raw_path), "body_kind": "http_response_body",
            "body_is_provider_response": True, "body_size_bytes": len(body),
            "body_sha256": hashlib.sha256(body).hexdigest(),
            "body_saved": True, "http_ok": ok, "error": None if ok else f"HTTP {status}",
        }

    monkeypatch.setattr(diag, "capture_response", fake_capture)
    monkeypatch.setattr(diag, "fetch_yfinance_histories", lambda raw_dir: yahoo)
    result = diag.run(out, db, timeout=1)

    assert result["providers"]["stooq_candidate"]["daily_csv_accepted_for_parsing"] is False
    assert result["comparisons"][0]["stooq_candidate"] is None
    assert result["comparisons"][0]["stooq_candidate_valid"] is False


def _stooq_response(status=200, content_type="text/csv", http_ok=True):
    return {
        "http_status": status,
        "http_ok": http_ok,
        "response_headers": {"Content-Type": content_type},
    }


def test_stooq_http_200_html_content_type_is_not_csv():
    body = b"<!doctype html><html><script>window.__verify('/__verify')</script></html>"
    result = diag.classify_stooq_csv_response(
        _stooq_response(content_type="text/html; charset=utf-8"), body
    )
    assert result["accepted"] is False
    assert result["reason"] == "html_or_browser_challenge"
    assert result["content_type"] == "text/html"
    assert diag.parse_stooq_csv(body) == {}


def test_stooq_browser_verification_body_is_rejected_even_with_csv_content_type():
    body = (
        b"<html><body>Browser verification required"
        b"<script src='/__verify'></script></body></html>"
    )
    result = diag.classify_stooq_csv_response(_stooq_response(), body)
    assert result["accepted"] is False
    assert result["reason"] == "html_or_browser_challenge"
    assert diag.parse_stooq_csv(body) == {}


def test_stooq_arbitrary_html_is_not_csv():
    body = b"<html><body>Service temporarily unavailable</body></html>"
    result = diag.classify_stooq_csv_response(
        _stooq_response(content_type="text/html"), body
    )
    assert result["accepted"] is False
    assert diag.parse_stooq_csv(body) == {}


def test_stooq_valid_csv_requires_csv_content_type_and_valid_header():
    body = (
        b"Date,Open,High,Low,Close,Volume\n"
        b"2026-12-02,2.456,2.500,2.412,2.430,1000\n"
    )
    result = diag.classify_stooq_csv_response(_stooq_response(), body)
    assert result["accepted"] is True
    assert result["reason"] == "accepted_csv"
    assert result["body_format"]["row_count"] == 1
    assert diag.parse_stooq_csv(body)["2026-12-02"]["close"] == "2.430"


def test_stooq_html_with_csv_like_fragments_is_not_csv():
    body = (
        b"<html><body>Date,Open,High,Low,Close,Volume"
        b"<div>2026-12-02,2.4,2.5,2.3,2.4,100</div></body></html>"
    )
    result = diag.classify_stooq_csv_response(_stooq_response(), body)
    assert result["accepted"] is False
    assert result["reason"] == "html_or_browser_challenge"


def test_stooq_empty_body_is_rejected():
    result = diag.classify_stooq_csv_response(_stooq_response(), b"")
    assert result["accepted"] is False
    assert result["reason"] == "empty_body"
    assert diag.parse_stooq_csv(b"") == {}


def test_stooq_invalid_header_is_rejected():
    body = b"Date,Price,Something\n2026-12-02,2.4,x\n"
    result = diag.classify_stooq_csv_response(_stooq_response(), body)
    assert result["accepted"] is False
    assert result["reason"] == "invalid_csv_header"
    assert diag.parse_stooq_csv(body) == {}


def test_stooq_malformed_csv_row_is_rejected():
    body = (
        b"Date,Open,High,Low,Close,Volume\n"
        b"2026-12-02,2.4,2.5,2.3\n"
    )
    result = diag.classify_stooq_csv_response(_stooq_response(), body)
    assert result["accepted"] is False
    assert result["reason"] == "malformed_csv_row"


@pytest.mark.parametrize("status", [403, 429, 500])
def test_stooq_non_success_http_status_is_rejected(status):
    body = b"Date,Open,High,Low,Close,Volume\n"
    result = diag.classify_stooq_csv_response(
        _stooq_response(status=status, http_ok=False), body
    )
    assert result["accepted"] is False
    assert result["reason"] == "http_not_successful"


def test_stooq_transport_error_is_rejected_even_with_csv_fixture():
    body = b"Date,Open,High,Low,Close,Volume\n"
    result = diag.classify_stooq_csv_response(
        {"http_status": None, "http_ok": False, "response_headers": {}}, body
    )
    assert result["accepted"] is False
    assert result["reason"] == "http_not_successful"


def test_provider_coverage_is_incomplete_when_no_required_provider_has_usable_bars():
    comparisons = [
        {
            "date": day,
            "yahoo_repair_false": {"valid": False},
            "yahoo_repair_true": {"valid": False},
            "stooq_candidate_valid": False,
        }
        for day in diag.TARGET_DATES
    ]
    result = diag.assess_provider_coverage(comparisons, stooq_identity_verified=False)
    assert result["provider_coverage_status"] == "INCOMPLETE"
    assert result["diagnostic_completeness"] == "INCOMPLETE"
    assert result["provider_status"]["yahoo_repair_false"]["status"] == "UNAVAILABLE"
    assert result["provider_status"]["yahoo_repair_true"]["status"] == "UNAVAILABLE"
    assert result["provider_status"]["stooq"]["status"] == "UNAVAILABLE"


def test_provider_coverage_is_partial_when_only_one_required_provider_is_usable():
    comparisons = [
        {
            "date": day,
            "yahoo_repair_false": {"valid": day != "2026-12-04"},
            "yahoo_repair_true": {"valid": False},
            "stooq_candidate_valid": True,
        }
        for day in diag.TARGET_DATES
    ]
    result = diag.assess_provider_coverage(comparisons, stooq_identity_verified=False)
    assert result["provider_coverage_status"] == "PARTIAL"
    assert result["provider_status"]["yahoo_repair_false"]["status"] == "PARTIAL"
    assert result["provider_status"]["yahoo_repair_true"]["status"] == "UNAVAILABLE"
    assert result["provider_status"]["stooq"]["status"] == "UNAVAILABLE"


def test_provider_coverage_complete_requires_both_providers_all_target_dates():
    comparisons = [
        {
            "date": day,
            "yahoo_repair_false": {"valid": True},
            "yahoo_repair_true": {"valid": True},
            "stooq_candidate_valid": True,
        }
        for day in diag.TARGET_DATES
    ]
    result = diag.assess_provider_coverage(comparisons, stooq_identity_verified=True)
    assert result["provider_coverage_status"] == "COMPLETE"
    assert all(
        item["status"] == "COMPLETE"
        for item in result["provider_status"].values()
    )


def test_run_marks_http_200_stooq_html_as_technical_success_but_incomplete(
    tmp_path, monkeypatch
):
    db = tmp_path / "historical.sqlite"
    make_db(db)
    out = tmp_path / "out"
    yahoo = {
        "library": "yfinance", "library_version": "test",
        "repair_false": {"status": "returned", "frame": {"rows": []}},
        "repair_true": {"status": "request_error", "error": "fixture failure"},
    }

    def fake_capture(session, url, *, params=None, timeout=25, raw_path):
        raw_path.parent.mkdir(parents=True, exist_ok=True)
        if "stooq.com/q/d/l/" in url:
            body, status, ctype, ok = (
                b"<html><script>verify('/__verify')</script></html>",
                200, "text/html; charset=utf-8", True,
            )
        elif "stooq.com/q/?s=" in url:
            body, status, ctype, ok = b"<html></html>", 200, "text/html", True
        else:
            body, status, ctype, ok = b"fixture", 200, "application/json", True
        raw_path.write_bytes(body)
        return {
            "status": "http_response", "captured_at_utc": "2026-12-05T00:00:00+00:00",
            "request_url": url, "http_status": status,
            "response_headers": {"Content-Type": ctype},
            "body_path": str(raw_path), "body_kind": "http_response_body",
            "body_is_provider_response": True, "body_size_bytes": len(body),
            "body_sha256": hashlib.sha256(body).hexdigest(),
            "body_saved": True, "http_ok": ok, "error": None,
        }

    monkeypatch.setattr(diag, "capture_response", fake_capture)
    monkeypatch.setattr(diag, "fetch_yfinance_histories", lambda raw_dir: yahoo)
    result = diag.run(out, db, timeout=1)

    assert result["technical_execution_status"] == "SUCCESS"
    assert result["provider_coverage_status"] == "INCOMPLETE"
    assert result["diagnostic_completeness"] == "INCOMPLETE"
    assert result["providers"]["stooq_candidate"]["daily_csv_accepted_for_parsing"] is False
    assert result["providers"]["stooq_candidate"]["daily_csv_classification"]["reason"] == "html_or_browser_challenge"
    assert all(item["stooq_candidate"] is None for item in result["comparisons"])
    report = json.loads((out / "lsug_ohlcv_diagnostic.json").read_text())
    assert report["technical_execution_status"] == "SUCCESS"
    assert report["provider_coverage_status"] == "INCOMPLETE"
    manifest = json.loads((out / "sha256_manifest.json").read_text())
    assert manifest["files"]["lsug_ohlcv_diagnostic.json"]["sha256"] == hashlib.sha256(
        (out / "lsug_ohlcv_diagnostic.json").read_bytes()
    ).hexdigest()


def test_stooq_content_type_lookup_is_case_insensitive():
    body = b"Date,Open,High,Low,Close,Volume\n"
    response = {
        "http_status": 200,
        "http_ok": True,
        "response_headers": {"content-type": "text/csv; charset=utf-8"},
    }
    assert diag.classify_stooq_csv_response(response, body)["accepted"] is True


def test_stooq_csv_body_with_html_content_type_is_rejected():
    body = (
        b"Date,Open,High,Low,Close,Volume\n"
        b"2026-12-02,2.4,2.5,2.3,2.4,100\n"
    )
    result = diag.classify_stooq_csv_response(
        _stooq_response(content_type="text/html; charset=utf-8"), body
    )
    assert result["accepted"] is False
    assert result["reason"] == "content_type_not_csv"


def test_failed_yahoo_repair_check_prevents_full_provider_comparison():
    comparisons = [
        {
            "date": day,
            "yahoo_repair_false": {"valid": True},
            "yahoo_repair_true": {"valid": False},
            "stooq_candidate_valid": True,
        }
        for day in diag.TARGET_DATES
    ]
    result = diag.assess_provider_coverage(comparisons, stooq_identity_verified=True)
    assert result["provider_status"]["yahoo_repair_false"]["status"] == "COMPLETE"
    assert result["provider_status"]["yahoo_repair_true"]["status"] == "UNAVAILABLE"
    assert result["provider_status"]["stooq"]["status"] == "COMPLETE"
    assert result["provider_coverage_status"] == "PARTIAL"
    assert result["diagnostic_completeness"] == "PARTIAL"
