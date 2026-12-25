#!/usr/bin/env python3
"""Build and immutably archive the complete Trading-Radar workflow workspace.

The archive contains the checked-out project plus all run-generated data,
reports, caches, evidence and logs present in the workspace at archive time.
Credential material and runtime-only tool caches are deliberately excluded.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any

ARCHIVE_ROOT_NAME = "Trading-Radar-Laufarchive"
DEFAULT_DRIVE_PARENT_ID = "1BaKFsiqVVOP3uOrYDYXV4PPnFnWZBnjL"
MANIFEST_NAME = "TRADING_RADAR_RUN_MANIFEST.json"

_EXCLUDED_DIRS = {
    ".git", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache",
    ".tox", ".nox", ".venv", "venv", "node_modules", "site-packages",
    ".ssh", ".aws", ".config", ".credentials", "credentials", "secrets",
}
_EXCLUDED_EXACT_FILES = {
    ".env", ".env.local", ".env.production", ".netrc", ".npmrc", ".pypirc",
    ".git-credentials", "credentials.json", "token.json", "gdrive_token",
    "google_drive_token", "access_token", "refresh_token", "authorized_keys",
    "id_rsa", "id_ed25519",
}
_EXCLUDED_SUFFIXES = {".pem", ".key", ".p12", ".pfx", ".kdb", ".jks"}
_EXCLUDED_NAME_PARTS = (
    "secret", "credential", "service_account", "oauth_token",
    "gdrive_token", "google_drive_token", "client_secret", "private_key",
)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _md5_file(path: Path) -> str:
    digest = hashlib.md5()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _excluded(relative: PurePosixPath, output_relative: str | None) -> str | None:
    parts = relative.parts
    if not parts:
        return "empty_path"
    relative_name = relative.as_posix()
    if output_relative and (
        relative_name == output_relative
        or relative_name.startswith(output_relative.rstrip("/") + "/")
    ):
        return "archive_output_directory"
    if any(part in _EXCLUDED_DIRS for part in parts[:-1]):
        return "runtime_or_dependency_directory"
    name = parts[-1]
    lowered = name.lower()
    if lowered in _EXCLUDED_EXACT_FILES:
        return "credential_filename"
    if lowered.endswith(tuple(_EXCLUDED_SUFFIXES)):
        return "credential_or_key_suffix"
    if lowered.startswith(".env."):
        return "environment_file"
    if any(part in lowered for part in _EXCLUDED_NAME_PARTS):
        return "credential_filename_pattern"
    if re.search(r"(^|[_-])(access|refresh|google|gdrive)[_-]?token(\.|$)", lowered):
        return "credential_token_filename"
    return None


def _run_metadata(args: argparse.Namespace) -> dict[str, Any]:
    env_names = (
        "TRADING_RADAR_CONTRACT_OUTCOME", "TRADING_RADAR_STEP_OUTCOME",
        "TRADING_RADAR_STATUS", "TRADING_RADAR_FACHLICH_FINAL",
        "TRADING_RADAR_REPORT_CHECK_OUTCOME", "TRADING_RADAR_EVIDENCE_OUTCOME",
        "TRADING_RADAR_OHLCV_PERSISTENCE_GATE", "TRADING_RADAR_OHLCV_QUEUE_GATE",
        "TRADING_RADAR_MARKET_FIRST_GATE",
    )
    return {
        "archive_type": "trading-radar-complete-run",
        "schema_version": 1,
        "run_id": str(args.run_id),
        "run_attempt": str(args.run_attempt),
        "commit_sha": str(args.commit_sha),
        "ref": os.getenv("GITHUB_REF", ""),
        "event_name": os.getenv("GITHUB_EVENT_NAME", ""),
        "repository": os.getenv("GITHUB_REPOSITORY", ""),
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "workflow_status_at_archive_time": "IN_PROGRESS_ARCHIVING_BEFORE_FINAL_JOB_GATE",
        "step_outcomes": {name: os.getenv(name, "NOT_SET") for name in env_names},
    }


def build_archive(
    *, source_dir: Path, output_dir: Path, run_id: str, run_attempt: str,
    commit_sha: str, metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    source = source_dir.resolve()
    output = output_dir.resolve()
    if not source.is_dir():
        raise ValueError(f"source directory does not exist: {source}")
    if output == source or output in source.parents:
        raise ValueError("output directory must be outside the source directory")
    output.mkdir(parents=True, exist_ok=True)

    safe_commit = re.sub(r"[^A-Za-z0-9._-]", "_", commit_sha)[:40] or "unknown"
    base_name = f"Trading_Radar_Run_{run_id}_Attempt_{run_attempt}_{safe_commit}"
    archive_path = output / f"{base_name}.zip"
    sidecar_path = output / f"{base_name}.manifest.json"
    if archive_path.exists() or sidecar_path.exists():
        raise FileExistsError("refusing to overwrite an existing run archive")

    try:
        output_relative = output.relative_to(source).as_posix()
    except ValueError:
        output_relative = None

    files: list[dict[str, Any]] = []
    excluded_counts: dict[str, int] = {}
    candidates = sorted(source.rglob("*"), key=lambda p: p.as_posix())
    with zipfile.ZipFile(
        archive_path, "x", compression=zipfile.ZIP_DEFLATED,
        compresslevel=6, allowZip64=True,
    ) as archive:
        for path in candidates:
            relative = PurePosixPath(path.relative_to(source).as_posix())
            reason = _excluded(relative, output_relative)
            if reason:
                excluded_counts[reason] = excluded_counts.get(reason, 0) + 1
                continue
            if path.is_symlink():
                excluded_counts["symbolic_link"] = excluded_counts.get("symbolic_link", 0) + 1
                continue
            if not path.is_file():
                continue
            try:
                size = path.stat().st_size
                digest = _sha256_file(path)
                archive.write(path, arcname=relative.as_posix())
            except OSError as exc:
                raise RuntimeError(f"cannot archive {relative}: {exc}") from exc
            files.append({
                "path": relative.as_posix(),
                "size_bytes": size,
                "sha256": digest,
            })

        run_manifest = {
            **(metadata or {}),
            "archive_type": "trading-radar-complete-run",
            "schema_version": 1,
            "run_id": str(run_id),
            "run_attempt": str(run_attempt),
            "commit_sha": str(commit_sha),
            "created_at_utc": datetime.now(timezone.utc).isoformat(),
            "file_count": len(files),
            "files": files,
            "excluded_entry_counts": excluded_counts,
            "exclusion_policy": (
                "Only credentials/key material and runtime/dependency directories are excluded. "
                "Project source, run data, reports, caches, evidence, logs and portfolio inputs "
                "present in the workspace are otherwise included."
            ),
        }
        archive.writestr(
            MANIFEST_NAME,
            json.dumps(run_manifest, ensure_ascii=False, indent=2) + "\n",
        )

    archive_digest = _sha256_file(archive_path)
    sidecar = {
        **run_manifest,
        "archive_filename": archive_path.name,
        "archive_size_bytes": archive_path.stat().st_size,
        "archive_sha256": archive_digest,
        "archive_md5": _md5_file(archive_path),
    }
    sidecar_path.write_text(
        json.dumps(sidecar, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return {
        "archive_path": archive_path,
        "manifest_path": sidecar_path,
        "manifest": sidecar,
    }


def _escape_drive_query(value: str) -> str:
    return value.replace("\\", "\\\\").replace("'", "\\'")


def _drive_find_one(service: Any, *, name: str, parent_id: str, mime_type: str | None = None) -> dict[str, Any] | None:
    query = (
        f"name = '{_escape_drive_query(name)}' and "
        f"'{_escape_drive_query(parent_id)}' in parents and trashed = false"
    )
    if mime_type:
        query += f" and mimeType = '{mime_type}'"
    result = service.files().list(
        q=query, fields="files(id,name,mimeType,size,md5Checksum,parents)", pageSize=100
    ).execute()
    matches = result.get("files", [])
    if len(matches) > 1:
        raise RuntimeError(f"Drive contains multiple objects named {name!r} in the same folder")
    return matches[0] if matches else None


def _get_or_create_folder(service: Any, *, name: str, parent_id: str) -> str:
    folder = _drive_find_one(
        service, name=name, parent_id=parent_id,
        mime_type="application/vnd.google-apps.folder",
    )
    if folder:
        return str(folder["id"])
    created = service.files().create(
        body={
            "name": name,
            "mimeType": "application/vnd.google-apps.folder",
            "parents": [parent_id],
        },
        fields="id,name,mimeType,parents",
    ).execute(num_retries=3)
    if not created.get("id"):
        raise RuntimeError(f"Drive did not return an ID for folder {name!r}")
    return str(created["id"])


def _upload_immutable(service: Any, path: Path, parent_id: str) -> dict[str, Any]:
    from googleapiclient.http import MediaFileUpload

    expected_size = path.stat().st_size
    expected_md5 = _md5_file(path)
    existing = _drive_find_one(service, name=path.name, parent_id=parent_id)
    if existing:
        if str(existing.get("size")) != str(expected_size) or existing.get("md5Checksum") != expected_md5:
            raise RuntimeError(
                f"immutable Drive collision for {path.name}: existing object differs; no overwrite performed"
            )
        uploaded = existing
    else:
        uploaded = service.files().create(
            body={"name": path.name, "parents": [parent_id]},
            media_body=MediaFileUpload(str(path), resumable=True),
            fields="id,name,size,md5Checksum,mimeType,parents,webViewLink",
        ).execute(num_retries=3)
        if not uploaded.get("id"):
            raise RuntimeError(f"Drive returned no file ID for {path.name}")

    verified = service.files().get(
        fileId=uploaded["id"],
        fields="id,name,size,md5Checksum,mimeType,parents,webViewLink",
    ).execute(num_retries=3)
    if str(verified.get("size")) != str(expected_size):
        raise RuntimeError(f"Drive size verification failed for {path.name}")
    if verified.get("md5Checksum") != expected_md5:
        raise RuntimeError(f"Drive MD5 verification failed for {path.name}")
    if str(parent_id) not in {str(item) for item in verified.get("parents", [])}:
        raise RuntimeError(f"Drive parent-folder verification failed for {path.name}")
    return verified


def _ensure_repository_root_on_sys_path() -> Path:
    """Make root-level project helpers importable when this script runs from scripts/."""
    repository_root = Path(__file__).resolve().parents[1]
    root_text = str(repository_root)
    if root_text not in sys.path:
        sys.path.insert(0, root_text)
    return repository_root


def upload_archive(archive_path: Path, manifest_path: Path, parent_folder_id: str) -> dict[str, Any]:
    archive_path = archive_path.resolve()
    manifest_path = manifest_path.resolve()
    if not archive_path.is_file() or not manifest_path.is_file():
        raise FileNotFoundError("archive or sidecar manifest is missing")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("archive_filename") != archive_path.name:
        raise ValueError("manifest archive filename does not match the selected archive")
    if manifest.get("archive_sha256") != _sha256_file(archive_path):
        raise ValueError("archive SHA-256 does not match its manifest")

    # Reuse the repository's already-tested OAuth refresh and Drive client setup.
    _ensure_repository_root_on_sys_path()
    from upload_to_drive import get_drive_service
    service = get_drive_service()
    archive_root_id = _get_or_create_folder(
        service, name=ARCHIVE_ROOT_NAME, parent_id=parent_folder_id
    )
    run_folder_name = (
        f"Run-{manifest['run_id']}-Attempt-{manifest['run_attempt']}-"
        f"{str(manifest['commit_sha'])[:12]}"
    )
    run_folder_id = _get_or_create_folder(
        service, name=run_folder_name, parent_id=archive_root_id
    )
    archive_result = _upload_immutable(service, archive_path, run_folder_id)
    manifest_result = _upload_immutable(service, manifest_path, run_folder_id)

    receipt = {
        "status": "VERIFIED",
        "run_id": manifest["run_id"],
        "run_attempt": manifest["run_attempt"],
        "commit_sha": manifest["commit_sha"],
        "drive_archive_root_folder_id": archive_root_id,
        "drive_run_folder_id": run_folder_id,
        "archive_file_id": archive_result["id"],
        "archive_web_view_link": archive_result.get("webViewLink"),
        "archive_size_bytes": archive_result.get("size"),
        "archive_md5": archive_result.get("md5Checksum"),
        "manifest_file_id": manifest_result["id"],
        "manifest_web_view_link": manifest_result.get("webViewLink"),
        "verified_at_utc": datetime.now(timezone.utc).isoformat(),
    }
    receipt_path = manifest_path.parent / "drive_upload_receipt.json"
    receipt_path.write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(
        "TRADING_RADAR_DRIVE_ARCHIVE=VERIFIED | "
        f"run_id={manifest['run_id']} | folder={run_folder_id} | "
        f"archive_file_id={archive_result['id']} | size={archive_result.get('size')}"
    )
    return receipt


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    build_parser = subparsers.add_parser("build")
    build_parser.add_argument("--source-dir", default=".")
    build_parser.add_argument("--output-dir", default="trading_radar_run_archive")
    build_parser.add_argument("--run-id", default=os.getenv("GITHUB_RUN_ID", "local"))
    build_parser.add_argument("--run-attempt", default=os.getenv("GITHUB_RUN_ATTEMPT", "1"))
    build_parser.add_argument("--commit", dest="commit_sha", default=os.getenv("GITHUB_SHA", "unknown"))

    upload_parser = subparsers.add_parser("upload")
    upload_parser.add_argument("--archive", required=True)
    upload_parser.add_argument("--manifest", required=True)
    upload_parser.add_argument(
        "--parent-folder-id",
        default=os.getenv("TRADING_RADAR_ARCHIVE_PARENT_FOLDER_ID", DEFAULT_DRIVE_PARENT_ID),
    )
    args = parser.parse_args()

    if args.command == "build":
        metadata = {
            "ref": os.getenv("GITHUB_REF", ""),
            "event_name": os.getenv("GITHUB_EVENT_NAME", ""),
            "repository": os.getenv("GITHUB_REPOSITORY", ""),
            "step_outcomes": _run_metadata(args)["step_outcomes"],
            "workflow_status_at_archive_time": "IN_PROGRESS_ARCHIVING_BEFORE_FINAL_JOB_GATE",
        }
        result = build_archive(
            source_dir=Path(args.source_dir), output_dir=Path(args.output_dir),
            run_id=args.run_id, run_attempt=args.run_attempt,
            commit_sha=args.commit_sha, metadata=metadata,
        )
        print(
            "TRADING_RADAR_ARCHIVE_BUILD=SUCCESS | "
            f"files={result['manifest']['file_count']} | "
            f"size={result['manifest']['archive_size_bytes']} | "
            f"sha256={result['manifest']['archive_sha256']}"
        )
        print(f"ARCHIVE_PATH={result['archive_path']}")
        print(f"MANIFEST_PATH={result['manifest_path']}")
        return 0

    receipt = upload_archive(
        Path(args.archive), Path(args.manifest), args.parent_folder_id
    )
    return 0 if receipt.get("status") == "VERIFIED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
