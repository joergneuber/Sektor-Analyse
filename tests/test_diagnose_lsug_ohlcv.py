from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pandas as pd
import requests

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
