#!/usr/bin/env python3
"""Create a minimal, run-scoped diagnostic artifact for Trading-Radar setup CSVs.

Only the four strategy setup exports for the current run date are copied.
No positions, credentials, caches, or complete workspace directories are included.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import shutil
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SETUP_PREFIXES = (
    "Setups",
    "Trendwende_Setups",
    "Short_Setups",
    "Edelmetalle_Setups",
)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def create_diagnostics(
    *,
    run_date: str,
    run_id: str,
    commit_sha: str,
    source_dir: Path,
    output_dir: Path,
    annex_path: Path | None = None,
) -> dict[str, Any]:
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", run_date):
        raise ValueError("run_date must use YYYY-MM-DD")
    # Validate that the date is real, not merely correctly formatted.
    datetime.strptime(run_date, "%Y-%m-%d")

    source_resolved = source_dir.resolve()
    output_resolved = output_dir.resolve()
    if output_resolved == source_resolved or output_resolved in source_resolved.parents:
        raise ValueError("output_dir must be a dedicated subdirectory, not the source directory or its parent")

    if output_dir.exists():
        shutil.rmtree(output_dir)
    output_dir.mkdir(parents=True)

    files: list[dict[str, Any]] = []
    missing: list[str] = []

    for prefix in SETUP_PREFIXES:
        filename = f"{prefix}({run_date}).csv"
        source = source_dir / filename
        if not source.is_file():
            missing.append(filename)
            continue

        target = output_dir / filename
        shutil.copy2(source, target)
        try:
            with target.open("r", encoding="utf-8-sig", newline="") as stream:
                reader = csv.reader(stream, delimiter=";")
                header = next(reader, [])
                row_count = sum(1 for row in reader)
        except (UnicodeError, csv.Error) as exc:
            # Preserve the exact source file even if its CSV structure is malformed.
            header = []
            row_count = None
            parse_error = f"{type(exc).__name__}: {exc}"
        else:
            parse_error = None

        record: dict[str, Any] = {
            "filename": filename,
            "size_bytes": target.stat().st_size,
            "sha256": _sha256(target),
            "data_rows": row_count,
            "columns": header,
        }
        if parse_error:
            record["csv_parse_error"] = parse_error
        files.append(record)

    if annex_path is None:
        candidate_annex = source_dir / f"Trading_Radar_Anlage({run_date}).zip"
        annex_path = candidate_annex if candidate_annex.is_file() else None
    technical_annex: dict[str, Any] = {"status": "MISSING"}
    if annex_path is not None and Path(annex_path).is_file():
        annex_path = Path(annex_path)
        try:
            with zipfile.ZipFile(annex_path, "r") as archive:
                bad_member = archive.testzip()
                if bad_member:
                    raise ValueError(f"ZIP-CRC-Fehler: {bad_member}")
                annex_manifest = json.loads(archive.read("manifest.json").decode("utf-8"))
            technical_annex = {
                "status": annex_manifest.get("completeness_status", "UNKNOWN"),
                "filename": annex_path.name,
                "size_bytes": annex_path.stat().st_size,
                "sha256": _sha256(annex_path),
                "schema_version": annex_manifest.get("schema_version"),
                "record_counts": annex_manifest.get("record_counts", {}),
                "missing_sources": annex_manifest.get("missing_sources", []),
            }
        except Exception as exc:
            technical_annex = {
                "status": "INVALID",
                "filename": annex_path.name,
                "sha256": _sha256(annex_path),
                "error": f"{type(exc).__name__}: {exc}",
            }

    manifest = {
        "artifact_type": "trading-radar-run-diagnostics",
        "schema_version": 1,
        "run_id": str(run_id),
        "commit_sha": str(commit_sha),
        "run_date_utc": run_date,
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "included_files": files,
        "missing_files": missing,
        "technical_annex": technical_annex,
        "scope_note": (
            "Only date-matched strategy setup CSVs are included. "
            "No positions, credentials, caches, or other workspace files."
        ),
    }
    manifest_path = output_dir / "manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", required=True, dest="run_date")
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--commit", required=True, dest="commit_sha")
    parser.add_argument("--source-dir", default=".")
    parser.add_argument("--output-dir", default="trading_radar_diagnostics")
    args = parser.parse_args()

    manifest = create_diagnostics(
        run_date=args.run_date,
        run_id=args.run_id,
        commit_sha=args.commit_sha,
        source_dir=Path(args.source_dir),
        output_dir=Path(args.output_dir),
    )
    print(
        "TRADING_RADAR_DIAGNOSTICS="
        f"OK | included={len(manifest['included_files'])} "
        f"missing={len(manifest['missing_files'])}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
