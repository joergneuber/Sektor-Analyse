"""Fail-soft capture of Gemini Trading-Radar text responses for a short-lived Actions artifact.

All files are written below RUNNER_TEMP (outside the repository workspace), so
existing workspace/run-archive collection cannot include them accidentally.
"""

from __future__ import annotations

import datetime as _datetime
import hashlib
import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any


class GeminiResponseCapture:
    """Persist exact response text and a hash manifest without affecting the run."""

    def __init__(self, root: str | os.PathLike[str] | None = None) -> None:
        if root is None:
            runner_temp = os.environ.get("RUNNER_TEMP") or tempfile.gettempdir()
            root = Path(runner_temp) / "trading-radar-gemini-capture"
        self.root = Path(root)
        self.manifest_path = self.root / "GEMINI_RESPONSE_MANIFEST.json"

    @staticmethod
    def _utc_now() -> str:
        return _datetime.datetime.now(_datetime.timezone.utc).isoformat(timespec="seconds")

    @staticmethod
    def _slug(value: str) -> str:
        slug = re.sub(r"[^A-Za-z0-9._-]+", "-", str(value or "retry")).strip("-._")
        return (slug or "retry")[:90]

    def _load_manifest(self) -> dict[str, Any]:
        if self.manifest_path.is_file():
            try:
                loaded = json.loads(self.manifest_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict) and isinstance(loaded.get("responses"), list):
                    return loaded
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                pass
        return {
            "artifact_type": "trading-radar-gemini-response-capture",
            "schema_version": 1,
            "run_id": os.environ.get("GITHUB_RUN_ID"),
            "run_attempt": os.environ.get("GITHUB_RUN_ATTEMPT"),
            "commit_sha": os.environ.get("GITHUB_SHA"),
            "created_at_utc": self._utc_now(),
            "capture_location": "RUNNER_TEMP (outside repository workspace)",
            "capture_status": "IN_PROGRESS",
            "responses": [],
            "capture_errors": [],
        }

    def _write_manifest(self, manifest: dict[str, Any]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        temp_path = self.manifest_path.with_suffix(".json.tmp")
        payload = (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        temp_path.write_bytes(payload)
        os.replace(temp_path, self.manifest_path)

    def capture(self, stage: str, text: Any, label: str, model: str | None = None) -> Path | None:
        """Capture text exactly as received; errors are warnings, never run blockers."""
        try:
            raw_text = "" if text is None else (text if isinstance(text, str) else str(text))
            raw_bytes = raw_text.encode("utf-8")
            manifest = self._load_manifest()
            responses = manifest["responses"]

            if stage == "primary":
                relative_path = Path("GEMINI_RAW_RESPONSE.md")
            elif stage == "retry":
                retry_number = 1 + sum(1 for item in responses if item.get("stage") == "retry")
                relative_path = Path("GEMINI_RETRIES") / (
                    f"{retry_number:03d}_{self._slug(label)}.md"
                )
            elif stage == "assembled":
                relative_path = Path("GEMINI_ASSEMBLED_REPORT.md")
            else:
                raise ValueError(f"Unsupported Gemini capture stage: {stage}")

            target = self.root / relative_path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(raw_bytes)
            responses.append({
                "stage": stage,
                "label": str(label),
                "model": str(model) if model else None,
                "file": relative_path.as_posix(),
                "captured_at_utc": self._utc_now(),
                "byte_count": len(raw_bytes),
                "sha256": hashlib.sha256(raw_bytes).hexdigest(),
            })
            if manifest.get("capture_errors"):
                manifest["capture_status"] = "PARTIAL"
            elif stage == "assembled":
                manifest["capture_status"] = "COMPLETE"
            else:
                manifest["capture_status"] = "IN_PROGRESS"
            manifest["updated_at_utc"] = self._utc_now()
            self._write_manifest(manifest)
            print(
                "TRADING_RADAR_GEMINI_CAPTURE=PASS | "
                f"stage={stage} | file={relative_path.as_posix()} | bytes={len(raw_bytes)}"
            )
            return target
        except Exception as exc:  # noqa: BLE001 - intentionally fail-soft diagnostic capture
            try:
                manifest = self._load_manifest()
                manifest.setdefault("capture_errors", []).append({
                    "stage": stage,
                    "label": str(label),
                    "at_utc": self._utc_now(),
                    "error": f"{type(exc).__name__}: {exc}",
                })
                manifest["capture_status"] = "PARTIAL"
                manifest["updated_at_utc"] = self._utc_now()
                self._write_manifest(manifest)
            except Exception:
                # If RUNNER_TEMP itself is unavailable, the workflow warning is
                # the only remaining diagnostic; never fail the Trading-Radar run.
                pass
            print(
                "::warning::TRADING_RADAR_GEMINI_CAPTURE=FAILED | "
                f"stage={stage} | {type(exc).__name__}: {exc}"
            )
            return None


_CAPTURE: GeminiResponseCapture | None = None


def _capture_instance() -> GeminiResponseCapture:
    global _CAPTURE
    if _CAPTURE is None:
        _CAPTURE = GeminiResponseCapture()
    return _CAPTURE


def capture_gemini_response(stage: str, response: Any, label: str, model: str | None = None) -> Path | None:
    """Capture the SDK text payload without stripping or normalizing whitespace."""
    try:
        response_text = getattr(response, "text", response)
    except Exception as exc:  # noqa: BLE001 - capture must not interrupt trading run
        print(
            "::warning::TRADING_RADAR_GEMINI_CAPTURE=FAILED | "
            f"stage={stage} | response_text={type(exc).__name__}: {exc}"
        )
        return None
    return _capture_instance().capture(stage, response_text, label, model=model)


def capture_gemini_assembled_report(report_text: str, model: str | None = None) -> Path | None:
    return _capture_instance().capture(
        "assembled", report_text, "Gemini-Bericht nach Retry-Zusammenführung", model=model
    )
