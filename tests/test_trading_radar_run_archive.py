import hashlib
import importlib.util
import json
import tempfile
import unittest
import zipfile
import sys
import types
from pathlib import Path
from unittest.mock import patch

from scripts.archive_trading_radar_run import (
    _get_or_create_folder,
    _upload_immutable,
    build_archive,
    upload_archive,
    _ensure_repository_root_on_sys_path,
)


class _FakeRequest:
    def __init__(self, value):
        self.value = value

    def execute(self, **kwargs):
        return self.value


class _FakeFiles:
    def __init__(self):
        self.items = []
        self.next_id = 1

    def list(self, q, fields=None, pageSize=None):
        import re
        name = re.search(r"name = '((?:\\'|[^'])*)'", q).group(1).replace("\\'", "'")
        parent = re.search(r"'([^']+)' in parents", q).group(1)
        mime = re.search(r"mimeType = '([^']+)'", q)
        matches = [
            {k: v for k, v in item.items() if k in {"id", "name", "mimeType", "size", "md5Checksum", "parents"}}
            for item in self.items
            if item.get("name") == name and parent in item.get("parents", [])
            and (not mime or item.get("mimeType") == mime.group(1))
        ]
        return _FakeRequest({"files": matches})

    def create(self, body, media_body=None, fields=None):
        item = {"id": str(self.next_id), **body}
        self.next_id += 1
        if media_body is not None:
            data = Path(media_body.filename).read_bytes()
            item.update({
                "size": str(len(data)),
                "md5Checksum": hashlib.md5(data).hexdigest(),
                "mimeType": "application/zip" if str(media_body.filename).endswith(".zip") else "application/json",
                "webViewLink": f"https://drive.example/file/{item['id']}",
            })
        self.items.append(item)
        return _FakeRequest(item)

    def get(self, fileId, fields=None):
        return _FakeRequest(next(item for item in self.items if item["id"] == fileId))


class _FakeDriveService:
    def __init__(self):
        self._files = _FakeFiles()

    def files(self):
        return self._files


class _FakeMediaFileUpload:
    def __init__(self, filename, resumable=False):
        self.filename = filename



