#!/usr/bin/env python3
"""One-shot, read-only OHLCV SQLite snapshot forensic test.

Tests the exact SQLite backup operation on archived release DBs and a controlled
WAL-mode copy. All writes are confined to the runner's temporary directory.
"""
from __future__ import annotations
import argparse, hashlib, json, sqlite3, tempfile, zipfile
from pathlib import Path
from datetime import datetime, timezone

DB = "historical_ohlcv.sqlite"
UNIVERSE = "historical_ohlcv_universe.json"
MANIFEST = "manifest.json"

def sha(path: Path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()

def sidecar(path: Path, suffix: str):
    p = Path(str(path) + suffix)
    return {"exists": p.is_file(), "size": p.stat().st_size if p.is_file() else 0,
            "sha256": sha(p) if p.is_file() else None}

def connect_ro(path: Path):
    return sqlite3.connect(f"file:{path.resolve().as_posix()}?mode=ro", uri=True)

def fingerprint(conn):
    objects = [list(r) for r in conn.execute(
        "SELECT type,name,tbl_name,sql FROM sqlite_master "
        "WHERE name NOT LIKE 'sqlite_%' ORDER BY type,name")]
    tables = {}
    for typ, name, _, _ in objects:
        if typ != "table":
            continue
        cols = [r[1] for r in conn.execute(f'PRAGMA table_info("{name.replace(chr(34), chr(34)*2)}")')]
        qname = '"' + name.replace('"', '""') + '"'
        qcols = ",".join('"' + c.replace('"', '""') + '"' for c in cols)
        pk_rows = conn.execute(f'PRAGMA table_info({qname})').fetchall()
        pk = [r[1] for r in sorted((r for r in pk_rows if r[5]), key=lambda r:r[5])]
        order = pk or cols
        qorder = ",".join('"' + c.replace('"', '""') + '"' for c in order)
        h = hashlib.sha256(); count = 0
        query = f"SELECT {qcols} FROM {qname} ORDER BY {qorder}" if qcols else f"SELECT * FROM {qname}"
        for row in conn.execute(query):
            h.update(json.dumps(row, ensure_ascii=False, separators=(",", ":"), default=lambda x: {"bytes":x.hex()}).encode("utf-8"))
            h.update(b"\\n"); count += 1
        tables[name] = {"rows": count, "sha256": h.hexdigest(), "order": "primary_key" if pk else "all_columns"}
    return {"schema_objects": objects, "tables": tables}

def inspect_db(path: Path):
    conn = connect_ro(path)
    try:
        return {
            "file_size": path.stat().st_size, "file_sha256": sha(path),
            "sqlite_version": sqlite3.sqlite_version,
            "journal_mode": conn.execute("PRAGMA journal_mode").fetchone()[0],
            "page_size": conn.execute("PRAGMA page_size").fetchone()[0],
            "page_count": conn.execute("PRAGMA page_count").fetchone()[0],
            "integrity_check": [r[0] for r in conn.execute("PRAGMA integrity_check")],
            "foreign_key_violations": [list(r) for r in conn.execute("PRAGMA foreign_key_check")],
            "wal": sidecar(path, "-wal"), "shm": sidecar(path, "-shm"),
            "logical": fingerprint(conn),
        }
    finally:
        conn.close()

def backup_roundtrip(source: Path, dest: Path):
    before = inspect_db(source)
    src = connect_ro(source)
    dst = sqlite3.connect(dest)
    try:
        src.backup(dst, pages=1000, sleep=0.1)
    finally:
        dst.close(); src.close()
    after_source = inspect_db(source)
    snapshot = inspect_db(dest)
    return {
        "source_before": before,
        "source_after": after_source,
        "snapshot": snapshot,
        "source_bytes_unchanged_during_backup": before["file_sha256"] == after_source["file_sha256"],
        "source_snapshot_byte_equal": before["file_sha256"] == snapshot["file_sha256"],
        "source_snapshot_logically_equal": before["logical"] == snapshot["logical"],
        "snapshot_integrity_ok": snapshot["integrity_check"] == ["ok"] and not snapshot["foreign_key_violations"],
    }

def extract_bundle(bundle: Path, target: Path):
    with zipfile.ZipFile(bundle) as z:
        names = z.namelist()
        if len(names) != len(set(names)) or set(names) != {DB, UNIVERSE, MANIFEST}:
            raise RuntimeError(f"Unerwartete Bundle-Mitglieder: {bundle.name}")
        if z.testzip():
            raise RuntimeError(f"ZIP CRC-Fehler: {bundle.name}")
        manifest = json.loads(z.read(MANIFEST))
        meta = manifest["files"][DB]
        z.extract(DB, target)
        z.extract(UNIVERSE, target)
    db = target / DB
    if db.stat().st_size != meta["size"] or sha(db) != meta["sha256"]:
        raise RuntimeError(f"Manifest-Prüfung fehlgeschlagen: {bundle.name}")
    return db, meta

def wal_reproducer(seed_db: Path, work: Path):
    # WAL test only mutates an isolated copy, never the source or repository DB.
    work.mkdir(parents=True, exist_ok=True)
    db = work / "wal_fixture.sqlite"
    import shutil
    shutil.copyfile(seed_db, db)
    writer = sqlite3.connect(db, timeout=30)
    try:
        mode = writer.execute("PRAGMA journal_mode=WAL").fetchone()[0]
        if mode.lower() != "wal":
            raise RuntimeError(f"WAL-Modus konnte nicht aktiviert werden: {mode}")
        writer.execute("PRAGMA wal_autocheckpoint=0")
        writer.execute("CREATE TABLE forensic_probe (id INTEGER PRIMARY KEY, payload TEXT NOT NULL)")
        writer.execute("INSERT INTO forensic_probe(id,payload) VALUES(1,'one-shot-wal-probe')")
        writer.commit()
        pre = {
            "main_db": {"size": db.stat().st_size, "sha256": sha(db)},
            "wal": sidecar(db, "-wal"), "shm": sidecar(db, "-shm"),
            "journal_mode": writer.execute("PRAGMA journal_mode").fetchone()[0],
            "logical": fingerprint(writer),
        }
        snap = work / "wal_snapshot.sqlite"
        reader = connect_ro(db)
        target = sqlite3.connect(snap)
        try:
            reader.backup(target, pages=1000, sleep=0.1)
        finally:
            target.close(); reader.close()
        post = {
            "main_db": {"size": db.stat().st_size, "sha256": sha(db)},
            "wal": sidecar(db, "-wal"), "shm": sidecar(db, "-shm"),
            "logical": fingerprint(writer),
        }
        snap_report = inspect_db(snap)
        return {
            "pre_backup_live_source": pre,
            "post_backup_live_source": post,
            "snapshot": snap_report,
            "source_main_bytes_unchanged": pre["main_db"]["sha256"] == post["main_db"]["sha256"],
            "source_logically_unchanged": pre["logical"] == post["logical"],
            "snapshot_contains_committed_wal_data": snap_report["logical"] == pre["logical"],
            "snapshot_byte_equal_to_main_db": pre["main_db"]["sha256"] == snap_report["file_sha256"],
            "snapshot_integrity_ok": snap_report["integrity_check"] == ["ok"] and not snap_report["foreign_key_violations"],
        }
    finally:
        writer.close()

def evidence_db_record(evidence_dir: Path, run_id: str):
    end_file = evidence_dir / run_id / "trading_radar_run_evidence_end.json"
    if not end_file.is_file():
        raise RuntimeError(f"End-Evidence-Datei fehlt: {end_file}")
    payload = json.loads(end_file.read_text(encoding="utf-8"))
    found = []
    def walk(value):
        if isinstance(value, dict):
            p = value.get("path")
            h = value.get("sha256")
            if isinstance(p, str) and p.replace("\\", "/").endswith("historical_ohlcv.sqlite") and isinstance(h, str):
                found.append(value)
            for child in value.values():
                walk(child)
        elif isinstance(value, list):
            for child in value:
                walk(child)
    walk(payload)
    unique = {(x.get("path"), x.get("sha256"), x.get("size_bytes")): x for x in found}
    if len(unique) != 1:
        raise RuntimeError(f"End-Evidence DB-Fingerprint fehlt/mehrdeutig für Run {run_id}: {len(unique)}")
    item = next(iter(unique.values()))
    return {"path": item.get("path"), "sha256": item.get("sha256"),
            "size_bytes": item.get("size_bytes"), "captured_at_utc": payload.get("captured_at_utc")}

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bundle", action="append", required=True, type=Path)
    ap.add_argument("--evidence-dir", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    runs = []
    seed = None
    with tempfile.TemporaryDirectory(prefix="ohlcv-one-shot-") as td:
        tmp = Path(td)
        for bundle in args.bundle:
            folder = tmp / bundle.stem; folder.mkdir()
            db, meta = extract_bundle(bundle, folder)
            backup = backup_roundtrip(db, folder / "rebackup.sqlite")
            match = __import__("re").fullmatch(r"historical_ohlcv_bundle_(\d+)_\d+\.zip", bundle.name)
            if not match:
                raise RuntimeError(f"Unerwarteter Bundle-Dateiname: {bundle.name}")
            run_id = match.group(1)
            evidence = evidence_db_record(args.evidence_dir, run_id)
            item = {"run_id": run_id, "bundle": bundle.name, "end_evidence_db": evidence,
                    "manifest_db_sha256": meta["sha256"], "manifest_db_size": meta["size"],
                    "end_evidence_equals_manifest": evidence["sha256"] == meta["sha256"],
                    "rebackup_test": backup}
            runs.append(item)
            if seed is None: seed = db
        wal = wal_reproducer(seed, tmp / "wal_case")
        report = {
            "schema_version": 1,
            "created_at_utc": datetime.now(timezone.utc).isoformat(),
            "scope": "single controlled reproduction of SQLite backup on archived release DBs plus live WAL fixture",
            "historical_limit": "The original pre-backup workspace DB and its WAL/SHM files from the past production runs were not archived. End-Evidence hashes are compared to bundle manifests, while the backup and WAL mechanisms are reproduced on isolated copies. This cannot retroactively prove the exact historical WAL state.",
            "archived_bundle_tests": runs,
            "controlled_wal_reproducer": wal,
        }
        (args.out / "one_shot_report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(json.dumps({
            "archived_bundles": len(runs),
            "all_rebackups_logically_equal": all(x["rebackup_test"]["source_snapshot_logically_equal"] for x in runs),
            "all_rebackups_integrity_ok": all(x["rebackup_test"]["snapshot_integrity_ok"] for x in runs),
            "wal_snapshot_contains_committed_data": wal["snapshot_contains_committed_wal_data"],
            "wal_snapshot_integrity_ok": wal["snapshot_integrity_ok"],
            "report": str(args.out / "one_shot_report.json")
        }, indent=2))

if __name__ == "__main__":
    main()
