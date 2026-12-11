"""Additional qualitative YouTube market sources for Gold and Silver.

This module shares the channel upload queue and transcript cache across Bitcoin,
Gold and Silver. It adds historical discovery since 2026-12-01 without touching
any trading calculations.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
from pathlib import Path
from typing import Any

import requests
import bitcoin_youtube as btc

BASE_DIR = Path(__file__).resolve().parent
STATE_DIR = BASE_DIR / ".youtube_market_sources_state"
STATE_FILE = STATE_DIR / "state.json"
INCLUDED_FILE = STATE_DIR / "included_for_gemini.json"
MAX_NEW_RELEVANT_VIDEOS = 3
MAX_TRANSCRIPT_CHARS = 18000
HISTORICAL_CUTOFF = dt.datetime(2026, 12, 1, tzinfo=dt.timezone.utc)
MAX_UPLOAD_PAGES = 100

GENERAL_RELEVANCE_TERMS = (
    "chartanalyse", "technical analysis", "technische analyse", "rsi", "macd",
    "moving average", "gleitender durchschnitt", "liquidität", "liquiditaet",
    "trend", "breakout", "breakdown", "support", "widerstand", "boden", "top",
)

MARKETS: dict[str, dict[str, Any]] = {
    "gold": {
        "display": "Gold Trading DE",
        "briefing": BASE_DIR / "Gold_Trading_DE_Briefing.txt",
        "context_terms": ("gold", "goldpreis", "gold price", "xau", "xau/usd", "xauusd"),
        "high_terms": (
            "gold", "goldpreis", "gold price", "xau", "xau/usd", "xauusd",
            "allzeithoch", "hoch", "konsolidierung", "korrektur", "support",
            "widerstand", "ausbruch", "trendwechsel", "bullrun", "bärenmarkt",
            "baerenmarkt", "ziel", "prognose",
        ),
        "rule": "Sie darf Gold-Kursdaten, technische Berechnungen, CRV, Setup-Scores, Filter oder Handelsentscheidungen nicht ersetzen.",
    },
    "silver": {
        "display": "Silber Trading DE",
        "briefing": BASE_DIR / "Silber_Trading_DE_Briefing.txt",
        "context_terms": ("silver", "silber", "silberpreis", "silver price", "xag", "xag/usd", "xagusd"),
        "high_terms": (
            "silver", "silber", "silberpreis", "silver price", "xag", "xag/usd", "xagusd",
            "allzeithoch", "hoch", "konsolidierung", "korrektur", "support",
            "widerstand", "ausbruch", "trendwechsel", "bullrun", "bärenmarkt",
            "baerenmarkt", "ziel", "prognose",
        ),
        "rule": "Sie darf Silber-Kursdaten, technische Berechnungen, CRV, Setup-Scores, Filter oder Handelsentscheidungen nicht ersetzen.",
    },
}



def _fetch_channel_entries() -> list[dict[str, Any]]:
    """Fetch every upload from the historical cutoff onward, newest page first."""
    api_key = os.environ.get("YOUTUBE_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("YOUTUBE_API_KEY ist nicht gesetzt. Bitte als GitHub Secret bereitstellen.")

    handle_match = re.search(r"/@([^/?#]+)", btc.CHANNEL_URL)
    if not handle_match:
        raise RuntimeError(f"YouTube-Handle konnte nicht aus CHANNEL_URL ermittelt werden: {btc.CHANNEL_URL}")
    handle = handle_match.group(1)
    base_url = "https://www.googleapis.com/youtube/v3"
    try:
        response = requests.get(
            f"{base_url}/channels",
            params={"part": "contentDetails", "forHandle": f"@{handle}", "key": api_key},
            timeout=20,
        )
        response.raise_for_status()
        channel_data = response.json()
    except requests.RequestException as exc:
        raise RuntimeError(f"YouTube Data API channels.list fehlgeschlagen: {exc}") from exc
    except ValueError as exc:
        raise RuntimeError("YouTube Data API lieferte keine gültige JSON-Antwort für channels.list.") from exc

    channels = channel_data.get("items") or []
    if not channels:
        raise RuntimeError(f"YouTube Data API hat keinen Kanal für @{handle} zurückgegeben.")
    channel = channels[0]
    channel_id = channel.get("id")
    uploads_playlist_id = (channel.get("contentDetails", {}).get("relatedPlaylists", {}).get("uploads"))
    if not channel_id or not uploads_playlist_id:
        raise RuntimeError("YouTube Data API lieferte keine gültige Channel-ID bzw. Uploads-Playlist-ID.")

    entries: list[dict[str, Any]] = []
    seen: set[str] = set()
    page_token = None
    pages = 0
    reached_cutoff = False
    while pages < MAX_UPLOAD_PAGES:
        params = {
            "part": "snippet,contentDetails", "playlistId": uploads_playlist_id,
            "maxResults": 50, "key": api_key,
        }
        if page_token:
            params["pageToken"] = page_token
        try:
            response = requests.get(f"{base_url}/playlistItems", params=params, timeout=20)
            response.raise_for_status()
            page_data = response.json()
        except requests.RequestException as exc:
            raise RuntimeError(f"YouTube Data API playlistItems.list fehlgeschlagen (Seite {pages + 1}): {exc}") from exc
        except ValueError as exc:
            raise RuntimeError(f"YouTube Data API lieferte ungültiges JSON (Seite {pages + 1}).") from exc

        pages += 1
        for item in page_data.get("items", []):
            snippet = item.get("snippet") or {}
            content = item.get("contentDetails") or {}
            resource = snippet.get("resourceId") or {}
            video_id = content.get("videoId") or resource.get("videoId")
            title = snippet.get("title")
            published = str(content.get("videoPublishedAt") or snippet.get("publishedAt") or "")
            if not video_id or not title or video_id in seen:
                continue
            try:
                published_at = dt.datetime.fromisoformat(published.replace("Z", "+00:00"))
                if published_at.tzinfo is None:
                    published_at = published_at.replace(tzinfo=dt.timezone.utc)
                published_at = published_at.astimezone(dt.timezone.utc)
            except ValueError:
                # An undated upload cannot safely be assigned to the historical window.
                print(f"WARNUNG: Upload {video_id} ohne gültigen Veröffentlichungszeitpunkt übersprungen.")
                continue
            if published_at < HISTORICAL_CUTOFF:
                reached_cutoff = True
                continue
            entries.append({
                "video_id": video_id, "title": btc.html.unescape(str(title)),
                "published": published, "url": f"https://www.youtube.com/watch?v={video_id}",
                "channel_id": channel_id,
            })
            seen.add(video_id)

        if reached_cutoff:
            break
        page_token = page_data.get("nextPageToken")
        if not page_token:
            break
    else:
        raise RuntimeError(f"Uploads-Paginierung erreichte Sicherheitslimit von {MAX_UPLOAD_PAGES} Seiten vor dem Stichtag.")

    entries.sort(key=lambda item: (item.get("published", ""), item["video_id"]))
    print(
        f"YouTube Data API: Kanal @{handle}, Channel-ID {channel_id}, "
        f"{len(entries)} Uploads seit {HISTORICAL_CUTOFF.date().isoformat()} gefunden "
        f"({pages} Playlist-Seiten geprüft)."
    )
    return entries


def _load_state() -> dict[str, Any]:
    try:
        if STATE_FILE.exists():
            value = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            if isinstance(value, dict):
                value.setdefault("initialized", False)
                value.setdefault("processed_video_ids", [])
                value.setdefault("pending_by_market", {k: [] for k in MARKETS})
                value.setdefault("video_queue", [])
                value.setdefault("historical_backfill_seeded", False)
                # Migrate the former global completion list conservatively:
                # entries already marked processed by the old implementation
                # must not be backfilled into either market after deployment.
                if "processed_by_market" not in value:
                    legacy_processed = list(value.get("processed_video_ids", []))
                    value["processed_by_market"] = {
                        market: list(legacy_processed) for market in MARKETS
                    }
                else:
                    value["processed_by_market"] = {
                        market: list(value["processed_by_market"].get(market, []))
                        for market in MARKETS
                    }
                return value
    except Exception as exc:
        print(f"WARNUNG: YouTube-Marktquellen-State konnte nicht gelesen werden: {exc}")
    return {
        "initialized": False,
        "processed_video_ids": [],
        "processed_by_market": {k: [] for k in MARKETS},
        "pending_by_market": {k: [] for k in MARKETS},
        "video_queue": [],
        "historical_backfill_seeded": False,
    }


def _save_state(state: dict[str, Any]) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(STATE_FILE)


def _clean_transcript(text: str) -> str:
    text = btc.html.unescape(text).replace("\r\n", "\n").replace("\r", "\n")
    lines: list[str] = []
    previous = None
    for raw in text.splitlines():
        line = re.sub(r"\s+", " ", raw).strip()
        if not line:
            continue
        spoken = re.sub(r"^\[[0-9:.]+\]\s*", "", line).strip()
        if spoken == previous:
            continue
        lines.append(line)
        previous = spoken
    cleaned = "\n".join(lines)
    if len(cleaned) <= MAX_TRANSCRIPT_CHARS:
        return cleaned

    lower = cleaned.lower()
    positions: list[int] = []
    for config in MARKETS.values():
        for term in config["high_terms"] + GENERAL_RELEVANCE_TERMS:
            start = 0
            while True:
                pos = lower.find(term, start)
                if pos < 0:
                    break
                positions.append(pos)
                start = pos + len(term)
    chunks = [cleaned[max(0, pos - 700): min(len(cleaned), pos + 1400)]
              for pos in sorted(set(positions))[:25]]
    if not chunks:
        return cleaned[:6000]
    selected: list[str] = []
    seen: set[str] = set()
    for chunk in chunks:
        key = chunk[:250]
        if key not in seen:
            selected.append(chunk)
            seen.add(key)
    return "\n...\n".join(selected)[:MAX_TRANSCRIPT_CHARS]


def _score_market(title: str, transcript: str, config: dict[str, Any]) -> tuple[int, list[str]]:
    haystack = f"{title}\n{transcript}".lower()
    context_hits = [term for term in config["context_terms"] if term in haystack]
    if not context_hits:
        return 0, []
    score = 0
    hits: list[str] = []
    for term in config["high_terms"]:
        if term in haystack:
            score += 3
            hits.append(term)
    for term in GENERAL_RELEVANCE_TERMS:
        if term in haystack:
            score += 1
            hits.append(term)
    return score, list(dict.fromkeys(hits))


def _write_briefings(items_by_market: dict[str, list[dict[str, Any]]]) -> None:
    for market, config in MARKETS.items():
        items = items_by_market.get(market, [])
        lines = [
            f"{config['display'].upper()} – EXTERNE YOUTUBE-INFORMATIONSQUELLE",
            "",
            f"Quelle: {btc.CHANNEL_NAME}",
            f"Kanal: {btc.CHANNEL_URL}",
            f"Erstellt: {dt.datetime.now().astimezone().strftime('%d.%m.%Y %H:%M %Z')}",
            "",
            "WICHTIGE REGEL:",
            "Diese Quelle ist ausschließlich qualitative Information.",
            config["rule"],
            "",
        ]
        if not items:
            lines.append("Keine neuen relevanten Videos verarbeitet")
        else:
            for item in items:
                lines += [
                    "------------------------------------------------------------",
                    f"Titel: {item['title']}",
                    f"Veröffentlicht: {item['published']}",
                    f"Video: {item['url']}",
                    f"Relevanztreffer: {', '.join(item['hits'])}",
                    "",
                    "Transcript / relevante Transcript-Passagen:",
                    item["transcript"],
                    "",
                ]
        config["briefing"].write_text("\n".join(lines), encoding="utf-8")


def _merge_queue(existing: list[dict[str, Any]], discovered: list[dict[str, Any]]) -> list[dict[str, Any]]:
    by_id: dict[str, dict[str, Any]] = {}
    for entry in existing + discovered:
        video_id = str(entry.get("video_id", ""))
        if not video_id:
            continue
        try:
            published = dt.datetime.fromisoformat(str(entry.get("published", "")).replace("Z", "+00:00"))
            if published.tzinfo is None:
                published = published.replace(tzinfo=dt.timezone.utc)
            if published.astimezone(dt.timezone.utc) < HISTORICAL_CUTOFF:
                continue
        except ValueError:
            continue
        by_id[video_id] = entry
    return sorted(by_id.values(), key=lambda item: (item.get("published", ""), item["video_id"]))


def _seed_historical_backfill(state: dict[str, Any], entries: list[dict[str, Any]]) -> None:
    """Undo legacy bootstrap skips once so all post-cutoff uploads enter the queue."""
    if state.get("historical_backfill_seeded"):
        return
    queued_ids = {entry["video_id"] for entry in entries}
    btc_state = btc._load_state()
    btc_state["processed_video_ids"] = [
        video_id for video_id in btc_state.get("processed_video_ids", []) if video_id not in queued_ids
    ]
    btc_state["pending_video_ids"] = list(dict.fromkeys(
        btc_state.get("pending_video_ids", []) + sorted(queued_ids)
    ))
    btc._save_state(btc_state)
    for market_name in MARKETS:
        state.setdefault("processed_by_market", {}).setdefault(market_name, [])
        state["processed_by_market"][market_name] = [
            video_id for video_id in state["processed_by_market"][market_name] if video_id not in queued_ids
        ]
    state["processed_video_ids"] = [
        video_id for video_id in state.get("processed_video_ids", []) if video_id not in queued_ids
    ]
    state["historical_backfill_seeded"] = True


def _prune_completed_queue(state: dict[str, Any]) -> None:
    btc_processed = set(btc._load_state().get("processed_video_ids", []))
    processed_by_market = {
        market: set(state.get("processed_by_market", {}).get(market, [])) for market in MARKETS
    }
    state["video_queue"] = [
        entry for entry in state.get("video_queue", [])
        if entry.get("video_id") not in btc_processed
        or any(entry.get("video_id") not in processed_by_market[market] for market in MARKETS)
    ]


def prepare_youtube_market_context() -> dict[str, list[str]]:
    """Discover and persist the historical queue, then classify shared transcripts."""
    # Never allow a previous run's included-ID manifest to be confirmed after a failed prep.
    INCLUDED_FILE.unlink(missing_ok=True)
    state = _load_state()
    try:
        discovered = _fetch_channel_entries()
    except Exception as exc:
        if not state.get("video_queue"):
            raise
        print(f"WARNUNG: Upload-Ermittlung fehlgeschlagen; vorhandene Queue wird weiterverarbeitet: {exc}")
        discovered = []
    queue = _merge_queue(state.get("video_queue", []), discovered)
    _seed_historical_backfill(state, queue)
    state["video_queue"] = queue
    _save_state(state)  # Discovery is durable before transcript calls begin.

    entries = queue
    original_fetch_feed = btc._fetch_feed
    original_resolve_channel_id = btc._resolve_channel_id
    try:
        btc._fetch_feed = lambda _channel_id: entries
        btc._resolve_channel_id = lambda: (
            entries[0].get("channel_id") if entries and entries[0].get("channel_id") else original_resolve_channel_id()
        )
        btc_ids = btc.prepare_bitcoin_youtube_context()
    finally:
        btc._fetch_feed = original_fetch_feed
        btc._resolve_channel_id = original_resolve_channel_id

    processed_by_market = {
        market: set(state.get("processed_by_market", {}).get(market, [])) for market in MARKETS
    }
    pending_by_market = {k: set(v) for k, v in state.get("pending_by_market", {}).items()}
    pending_by_market = {k: pending_by_market.get(k, set()) for k in MARKETS}

    items_by_market: dict[str, list[dict[str, Any]]] = {k: [] for k in MARKETS}
    for entry in entries:
        if all(len(items_by_market[k]) >= MAX_NEW_RELEVANT_VIDEOS for k in MARKETS):
            break
        video_id = entry["video_id"]
        if all(video_id in processed_by_market[k] for k in MARKETS):
            continue
        try:
            transcript = _clean_transcript(btc._fetch_transcript(video_id))
        except Exception as exc:
            print(f"WARNUNG: Transcript für {video_id} konnte für Gold/Silber nicht verarbeitet werden: {exc}")
            continue

        for market_name, config in MARKETS.items():
            if video_id in processed_by_market[market_name]:
                continue
            score, hits = _score_market(entry["title"], transcript, config)
            if score >= 4:
                pending_by_market[market_name].add(video_id)
                if len(items_by_market[market_name]) < MAX_NEW_RELEVANT_VIDEOS:
                    items_by_market[market_name].append({
                        **entry, "transcript": transcript, "score": score, "hits": hits
                    })
            else:
                pending_by_market[market_name].discard(video_id)
                processed_by_market[market_name].add(video_id)

    processed = set.intersection(*(processed_by_market[k] for k in MARKETS))
    state["processed_video_ids"] = sorted(processed)[-200:]
    state["processed_by_market"] = {k: sorted(v)[-200:] for k, v in processed_by_market.items()}
    state["pending_by_market"] = {k: sorted(v) for k, v in pending_by_market.items()}
    _prune_completed_queue(state)
    print(
        "YouTube-Marktquellen: "
        f"Queue={len(state['video_queue'])}, entdeckt/geprüft={len(entries)}, "
        + ", ".join(f"{k}={len(items_by_market[k])}" for k in MARKETS)
    )
    _save_state(state)
    _write_briefings(items_by_market)

    included = {k: [x["video_id"] for x in items_by_market[k]] for k in MARKETS}
    included["bitcoin"] = btc_ids
    INCLUDED_FILE.write_text(json.dumps(included, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"bitcoin": btc_ids, **{k: [x["video_id"] for x in items_by_market[k]] for k in MARKETS}}


def mark_youtube_market_context_processed() -> None:
    """Commit Bitcoin plus Gold/Silver pending IDs only after Gemini succeeds."""
    btc_ids: list[str] = []
    included = {}
    if INCLUDED_FILE.exists():
        try:
            included = json.loads(INCLUDED_FILE.read_text(encoding="utf-8"))
        except Exception:
            included = {}
    btc_ids = included.get("bitcoin", []) or []
    # The Bitcoin file remains authoritative for its own state semantics.
    if btc_ids:
        btc.mark_bitcoin_youtube_processed(btc_ids)

    state = _load_state()
    processed_by_market = {
        market: set(state.get("processed_by_market", {}).get(market, []))
        for market in MARKETS
    }
    pending_by_market = {k: set(v) for k, v in state.get("pending_by_market", {}).items()}
    for market_name in MARKETS:
        for video_id in included.get(market_name, []) or []:
            pending_by_market.setdefault(market_name, set()).discard(video_id)
            processed_by_market[market_name].add(video_id)
    processed = set.intersection(*(processed_by_market[k] for k in MARKETS))
    state["processed_by_market"] = {
        k: sorted(v)[-200:] for k, v in processed_by_market.items()
    }
    state["pending_by_market"] = {k: sorted(v) for k, v in pending_by_market.items()}
    state["processed_video_ids"] = sorted(processed)[-200:]
    _prune_completed_queue(state)
    _save_state(state)


if __name__ == "__main__":
    result = prepare_youtube_market_context()
    print(f"YouTube-Marktquellen vorbereitet: {result}")
