#!/usr/bin/env python3
"""Resolve and download metadata for the newest main Trading-Radar run.

The selected run is determined by creation time, not conclusion/status.
No fallback to an older run is permitted when its report artifact is missing.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

WORKFLOW_PATH = ".github/workflows/main.yml"


class SelectionError(RuntimeError):
    """Raised when the latest main run or its report artifact is unavailable."""


def select_latest_main_run(payload: dict[str, Any]) -> dict[str, Any]:
    runs = payload.get("workflow_runs")
    if not isinstance(runs, list):
        raise SelectionError("GitHub-Antwort enthält keine workflow_runs-Liste.")
    candidates = [
        run for run in runs
        if isinstance(run, dict)
        and run.get("path") == WORKFLOW_PATH
        and run.get("head_branch") == "main"
        and run.get("id") is not None
        and run.get("created_at")
    ]
    if not candidates:
        raise SelectionError("Kein Hauptlauf für main.yml auf Branch main gefunden.")
    return max(
        candidates,
        key=lambda run: (str(run["created_at"]), int(run.get("run_number", 0)), int(run["id"])),
    )


def select_latest_report_run(
    payload: dict[str, Any],
    artifacts_by_run: dict[int, dict[str, Any]],
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any] | None]:
    """Resolve the newest main run before deciding whether its report is applicable.

    Cancelled runs without a report may be skipped. The first non-cancelled run
    is authoritative: its missing report is returned as ``None`` rather than
    replaced by an older run. ``main`` then permits that metadata-only result
    solely when the run commit differs from the commit being tested. A missing
    report for the tested commit remains a hard failure (fail-closed).
    """
    latest = select_latest_main_run(payload)
    ordered = sorted(
        [run for run in payload["workflow_runs"]
         if isinstance(run, dict)
         and run.get("path") == WORKFLOW_PATH
         and run.get("head_branch") == "main"
         and run.get("id") is not None
         and run.get("created_at")],
        key=lambda run: (str(run["created_at"]), int(run.get("run_number", 0)), int(run["id"])),
        reverse=True,
    )
    for run in ordered:
        run_id = int(run["id"])
        artifact_payload = artifacts_by_run.get(run_id)
        if artifact_payload is None:
            if run.get("conclusion") == "cancelled":
                continue
            raise SelectionError(f"Für Hauptlauf {run_id} fehlen Artefakt-Metadaten.")
        try:
            artifact = select_report_artifact(artifact_payload, run_id)
        except SelectionError:
            if run.get("conclusion") == "cancelled":
                continue
            return latest, run, None
        if run.get("conclusion") == "cancelled":
            # Keep looking for the first non-cancelled run; a cancelled report
            # cannot establish the latest production report status.
            continue
        return latest, run, artifact
    # No non-cancelled run exists. Keep the latest cancelled run identifiable
    # so main() can classify it as stale or reject it for a matching commit.
    return latest, latest, None


def report_matches_commit(run: dict[str, Any], expected_commit_sha: str) -> bool:
    """Return true only when the selected production report belongs to this code commit."""
    expected = str(expected_commit_sha or "").strip().lower()
    actual = str(run.get("head_sha", "") or "").strip().lower()
    return bool(expected and actual and actual == expected)


def select_report_artifact(payload: dict[str, Any], run_id: int) -> dict[str, Any]:
    artifacts = payload.get("artifacts")
    if not isinstance(artifacts, list):
        raise SelectionError("GitHub-Antwort enthält keine artifacts-Liste.")
    expected_names = {
        f"trading-radar-FINAL-{run_id}",
        f"trading-radar-NICHT_FINAL-{run_id}",
    }
    matches = [
        artifact for artifact in artifacts
        if isinstance(artifact, dict)
        and artifact.get("name") in expected_names
        and artifact.get("expired") is False
    ]
    if not matches:
        raise SelectionError(
            f"Der letzte Hauptlauf {run_id} besitzt kein verfügbares Trading-Radar-Berichtsartefakt. "
            "Es wird ausdrücklich kein älterer Lauf verwendet."
        )
    if len(matches) != 1:
        raise SelectionError(
            f"Der letzte Hauptlauf {run_id} besitzt {len(matches)} passende Berichtsartefakte; "
            "die Zuordnung ist nicht eindeutig."
        )
    return matches[0]


def _gh_api(endpoint: str) -> dict[str, Any]:
    try:
        completed = subprocess.run(
            ["gh", "api", endpoint],
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
    except subprocess.CalledProcessError as exc:
        detail = (exc.stderr or exc.stdout or str(exc)).strip()
        raise SelectionError(f"GitHub API-Aufruf fehlgeschlagen: {detail}") from exc
    except FileNotFoundError as exc:
        raise SelectionError("GitHub CLI 'gh' ist auf dem Runner nicht verfügbar.") from exc
    try:
        value = json.loads(completed.stdout)
    except json.JSONDecodeError as exc:
        raise SelectionError(f"GitHub API lieferte ungültiges JSON: {exc}") from exc
    if not isinstance(value, dict):
        raise SelectionError("GitHub API lieferte kein JSON-Objekt.")
    return value


def main() -> int:
    repository = os.environ.get("GITHUB_REPOSITORY", "").strip()
    output_path = os.environ.get("GITHUB_OUTPUT", "").strip()
    if not repository or not output_path:
        print("FEHLER: GITHUB_REPOSITORY oder GITHUB_OUTPUT fehlt.", file=sys.stderr)
        return 2
    try:
        runs_payload = _gh_api(
            f"repos/{repository}/actions/workflows/main.yml/runs?branch=main&per_page=100"
        )
        candidates = [
            run for run in runs_payload.get("workflow_runs", [])
            if isinstance(run, dict)
            and run.get("path") == WORKFLOW_PATH
            and run.get("head_branch") == "main"
            and run.get("id") is not None
        ]
        ordered_candidates = sorted(
            candidates,
            key=lambda item: (
                str(item.get("created_at", "")),
                int(item.get("run_number", 0)),
                int(item["id"]),
            ),
            reverse=True,
        )
        artifacts_by_run: dict[int, dict[str, Any]] = {}
        # A cancelled run without a report may be skipped. Fetch metadata for
        # that cancelled prefix and the first non-cancelled run only. That run
        # must have its own report artifact; never search farther back for one.
        for candidate in ordered_candidates:
            candidate_id = int(candidate["id"])
            artifacts_by_run[candidate_id] = _gh_api(
                f"repos/{repository}/actions/runs/{candidate_id}/artifacts?per_page=100"
            )
            if candidate.get("conclusion") != "cancelled":
                break
        latest_run, run, artifact = select_latest_report_run(
            {"workflow_runs": ordered_candidates[:len(artifacts_by_run)]},
            artifacts_by_run,
        )
        run_id = int(run["id"])
        report_is_current = report_matches_commit(run, os.environ.get("GITHUB_SHA", ""))
        if artifact is None and report_is_current:
            raise SelectionError(
                f"Der Hauptlauf {run_id} entspricht dem geprüften Commit, besitzt aber "
                "kein verfügbares Trading-Radar-Berichtsartefakt. Keine Freigabe."
            )
    except (SelectionError, subprocess.CalledProcessError, ValueError, KeyError) as exc:
        print(f"LATEST_MAIN_RUN_SELECTION=FAIL | {exc}", file=sys.stderr)
        return 1

    outputs = {
        "run_id": run_id,
        "run_created_at": run.get("created_at", ""),
        "run_status": run.get("status", "unknown"),
        "run_conclusion": run.get("conclusion") or "none",
        "run_commit": run.get("head_sha", ""),
        "report_is_current": str(report_is_current).lower(),
        "artifact_id": artifact.get("id", "") if artifact else "",
        "artifact_name": artifact.get("name", "") if artifact else "",
        "artifact_digest": (artifact.get("digest") or "unavailable") if artifact else "unavailable",
    }
    with Path(output_path).open("a", encoding="utf-8") as handle:
        for key, value in outputs.items():
            handle.write(f"{key}={value}\n")
    print(
        "LATEST_MAIN_RUN_SELECTED | "
        f"latest_main_run_id={latest_run.get('id')} | latest_main_conclusion={latest_run.get('conclusion')} | "
        f"selected_report_run_id={outputs['run_id']} | created_at={outputs['run_created_at']} | "
        f"status={outputs['run_status']} | conclusion={outputs['run_conclusion']} | "
        f"commit={outputs['run_commit']} | artifact_id={outputs['artifact_id']} | "
        f"artifact={outputs['artifact_name']} | digest={outputs['artifact_digest']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
