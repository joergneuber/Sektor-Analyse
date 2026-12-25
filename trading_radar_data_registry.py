"""Run-scoped canonical data registry for Trading Radar.

The registry is append-only within a workflow run. A logical key is written once;
identical repeats are idempotent and differing repeats are preserved as conflicts.
No credentials or request secrets are stored.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import json
import os
import sqlite3
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_DB = "trading_radar_data_registry.sqlite"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _json_default(value: Any):
    if hasattr(value, "isoformat"):
        return value.isoformat()
    if hasattr(value, "item"):
        return value.item()
    return str(value)


class TradingRadarDataRegistry:
    def __init__(self, path: str | Path | None = None):
        self.path = Path(path or os.getenv("TRADING_RADAR_DATA_REGISTRY_PATH", DEFAULT_DB))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        bootstrap = sqlite3.connect(str(self.path), timeout=30)
        try:
            bootstrap.execute("PRAGMA journal_mode=WAL")
            bootstrap.execute("PRAGMA synchronous=FULL")
        finally:
            bootstrap.close()
        with self._connect() as con:
            con.execute("""
                CREATE TABLE IF NOT EXISTS records (
                    record_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    logical_key TEXT NOT NULL UNIQUE,
                    record_type TEXT NOT NULL,
                    source TEXT NOT NULL,
                    series_id TEXT NOT NULL,
                    observation_date TEXT,
                    retrieved_at TEXT NOT NULL,
                    status TEXT NOT NULL,
                    unit TEXT,
                    payload_json TEXT NOT NULL,
                    raw_payload_json TEXT,
                    payload_sha256 TEXT NOT NULL,
                    metadata_json TEXT NOT NULL
                )
            """)
            con.execute("""
                CREATE TABLE IF NOT EXISTS conflicts (
                    conflict_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    logical_key TEXT NOT NULL,
                    existing_sha256 TEXT NOT NULL,
                    incoming_sha256 TEXT NOT NULL,
                    observed_at TEXT NOT NULL,
                    incoming_metadata_json TEXT NOT NULL
                )
            """)
            con.execute("CREATE INDEX IF NOT EXISTS idx_records_series ON records(series_id, observation_date)")
            con.commit()

    @contextmanager
    def _connect(self):
        con = sqlite3.connect(str(self.path), timeout=30)
        try:
            con.execute("PRAGMA busy_timeout=30000")
            con.execute("PRAGMA synchronous=FULL")
            yield con
            con.commit()
        except Exception:
            con.rollback()
            raise
        finally:
            con.close()

    @staticmethod
    def _digest(payload_json: str) -> str:
        return hashlib.sha256(payload_json.encode("utf-8")).hexdigest()

    def record(
        self, logical_key: str, payload: Any, *, source: str, series_id: str,
        observation_date: str | None = None, status: str = "REAL",
        unit: str | None = None, raw_payload: Any = None,
        metadata: dict[str, Any] | None = None, record_type: str = "json",
    ) -> dict[str, Any]:
        if not logical_key or not source or not series_id:
            raise ValueError("logical_key, source and series_id are required")
        payload_json = json.dumps(payload, ensure_ascii=False, sort_keys=True,
                                  separators=(",", ":"), default=_json_default)
        raw_json = None if raw_payload is None else json.dumps(
            raw_payload, ensure_ascii=False, sort_keys=True,
            separators=(",", ":"), default=_json_default
        )
        digest = self._digest(payload_json)
        metadata_with_hashes = dict(metadata or {})
        metadata_with_hashes["raw_payload_sha256"] = (
            self._digest(raw_json) if raw_json is not None else None
        )
        meta_json = json.dumps(metadata_with_hashes, ensure_ascii=False, sort_keys=True,
                               separators=(",", ":"), default=_json_default)
        now = _now()
        with self._connect() as con:
            row = con.execute(
                "SELECT record_id,payload_sha256 FROM records WHERE logical_key=?",
                (logical_key,),
            ).fetchone()
            if row:
                if row[1] != digest:
                    con.execute(
                        "INSERT INTO conflicts(logical_key,existing_sha256,incoming_sha256,observed_at,incoming_metadata_json) VALUES(?,?,?,?,?)",
                        (logical_key, row[1], digest, now, meta_json),
                    )
                    con.commit()
                    return {"status": "CONFLICT", "record_id": row[0], "sha256": row[1],
                            "incoming_sha256": digest}
                return {"status": "REUSED", "record_id": row[0], "sha256": digest}
            cur = con.execute("""
                INSERT INTO records(
                    logical_key,record_type,source,series_id,observation_date,
                    retrieved_at,status,unit,payload_json,raw_payload_json,
                    payload_sha256,metadata_json
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
            """, (logical_key, record_type, source, series_id, observation_date,
                  now, status, unit, payload_json, raw_json, digest, meta_json))
            con.commit()
            return {"status": "RECORDED", "record_id": cur.lastrowid, "sha256": digest}

    def get(self, logical_key: str) -> dict[str, Any] | None:
        with self._connect() as con:
            row = con.execute("""
                SELECT record_id,record_type,source,series_id,observation_date,
                       retrieved_at,status,unit,payload_json,raw_payload_json,
                       payload_sha256,metadata_json
                FROM records WHERE logical_key=?
            """, (logical_key,)).fetchone()
        if not row:
            return None
        return {
            "record_id": row[0], "record_type": row[1], "source": row[2],
            "series_id": row[3], "observation_date": row[4], "retrieved_at": row[5],
            "status": row[6], "unit": row[7], "payload": json.loads(row[8]),
            "raw_payload": json.loads(row[9]) if row[9] else None,
            "sha256": row[10], "metadata": json.loads(row[11]),
        }

    def record_frame(self, logical_key: str, frame, *, source: str, series_id: str,
                     status: str = "REAL", unit: str | None = None,
                     raw_payload: Any = None, metadata: dict[str, Any] | None = None):
        import pandas as pd
        if not isinstance(frame, pd.DataFrame):
            raise TypeError("frame must be a pandas DataFrame")
        clean = frame.copy()
        index_values = []
        valid_dates = []
        for value in clean.index:
            if pd.isna(value):
                index_values.append({"kind": "null", "value": None})
            elif isinstance(value, pd.Timestamp):
                index_values.append({"kind": "datetime", "value": value.isoformat()})
                valid_dates.append(value)
            else:
                index_values.append({"kind": "scalar", "value": _json_default(value)})
        payload = {
            "columns": [str(c) for c in clean.columns],
            "dtypes": {str(column): str(clean[column].dtype) for column in clean.columns},
            "index": index_values,
            "data": clean.astype(object).where(pd.notna(clean), None).values.tolist(),
        }
        obs_date = None
        if "DATE" in clean.columns:
            dates = pd.to_datetime(clean["DATE"], errors="coerce").dropna()
            if not dates.empty:
                obs_date = dates.max().date().isoformat()
        elif valid_dates:
            obs_date = max(valid_dates).date().isoformat()
        return self.record(logical_key, payload, source=source, series_id=series_id,
                           observation_date=obs_date, status=status, unit=unit,
                           raw_payload=raw_payload, metadata=metadata,
                           record_type="dataframe")

    def get_frame(self, logical_key: str):
        import pandas as pd
        record = self.get(logical_key)
        if not record or record["record_type"] != "dataframe":
            return None
        payload = record["payload"]
        frame = pd.DataFrame(payload["data"], columns=payload["columns"])
        for column, dtype in payload.get("dtypes", {}).items():
            if dtype.startswith("datetime64"):
                frame[column] = pd.to_datetime(frame[column], errors="coerce")
        index_values = payload["index"]
        if index_values and all(item.get("kind") in {"datetime", "null"} for item in index_values):
            frame.index = pd.to_datetime(
                [item.get("value") for item in index_values], errors="coerce"
            )
        else:
            frame.index = [item.get("value") for item in index_values]
        frame.attrs["registry_record"] = {
            "record_id": record["record_id"], "source": record["source"],
            "series_id": record["series_id"], "observation_date": record["observation_date"],
            "status": record["status"], "sha256": record["sha256"],
            "metadata": record["metadata"],
        }
        return frame

    def summary(self) -> dict[str, Any]:
        with self._connect() as con:
            count = con.execute("SELECT COUNT(*) FROM records").fetchone()[0]
            conflicts = con.execute("SELECT COUNT(*) FROM conflicts").fetchone()[0]
            sources = con.execute("SELECT source,COUNT(*) FROM records GROUP BY source ORDER BY source").fetchall()
            series = con.execute("SELECT series_id,COUNT(*) FROM records GROUP BY series_id ORDER BY series_id").fetchall()
        return {"schema_version": 1, "record_count": count, "conflict_count": conflicts,
                "sources": dict(sources), "series": dict(series), "database": self.path.name}

    def export(self, output: str | Path) -> dict[str, Any]:
        target = Path(output)
        with self._connect() as con:
            con.execute("PRAGMA wal_checkpoint(FULL)")
            con.row_factory = sqlite3.Row
            rows = con.execute("SELECT * FROM records ORDER BY record_id").fetchall()
            conflicts = con.execute("SELECT * FROM conflicts ORDER BY conflict_id").fetchall()
        payload = {
            "schema_version": 1, "exported_at_utc": _now(),
            "summary": self.summary(),
            "records": [dict(row) for row in rows],
            "conflicts": [dict(row) for row in conflicts],
        }
        target.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=_json_default), encoding="utf-8")
        return payload


_REGISTRY_INSTANCES: dict[str, TradingRadarDataRegistry] = {}
_REGISTRY_LOCK = threading.Lock()


def get_registry() -> TradingRadarDataRegistry | None:
    # Production workflows set an explicit run-scoped path. Local unit tests
    # and unrelated scripts remain isolated unless they opt in deliberately.
    path = os.getenv("TRADING_RADAR_DATA_REGISTRY_PATH")
    if not path and os.getenv("TRADING_RADAR_DATA_REGISTRY_ENABLED") != "1":
        return None
    resolved = str(Path(path or DEFAULT_DB).resolve())
    with _REGISTRY_LOCK:
        if resolved not in _REGISTRY_INSTANCES:
            _REGISTRY_INSTANCES[resolved] = TradingRadarDataRegistry(resolved)
        return _REGISTRY_INSTANCES[resolved]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["export", "status"])
    parser.add_argument("--db", default=os.getenv("TRADING_RADAR_DATA_REGISTRY_PATH", DEFAULT_DB))
    parser.add_argument("--output", default="trading_radar_data_registry_export.json")
    parser.add_argument("--require-records", type=int, default=0)
    parser.add_argument("--fail-on-conflicts", action="store_true")
    parser.add_argument("--require-keys", nargs="*", default=[])
    args = parser.parse_args(argv)
    registry = TradingRadarDataRegistry(args.db)
    summary = registry.summary()
    print(json.dumps(summary, ensure_ascii=False, sort_keys=True))
    if args.command == "export":
        if summary["record_count"] < args.require_records:
            raise SystemExit(f"registry has {summary['record_count']} records; expected >= {args.require_records}")
        registry.export(args.output)
        missing_keys = [key for key in args.require_keys if registry.get(key) is None]
        if missing_keys:
            raise SystemExit(f"registry is missing required canonical records: {missing_keys}")
        if args.fail_on_conflicts and summary["conflict_count"]:
            raise SystemExit(f"registry contains {summary['conflict_count']} canonical data conflicts")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
