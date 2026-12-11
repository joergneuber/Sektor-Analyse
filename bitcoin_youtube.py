"""Bitcoin Trading DE YouTube source for the Gemini BTC briefing.

The source is qualitative only. It never creates or changes a trading signal.
The BTC 50W-SMA calculation remains the authoritative market signal.

Pipeline:
YouTube channel feed -> new video -> transcript -> relevance filter ->
compact source briefing -> Gemini -> state marked processed after successful
Gemini output.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import html
import json
import os
import re
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any
from urllib.parse import urlparse, parse_qs

import requests


CHANNEL_URL = "https://www.youtube.com/@bitcointradingde"
CHANNEL_NAME = "Bitcoin Trading DE"
TRANSCRIPT_URL_TEMPLATE = "https://youtube-transcript.ai/transcript/{video_id}.txt"

STATE_DIR = Path(__file__).resolve().parent / ".bitcoin_youtube_state"
STATE_FILE = STATE_DIR / "state.json"
TRANSCRIPT_CACHE_DIR = Path(__file__).resolve().parent / ".youtube_transcript_cache"
TRANSCRIPT_CACHE_TTL_DAYS = 60
TRANSCRIPT_CACHE_MAX_BYTES = 2 * 1024 * 1024
TRANSCRIPT_DAILY_REQUEST_LIMIT = 10
_TRANSCRIPT_FAILURES_THIS_RUN: dict[str, str] = {}
_TRANSCRIPT_RESULTS_THIS_RUN: dict[str, str] = {}
BRIEFING_FILE = Path(__file__).resolve().parent / "Bitcoin_Trading_DE_Briefing.txt"

REQUEST_TIMEOUT = 30
MAX_NEW_RELEVANT_VIDEOS = 3
MAX_TRANSCRIPT_CHARS = 18000

# High-signal terms get more weight; general BTC terms only establish context.
HIGH_RELEVANCE_TERMS = (
    "50 wochen", "50w", "50-week", "50 week", "50w sma", "50 wochen sma",
    "trendwechsel", "trendwechsel", "bullmarkt", "bärenmarkt", "baerenmarkt",
    "bärenmarktstart", "baerenmarktstart", "bullrun", "bear market",
    "breakout", "breakdown", "support", "widerstand", "widerstandszone",
    "unterstützung", "unterstuetzung", "boden", "top", "trend",
)
GENERAL_RELEVANCE_TERMS = (
    "bitcoin", "btc", "bitcoinpreis", "btc/usd", "chartanalyse",
    "chartanalyse", "technical analysis", "technische analyse",
    "rsi", "macd", "moving average", "gleitender durchschnitt",
    "etf", "on-chain", "liquidität", "liquiditaet",
)

_ATOM_NS = {
    "atom": "http://www.w3.org/2005/Atom",
    "yt": "http://www.youtube.com/xml/schemas/2015",
}


def _http_get(url: str) -> requests.Response:
    return requests.get(
        url,
        timeout=REQUEST_TIMEOUT,
        headers={"User-Agent": "Mozilla/5.0 (compatible; Neuber-BTC-Research/1.0)"},
    )


def _load_state() -> dict[str, Any]:
    try:
        if STATE_FILE.exists():
            with STATE_FILE.open("r", encoding="utf-8") as f:
                value = json.load(f)
            if isinstance(value, dict):
                value.setdefault("initialized", False)
                value.setdefault("processed_video_ids", [])
                value.setdefault("pending_video_ids", [])
                return value
    except Exception as exc:
        print(f"WARNUNG: Bitcoin-Trading-DE-State konnte nicht gelesen werden: {exc}")
    return {
        "initialized": False,
        "processed_video_ids": [],
        "pending_video_ids": [],
    }


def _save_state(state: dict[str, Any]) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)
    tmp.replace(STATE_FILE)


def _resolve_channel_id() -> str:
    # Resolve the stable UC... channel ID from the public handle page.
    response = _http_get(CHANNEL_URL)
    response.raise_for_status()
    text = response.text

    patterns = (
        r'"channelId":"(UC[a-zA-Z0-9_-]{20,})"',
        r'"externalId":"(UC[a-zA-Z0-9_-]{20,})"',
        r'"browseId":"(UC[a-zA-Z0-9_-]{20,})"',
    )
    for pattern in patterns:
        match = re.search(pattern, text)
        if match:
            return match.group(1)

    raise RuntimeError("YouTube-Kanal-ID konnte aus dem öffentlichen Kanal nicht ermittelt werden.")


def _fetch_feed(channel_id: str) -> list[dict[str, str]]:
    url = f"https://www.youtube.com/feeds/videos.xml?channel_id={channel_id}"
    response = _http_get(url)
    response.raise_for_status()

    root = ET.fromstring(response.content)
    entries: list[dict[str, str]] = []
    for entry in root.findall("atom:entry", _ATOM_NS):
        video_id = entry.findtext("yt:videoId", default="", namespaces=_ATOM_NS).strip()
        title = entry.findtext("atom:title", default="", namespaces=_ATOM_NS).strip()
        published = entry.findtext("atom:published", default="", namespaces=_ATOM_NS).strip()
        link_el = entry.find("atom:link", _ATOM_NS)
        link = link_el.attrib.get("href", "") if link_el is not None else ""
        if video_id:
            entries.append({
                "video_id": video_id,
                "title": html.unescape(title),
                "published": published,
                "url": link or f"https://www.youtube.com/watch?v={video_id}",
            })
    entries.sort(key=lambda x: x.get("published", ""), reverse=True)
    return entries


def _transcript_cache_path(video_id: str) -> Path:
    if not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id or ""):
        raise ValueError("Ungültige YouTube-Video-ID für den Transcript-Cache.")
    return TRANSCRIPT_CACHE_DIR / f"{video_id}.json"


def _transcript_cache_entry_is_valid(payload: Any, video_id: str) -> tuple[str, dt.datetime]:
    if (
        not isinstance(payload, dict)
        or type(payload.get("schema_version")) is not int
        or payload.get("schema_version") != 1
    ):
        raise ValueError("Ungültiges Transcript-Cache-Schema.")
    if payload.get("video_id") != video_id:
        raise ValueError("Transcript-Cache enthält eine abweichende Video-ID.")
    transcript = payload.get("transcript")
    if not isinstance(transcript, str) or not transcript.strip():
        raise ValueError("Transcript-Cache enthält keinen gültigen Text.")
    if len(transcript.encode("utf-8")) > TRANSCRIPT_CACHE_MAX_BYTES:
        raise ValueError("Transcript-Cache-Eintrag überschreitet die Größenbegrenzung.")
    expected_hash = hashlib.sha256(transcript.encode("utf-8")).hexdigest()
    if payload.get("transcript_sha256") != expected_hash:
        raise ValueError("Transcript-Cache-Hash stimmt nicht.")
    fetched_at_raw = payload.get("fetched_at")
    if not isinstance(fetched_at_raw, str):
        raise ValueError("Transcript-Cache enthält keinen Abrufzeitpunkt.")
    fetched_at = dt.datetime.fromisoformat(fetched_at_raw.replace("Z", "+00:00"))
    if fetched_at.tzinfo is None:
        raise ValueError("Transcript-Cache-Zeitpunkt besitzt keine Zeitzone.")
    return transcript, fetched_at.astimezone(dt.timezone.utc)


def _prune_transcript_cache(now: dt.datetime | None = None) -> None:
    """Remove invalid or 60-day-old entries; access never extends their TTL."""
    TRANSCRIPT_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    current = now or dt.datetime.now(dt.timezone.utc)
    for path in TRANSCRIPT_CACHE_DIR.glob("*.json"):
        if path.name == "daily_budget.json":
            continue
        try:
            video_id = path.stem
            payload = json.loads(path.read_text(encoding="utf-8"))
            _transcript, fetched_at = _transcript_cache_entry_is_valid(payload, video_id)
            age = current - fetched_at
            if age < dt.timedelta(0) or age >= dt.timedelta(days=TRANSCRIPT_CACHE_TTL_DAYS):
                path.unlink(missing_ok=True)
        except Exception as exc:
            print(
                f"WARNUNG: Ungültiger YouTube-Transcript-Cache-Eintrag "
                f"{path.name} wird gelöscht: {exc}"
            )
            path.unlink(missing_ok=True)


def _read_cached_transcript(video_id: str) -> str | None:
    path = _transcript_cache_path(video_id)
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        transcript, fetched_at = _transcript_cache_entry_is_valid(payload, video_id)
        age = dt.datetime.now(dt.timezone.utc) - fetched_at
        if age < dt.timedelta(0) or age >= dt.timedelta(days=TRANSCRIPT_CACHE_TTL_DAYS):
            path.unlink(missing_ok=True)
            return None
        return transcript
    except Exception as exc:
        print(f"WARNUNG: YouTube-Transcript-Cache {path.name} ist ungültig und wird neu geladen: {exc}")
        path.unlink(missing_ok=True)
        return None


def _write_cached_transcript(video_id: str, transcript: str) -> None:
    TRANSCRIPT_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    raw = transcript.encode("utf-8")
    if len(raw) > TRANSCRIPT_CACHE_MAX_BYTES:
        raise ValueError("Transcript überschreitet die Cache-Größenbegrenzung.")
    payload = {
        "schema_version": 1,
        "video_id": video_id,
        "fetched_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "transcript_sha256": hashlib.sha256(raw).hexdigest(),
        "transcript": transcript,
    }
    target = _transcript_cache_path(video_id)
    temp_name = None
    try:
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", dir=TRANSCRIPT_CACHE_DIR,
            prefix=f".{video_id}.", suffix=".tmp", delete=False,
        ) as handle:
            temp_name = handle.name
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, target)
        temp_name = None
    finally:
        if temp_name and os.path.exists(temp_name):
            os.unlink(temp_name)


def _load_transcript_daily_budget(now: dt.datetime | None = None) -> dict[str, Any]:
    current = (now or dt.datetime.now(dt.timezone.utc)).astimezone(dt.timezone.utc)
    today = current.date().isoformat()
    payload: dict[str, Any] = {}
    budget_path = TRANSCRIPT_CACHE_DIR / "daily_budget.json"
    corrupt_existing_budget = False
    try:
        if budget_path.is_file():
            loaded = json.loads(budget_path.read_text(encoding="utf-8"))
            if (
                isinstance(loaded, dict)
                and isinstance(loaded.get("utc_date"), str)
                and isinstance(loaded.get("requests_reserved"), int)
                and loaded.get("requests_reserved", -1) >= 0
            ):
                payload = loaded
            else:
                corrupt_existing_budget = True
    except Exception as exc:
        corrupt_existing_budget = True
        print(f"WARNUNG: Transcript-Tagesbudget konnte nicht gelesen werden: {exc}")
    if payload.get("utc_date") != today:
        payload = {"schema_version": 1, "utc_date": today,
                   "requests_reserved": TRANSCRIPT_DAILY_REQUEST_LIMIT if corrupt_existing_budget else 0,
                   "blocked_until": None, "auth_blocked": False}
    payload.setdefault("requests_reserved", TRANSCRIPT_DAILY_REQUEST_LIMIT if corrupt_existing_budget else 0)
    payload.setdefault("blocked_until", None)
    payload.setdefault("auth_blocked", False)
    return payload


def _save_transcript_daily_budget(payload: dict[str, Any]) -> None:
    TRANSCRIPT_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    target = TRANSCRIPT_CACHE_DIR / "daily_budget.json"
    temp = target.with_suffix(".tmp")
    temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(temp, target)


def _reserve_transcript_provider_request(now: dt.datetime | None = None) -> None:
    current = (now or dt.datetime.now(dt.timezone.utc)).astimezone(dt.timezone.utc)
    budget = _load_transcript_daily_budget(current)
    if budget.get("auth_blocked"):
        raise RuntimeError("Transcript-Provider ist nach HTTP 401 bis zum nächsten UTC-Tag gesperrt.")
    blocked_until = budget.get("blocked_until")
    if blocked_until:
        try:
            retry_at = dt.datetime.fromisoformat(str(blocked_until).replace("Z", "+00:00"))
            if retry_at > current:
                raise RuntimeError(f"Transcript-Provider wartet gemäß Retry-After bis {retry_at.isoformat()}.")
        except ValueError:
            pass
    if int(budget.get("requests_reserved", 0)) >= TRANSCRIPT_DAILY_REQUEST_LIMIT:
        raise RuntimeError(
            f"Tageslimit von {TRANSCRIPT_DAILY_REQUEST_LIMIT} Transcript-Aufrufen (UTC) erreicht."
        )
    # Reserve before network I/O: failed calls also consume the conservative budget.
    budget["requests_reserved"] = int(budget.get("requests_reserved", 0)) + 1
    _save_transcript_daily_budget(budget)


def _record_transcript_provider_block(status_code: int, retry_after: str | None = None) -> None:
    budget = _load_transcript_daily_budget()
    if status_code == 401:
        budget["auth_blocked"] = True
    elif status_code == 429:
        retry_at = None
        if retry_after:
            try:
                retry_at = dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=max(0, int(retry_after)))
            except (TypeError, ValueError):
                try:
                    from email.utils import parsedate_to_datetime
                    retry_at = parsedate_to_datetime(retry_after).astimezone(dt.timezone.utc)
                except Exception:
                    retry_at = None
        if retry_at is None:
            retry_at = dt.datetime.combine(
                dt.datetime.now(dt.timezone.utc).date() + dt.timedelta(days=1),
                dt.time.min, tzinfo=dt.timezone.utc,
            )
        budget["blocked_until"] = retry_at.isoformat()
    _save_transcript_daily_budget(budget)


def _fetch_transcript(video_id: str) -> str:
    """Return the raw transcript from the 60-day cache or the authenticated provider."""
    if video_id in _TRANSCRIPT_FAILURES_THIS_RUN:
        reason = _TRANSCRIPT_FAILURES_THIS_RUN[video_id]
        raise RuntimeError(
            f"Transcript für {video_id} wurde in diesem Lauf bereits erfolglos angefragt; "
            f"kein zweiter Provider-Aufruf: {reason}"
        )

    if video_id in _TRANSCRIPT_RESULTS_THIS_RUN:
        return _TRANSCRIPT_RESULTS_THIS_RUN[video_id]

    cached = _read_cached_transcript(video_id)
    if cached is not None:
        _TRANSCRIPT_RESULTS_THIS_RUN[video_id] = cached
        return cached

    api_key = os.environ.get("YOUTUBE_TRANSCRIPT_API_KEY", "").strip()
    if not api_key:
        reason = "YOUTUBE_TRANSCRIPT_API_KEY ist nicht gesetzt."
        _TRANSCRIPT_FAILURES_THIS_RUN[video_id] = reason
        raise RuntimeError(reason)

    url = TRANSCRIPT_URL_TEMPLATE.format(video_id=video_id)
    try:
        _reserve_transcript_provider_request()
        # The provider credential is deliberately scoped to this request only;
        # it is never attached to YouTube Data API or channel/feed requests.
        response = requests.get(
            url,
            timeout=REQUEST_TIMEOUT,
            headers={
                "Authorization": f"Bearer {api_key}",
                "User-Agent": "Mozilla/5.0 (compatible; Neuber-BTC-Research/1.0)",
            },
        )
        status_code = getattr(response, "status_code", None)
        if status_code in (401, 429):
            _record_transcript_provider_block(status_code, response.headers.get("Retry-After"))
            if status_code == 401:
                raise RuntimeError("Transcript-Provider verweigert den API-Key (HTTP 401); keine Wiederholung bis zum nächsten UTC-Tag.")
            raise RuntimeError("Transcript-Tageslimit erreicht (HTTP 429); Retry-After wurde gespeichert.")
        response.raise_for_status()
        text = response.text.strip()
        if not text:
            raise RuntimeError("Transcript ist leer.")
        if "Transcript:" not in text:
            raise RuntimeError("Antwort sieht nicht wie das erwartete Transcript aus.")
        _TRANSCRIPT_RESULTS_THIS_RUN[video_id] = text
        try:
            _write_cached_transcript(video_id, text)
        except Exception as cache_exc:
            # A local disk/cache problem must not discard a valid provider
            # response or cause a second request for another market.
            print(
                f"WARNUNG: Transcript für {video_id} konnte nicht dauerhaft "
                f"gecacht werden: {cache_exc}"
            )
        return text
    except Exception as exc:
        # A failed video is not persisted across runs, but it is attempted only
        # once per run even when BTC, Gold and Silver all inspect the same ID.
        _TRANSCRIPT_FAILURES_THIS_RUN[video_id] = f"{type(exc).__name__}: {exc}"
        raise


def _clean_transcript(text: str) -> str:
    # Remove HTML entities, excessive blank lines and repeated consecutive
    # transcript lines caused by automatic-caption extraction.
    text = html.unescape(text).replace("\r\n", "\n").replace("\r", "\n")
    lines = []
    previous = None
    repeat_count = 0
    for raw in text.splitlines():
        line = re.sub(r"\s+", " ", raw).strip()
        if not line:
            continue
        # Transcript timestamps can differ even when the caption text is
        # repeated several times by the extractor. Compare the spoken text
        # without the leading [mm:ss] marker.
        compare_line = re.sub(r"^\[[0-9:.]+\]\s*", "", line).strip()
        if compare_line == previous:
            repeat_count += 1
            if repeat_count >= 1:
                continue
        else:
            repeat_count = 0
        lines.append(line)
        previous = compare_line

    cleaned = "\n".join(lines)
    # Keep the beginning and keyword-relevant context if the transcript is long.
    if len(cleaned) <= MAX_TRANSCRIPT_CHARS:
        return cleaned

    lower = cleaned.lower()
    positions = []
    for term in HIGH_RELEVANCE_TERMS + GENERAL_RELEVANCE_TERMS:
        start = 0
        while True:
            pos = lower.find(term, start)
            if pos < 0:
                break
            positions.append(pos)
            start = pos + len(term)
    positions = sorted(set(positions))

    chunks = []
    if positions:
        for pos in positions[:20]:
            a = max(0, pos - 700)
            b = min(len(cleaned), pos + 1400)
            chunks.append(cleaned[a:b])
    else:
        chunks.append(cleaned[:6000])

    selected = []
    seen = set()
    for chunk in chunks:
        key = chunk[:250]
        if key not in seen:
            selected.append(chunk)
            seen.add(key)
    compact = "\n...\n".join(selected)
    return compact[:MAX_TRANSCRIPT_CHARS]


def _relevance_score(title: str, transcript: str) -> tuple[int, list[str]]:
    haystack = f"{title}\n{transcript}".lower()
    score = 0
    hits: list[str] = []

    for term in HIGH_RELEVANCE_TERMS:
        if term in haystack:
            score += 3
            hits.append(term)

    for term in GENERAL_RELEVANCE_TERMS:
        if term in haystack:
            score += 1
            hits.append(term)

    # A video must clearly concern Bitcoin/BTC, then pass the relevance threshold.
    btc_context = any(term in haystack for term in ("bitcoin", "btc", "btc/usd"))
    if not btc_context:
        return 0, []

    return score, list(dict.fromkeys(hits))


def _write_briefing(items: list[dict[str, Any]]) -> None:
    lines = [
        "BITCOIN TRADING DE – EXTERNE BTC-INFORMATIONSQUELLE",
        "",
        "Quelle: Bitcoin Trading DE",
        f"Kanal: {CHANNEL_URL}",
        "",
        "WICHTIGE REGEL:",
        "Diese Quelle ist ausschließlich qualitative Information.",
        "Sie verändert niemals BTC-Kursdaten, die 50W-SMA-Berechnung, CRV, Setup-Scores, Filter oder Handelsentscheidungen.",
        "Gemini soll die externe Einschätzung nur mit dem objektiven BTC/USD-50W-SMA-Status abgleichen.",
        "",
    ]

    if not items:
        lines.append("Keine neuen relevanten Videos seit dem letzten Lauf.")
    else:
        for item in items:
            lines.extend([
                "------------------------------------------------------------",
                f"Titel: {item['title']}",
                f"Veröffentlicht: {item['published']}",
                f"Video: {item['url']}",
                f"Relevanztreffer: {', '.join(item['hits'])}",
                "",
                "Transcript / relevante Transcript-Passagen:",
                item["transcript"],
                "",
            ])

    BRIEFING_FILE.write_text("\n".join(lines), encoding="utf-8")
    print(f"Bitcoin-Trading-DE-Briefing: {BRIEFING_FILE}")


def prepare_bitcoin_youtube_context() -> list[str]:
    """Fetch new relevant videos and prepare a Gemini input file.

    The returned IDs remain pending until mark_bitcoin_youtube_processed()
    is called after a successful Gemini output.
    """
    _prune_transcript_cache()
    state = _load_state()
    channel_id = _resolve_channel_id()
    entries = _fetch_feed(channel_id)
    if not entries:
        _write_briefing([])
        return []

    processed = set(state.get("processed_video_ids", []))
    pending = set(state.get("pending_video_ids", []))

    if not state.get("initialized"):
        # Historical queue supplies all uploads since the contractual cutoff.
        # Process oldest-first; do not silently skip older entries on bootstrap.
        candidates = entries
        state["initialized"] = True
    else:
        # Pending videos must be presented again until the successful report
        # gate confirms them. Their transcript is served from the shared cache.
        candidates = [entry for entry in entries if entry["video_id"] not in processed]

    relevant: list[dict[str, Any]] = []
    pending_ids = list(pending)

    for entry in candidates:
        if len(relevant) >= MAX_NEW_RELEVANT_VIDEOS:
            break
        try:
            transcript = _fetch_transcript(entry["video_id"])
            cleaned = _clean_transcript(transcript)
            score, hits = _relevance_score(entry["title"], cleaned)
        except Exception as exc:
            print(f"WARNUNG: Transcript für {entry['video_id']} konnte nicht verarbeitet werden: {exc}")
            continue  # Retry on the next regular run.

        if score >= 4:
            relevant.append({
                **entry,
                "transcript": cleaned,
                "score": score,
                "hits": hits,
            })
            if entry["video_id"] not in pending_ids:
                pending_ids.append(entry["video_id"])
        else:
            processed.add(entry["video_id"])

    pending_ids = [video_id for video_id in pending_ids if video_id not in processed]
    state["processed_video_ids"] = sorted(processed)[-200:]
    state["pending_video_ids"] = sorted(set(pending_ids))
    _save_state(state)
    _write_briefing(relevant)
    print(
        f"Bitcoin Trading DE: {len(relevant)} neue relevante Videos, "
        f"{len(state['processed_video_ids'])} bereits verarbeitet."
    )
    return [item["video_id"] for item in relevant]


def mark_bitcoin_youtube_processed(video_ids: list[str] | None) -> None:
    """Mark pending videos as processed only after Gemini output succeeded."""
    if not video_ids:
        return
    state = _load_state()
    pending = set(state.get("pending_video_ids", []))
    processed = set(state.get("processed_video_ids", []))
    for video_id in video_ids:
        pending.discard(video_id)
        processed.add(video_id)
    state["pending_video_ids"] = sorted(pending)
    state["processed_video_ids"] = sorted(processed)[-200:]
    _save_state(state)


if __name__ == "__main__":
    ids = prepare_bitcoin_youtube_context()
    print(f"Pending Video-IDs: {ids}")
