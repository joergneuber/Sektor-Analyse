#!/usr/bin/env python3
"""One-request smoke test for youtube-transcript.ai.

Reads YOUTUBE_TRANSCRIPT_API_KEY from the environment, requests exactly one
video transcript, and writes the response to youtube_transcript_test.txt.
The API key and transcript body are never printed to the Actions log.
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

import requests

API_URL = "https://youtube-transcript.ai/transcript/{video_id}.txt"
OUTPUT_FILE = Path("youtube_transcript_test.txt")
TIMEOUT_SECONDS = 30


def main() -> int:
    parser = argparse.ArgumentParser(description="One-video YouTube transcript API smoke test")
    parser.add_argument("--video-id", required=True, help="YouTube video ID (11 characters)")
    args = parser.parse_args()

    video_id = args.video_id.strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
        print("FEHLER: Die Video-ID muss aus genau 11 gültigen Zeichen bestehen.", file=sys.stderr)
        return 2

    api_key = os.environ.get("YOUTUBE_TRANSCRIPT_API_KEY", "").strip()
    if not api_key:
        print("FEHLER: Umgebungsvariable YOUTUBE_TRANSCRIPT_API_KEY fehlt.", file=sys.stderr)
        return 2

    url = API_URL.format(video_id=video_id)
    try:
        response = requests.get(
            url,
            headers={
                "Authorization": f"Bearer {api_key}",
                "User-Agent": "Neuber-YouTube-Transcript-Smoke-Test/1.0",
            },
            timeout=TIMEOUT_SECONDS,
        )
    except requests.RequestException as exc:
        print(f"FEHLER: HTTP-Verbindungsproblem: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1

    remaining = response.headers.get("X-RateLimit-Remaining", "nicht mitgeteilt")
    limit = response.headers.get("X-RateLimit-Limit", "nicht mitgeteilt")
    retry_after = response.headers.get("Retry-After")
    print(f"HTTP-Status: {response.status_code}")
    print(f"Tageskontingent: {remaining} verbleibend von {limit}")

    if response.status_code == 401:
        print("FEHLER: API-Key wurde nicht erkannt (401). Secret-Namen und Key prüfen.", file=sys.stderr)
        return 1
    if response.status_code == 429:
        suffix = f" Retry-After: {retry_after} Sekunden." if retry_after else ""
        print(f"FEHLER: Tageskontingent ausgeschöpft (429).{suffix}", file=sys.stderr)
        return 1
    if response.status_code != 200:
        print(f"FEHLER: Anbieter antwortete mit HTTP {response.status_code}.", file=sys.stderr)
        return 1

    transcript = response.text.strip()
    if not transcript:
        print("FEHLER: HTTP 200, aber der Transkripttext ist leer.", file=sys.stderr)
        return 1

    OUTPUT_FILE.write_text(transcript + "\n", encoding="utf-8")
    print(f"ERFOLG: Transkript empfangen ({len(transcript)} Zeichen).")
    print(f"Datei geschrieben: {OUTPUT_FILE}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