class TradingRadarRunArchiveTests(unittest.TestCase):
    def test_archives_workspace_and_preserves_manifest_hashes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "repo"
            output = root / "archive-out"
            (source / ".github" / "workflows").mkdir(parents=True)
            (source / "run-data").mkdir()
            (source / ".git").mkdir()
            (source / ".venv" / "bin").mkdir(parents=True)
            (source / ".github" / "workflows" / "main.yml").write_text("workflow", encoding="utf-8")
            (source / "run-data" / "market_snapshot.json").write_text('{"close": 123}', encoding="utf-8")
            (source / "run-data" / "positions.xlsx").write_bytes(b"private portfolio snapshot")
            (source / ".git" / "config").write_text("git internals", encoding="utf-8")
            (source / ".venv" / "bin" / "python").write_text("runtime", encoding="utf-8")
            (source / ".env.production").write_text("secret", encoding="utf-8")
            (source / "oauth_token.json").write_text("secret", encoding="utf-8")
            (source / "gdrive_token.json").write_text("secret", encoding="utf-8")

            result = build_archive(
                source_dir=source, output_dir=output, run_id="1234",
                run_attempt="2", commit_sha="abcdef0123456789",
                metadata={"step_outcomes": {"report": "failure"}},
            )
            archive_path = result["archive_path"]
            sidecar = result["manifest"]
            with zipfile.ZipFile(archive_path) as archive:
                names = set(archive.namelist())
                self.assertIn(".github/workflows/main.yml", names)
                self.assertIn("run-data/market_snapshot.json", names)
                self.assertIn("run-data/positions.xlsx", names)
                self.assertIn("TRADING_RADAR_RUN_MANIFEST.json", names)
                self.assertFalse(any(name.startswith(".git/") for name in names))
                self.assertFalse(any(name.startswith(".venv/") for name in names))
                self.assertNotIn(".env.production", names)
                self.assertNotIn("oauth_token.json", names)
                self.assertNotIn("gdrive_token.json", names)
                internal = json.loads(archive.read("TRADING_RADAR_RUN_MANIFEST.json"))
                for item in internal["files"]:
                    payload = archive.read(item["path"])
                    self.assertEqual(len(item["sha256"]), 64)
                    self.assertEqual(hashlib.sha256(payload).hexdigest(), item["sha256"])
            self.assertEqual(sidecar["archive_sha256"], hashlib.sha256(archive_path.read_bytes()).hexdigest())
            self.assertTrue(result["manifest_path"].is_file())

    def test_refuses_to_overwrite_an_existing_run_archive(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "repo"
            source.mkdir()
            output = root / "out"
            build_archive(
                source_dir=source, output_dir=output, run_id="1", run_attempt="1",
                commit_sha="abc",
            )
            with self.assertRaises(FileExistsError):
                build_archive(
                    source_dir=source, output_dir=output, run_id="1", run_attempt="1",
                    commit_sha="abc",
                )

    def test_allows_dedicated_child_output_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "repo"
            source.mkdir()
            result = build_archive(
                source_dir=source, output_dir=source / "archive", run_id="1",
                run_attempt="1", commit_sha="abc",
            )
            with zipfile.ZipFile(result["archive_path"]) as archive:
                self.assertNotIn("archive/", archive.namelist())

    def test_drive_upload_is_append_only_and_checksum_verified(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            payload = root / "archive.zip"
            payload.write_bytes(b"immutable archive payload")
            fake_http = types.ModuleType("googleapiclient.http")
            fake_http.MediaFileUpload = _FakeMediaFileUpload
            fake_google = types.ModuleType("googleapiclient")
            fake_google.http = fake_http
            service = _FakeDriveService()
            with patch.dict(sys.modules, {
                "googleapiclient": fake_google,
                "googleapiclient.http": fake_http,
            }):
                first = _upload_immutable(service, payload, "folder-1")
                second = _upload_immutable(service, payload, "folder-1")
                self.assertEqual(first["id"], second["id"])
                self.assertEqual(len(service._files.items), 1)
                payload.write_bytes(b"different payload")
                with self.assertRaises(RuntimeError):
                    _upload_immutable(service, payload, "folder-1")

    def test_drive_folder_creation_reuses_exact_existing_folder(self):
        service = _FakeDriveService()
        created = _get_or_create_folder(service, name="Archive", parent_id="parent")
        reused = _get_or_create_folder(service, name="Archive", parent_id="parent")
        self.assertEqual(created, reused)
        self.assertEqual(len(service._files.items), 1)

    def test_drive_helper_is_resolvable_when_only_scripts_directory_is_on_path(self):
        repository_root = Path(__file__).resolve().parents[1]
        isolated_path = [
            item for item in sys.path
            if item and Path(item).resolve() != repository_root
        ]
        with patch.object(sys, "path", isolated_path):
            resolved_root = _ensure_repository_root_on_sys_path()
            spec = importlib.util.find_spec("upload_to_drive")
            self.assertEqual(resolved_root, repository_root)
            self.assertIsNotNone(spec)
            self.assertEqual(Path(spec.origin).resolve(), repository_root / "upload_to_drive.py")

    def test_complete_drive_archive_upload_creates_verified_run_folder_and_receipt(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "repo"
            source.mkdir()
            (source / "report.txt").write_text("diagnostic report", encoding="utf-8")
            built = build_archive(
                source_dir=source, output_dir=root / "out", run_id="987",
                run_attempt="3", commit_sha="1234567890abcdef",
            )
            service = _FakeDriveService()
            fake_upload_module = types.ModuleType("upload_to_drive")
            fake_upload_module.get_drive_service = lambda: service
            fake_http = types.ModuleType("googleapiclient.http")
            fake_http.MediaFileUpload = _FakeMediaFileUpload
            fake_google = types.ModuleType("googleapiclient")
            fake_google.http = fake_http
            repository_root = str(Path(__file__).resolve().parents[1])
            isolated_path = [
                item for item in sys.path
                if item and Path(item).resolve() != Path(repository_root)
            ]
            with patch.object(sys, "path", isolated_path), patch.dict(sys.modules, {
                "upload_to_drive": fake_upload_module,
                "googleapiclient": fake_google,
                "googleapiclient.http": fake_http,
            }):
                receipt = upload_archive(
                    built["archive_path"], built["manifest_path"], "project-folder"
                )
                self.assertIn(repository_root, sys.path)
            self.assertEqual(receipt["status"], "VERIFIED")
            self.assertEqual(receipt["run_id"], "987")
            self.assertTrue((built["manifest_path"].parent / "drive_upload_receipt.json").is_file())
            self.assertEqual(len(service._files.items), 4)


if __name__ == "__main__":
    unittest.main()
