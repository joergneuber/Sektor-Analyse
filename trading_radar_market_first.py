"""Deterministic market-data and event normalization helpers for Trading Radar.

These helpers do not infer financial facts. They normalize source rows into one
canonical record and aggregate explicit source statuses without conflating them.
"""
from __future__ import annotations
from collections.abc import Iterable, Mapping
from datetime import datetime, date, timezone, timedelta
from dataclasses import dataclass, replace
import hashlib
import html
from pathlib import Path
import json
import math
from typing import Any
import re
import unicodedata
from urllib.parse import urlsplit, urlunsplit

MISSING_TOKENS = {"", "-", "—", "n/a", "na", "nicht verfügbar", "nicht verfuegbar",
                  "unbekannt", "fehlt", "unklar", "none", "null"}
OHLCV_STATUSES = {"VALID", "MISSING", "STALE", "INVALID"}

# One symbol contract is shared by the pre-Gemini freeze and final snapshot
# rendering. Commodity futures remain Yahoo instruments; ETFs keep their
# existing provider/adjustment rules in trading_radar_shared_market.py.
TRADING_RADAR_MARKET_SNAPSHOT_SYMBOLS = (
    "^GSPC", "^IXIC", "^RUT", "^VIX", "DX-Y.NYB", "^TNX", "TLT",
    "XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY",
    "SPY", "VGK", "EEM", "EWJ", "GLD", "SLV", "USO", "UUP", "BTC-USD",
    "GC=F", "SI=F", "PL=F", "PA=F",
)


@dataclass(frozen=True, eq=False)
class _EventVerificationEvidence:
    """Opaque in-process evidence created only by a completed live verifier."""
    kind: str
    event_id: str
    event_name: str
    event_date: str
    event_time: str | None
    timezone: str | None
    requested_url: str
    final_url: str
    http_status: int
    retrieved_at: str
    content_match: bool
    adapter: str
    response_sha256: str
    verified: bool
    detail: str
    press_conference_verified: bool = False
    reporting_period: str | None = None
    previous: str | None = None
    consensus: str | None = None
    actual: str | None = None
    # The annual FOMC schedule can list a tentative meeting date before the
    # month-specific calendar publishes the exact decision/press-conference time.
    date_listed: bool = False
    time_verified: bool = False

    def __iter__(self):
        # Backward-compatible diagnostic unpacking; production validation uses
        # the opaque evidence object itself, never this textual projection.
        yield self.verified
        yield self.detail


# Identity registration prevents report text or caller-constructed dictionaries
# from being mistaken for a result returned by this module's live verifier.
_VERIFIED_EVIDENCE: dict[int, _EventVerificationEvidence] = {}


def _register_verified_evidence(evidence: _EventVerificationEvidence):
    if (
        (evidence.verified or evidence.date_listed)
        and evidence.content_match
        and evidence.http_status == 200
    ):
        _VERIFIED_EVIDENCE[id(evidence)] = evidence
    return evidence


def _normalized_event_identity(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(value or "").casefold()).strip()


def _fomc_source_identity(value: Any) -> tuple:
    """Return a conservative source identity for FOMC provenance comparison.

    Display labels may differ by language ("offizieller Kalender" versus
    "official calendar") while pointing to the exact same official resource.
    Compare the canonical HTTPS URL in that case; without a URL, retain a
    normalized text identity so unrelated descriptions are never conflated.
    """
    source = str(value or "").strip()
    urls = re.findall(r"https://[^\s)<>]+", source, flags=re.I)
    if not urls:
        return ("text", _normalized_event_identity(source))

    identities = []
    for raw_url in urls:
        candidate = raw_url.rstrip(".,;:!?)]}>")
        try:
            parsed = urlsplit(candidate)
        except ValueError:
            identities.append(("invalid-url", candidate.casefold()))
            continue
        host = (parsed.hostname or "").casefold().rstrip(".")
        path = re.sub(r"/+", "/", parsed.path or "/").rstrip("/").casefold()
        query = re.sub(r"\s+", "", parsed.query).casefold()
        identities.append((parsed.scheme.casefold(), host, path, query))
    return ("url", tuple(sorted(set(identities))))


def _is_forexfactory_source(value: Any) -> bool:
    source = str(value or "")
    if re.search(r"(?i)\bForexFactory\b", source):
        return True
    match = re.search(r"https://[^\s)<>]+", source, flags=re.I)
    if not match:
        return False
    try:
        host = (urlsplit(match.group(0).rstrip(".,;]")).hostname or "").lower().rstrip(".")
    except ValueError:
        return False
    return host == "forexfactory.com" or host.endswith(".forexfactory.com")


def _event_identity_matches(report_name: Any, source_name: Any) -> bool:
    report_identity = _normalized_event_identity(report_name)
    source_identity = _normalized_event_identity(source_name)
    if report_identity == source_identity and report_identity:
        return True
    # Some generated event metrics append a parenthetical canonical alias,
    # e.g. "Unemployment Claims (Initial Jobless Claims)". Match only when the
    # complete primary title before that explanatory suffix is exact.
    primary_title = str(report_name or "").split(" (", 1)[0]
    if primary_title != str(report_name or ""):
        primary_identity = _normalized_event_identity(primary_title)
        if primary_identity and primary_identity == source_identity:
            return True
    # ForexFactory's USD calendar titles omit the report's explicit country
    # prefix (e.g. "US Prelim GDP q/q" vs "Prelim GDP q/q"). The verifier has
    # already restricted the candidate row to USD before this comparison.
    countryless_title = re.sub(r"(?i)^\s*(?:US|USA|United States)\s+", "", primary_title).strip()
    countryless_identity = _normalized_event_identity(countryless_title)
    if countryless_identity and countryless_identity == source_identity:
        return True
    # The macro snapshot prefixes some event titles with its deterministic
    # canonical category (for example "ADP: ADP Weekly Employment Change").
    if ":" in str(report_name or ""):
        prefix, suffix = str(report_name).split(":", 1)
        if _normalized_event_identity(prefix) in {
            "adp", "nfp", "cpi", "core cpi", "ppi", "pce", "gdp",
            "jolts", "ism", "jobless claims", "fomc",
        } and _normalized_event_identity(suffix) == source_identity:
            return True
    return False


def _is_trusted_fomc_date_listing_evidence(
    evidence: Any, *, event_name: Any, event_date: Any
) -> bool:
    """Accept registered Fed annual-calendar evidence for a tentative meeting date only.

    This proves that the official annual schedule lists the meeting's second day.
    It does not prove a specific decision or press-conference clock.
    """
    if not isinstance(evidence, _EventVerificationEvidence):
        return False
    if _VERIFIED_EVIDENCE.get(id(evidence)) is not evidence:
        return False
    if (
        evidence.kind != "FOMC"
        or evidence.verified
        or not evidence.date_listed
        or evidence.time_verified
        or evidence.http_status != 200
        or evidence.adapter != "federal_reserve_annual_calendar_date_verifier"
        or not evidence.requested_url
        or not evidence.final_url
        or not evidence.retrieved_at
        or not evidence.response_sha256
    ):
        return False
    try:
        expected_date = date.fromisoformat(str(event_date or "")[:10]).isoformat()
        evidence_date = date.fromisoformat(evidence.event_date[:10]).isoformat()
        final = urlsplit(evidence.final_url)
    except (TypeError, ValueError):
        return False
    return bool(
        expected_date == evidence_date
        and _fomc_event_kind_from_record(event_name) == "DECISION"
        and final.scheme.lower() == "https"
        and (final.hostname or "").lower() == "www.federalreserve.gov"
        and final.path.lower() == "/monetarypolicy/fomccalendars.htm"
    )


def _is_ecb_council_event(value: Any) -> bool:
    text = _normalized_event_identity(value)
    has_ecb_identity = "ecb" in text or "ezb" in text
    has_council_identity = "governing council" in text or "rat" in text
    has_non_monetary_meeting = (
        "non monetary policy meeting" in text
        or "nicht geldpolitische sitzung" in text
        or "nicht geldpolitisch" in text
    )
    return bool(has_ecb_identity and has_council_identity and has_non_monetary_meeting)

def _is_fomc_press_conference_event(value: Any) -> bool:
    text = _normalized_event_identity(value)
    return bool("fomc" in text and ("press conference" in text or "pressekonferenz" in text))


def _is_fomc_minutes_event(value: Any) -> bool:
    text = _normalized_event_identity(value)
    return bool("fomc" in text and re.search(r"\b(?:minutes|protokoll|sitzungsprotokoll)\b", text))


def _is_fomc_decision_event(value: Any) -> bool:
    text = _normalized_event_identity(value)
    if "fomc" not in text or _is_fomc_minutes_event(value) or _is_fomc_press_conference_event(value):
        return False
    return bool(re.search(r"\b(?:leitzinsentscheid(?:ung)?|zinsentscheid(?:ung)?|entscheidung|decision|rate decision|statement|fed funds rate)\b", text))


def _fomc_event_kind(value: Any) -> str | None:
    text = _normalized_event_identity(value)
    is_minutes = _is_fomc_minutes_event(value)
    is_press = _is_fomc_press_conference_event(value)
    is_decision_label = bool(
        "fomc" in text
        and re.search(r"\b(?:leitzinsentscheid(?:ung)?|zinsentscheid(?:ung)?|entscheidung|decision|rate decision|statement|fed funds rate)\b", text)
    )
    if is_minutes:
        # Minutes are a distinct publication. A generic reference to the
        # decision inside its description must never turn minutes into a
        # decision event.
        return None if is_press else "MINUTES"
    if is_press and is_decision_label:
        # This is the canonical descriptive label used for the press
        # conference; it does not describe a second event.
        descriptive_decision = bool(re.search(
            r"\b(?:erlaeuterung|explanation)\s+(?:des|of)\s+"
            r"(?:fomc[- ]?)?zinsentscheids?\b",
            text,
        ))
        if not descriptive_decision:
            return None
        return "PRESS_CONFERENCE"
    if is_press:
        return "PRESS_CONFERENCE"
    if is_decision_label:
        return "DECISION"
    return None


def _fomc_event_kind_from_record(value: Any) -> str | None:
    """Resolve FOMC identity from explicit event fields, never incidental prose."""
    text = str(value or "")
    id_matches = re.findall(
        r"(?im)^[ \t]*(?:[-*•][ \t]*)?(?:\*\*)?Event-ID(?:\*\*)?[ \t]*[:=][ \t]*(.*?)[ \t]*$",
        text,
    )
    if any(not item.strip() for item in id_matches):
        return None
    id_kinds = {
        "FOMC_DECISION": "DECISION",
        "FOMC_PRESS_CONFERENCE": "PRESS_CONFERENCE",
        "FOMC_MINUTES": "MINUTES",
    }
    id_values = [item.strip().upper() for item in id_matches]
    if any(item not in id_kinds for item in id_values):
        return None
    mapped_ids = {id_kinds[item] for item in id_values}
    if len(mapped_ids) > 1:
        return None

    # These are identity-bearing fields. Production reports also use
    # "Ereignis-Uhrzeit" as the event header.
    header_values = re.findall(
        r"(?im)^\s*(?:[-*•]\s*)?(?:Ereignis|Termin|Event|Ereignis[- ]Uhrzeit|Event-Name)\s*[:=]\s*([^\r\n|;]+)",
        text,
    )
    header_kinds = {
        kind for kind in (_fomc_event_kind(header) for header in header_values)
        if kind in {"DECISION", "PRESS_CONFERENCE", "MINUTES"}
    }
    if len(header_kinds) > 1:
        return None
    # Kennzahl is an explicit identity field when the event-clock header
    # itself contains only a timestamp. If present, it must also agree with
    # any explicit Event-ID or named event header.
    metric_values = re.findall(
        r"(?im)^\s*(?:[-*•]\s*)?(?:Kennzahl|Indikator)\s*[:=]\s*([^\r\n|;]+)",
        text,
    )
    metric_kinds = {
        kind for kind in (_fomc_event_kind(item) for item in metric_values)
        if kind in {"DECISION", "PRESS_CONFERENCE", "MINUTES"}
    }
    if len(metric_kinds) > 1:
        return None
    if mapped_ids and header_kinds and mapped_ids != header_kinds:
        return None
    if mapped_ids and metric_kinds and mapped_ids != metric_kinds:
        return None
    if header_kinds and metric_kinds and header_kinds != metric_kinds:
        return None
    if mapped_ids:
        return next(iter(mapped_ids))
    if header_kinds:
        return next(iter(header_kinds))
    if metric_kinds:
        return next(iter(metric_kinds))
    return _fomc_event_kind(text)


def _is_trusted_event_evidence(
    evidence: Any, *, kind: str, event_name: Any, event_date: Any
) -> bool:
    if not isinstance(evidence, _EventVerificationEvidence):
        return False
    if _VERIFIED_EVIDENCE.get(id(evidence)) is not evidence:
        return False
    if (not evidence.verified or not evidence.content_match or evidence.http_status != 200
            or evidence.kind != kind or not evidence.requested_url or not evidence.final_url
            or not evidence.retrieved_at or not evidence.response_sha256):
        return False
    try:
        expected_date = date.fromisoformat(str(event_date or "")[:10]).isoformat()
        evidence_date = date.fromisoformat(evidence.event_date[:10]).isoformat()
    except (TypeError, ValueError):
        return False
    if expected_date != evidence_date:
        return False
    if kind == "FOREXFACTORY":
        return bool(
            _normalized_event_identity(event_name)
            and _event_identity_matches(event_name, evidence.event_name)
            and evidence.adapter == "forexfactory_weekly_json_adapter"
        )
    if kind == "BLS_JOLTS":
        final = urlsplit(evidence.final_url)
        return bool(
            _is_jolts_event(event_name)
            and evidence.event_id == "BLS_JOLTS_RELEASE"
            and evidence.adapter == "bls_jolts_schedule_verifier"
            and final.scheme.lower() == "https"
            and (final.hostname or "").lower() == "www.bls.gov"
            and final.path.rstrip("/") == "/schedule/news_release/jolts.htm"
            and _event_identity_matches(event_name, evidence.event_name)
        )
    if kind == "ECB_COUNCIL":
        final = urlsplit(evidence.final_url)
        return bool(
            _is_ecb_council_event(event_name)
            and evidence.event_id == "ECB_GOVERNING_COUNCIL_NON_MONETARY"
            and evidence.adapter == "ecb_governing_council_calendar_verifier"
            and final.scheme.lower() == "https"
            and (final.hostname or "").lower() in {"ecb.europa.eu", "www.ecb.europa.eu"}
            and "/press/calendars/mgcgc/html/" in final.path
            and "governing council" in _normalized_event_identity(evidence.event_name)
            and "non monetary policy meeting" in _normalized_event_identity(evidence.event_name)
        )
    if kind == "FED_SPEAKER":
        return bool(
            _is_fed_waller_speaker_event(event_name)
            and evidence.event_id == "FED_WALLER_COLLEGE_FED_CHALLENGE"
            and evidence.adapter == "federal_reserve_month_calendar_speaker_verifier"
            and "christopher j waller" in _normalized_event_identity(evidence.event_name)
            and "welcoming remarks" in _normalized_event_identity(evidence.event_name)
        )
    if kind == "FOMC":
        event_kind = _fomc_event_kind_from_record(event_name)
        expected = {
            "DECISION": ("FOMC_DECISION", "14:00", "fomc zinsentscheid"),
            "PRESS_CONFERENCE": ("FOMC_PRESS_CONFERENCE", "14:30", "fomc press conference"),
        }.get(event_kind)
        if expected is None:
            return False
        expected_id, expected_time, expected_name = expected
        final = urlsplit(evidence.final_url)
        event_month = date.fromisoformat(evidence.event_date).month
        month_name = (
            "January February March April May June July August September October November December"
            .split()[event_month - 1]
        )
        expected_path = f"/newsevents/{evidence.event_date[:4]}-{month_name.lower()}.htm"
        if evidence.adapter == "federal_reserve_month_calendar_verifier":
            source_url_valid = (
                final.scheme.lower() == "https"
                and (final.hostname or "").lower() == "www.federalreserve.gov"
                and final.path.lower() == expected_path.lower()
            )
        elif evidence.adapter == "federal_reserve_month_calendar_text_fallback":
            source_url_valid = (
                final.scheme.lower() == "https"
                and (final.hostname or "").lower() == "www.federalreserve.gov"
                and final.path.lower() == expected_path.lower()
            )
        else:
            source_url_valid = False
        return bool(
            source_url_valid
            and evidence.event_id == expected_id
            and evidence.event_time == expected_time
            and _normalized_event_identity(evidence.event_name) == expected_name
        )
    return False


def _verify_forexfactory_event(
    event_name: str, event_date: str | None = None, *, requester=None, today: date | None = None
):
    """Bind one exact USD event from a fresh ForexFactory feed.

    An explicit event date is matched exactly. Without one, only one exact
    upcoming match in the next 14 calendar days may establish the date. Zero
    or multiple matches fail closed; reporting periods are never date proxies.
    """
    requested_url = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
    if requester is None:
        import requests
        requester = requests.get
    try:
        response = requester(
            requested_url, timeout=20,
            headers={"User-Agent": "NeuberMacro/1.0 TradingRadar-event-verification"},
        )
        status = int(getattr(response, "status_code", 0) or 0)
        final_url = str(getattr(response, "url", requested_url) or requested_url)
        if status != 200:
            return None, f"ForexFactory-Adapter HTTP {status}; Event nicht verifiziert"
        final = urlsplit(final_url)
        if (final.scheme.lower() != "https" or final.hostname != "nfs.faireconomy.media"
                or final.path.rstrip("/") != "/ff_calendar_thisweek.json"):
            return None, "ForexFactory-Adapter: unzulässige finale URL; Event nicht verifiziert"
        payload = response.json()
        if not isinstance(payload, list):
            return None, "ForexFactory-Adapter: JSON-Antwort ist keine Eventliste"
        retrieved_at = datetime.now(timezone.utc).isoformat()
        raw_text = getattr(response, "text", None)
        if not isinstance(raw_text, str) or not raw_text:
            raw_text = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        response_hash = hashlib.sha256(raw_text.encode("utf-8")).hexdigest()
        expected_date = None
        if event_date and _is_valid_calendar_event_date(event_date):
            normalized_date = re.sub(
                r"\s+(?:UTC|GMT)$", "+00:00", str(event_date).strip(), flags=re.I
            ).replace("Z", "+00:00")
            if re.fullmatch(r"\d{2}\.\d{2}\.\d{4}", normalized_date):
                expected_date = date.fromisoformat(
                    f"{normalized_date[6:10]}-{normalized_date[3:5]}-{normalized_date[0:2]}"
                )
            else:
                expected_date = datetime.fromisoformat(normalized_date).date()
        from zoneinfo import ZoneInfo
        calendar_timezone = ZoneInfo("America/New_York")
        if isinstance(today, datetime):
            today = today.astimezone(calendar_timezone).date() if today.tzinfo else today.date()
        elif isinstance(today, str):
            today = date.fromisoformat(today[:10])
        today = today or datetime.now(calendar_timezone).date()
        latest_allowed_date = today + timedelta(days=14)
        matches = []
        for item in payload:
            if not isinstance(item, Mapping):
                continue
            country = str(item.get("country") or "").strip().casefold()
            if country not in {"usd", "us", "usa", "united states", "united states of america"}:
                continue
            title = _clean(item.get("title") or item.get("event") or item.get("name"))
            raw_date = str(item.get("date") or "").strip()
            event_datetime = None
            try:
                event_datetime = datetime.fromisoformat(raw_date.replace("Z", "+00:00"))
                actual_date = event_datetime.date().isoformat()
            except ValueError:
                try:
                    actual_date = date.fromisoformat(raw_date[:10]).isoformat()
                except ValueError:
                    continue
            candidate_date = date.fromisoformat(actual_date)
            date_matches = (
                candidate_date == expected_date
                if expected_date is not None
                else today <= candidate_date <= latest_allowed_date
            )
            if title and date_matches and _event_identity_matches(event_name, title):
                matches.append((item, title, actual_date, event_datetime))
        if len(matches) != 1:
            date_scope = (
                f"am {expected_date.isoformat()}" if expected_date is not None
                else f"im Zukunftsfenster {today.isoformat()} bis {latest_allowed_date.isoformat()}"
            )
            return None, (
                f"ForexFactory-Adapter: {len(matches)} exakt passende USD-Events "
                f"für {event_name!r} {date_scope}; Event nicht verifiziert"
            )
        item, title, actual_date, event_datetime = matches[0]
        event_id = str(item.get("id") or _normalized_event_identity(title))
        event_time = _clean(item.get("time"))
        event_timezone = _clean(item.get("timezone") or item.get("tz"))
        # The weekly JSON feed often encodes the local wall-clock time and UTC
        # offset only in its ISO-8601 ``date`` field. Preserve that source data
        # rather than leaving M-08 without a verifiable time/zone.
        if not event_time and event_datetime is not None and event_datetime.tzinfo is not None:
            event_time = event_datetime.strftime("%H:%M")
        if not event_timezone and event_datetime is not None:
            offset = event_datetime.strftime("%z")
            if offset:
                event_timezone = f"UTC{offset[:3]}:{offset[3:]}"
        def source_value(*keys):
            for key in keys:
                value = _clean(item.get(key))
                if value and value.casefold() not in MISSING_TOKENS:
                    return value
            return None

        reporting_period = source_value("period", "reporting_period", "reference_period")
        previous = source_value("previous", "previous_value")
        consensus = source_value("forecast", "consensus", "expected")
        actual = source_value("actual", "actual_value")
        detail = (
            f"ForexFactory LIVE-Adapter: HTTP 200; Event={title}; Datum={actual_date}; "
            f"Uhrzeit={event_time or 'NICHT VERFÜGBAR'}; Zeitzone={event_timezone or 'NICHT VERFÜGBAR'}; "
            f"Berichtszeitraum={reporting_period or 'NICHT VERFÜGBAR'}; "
            f"Vorwert={previous or 'NICHT VERFÜGBAR'}; Konsens={consensus or 'NICHT VERFÜGBAR'}; "
            f"Istwert={actual or 'NICHT VERFÜGBAR'}; Payload-SHA256={response_hash}; "
            f"Abrufzeit={retrieved_at}; Abruf={requested_url}; Final={final_url}"
        )
        evidence = _EventVerificationEvidence(
            kind="FOREXFACTORY", event_id=event_id, event_name=title, event_date=actual_date,
            event_time=event_time, timezone=event_timezone, requested_url=requested_url,
            final_url=final_url, http_status=status, retrieved_at=retrieved_at,
            content_match=True, adapter="forexfactory_weekly_json_adapter",
            response_sha256=response_hash, verified=True, detail=detail,
            reporting_period=reporting_period, previous=previous,
            consensus=consensus, actual=actual,
        )
        return _register_verified_evidence(evidence), detail
    except Exception as exc:
        return None, f"ForexFactory-Adapter fehlgeschlagen: {type(exc).__name__}: {exc}"



def _is_jolts_event(value: Any) -> bool:
    """Recognize only the JOLTS release, not generic employment observations."""
    text = _normalized_event_identity(value)
    return "jolts" in text or "job openings and labor turnover" in text


def _bls_jolts_period_key(value: Any) -> tuple[int, int] | None:
    """Parse an explicit English/German JOLTS reference month."""
    months = {
        "january": 1, "januar": 1, "february": 2, "februar": 2,
        "march": 3, "maerz": 3, "märz": 3, "april": 4,
        "may": 5, "mai": 5, "june": 6, "juni": 6,
        "july": 7, "juli": 7, "august": 8,
        "september": 9, "october": 10, "oktober": 10,
        "november": 11, "december": 12, "dezember": 12,
    }
    text = str(value or "").strip()
    match = re.search(
        r"(?i)\b(" + "|".join(sorted(months, key=len, reverse=True)) + r")\s+(20\d{2})\b",
        text,
    )
    if match:
        return months[match.group(1).casefold()], int(match.group(2))
    numeric = re.search(r"\b(20\d{2})[-/.](0?[1-9]|1[0-2])\b|\b(0?[1-9]|1[0-2])[-/.](20\d{2})\b", text)
    if numeric:
        if numeric.group(1):
            return int(numeric.group(2)), int(numeric.group(1))
        return int(numeric.group(3)), int(numeric.group(4))
    return None


def _bls_jolts_schedule_rows(raw_html: str) -> list[tuple[str, str, str]]:
    """Extract rows only from a BLS table with the expected three column headers."""
    extracted = []
    for table_html in re.findall(r"(?is)<table\b[^>]*>(.*?)</table>", raw_html):
        parsed_rows = []
        for row_html in re.findall(r"(?is)<tr\b[^>]*>(.*?)</tr>", table_html):
            cells = re.findall(r"(?is)<t[dh]\b[^>]*>(.*?)</t[dh]>", row_html)
            cleaned = [
                " ".join(html.unescape(re.sub(r"<[^>]+>", " ", cell)).split())
                for cell in cells
            ]
            if cleaned:
                parsed_rows.append(cleaned)
        header_index = None
        column_indices = {}
        for index, cells in enumerate(parsed_rows):
            normalized = [re.sub(r"[^a-z]+", " ", cell.casefold()).strip() for cell in cells]
            expected = ("reference month", "release date", "release time")
            if all(label in normalized for label in expected):
                header_index = index
                column_indices = {label: normalized.index(label) for label in expected}
                break
        if header_index is None:
            continue
        for cells in parsed_rows[header_index + 1:]:
            indices = [column_indices[label] for label in ("reference month", "release date", "release time")]
            if max(indices) >= len(cells):
                continue
            values = tuple(cells[index] for index in indices)
            if all(values):
                extracted.append(values)
    return extracted


def _verify_bls_jolts_event(
    event_name: str, event_date: str, *, reporting_period: str | None = None,
    event_time: str | None = None, timezone_value: str | None = None, requester=None,
):
    """Verify one exact JOLTS release against the BLS's official release schedule."""
    requested_url = "https://www.bls.gov/schedule/news_release/jolts.htm"
    if not _is_jolts_event(event_name) or not _is_valid_calendar_event_date(event_date):
        return None, "BLS-JOLTS-Adapter: Ereignisidentität oder Datum ungültig"
    if requester is None:
        import requests
        requester = requests.get
    try:
        raw_date = str(event_date).strip()
        expected_date = None
        for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%m/%d/%Y"):
            try:
                expected_date = datetime.strptime(raw_date[:10], fmt).date()
                break
            except ValueError:
                continue
        if expected_date is None:
            return None, "BLS-JOLTS-Adapter: Ereignisdatum nicht eindeutig parsebar"
        expected_period = _bls_jolts_period_key(reporting_period)
        if reporting_period and expected_period is None:
            return None, "BLS-JOLTS-Adapter: angegebener Berichtszeitraum nicht eindeutig parsebar"
        expected_clock = None
        if event_time:
            clock_match = re.search(r"\b([01]?\d|2[0-3]):([0-5]\d)\b", str(event_time))
            if clock_match:
                expected_clock = (int(clock_match.group(1)), int(clock_match.group(2)))
            else:
                parsed_clock = None
                for fmt in ("%I:%M %p", "%I %p"):
                    try:
                        parsed_clock = datetime.strptime(str(event_time).strip(), fmt).time()
                        break
                    except ValueError:
                        continue
                if parsed_clock is None:
                    return None, "BLS-JOLTS-Adapter: angegebene Uhrzeit nicht eindeutig parsebar"
                expected_clock = (parsed_clock.hour, parsed_clock.minute)

        from zoneinfo import ZoneInfo
        eastern = datetime(
            expected_date.year, expected_date.month, expected_date.day, 12, 0,
            tzinfo=ZoneInfo("America/New_York"),
        )
        expected_abbreviation = eastern.tzname()
        expected_offset = eastern.utcoffset()
        if timezone_value:
            zone_text = str(timezone_value).strip()
            zone = _normalized_event_identity(zone_text)
            abbreviation_tokens = {
                token.upper() for token in re.findall(r"(?i)\b(?:EST|EDT)\b", zone_text)
            }
            if any(token != expected_abbreviation for token in abbreviation_tokens):
                return None, "BLS-JOLTS-Adapter: angegebene EST/EDT-Zeitzone widerspricht dem Ereignisdatum"
            offset_matches = re.findall(
                r"(?i)\bUTC\s*([+-])\s*(\d{1,2})(?::?([0-5]\d))?\b",
                zone_text,
            )
            for sign_text, hours_text, minutes_text in offset_matches:
                sign = -1 if sign_text == "-" else 1
                hours = int(hours_text)
                minutes = int(minutes_text or 0)
                supplied_seconds = sign * (hours * 3600 + minutes * 60)
                if expected_offset is None or supplied_seconds != int(expected_offset.total_seconds()):
                    return None, "BLS-JOLTS-Adapter: angegebener UTC-Offset widerspricht Eastern Time am Ereignisdatum"
            if not abbreviation_tokens and not offset_matches and not any(
                marker in zone for marker in ("eastern", "america new york", " et ")
            ) and zone != "et":
                return None, "BLS-JOLTS-Adapter: angegebene Zeitzone widerspricht Eastern Time"

        response = requester(requested_url, timeout=20, headers={
            "User-Agent": "NeuberMacro/1.0 TradingRadar-BLS-JOLTS-calendar-verification"
        })
        status = int(getattr(response, "status_code", 0) or 0)
        final_url = str(getattr(response, "url", requested_url) or requested_url)
        final = urlsplit(final_url)
        if status != 200:
            return None, f"BLS-JOLTS-Adapter HTTP {status}; Termin nicht verifiziert"
        if (final.scheme.lower() != "https" or (final.hostname or "").lower() != "www.bls.gov"
                or final.path.rstrip("/") != "/schedule/news_release/jolts.htm"):
            return None, "BLS-JOLTS-Adapter: unzulässige finale URL"
        raw = getattr(response, "text", "")
        if not isinstance(raw, str) or not raw:
            return None, "BLS-JOLTS-Adapter: leere HTML-Antwort"

        matches = []
        for period_text, date_text, time_text in _bls_jolts_schedule_rows(raw):
            parsed_date = None
            for fmt in ("%b. %d, %Y", "%b %d, %Y", "%B %d, %Y"):
                try:
                    parsed_date = datetime.strptime(date_text, fmt).date()
                    break
                except ValueError:
                    pass
            if parsed_date is None or parsed_date != expected_date:
                continue
            period_key = _bls_jolts_period_key(period_text)
            if period_key is None or (expected_period is not None and period_key != expected_period):
                continue
            parsed_time = None
            for fmt in ("%I:%M %p", "%I %p"):
                try:
                    parsed_time = datetime.strptime(time_text, fmt).time()
                    break
                except ValueError:
                    pass
            if parsed_time is None or (expected_clock is not None and
                    (parsed_time.hour, parsed_time.minute) != expected_clock):
                continue
            matches.append((period_text, parsed_date, parsed_time))
        if len(matches) != 1:
            return None, f"BLS-JOLTS-Adapter: {len(matches)} exakt passende Tabellenzeilen für {event_name!r} am {expected_date.isoformat()}"
        period_text, parsed_date, parsed_time = matches[0]
        retrieved_at = datetime.now(timezone.utc).isoformat()
        digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
        clock = parsed_time.strftime("%H:%M")
        detail = (
            f"BLS LIVE-Kalender: HTTP 200; Event={event_name}; Berichtszeitraum={period_text}; "
            f"Datum={parsed_date.isoformat()}; Uhrzeit={clock}; Zeitzone=America/New_York; "
            f"Payload-SHA256={digest}; Abrufzeit={retrieved_at}; Abruf={requested_url}; Final={final_url}"
        )
        evidence = _EventVerificationEvidence(
            kind="BLS_JOLTS", event_id="BLS_JOLTS_RELEASE", event_name=str(event_name).strip(),
            event_date=parsed_date.isoformat(), event_time=clock, timezone="America/New_York",
            requested_url=requested_url, final_url=final_url, http_status=status,
            retrieved_at=retrieved_at, content_match=True, adapter="bls_jolts_schedule_verifier",
            response_sha256=digest, verified=True, detail=detail, reporting_period=period_text,
        )
        return _register_verified_evidence(evidence), detail
    except Exception as exc:
        return None, f"BLS-JOLTS-Adapter fehlgeschlagen: {type(exc).__name__}: {exc}"


def _verify_ecb_governing_council_event(
    event_name: str, event_date: str | None = None, *, requester=None, today: date | None = None
):
    """Verify an ECB non-monetary Governing Council meeting against its official calendar.

    With an explicit date, the exact date/event pair must match. Without a date,
    the earliest upcoming event of this exact type is resolved from the live
    calendar; duplicate entries for that date fail closed.
    """
    if not _is_ecb_council_event(event_name):
        return None, "ECB-Kalender: Ereignisidentität ist keine nicht-geldpolitische Ratssitzung"
    requested_url = "https://www.ecb.europa.eu/press/calendars/mgcgc/html/index.en.html"
    if requester is None:
        import requests
        requester = requests.get
    try:
        response = requester(
            requested_url, timeout=20,
            headers={"User-Agent": "NeuberMacro/1.0 TradingRadar-ECB-event-verification"},
        )
        status = int(getattr(response, "status_code", 0) or 0)
        final_url = str(getattr(response, "url", requested_url) or requested_url)
        if status != 200:
            return None, f"ECB-Kalender HTTP {status}; Ereignis nicht verifiziert"
        final = urlsplit(final_url)
        if (
            final.scheme.lower() != "https"
            or (final.hostname or "").lower() not in {"ecb.europa.eu", "www.ecb.europa.eu"}
            or "/press/calendars/mgcgc/html/" not in final.path
        ):
            return None, "ECB-Kalender: unzulässige finale URL; Ereignis nicht verifiziert"

        raw_text = getattr(response, "text", None)
        if not isinstance(raw_text, str) or not raw_text:
            return None, "ECB-Kalender: leere HTML-Antwort"
        plain_text = html.unescape(re.sub(r"<[^>]+>", " ", raw_text))
        plain_text = re.sub(r"\s+", " ", plain_text).strip()
        from zoneinfo import ZoneInfo
        calendar_timezone = ZoneInfo("Europe/Berlin")
        if today is None:
            today_date = datetime.now(calendar_timezone).date()
        elif isinstance(today, datetime):
            today_date = (
                today.astimezone(calendar_timezone).date()
                if today.tzinfo is not None else today.date()
            )
        elif isinstance(today, date):
            today_date = today
        else:
            today_date = date.fromisoformat(str(today)[:10])

        date_token = re.compile(
            r"(?i)\b(?:\d{1,2}/\d{1,2}/20\d{2}|"
            r"\d{1,2}\.\d{1,2}\.20\d{2}|"
            r"20\d{2}-\d{2}-\d{2}|"
            r"\d{1,2}\s+[A-Za-z]+\s+20\d{2}|"
            r"[A-Za-z]+\s+\d{1,2},\s*20\d{2})\b"
        )

        def parse_calendar_date(value):
            candidate = str(value or "").strip()
            if not candidate:
                return None
            try:
                parsed_datetime = datetime.fromisoformat(candidate.replace("Z", "+00:00"))
                if parsed_datetime.tzinfo is not None:
                    return parsed_datetime.astimezone(calendar_timezone).date()
                return parsed_datetime.date()
            except ValueError:
                pass
            for date_format in (
                "%d/%m/%Y", "%d.%m.%Y", "%Y-%m-%d", "%d %B %Y",
                "%d %b %Y", "%B %d, %Y", "%b %d, %Y",
            ):
                try:
                    return datetime.strptime(candidate, date_format).date()
                except ValueError:
                    continue
            return None

        expected_date = parse_calendar_date(event_date) if event_date else None
        if event_date and expected_date is None:
            return None, "ECB-Kalender: Ereignisdatum hat ein nicht unterstütztes Format"

        candidates = []
        structured_blocks = re.findall(
            r"(?is)<(?:tr|li|article)\b[^>]*>.*?</(?:tr|li|article)>", raw_text
        )
        for block in structured_blocks:
            block_text = html.unescape(re.sub(r"<[^>]+>", " ", block))
            block_text = re.sub(r"\s+", " ", block_text).strip()
            normalized = _normalized_event_identity(block_text)
            if (
                "governing council" not in normalized
                or "non monetary policy meeting" not in normalized
                or not re.search(r"\b(?:frankfurt|virtual)\b", normalized)
            ):
                continue
            date_match = date_token.search(block_text)
            parsed_date = parse_calendar_date(date_match.group(0)) if date_match else None
            if parsed_date is None:
                continue
            if expected_date is not None and parsed_date != expected_date:
                continue
            if expected_date is None and parsed_date < today_date:
                continue
            candidates.append((parsed_date, block_text))

        if not candidates:
            # Some page versions render dates and titles as adjacent text nodes.
            title_pattern = re.compile(
                r"(?i)Governing Council of the ECB\s*:\s*"
                r"non[- ]monetary policy meeting"
            )
            for title_match in title_pattern.finditer(plain_text):
                before = plain_text[max(0, title_match.start() - 180):title_match.start()]
                tokens = list(date_token.finditer(before))
                if not tokens:
                    continue
                parsed_date = parse_calendar_date(tokens[-1].group(0))
                after = plain_text[title_match.end():title_match.end() + 180]
                if parsed_date is None or not re.search(r"(?i)\b(?:Frankfurt|virtual)\b", after):
                    continue
                if expected_date is not None and parsed_date != expected_date:
                    continue
                if expected_date is None and parsed_date < today_date:
                    continue
                candidates.append((
                    parsed_date,
                    before[-80:] + " " + plain_text[title_match.start():title_match.end()] + " " + after[:100],
                ))

        if expected_date is None and candidates:
            earliest = min(item[0] for item in candidates)
            candidates = [item for item in candidates if item[0] == earliest]
            expected_date = earliest
        if len(candidates) != 1 or expected_date is None:
            scope = expected_date.isoformat() if expected_date else f"ab {today_date.isoformat()}"
            return None, (
                "ECB-Kalender: "
                f"{len(candidates)} exakt datums- und ereignisgebundene Treffer für {scope}; "
                "Ereignis nicht verifiziert"
            )

        snippet = candidates[0][1]
        time_match = re.search(r"\b(?:[01]?\d|2[0-3]):[0-5]\d\b", snippet)
        event_time = time_match.group(0) if time_match else None
        location = "virtual" if re.search(r"(?i)\bvirtual\b", snippet) else "Frankfurt"
        event_timezone = "Europe/Berlin"
        retrieved_at = datetime.now(timezone.utc).isoformat()
        response_hash = hashlib.sha256(raw_text.encode("utf-8")).hexdigest()
        canonical_name = "ECB Governing Council non-monetary policy meeting"
        reporting_period = "NICHT VERFÜGBAR (Sitzungstermin; kein statistischer Berichtszeitraum)"
        detail = (
            f"ECB LIVE-Kalender: HTTP 200; Event={canonical_name}; "
            f"Datum={expected_date.isoformat()}; Ort={location}; "
            f"Uhrzeit={event_time or 'im offiziellen Kalender nicht veröffentlicht'}; "
            f"Zeitzone={event_timezone}; Berichtszeitraum={reporting_period}; "
            f"Payload-SHA256={response_hash}; Abrufzeit={retrieved_at}; "
            f"Abruf={requested_url}; Final={final_url}"
        )
        evidence = _EventVerificationEvidence(
            kind="ECB_COUNCIL",
            event_id="ECB_GOVERNING_COUNCIL_NON_MONETARY",
            event_name=canonical_name,
            event_date=expected_date.isoformat(),
            event_time=event_time,
            timezone=event_timezone,
            requested_url=requested_url,
            final_url=final_url,
            http_status=status,
            retrieved_at=retrieved_at,
            content_match=True,
            adapter="ecb_governing_council_calendar_verifier",
            response_sha256=response_hash,
            verified=True,
            detail=detail,
            reporting_period=reporting_period,
        )
        return _register_verified_evidence(evidence), detail
    except Exception as exc:
        return None, f"ECB-Kalender-Adapter fehlgeschlagen: {type(exc).__name__}: {exc}"

def _is_fed_waller_speaker_event(value: Any) -> bool:
    text = _normalized_event_identity(value)
    return "waller" in text and bool(re.search(r"\b(?:speaks|speech|remarks|rede)\b", text))


def _verify_fed_waller_speaker_event(
    event_name: str, event_date: str | None = None, *, requester=None, today: date | None = None
):
    """Verify the exact Waller College Fed Challenge speech on the official Fed calendar."""
    if not _is_fed_waller_speaker_event(event_name):
        return None, "Kein eindeutig identifizierbares Waller-Sprecherereignis"
    import html
    from calendar import monthrange
    from datetime import timedelta
    from zoneinfo import ZoneInfo
    if requester is None:
        import requests
        requester = requests.get
    today = today or datetime.now(timezone.utc).date()
    expected = None
    if event_date and _is_valid_calendar_event_date(event_date):
        try:
            expected = date.fromisoformat(event_date[:10])
        except ValueError:
            expected = None
    target = expected or today
    requested_url = f"https://www.federalreserve.gov/newsevents/{target.year}-{target.strftime('%B')}.htm"
    try:
        response = requester(
            requested_url, timeout=20,
            headers={"User-Agent": "NeuberMacro/1.0 TradingRadar-Fed-calendar-verification"},
        )
        status = int(getattr(response, "status_code", 0) or 0)
        final_url = str(getattr(response, "url", requested_url) or requested_url)
        if status != 200:
            return None, f"Federal-Reserve-Kalender HTTP {status}; Event nicht verifiziert"
        final = urlsplit(final_url)
        if (final.scheme.lower() != "https" or final.hostname != "www.federalreserve.gov"
                or final.path != f"/newsevents/{target.year}-{target.strftime('%B')}.htm"):
            return None, "Federal-Reserve-Kalender: unzulässige finale URL"
        raw = getattr(response, "text", "")
        if not isinstance(raw, str) or not raw:
            return None, "Federal-Reserve-Kalender: leere HTML-Antwort"
        plain = html.unescape(re.sub(r"<[^>]+>", " ", raw))
        plain = re.sub(r"\s+", " ", plain).strip()
        segments = re.split(r"(?i)(?=\b\d{1,2}:\d{2}\s*[ap]\.m\.)", plain)
        matches = []
        for segment in segments:
            if not re.search(r"(?i)\bSpeech\s*-\s*Governor\s+Christopher\s+J\.\s+Waller\b", segment):
                continue
            if not re.search(r"(?i)\bWelcoming\s+Remarks\b", segment):
                continue
            if not re.search(r"(?i)\bCollege\s+Fed\s+Challenge\s+Finals\b", segment):
                continue
            tm = re.search(r"(?i)\b(\d{1,2}):(\d{2})\s*([ap])\.m\.", segment)
            dm = re.search(r"\b(\d{1,2})\s*$", segment)
            if not tm or not dm:
                continue
            day = int(dm.group(1))
            if not 1 <= day <= monthrange(target.year, target.month)[1]:
                continue
            actual_date = date(target.year, target.month, day)
            if expected and actual_date != expected:
                continue
            if not expected and not (today <= actual_date <= today + timedelta(days=14)):
                continue
            hour = int(tm.group(1)) % 12
            if tm.group(3).casefold() == "p":
                hour += 12
            local_dt = datetime(
                actual_date.year, actual_date.month, actual_date.day, hour,
                int(tm.group(2)), tzinfo=ZoneInfo("America/New_York")
            )
            utc_dt = local_dt.astimezone(timezone.utc)
            matches.append((actual_date, local_dt, utc_dt))
        if len(matches) != 1:
            return None, f"Federal-Reserve-Kalender: {len(matches)} exakt passende Waller-Reden; Event nicht verifiziert"
        actual_date, local_dt, utc_dt = matches[0]
        retrieved_at = datetime.now(timezone.utc).isoformat()
        response_hash = hashlib.sha256(raw.encode("utf-8")).hexdigest()
        title = "Speech - Governor Christopher J. Waller: Welcoming Remarks"
        detail = (
            f"Federal Reserve LIVE-Kalender: HTTP 200; Event={title}; Datum={actual_date.isoformat()}; "
            f"Ortszeit={local_dt.strftime('%H:%M')} America/New_York; UTC={utc_dt.strftime('%H:%M')} UTC; "
            f"Abrufzeit={retrieved_at}; Abruf={requested_url}; Final={final_url}"
        )
        evidence = _EventVerificationEvidence(
            kind="FED_SPEAKER", event_id="FED_WALLER_COLLEGE_FED_CHALLENGE",
            event_name=title, event_date=actual_date.isoformat(),
            event_time=utc_dt.strftime("%H:%M"), timezone="UTC",
            requested_url=requested_url, final_url=final_url, http_status=status,
            retrieved_at=retrieved_at, content_match=True,
            adapter="federal_reserve_month_calendar_speaker_verifier",
            response_sha256=response_hash, verified=True, detail=detail,
        )
        return _register_verified_evidence(evidence), detail
    except Exception as exc:
        return None, f"Federal-Reserve-Kalender fehlgeschlagen: {type(exc).__name__}: {exc}"


SECTOR_ETF_LABELS = {
    "XLB": "Rohstoff-ETF",
    "XLC": "Kommunikations-ETF",
    "XLE": "Energie-ETF",
    "XLF": "Finanz-ETF",
    "XLI": "Industrie-ETF",
    "XLK": "Technologie-ETF",
    "XLP": "Basiskonsum-ETF",
    "XLRE": "Immobilien-ETF",
    "XLU": "Versorger-ETF",
    "XLV": "Gesundheit-ETF",
    "XLY": "Zyklischer-Konsum-ETF",
}


def _is_valid_calendar_event_date(value: str) -> bool:
    """Accept supported ISO/German date forms only when the calendar date exists."""
    candidate = str(value or "").strip()
    if not candidate:
        return False
    iso_candidate = re.sub(r"\s+(?:UTC|GMT)$", "+00:00", candidate, flags=re.I)
    try:
        datetime.fromisoformat(iso_candidate.replace("Z", "+00:00"))
        return True
    except ValueError:
        pass
    if re.fullmatch(r"\d{2}\.\d{2}\.\d{4}", candidate):
        try:
            date.fromisoformat(f"{candidate[6:10]}-{candidate[3:5]}-{candidate[0:2]}")
            return True
        except ValueError:
            return False
    return False


def _clean(value: Any) -> str | None:
    if value is None:
        return None
    value = " ".join(str(value).strip().split())
    return None if value.casefold() in MISSING_TOKENS else value


def _legacy_event_source_evidence(value: Any) -> bool:
    """Keep the pre-existing provider/source recognition for non-FF/FOMC events."""
    source = _clean(value) or ""
    if not source or re.search(r"(?i)\b(?:CACHE|CACHED|STALE|VERALTET)\b", source):
        return False
    if re.search(r"(?i)https://api\.stlouisfed\.org/fred/series/observations", source):
        return False
    if re.search(r"https?://", source, re.I):
        return _is_verified_event_source(source)
    return bool(re.search(
        r"(?i)(?:forexfactory|\bfred\b|federal reserve|official|"
        r"\bbls\b|bureau of labor|\bbea\b|\becb\b|\beia\b|"
        r"\bism\b|\badp\b|\bcme\b|\bsec\b|treasury|"
        r"opec|world bank|imf|yahoo finance|trading economics)",
        source,
    ))


def _has_live_verification(
    value: Any,
    source_value: Any = None,
    *,
    event_name: Any = None,
    event_date: Any = None,
    evidence: Any = None,
) -> bool:
    """Validate structured evidence for FF/FOMC; retain legacy text checks elsewhere."""
    source = _clean(source_value) or ""
    if _is_forexfactory_source(source):
        return _is_verified_event_source(source) and _is_trusted_event_evidence(
            evidence, kind="FOREXFACTORY", event_name=event_name, event_date=event_date
        )
    if re.search(r"(?i)\bFOMC\b", str(event_name or "")):
        return _is_trusted_event_evidence(
            evidence, kind="FOMC", event_name=event_name, event_date=event_date
        )

    text = _clean(value)
    if not text:
        return _is_verified_event_source(source)
    if re.search(r"(?i)\bNICHT\s+(?:LIVE[_ ]?)?VERIFIZIERT\b", text):
        return False
    if not re.match(r"(?i)^\s*(?:\(?\s*)LIVE_VERIFIZIERT\b", text):
        return False
    if not re.search(r"(?i)\bHTTP\s*200\b", text):
        return False
    fetched = re.search(r"(?i)\bAbruf\s*:\s*(https://[^\s)<>]+)", text)
    declared = re.search(r"https://[^\s)<>]+", source, flags=re.I)
    if not fetched or not declared:
        return False
    try:
        fetched_url = urlsplit(fetched.group(1).rstrip(".,;]"))
        declared_url = urlsplit(declared.group(0).rstrip(".,;]"))
    except ValueError:
        return False
    if (
        (fetched_url.hostname or "").lower().rstrip(".")
        != (declared_url.hostname or "").lower().rstrip(".")
        or (fetched_url.path or "/").rstrip("/").casefold()
        != (declared_url.path or "/").rstrip("/").casefold()
        or not _is_verified_event_source(fetched_url.geturl())
    ):
        return False
    expected_name = _normalized_event_identity(event_name)
    expected_date = str(event_date or "")[:10]
    if not expected_name or not re.search(r"(?<!\d)20\d{2}-\d{2}-\d{2}(?!\d)", text):
        return False
    date_match = re.search(r"(?<!\d)(20\d{2}-\d{2}-\d{2})(?!\d)", text)
    if not date_match or date_match.group(1) != expected_date:
        return False
    event_match = re.search(
        r"(?i)(?:event|ereignis|bestätigt|bestaetigt)\s*[:=]\s*([^;|]+)", text
    )
    if not event_match:
        return False
    evidence_name = re.sub(r"\s+am\s+20\d{2}-\d{2}-\d{2}.*$", "", event_match.group(1)).strip()
    return _event_identity_matches(event_name, evidence_name)


def _is_verified_event_source(value: Any) -> bool:
    """Accept only explicit HTTPS calendar/release URLs on trusted domains.

    Provider names, search snippets, observation APIs and arbitrary URLs are
    not evidence that an event's publication date was verified.
    """
    source = _clean(value)
    if not source:
        return False
    if re.search(r"(?i)\b(?:CACHE|CACHED|STALE|VERALTET)\b", source):
        return False
    # The project's ForexFactory adapter stamps LIVE only after a successful
    # calendar HTTP fetch; CACHE/UNAVAILABLE values are rejected above.
    if re.search(r"(?i)\bForexFactory\s*\(\s*LIVE\s*\)", source):
        return True
    url_match = re.search(r"https://[^\s)<>]+", source, flags=re.I)
    if not url_match:
        return False
    try:
        parsed = urlsplit(url_match.group(0).rstrip(".,;]"))
    except ValueError:
        return False
    try:
        port = parsed.port
    except ValueError:
        return False
    if (
        parsed.scheme.lower() != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or port not in (None, 443)
    ):
        return False
    host = parsed.hostname.lower().rstrip(".")
    path = (parsed.path or "/").lower()
    if host == "fred.stlouisfed.org" or host.endswith(".fred.stlouisfed.org") or host == "api.stlouisfed.org":
        return False

    trusted_hosts = {
        "forexfactory.com", "www.forexfactory.com",
        "bls.gov", "www.bls.gov",
        "dol.gov", "www.dol.gov",
        "adp.com", "www.adp.com",
        "federalreserve.gov", "www.federalreserve.gov",
        "bea.gov", "www.bea.gov",
        "ecb.europa.eu",
        "eia.gov", "www.eia.gov",
        "ismworld.org", "www.ismworld.org",
        "cmegroup.com", "www.cmegroup.com",
        "sec.gov", "www.sec.gov",
        "treasury.gov", "home.treasury.gov",
        "opec.org", "www.opec.org",
        "worldbank.org", "www.worldbank.org",
        "imf.org", "www.imf.org",
    }
    if host not in trusted_hosts:
        return False

    # A trusted domain is not sufficient: the URL must identify a calendar,
    # schedule, release/newsroom page or a provider's calendar endpoint.
    calendar_path = bool(re.search(
        r"(?:calendar|schedule|release|releases|newsroom|press-release|press_release)",
        path,
    ))
    if host.endswith("forexfactory.com"):
        return path.rstrip("/") == "/calendar"
    if host.endswith("bls.gov"):
        return path.startswith("/schedule/news_release/")
    if host.endswith("dol.gov"):
        return calendar_path and ("release" in path or "newsroom" in path)
    if host.endswith("adp.com"):
        return calendar_path
    if host.endswith("federalreserve.gov"):
        return calendar_path or path.startswith("/newsevents/")
    return calendar_path


def normalize_event(event: Mapping[str, Any], *, verification_evidence=None) -> dict[str, Any]:
    """Normalize one event. Missing fields are represented once as null/status."""
    out = {
        "event_id": _clean(event.get("event_id") or event.get("id")),
        "name": _clean(event.get("name") or event.get("event") or event.get("kennzahl")),
        "date": _clean(event.get("date") or event.get("datum")),
        "time": _clean(event.get("time") or event.get("uhrzeit")),
        "timezone": _clean(event.get("timezone") or event.get("zeitzone")),
        "period": _clean(event.get("period") or event.get("berichtszeitraum")),
        "previous": _clean(event.get("previous") or event.get("last_value") or event.get("letzter_wert")),
        "consensus": _clean(event.get("consensus") or event.get("konsens")),
        "actual": _clean(event.get("actual") or event.get("istwert")),
        "source": _clean(event.get("source") or event.get("quelle")),
        "source_verification": _clean(
            event.get("source_verification") or event.get("verification")
            or event.get("quellenpruefung") or event.get("quellenprüfung")
        ),
    }
    live_verified = _has_live_verification(
        out["source_verification"], out["source"],
        event_name=out["name"], event_date=out["date"], evidence=verification_evidence,
    )
    out["source_verified"] = _is_verified_event_source(out["source"]) and live_verified
    out["date_valid"] = bool(out["date"] and _is_valid_calendar_event_date(out["date"]))
    missing = [key for key in ("name",) if out[key] is None]
    if not out["date_valid"]:
        missing.append("date")
    if not out["source_verified"]:
        missing.append("source")
    out["status"] = "INCOMPLETE" if missing else "READY"
    out["missing_required"] = missing
    out["time_verified"] = bool(out["time"] and out["timezone"])
    return out


def _event_dedup_text(value: Any) -> str:
    """Normalize free-text identity fields without changing the emitted event."""
    if value is None:
        return ""
    normalized = unicodedata.normalize("NFKC", str(value))
    return " ".join(normalized.split()).casefold()


def _event_dedup_source(value: Any) -> str:
    """Normalize source labels and URL hosts without folding case-sensitive paths."""
    if value is None:
        return ""
    normalized = unicodedata.normalize("NFKC", str(value))
    normalized = " ".join(normalized.split())
    if not normalized:
        return ""

    # A source can be a bare URL or a label containing a URL. Normalize only
    # the URI scheme/host; paths, query strings and fragments remain untouched.
    match = re.search(r"(?i)https?://[^\s)<>]+", normalized)
    if match:
        raw_url = match.group(0)
        candidate = raw_url.rstrip(".,;]")
        trailing = raw_url[len(candidate):]
        try:
            parsed = urlsplit(candidate)
            if parsed.scheme and parsed.netloc and parsed.hostname:
                port = parsed.port
                userinfo = parsed.netloc.rsplit("@", 1)[0] + "@" if "@" in parsed.netloc else ""
                host = parsed.hostname.casefold()
                if ":" in host and not host.startswith("["):
                    host = f"[{host}]"
                netloc = userinfo + host + (f":{port}" if port is not None else "")
                canonical_url = urlunsplit((
                    parsed.scheme.casefold(), netloc, parsed.path, parsed.query, parsed.fragment
                ))
                return (
                    normalized[:match.start()].casefold()
                    + canonical_url
                    + trailing.casefold()
                    + normalized[match.end():].casefold()
                )
        except ValueError:
            pass
    return normalized.casefold()


def deduplicate_events(events: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Deduplicate events by stable ID/name/date/source, case-insensitively.

    Only the comparison key is normalized. The first normalized event record
    remains untouched so original casing and source evidence are preserved.
    URL schemes/hosts are case-insensitive; URL paths and query strings are not.
    """
    result: list[dict[str, Any]] = []
    seen: set[tuple[str, ...]] = set()
    for raw in events:
        item = normalize_event(raw)
        key = (
            _event_dedup_text(item["event_id"]),
            _event_dedup_text(item["name"]),
            _event_dedup_text(item["date"]),
            _event_dedup_source(item["source"]),
        )
        if key in seen:
            continue
        seen.add(key)
        result.append(item)
    return result


def classify_ohlcv_row(row: Mapping[str, Any], *, cutoff: datetime) -> str:
    """Classify a symbol row as VALID/MISSING/STALE/INVALID using explicit inputs."""
    values = [row.get(k) for k in ("open", "high", "low", "close", "volume", "timestamp")]
    if any(v is None or (isinstance(v, str) and v.strip().casefold() in MISSING_TOKENS) for v in values):
        return "MISSING"
    try:
        numbers = [float(row[k]) for k in ("open", "high", "low", "close", "volume")]
        stamp = datetime.fromisoformat(str(row["timestamp"]).replace("Z", "+00:00"))
    except (ValueError, TypeError, KeyError):
        return "INVALID"
    if stamp.tzinfo is None:
        return "INVALID"
    op, hi, lo, close, vol = numbers
    if min(op, hi, lo, close) <= 0 or vol < 0 or hi < max(op, lo, close) or lo > min(op, hi, close):
        return "INVALID"
    if stamp > cutoff:
        return "INVALID"  # future-dated data is invalid for this cutoff
    if (cutoff - stamp).total_seconds() > 7 * 24 * 3600:
        return "STALE"
    return "VALID"


def summarize_ohlcv_status(statuses: Iterable[str]) -> dict[str, int]:
    """Count each explicit OHLCV status exactly once; unknown values fail closed."""
    counts = {status: 0 for status in sorted(OHLCV_STATUSES)}
    for status in statuses:
        if status not in OHLCV_STATUSES:
            raise ValueError(f"Unbekannter OHLCV-Status: {status!r}")
        counts[status] += 1
    counts["TOTAL"] = sum(counts.values())
    return counts




def _completed_exchange_session_cutoff(clock_utc, calendar_name: str, label: str):
    """Return the latest completed exchange session after a 15-minute buffer.

    Calendar uncertainty is an error, never a reason to substitute a weekday or
    calendar date. The caller must fail closed rather than publish a false cutoff.
    """
    import pandas as pd

    clock = pd.Timestamp(clock_utc)
    if clock.tzinfo is None:
        raise ValueError("Stichtagsuhr muss timezone-aware sein")
    clock = clock.tz_convert("UTC")
    try:
        import exchange_calendars as xc

        calendar = xc.get_calendar(calendar_name)
        start = (clock - pd.Timedelta(days=14)).date().isoformat()
        end = clock.date().isoformat()
        schedule = calendar.schedule.loc[start:end]
        eligible = schedule[schedule["close"] + pd.Timedelta(minutes=15) <= clock]
    except Exception as exc:
        raise RuntimeError(
            f"zuverlässiger {label}-Kalender nicht verfügbar ({type(exc).__name__}: {exc})"
        ) from exc
    if eligible.empty:
        raise RuntimeError(f"keine abgeschlossene {label}-Sitzung im geprüften Kalenderfenster")
    return eligible.index[-1].date()


def _completed_nyse_session_cutoff(clock_utc):
    """Return the latest completed XNYS session, including the 15-minute buffer."""
    return _completed_exchange_session_cutoff(clock_utc, "XNYS", "XNYS")


def _completed_comex_session_cutoff(clock_utc):
    """Return the latest completed COMEX session for gold and silver futures."""
    return _completed_exchange_session_cutoff(clock_utc, "COMEX", "COMEX")


def _completed_nymex_session_cutoff(clock_utc):
    """Return the latest completed NYMEX session for platinum/palladium futures."""
    return _completed_exchange_session_cutoff(clock_utc, "NYMEX", "NYMEX")


def _xnys_reference_session_dates(current_session, lookbacks=(5, 10)):
    """Return exact prior XNYS session dates for the supplied completed session."""
    import pandas as pd
    import exchange_calendars as xc

    calendar = xc.get_calendar("XNYS")
    current = pd.Timestamp(current_session).normalize()
    start = (current - pd.Timedelta(days=45)).date().isoformat()
    end = current.date().isoformat()
    schedule = calendar.schedule.loc[start:end]
    sessions = [pd.Timestamp(value).date() for value in schedule.index]
    if not sessions or sessions[-1] != current.date():
        return {int(n): None for n in lookbacks}
    return {
        int(n): (sessions[-1 - int(n)] if len(sessions) > int(n) else None)
        for n in lookbacks
    }


def _rank_sector_rs_results(sector_rs_results, *, limit=3):
    """Return up to three positive winners and negative laggards, deterministically ranked.

    Positive 3M relative strength is required for the winner group and negative
    3M relative strength for the laggard group. Groups are never padded with
    zero/contrary observations. Exact numeric ties use the ticker as a stable
    alphabetical fallback.
    """
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise ValueError("limit muss eine positive ganze Zahl sein")
    values = []
    for raw_symbol, raw_values in (sector_rs_results or {}).items():
        if not isinstance(raw_values, (tuple, list)) or len(raw_values) < 2:
            continue
        try:
            value = float(raw_values[1])
        except (TypeError, ValueError, OverflowError):
            continue
        if not math.isfinite(value):
            continue
        symbol = str(raw_symbol).strip().upper()
        if symbol:
            values.append((symbol, value))
    winners = sorted(
        ((symbol, value) for symbol, value in values if value > 0),
        key=lambda item: (-item[1], item[0]),
    )[:limit]
    losers = sorted(
        ((symbol, value) for symbol, value in values if value < 0),
        key=lambda item: (item[1], item[0]),
    )[:limit]
    return winners, losers


def restore_live_market_snapshot_block(report_text: str, snapshot_block: str) -> tuple[str, list[str]]:
    """Restore the exact same-run snapshot after downstream text normalization.

    The snapshot is source evidence, not narrative prose. Later deterministic
    normalizers may rewrite surrounding report text, but must not silently drop
    a metric row (especially an explicitly unavailable ^TNX observation) or
    mutate the captured source block. This helper restores only the captured
    bytes; it never creates or estimates a market value.
    """
    text = str(report_text or "")
    block = str(snapshot_block or "").strip()
    start = "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->"
    end = "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->"
    if not block or block.count(start) != 1 or block.count(end) != 1:
        return text, ["Live-Markt-Snapshot kann nicht aus einem eindeutigen Originalblock wiederhergestellt werden."]
    block_match = re.search(
        r"(?is)<!--\s*TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START\s*-->.*?"
        r"<!--\s*TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END\s*-->", block,
    )
    if not block_match or block_match.group(0) != block:
        return text, ["Live-Markt-Snapshot-Originalblock enthält unerlaubten Vor-/Nachtext."]
    current = list(re.finditer(
        r"(?is)<!--\s*TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START\s*-->.*?"
        r"<!--\s*TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END\s*-->", text,
    ))
    if len(current) > 1:
        return text, [f"Live-Markt-Snapshot wurde nachgelagert vervielfacht (Anzahl={len(current)})."]
    if len(current) == 1:
        match = current[0]
        if match.group(0) == block:
            return text, []
        return text[:match.start()] + block + text[match.end():], []
    # The snapshot belongs to section 1. Reinsert it immediately before the
    # next canonical/legacy section heading, preserving all other text.
    next_heading = re.search(
        r"(?im)^[ \t]*(?:#{1,6}[ \t]*)?2[.·][ \t]*(?:Relative Stärke und Kapitalrotation|Thesen-Update)\b[^\r\n]*$",
        text,
    )
    if not next_heading:
        return text, ["Live-Markt-Snapshot fehlt und Abschnitt-2-Grenze ist nicht eindeutig."]
    return text[:next_heading.start()].rstrip() + "\n\n" + block + "\n\n" + text[next_heading.start():], []


def append_live_market_snapshot(
    report_text: str, *, fetcher=None, as_of_time=None
) -> tuple[str, list[str]]:
    """Append source-stamped live market data and a common-cutoff 1M/3M matrix.

    Yahoo supplies index/risk instruments and all four precious-metal futures.
    One Alpaca Adjustment.ALL panel supplies SPY and all eleven sector ETFs.
    Futures use their own completed COMEX/NYMEX session; missing adjusted ETF
    observations remain unavailable and are never replaced with Yahoo/raw Close.
    """
    import pandas as pd
    import hashlib
    import json
    import os
    # Capture one immutable clock for every symbol, cutoff decision and report stamp.
    snapshot_clock = pd.Timestamp.now(tz="UTC") if as_of_time is None else pd.Timestamp(as_of_time)
    if snapshot_clock.tzinfo is None:
        snapshot_clock = snapshot_clock.tz_localize("America/New_York")
    snapshot_clock = snapshot_clock.tz_convert("UTC")

    try:
        session_cutoff = _completed_nyse_session_cutoff(snapshot_clock)
    except RuntimeError as exc:
        return report_text, [f"Markt-Snapshot nicht erstellt: NYSE-Kalenderfehler: {exc}"]
    try:
        comex_session_cutoff = _completed_comex_session_cutoff(snapshot_clock)
    except RuntimeError as exc:
        return report_text, [f"Markt-Snapshot nicht erstellt: COMEX-Kalenderfehler: {exc}"]
    try:
        nymex_session_cutoff = _completed_nymex_session_cutoff(snapshot_clock)
    except RuntimeError as exc:
        return report_text, [f"Markt-Snapshot nicht erstellt: NYMEX-Kalenderfehler: {exc}"]
    precious_metals_session_cutoffs = {
        "GC=F": comex_session_cutoff, "SI=F": comex_session_cutoff,
        "PL=F": nymex_session_cutoff, "PA=F": nymex_session_cutoff,
    }

    # The market-regime report requires one completed close shared by VIX and
    # Yahoo's DX-Y.NYB daily bar. An XNYS early close is not sufficient for the
    # 17:00 ET ICE USDX close (e.g. the 2026-11-27 Black Friday session).
    # Reuse the report gate's independently tested Cboe/ICE calendar contract;
    # if that calendar cannot establish the common date, do not publish a
    # plausible-looking but temporally inconsistent market snapshot.
    try:
        from trading_radar_report_gate import _m02_expected_common_session_date

        common_risk_session = _m02_expected_common_session_date(
            snapshot_clock.to_pydatetime()
        )
    except Exception as exc:
        return report_text, [
            "Markt-Snapshot nicht erstellt: gemeinsamer VIX/DXY-Kalenderfehler: "
            f"{type(exc).__name__}: {exc}"
        ]
    if common_risk_session is None:
        return report_text, [
            "Markt-Snapshot nicht erstellt: gemeinsamer abgeschlossener VIX/DXY-Stichtag "
            "ist nicht verifizierbar."
        ]
    # Keep the exchange-session cutoff and the common VIX/DXY risk cutoff
    # independent. NYSE indices, sector breadth and the relative-strength
    # matrix may use the completed XNYS close as soon as its publication buffer
    # expires. VIX/DXY remain tied to their later common Cboe/ICE daily close.
    # Collapsing both dates to the earlier one silently discards a valid NYSE
    # session (especially at 16:15 ET and on early-close sessions).
    risk_session_cutoff = common_risk_session
    if fetcher is None:
        try:
            from trading_radar_shared_market import build_shared_market_snapshot_fetcher
            fetcher = build_shared_market_snapshot_fetcher()
        except Exception as exc:
            return report_text, [
                "Markt-Snapshot nicht erstellt: gemeinsamer Markt-Snapshot-Adapter "
                f"nicht verfügbar ({type(exc).__name__}: {exc})"
            ]
    symbols = list(TRADING_RADAR_MARKET_SNAPSHOT_SYMBOLS)
    try:
        data = fetcher(symbols)
    except Exception as exc:
        return report_text, [f"Markt-Snapshot fehlgeschlagen: {type(exc).__name__}: {exc}"]
    if data is None or getattr(data, "empty", True):
        return report_text, ["Markt-Snapshot fehlgeschlagen: keine Kursdaten geliefert"]

    # Freeze and fingerprint the exact source payload before any report
    # calculations. The hash includes the requested/accepted/rejected symbol
    # contract and both independently defined session cutoffs.
    data = data.copy(deep=True)
    snapshot_payload = {
        "source": (getattr(data, "attrs", {}) or {}).get(
            "trading_radar_market_source", "Yahoo Finance"
        ),
        "requested": (getattr(data, "attrs", {}) or {}).get(
            "trading_radar_market_symbols_requested", symbols
        ),
        "accepted": (getattr(data, "attrs", {}) or {}).get(
            "trading_radar_market_symbols_accepted", []
        ),
        "rejected": (getattr(data, "attrs", {}) or {}).get(
            "trading_radar_market_symbols_rejected", []
        ),
        "adjusted_panel_provider": (getattr(data, "attrs", {}) or {}).get(
            "trading_radar_adjusted_panel_provider"
        ),
        "adjusted_panel_adjustment": (getattr(data, "attrs", {}) or {}).get(
            "trading_radar_adjusted_panel_adjustment"
        ),
        "adjusted_panel_feed": (getattr(data, "attrs", {}) or {}).get(
            "trading_radar_adjusted_panel_feed"
        ),
        "adjusted_panel_symbols": (getattr(data, "attrs", {}) or {}).get(
            "trading_radar_adjusted_panel_symbols", []
        ),
        "source_metadata_by_symbol": (getattr(data, "attrs", {}) or {}).get(
            "trading_radar_source_metadata_by_symbol", {}
        ),
        "feed_retrieved_at_utc": (getattr(data, "attrs", {}) or {}).get(
            "trading_radar_feed_retrieved_at_utc", {}
        ),
        "run_id": os.environ.get("GITHUB_RUN_ID"),
        "as_of_date": session_cutoff.isoformat(),
        "xnys_session": session_cutoff.isoformat(),
        "risk_session": risk_session_cutoff.isoformat(),
        "precious_metals_sessions": {
            symbol: cutoff.isoformat()
            for symbol, cutoff in precious_metals_session_cutoffs.items()
        },
        "data": data.sort_index().sort_index(axis=1).to_json(
            orient="split", date_format="iso", double_precision=15
        ),
    }
    snapshot_sha256 = hashlib.sha256(
        json.dumps(snapshot_payload, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    ).hexdigest()
    snapshot_source = str(snapshot_payload.get("source") or "NICHT VERFÜGBAR")
    data.attrs["trading_radar_market_snapshot_sha256"] = snapshot_sha256
    data.attrs["trading_radar_market_snapshot_assembled_at_utc"] = snapshot_clock.isoformat()
    try:
        from trading_radar_data_registry import get_registry
        registry = get_registry()
        if registry is not None:
            stored = registry.record(
                "trading_radar:canonical_market_snapshot", snapshot_payload,
                source=snapshot_source, series_id="TRADING_RADAR_MARKET_SNAPSHOT",
                observation_date=session_cutoff.isoformat(), status="REAL",
                raw_payload={"dataframe_json": snapshot_payload["data"]},
                metadata={"snapshot_sha256": snapshot_sha256,
                          "run_id": os.environ.get("GITHUB_RUN_ID"),
                          "as_of_date": session_cutoff.isoformat(),
                          "assembled_at_utc": snapshot_clock.isoformat(),
                          "source_metadata_by_symbol": snapshot_payload["source_metadata_by_symbol"],
                          "feed_retrieved_at_utc": snapshot_payload["feed_retrieved_at_utc"],
                          "xnys_session": session_cutoff.isoformat(),
                          "risk_session": risk_session_cutoff.isoformat(),
                          "precious_metals_sessions": {
                              symbol: cutoff.isoformat()
                              for symbol, cutoff in precious_metals_session_cutoffs.items()
                          }},
            )
            if stored.get("status") == "CONFLICT":
                raise RuntimeError(f"Canonical market snapshot conflict: {stored}")
    except Exception as exc:
        return report_text, [f"Canonicales Datenregister: Markt-Snapshot konnte nicht unveränderlich registriert werden: {type(exc).__name__}: {exc}"]

    # Preserve the shared adapter's rejection map. A rejected symbol stays
    # unavailable in every report field; no per-symbol retry may bypass it.
    market_rejections = {}
    for item in (getattr(data, "attrs", {}) or {}).get(
        "trading_radar_market_symbols_rejected", []
    ) or []:
        try:
            rejected_symbol, rejected_reason = item
        except (TypeError, ValueError):
            continue
        market_rejections[str(rejected_symbol).strip()] = str(rejected_reason).strip() or "REJECTED"

    def _series_for_fields(symbol, fields):
        """Extract one ticker series from the immutable shared multi-provider snapshot."""
        try:
            frame = data
            values = None
            if isinstance(frame.columns, pd.MultiIndex):
                for field in fields:
                    candidate = None
                    if (symbol, field) in frame.columns:
                        candidate = frame[(symbol, field)]
                    elif (field, symbol) in frame.columns:
                        candidate = frame[(field, symbol)]
                    if candidate is not None:
                        candidate = pd.to_numeric(candidate, errors="coerce").dropna()
                        if not candidate.empty:
                            values = candidate
                            break
            else:
                for field in fields:
                    if field in frame:
                        candidate = pd.to_numeric(frame[field], errors="coerce").dropna()
                        if not candidate.empty:
                            values = candidate
                            break
            if values is None or len(values) < 2:
                return None
            values = values.copy()
            parsed_index = pd.to_datetime(values.index, errors="coerce")
            if isinstance(parsed_index, pd.DatetimeIndex) and parsed_index.tz is not None:
                parsed_index = parsed_index.tz_localize(None)
            values.index = pd.DatetimeIndex(parsed_index).normalize()
            values = values[~values.index.isna()].sort_index()
            values = values[~values.index.duplicated(keep="last")]
            symbol_cutoff = precious_metals_session_cutoffs.get(symbol, session_cutoff)
            values = values[values.index.date <= symbol_cutoff]
            return values
        except (KeyError, TypeError, ValueError, AttributeError, OverflowError):
            return None

    # The corporate-action-adjusted panel is a single Alpaca Adjustment.ALL
    # request. Yahoo Close is never a substitute for its adjusted ETF series.
    series_source_by_symbol = {
        symbol: "Alpaca Adjustment.ALL"
        for symbol in ("SPY", "XLB", "XLC", "XLE", "XLF", "XLI",
                       "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY")
    }

    _UNADJUSTED_CLOSE_SYMBOLS = {
        "^GSPC", "^IXIC", "^RUT", "^VIX", "DX-Y.NYB", "^TNX", "UUP",
        # Futures are not corporate-action adjusted. Their canonical market
        # observation is the provider's actual Close, never an ETF proxy.
        "GC=F", "SI=F", "PL=F", "PA=F",
    }

    def series_for(symbol):
        fields = (
            ("Close", "Adj Close")
            if symbol in _UNADJUSTED_CLOSE_SYMBOLS
            else ("Adj Close", "Close")
        )
        return _series_for_fields(symbol, fields)

    _xnys_session_dates_cache = None

    def adjusted_series_for(symbol):
        # Strict contract: never substitute raw Close for a missing Adj Close.
        # Only actual XNYS sessions are eligible for sector RS and breadth.
        nonlocal _xnys_session_dates_cache
        values = _series_for_fields(symbol, ("Adj Close",))
        if values is None:
            return None
        numeric = pd.to_numeric(values, errors="coerce")
        # A positive infinity is numeric and > 0, but it is not a valid
        # market observation. Exclude every non-finite/non-positive value
        # before either the SPY inner join or the ETF-specific SMA50 cohort.
        numeric = numeric[numeric.map(
            lambda value: bool(pd.notna(value))
            and math.isfinite(float(value))
            and float(value) > 0
        )]
        if numeric.empty:
            return None
        if _xnys_session_dates_cache is None:
            import exchange_calendars as xc
            calendar = xc.get_calendar("XNYS")
            raw_index = pd.DatetimeIndex(pd.to_datetime(data.index, errors="coerce"))
            if raw_index.tz is not None:
                raw_index = raw_index.tz_localize(None)
            first_data_date = raw_index.min()
            start = (
                first_data_date.date().isoformat()
                if not pd.isna(first_data_date)
                else numeric.index[0].date().isoformat()
            )
            end = session_cutoff.isoformat()
            schedule = calendar.schedule.loc[start:end]
            _xnys_session_dates_cache = set(
                pd.Timestamp(value).date() for value in schedule.index
            )
        numeric = numeric[
            [value.date() in _xnys_session_dates_cache for value in numeric.index]
        ]
        return numeric if not numeric.empty else None

    def latest(symbol, *, require_session=False, cutoff=None):
        values = series_for(symbol)
        expected_date = cutoff if cutoff is not None else (
            precious_metals_session_cutoffs.get(symbol, session_cutoff)
            if require_session else None
        )
        try:
            if values is None or values.empty:
                return None
            if expected_date is not None:
                # Risk instruments may have a newer XNYS bar than the common
                # VIX/ICE risk cutoff (e.g. after an early close). Select the
                # exact requested session, not the last row of the broader
                # XNYS-filtered series; a later bar must neither mask nor
                # replace the valid common-risk-session observation.
                target_date = pd.Timestamp(expected_date).normalize()
                if target_date not in values.index:
                    return None
                return float(values.loc[target_date])
            return float(values.iloc[-1])
        except (ValueError, TypeError, IndexError, KeyError):
            return None

    def pct(symbol, periods, *, require_session=False):
        values = series_for(symbol)
        if require_session and (
            values is None or values.empty or values.index[-1].date() != session_cutoff
        ):
            return None
        if values is None or len(values) <= periods:
            return None
        try:
            base = float(values.iloc[-1-periods])
            return (float(values.iloc[-1]) / base - 1) * 100 if base else None
        except (ValueError, TypeError, ZeroDivisionError):
            return None

    def fmt(value, suffix=""):
        return f"{value:+.2f}{suffix}" if value is not None else "NICHT VERFÜGBAR"

    now = snapshot_clock.replace(microsecond=0).isoformat()
    adjusted_source_summary = "Alpaca Adjustment.ALL / IEX (ein gemeinsamer 12-Symbol-Panelabruf)"
    lines = [
        "",
        "**Live-Marktbelege (verifizierte Schlusskurse; keine Prognose):**",
        f"- Datenstand UTC: {now}",
        "- Snapshot-Vertrag: 2; Edelmetall-Futures: GC=F, SI=F, PL=F, PA=F.",
        f"- Gemeinsamer abgeschlossener Datenstichtag {session_cutoff.isoformat()}.",
        (
            f"- Marktdaten-Snapshot: Quelle={snapshot_source}; "
            f"Abruf-UTC={snapshot_clock.isoformat()}; "
            f"XNYS-Stichtag={session_cutoff.isoformat()}; "
            f"VIX/DXY-Stichtag={risk_session_cutoff.isoformat()}; "
            f"COMEX-Stichtag={comex_session_cutoff.isoformat()}; "
            f"NYMEX-Stichtag={nymex_session_cutoff.isoformat()}; "
            f"SHA256={snapshot_sha256}"
        ),
    ]
    for symbol, label in (("^GSPC", "S&P 500"), ("^IXIC", "Nasdaq Composite"), ("^RUT", "Russell 2000")):
        close = latest(symbol, require_session=True)
        r1 = pct(symbol, 21, require_session=True)
        r3 = pct(symbol, 63, require_session=True)
        rejected_reason = market_rejections.get(symbol)
        if rejected_reason in {"SOURCE_CONFLICT", "YF_SOURCE_CLOSE_CONFLICT"}:
            reason = "SOURCE_CONFLICT"
        elif close is None:
            reason = "NO_EXACT_SESSION_OR_NO_DATA"
        elif r1 is None or r3 is None:
            reason = "INSUFFICIENT_VALID_HISTORY"
        else:
            reason = "NONE"
        if rejected_reason in {"SOURCE_CONFLICT", "YF_SOURCE_CLOSE_CONFLICT"}:
            reason = "SOURCE_CONFLICT"
        status = "AVAILABLE" if close is not None and r1 is not None and r3 is not None else (
            "SOURCE_CONFLICT" if rejected_reason in {"SOURCE_CONFLICT", "YF_SOURCE_CLOSE_CONFLICT"} else "PARTIAL_OR_UNAVAILABLE"
        )
        close_text = f"{close:.2f}" if close is not None else "NICHT VERFÜGBAR"
        reason_detail = (
            "YF_SOURCE_CLOSE_CONFLICT (Datenlücke: widersprüchliche Yahoo-Beobachtungen; keine Auswahl eines Endpunkts)"
            if rejected_reason == "YF_SOURCE_CLOSE_CONFLICT" else
            "NO_EXACT_SESSION_OR_NO_DATA (Datenlücke: kein Kurs exakt am gemeinsamen Stichtag)"
            if reason == "NO_EXACT_SESSION_OR_NO_DATA" else reason
        )
        r1_text = f"{r1:+.2f}%" if r1 is not None else f"NICHT VERFÜGBAR (Grund={reason_detail})"
        r3_text = f"{r3:+.2f}%" if r3 is not None else f"NICHT VERFÜGBAR (Grund={reason_detail})"
        lines.append(
            f"- Index {label} ({symbol}): "
            f"{'NICHT VERFÜGBAR' if close is None else 'letzter Schluss ' + close_text}; "
            f"1M {r1_text}; "
            f"3M {r3_text}; Datenstichtag: {session_cutoff.isoformat()}; "
            f"Quelle: Yahoo Finance ({symbol}); Status: {status}; Grund: {reason}."
        )
    vix = latest("^VIX", cutoff=risk_session_cutoff)
    dxy = latest("DX-Y.NYB", cutoff=risk_session_cutoff)
    # Temporary spot-DXY defaults are replaced below after spot DXY and the
    # separately labelled UUP ETF proxy have been evaluated.
    dxy_descriptor, dxy_unit = "DXY (DX-Y.NYB)", "Indexpunkte"
    dxy_source_symbol = "DX-Y.NYB" if dxy is not None else None
    tnx_raw, tlt = latest("^TNX", cutoff=risk_session_cutoff), pct("TLT", 21, require_session=True)
    tnx = (tnx_raw / 10.0 if abs(tnx_raw) >= 10.0 else tnx_raw) if tnx_raw is not None else None
    tnx_observation_date = (
        risk_session_cutoff.isoformat() if tnx_raw is not None
        else "NICHT VERFÜGBAR"
    )
    # Precious-metal futures are part of the same frozen Yahoo market panel
    # as every other live market instrument. Publish only the exact completed
    # contract-specific exchange cutoff observation; never carry a prior session forward.
    for symbol, label in (
        ("GC=F", "Gold Future"), ("SI=F", "Silber Future"),
        ("PL=F", "Platin Future"), ("PA=F", "Palladium Future"),
    ):
        close = latest(symbol, require_session=True)
        rejected_reason = market_rejections.get(symbol)
        valid_close = bool(
            close is not None and math.isfinite(float(close)) and float(close) > 0
            and rejected_reason not in {"SOURCE_CONFLICT", "YF_SOURCE_CLOSE_CONFLICT"}
        )
        exchange_calendar = "COMEX" if symbol in {"GC=F", "SI=F"} else "NYMEX"
        metal_session_cutoff = precious_metals_session_cutoffs[symbol]
        if valid_close:
            lines.append(
                f"- {label} ({symbol}) bei {close:.2f} USD | Quelle: Yahoo Finance ({symbol}); "
                f"Abrufzeit: {now}; Datenstichtag: {metal_session_cutoff.isoformat()}; "
                f"Einheit: USD je Feinunze; Status: AVAILABLE; Instrument: Futures-Kontrakt; Börsenkalender: {exchange_calendar}."
            )
        else:
            reason = (
                "SOURCE_CONFLICT" if rejected_reason in {"SOURCE_CONFLICT", "YF_SOURCE_CLOSE_CONFLICT"}
                else "INVALID_PRICE" if close is not None
                else "NO_EXACT_SESSION_OR_NO_DATA"
            )
            lines.append(
                f"- {label} ({symbol}): NICHT VERFÜGBAR | Quelle: Yahoo Finance ({symbol}); "
                f"Abrufzeit: {now}; erwarteter Datenstichtag: {metal_session_cutoff.isoformat()}; "
                f"Status: {reason}; Börsenkalender: {exchange_calendar}; keine Ersatznotierung."
            )

    lines.extend([
        (
            f"- Volatilität VIX: {vix:.2f} | Quelle: Yahoo Finance (^VIX); Abrufzeit: {now}; "
            f"Datenstichtag: {risk_session_cutoff.isoformat()}; Einheit: Indexpunkte; "
            "Verzögerung: Tages-Schlusskurs."
        ) if vix is not None else "- Volatilität VIX: NICHT VERFÜGBAR.",
        (
            f"- Dollar-Proxy {dxy_descriptor}: {dxy:.2f} | Quelle: Yahoo Finance ({dxy_source_symbol}); "
            f"Abrufzeit: {now}; Datenstichtag: {risk_session_cutoff.isoformat()}; "
            f"Einheit: {dxy_unit}; Verzögerung: Tages-Schlusskurs."
        ) if dxy is not None else "- Dollar-Proxy: NICHT VERFÜGBAR.",
        (
            f"- US-10J-Rendite (^TNX): {tnx:.2f}% | Quelle: Yahoo Finance (^TNX); "
            f"Abrufzeit: {now}; Datenstichtag: {tnx_observation_date}; Einheit: %; "
            "Verzögerung: Tages-Schlusskurs; keine Intraday-Aktualität im gelieferten Snapshot."
        ) if tnx is not None else "- US-10J-Rendite (^TNX): NICHT VERFÜGBAR.",
        (
            f"- Anleihe-ETF TLT 1M: {fmt(tlt, '%')} | Datenstichtag: {session_cutoff.isoformat()}."
        ) if tlt is not None else "- Anleihe-ETF TLT 1M: NICHT VERFÜGBAR.",
    ])

    # The canonical executive rates field is the one formal US-10Y
    # observation. The live snapshot carries a machine-readable duplicate for
    # cross-section consistency; the report gate treats that marked snapshot
    # row as evidence, not as a second independent Treasury observation.
    rates_line_value = (
        f"US-10J-Rendite (^TNX): {tnx:.2f}% | Quelle: Yahoo Finance (^TNX); "
        f"Abrufzeit: {now}; Datenstichtag: {tnx_observation_date}; Einheit: %; "
        "Verzögerung: Tages-Schlusskurs."
        if tnx is not None else
        f"US-10J-Rendite (^TNX): NICHT VERFÜGBAR | Quelle: Yahoo Finance (^TNX); "
        f"Abrufzeit: {now}; Datenstichtag: {tnx_observation_date}; Einheit: %; "
        "Verzögerung: Tages-Schlusskurs."
    )
    rates_pattern = re.compile(
        r"(?im)^(?P<prefix>[ \t]*(?:[-*•][ \t]*)?(?:\*\*)?Zinsen/Renditen(?:\*\*)?[ \t]*:[ \t]*)[^\r\n]*$"
    )
    rates_matches = list(rates_pattern.finditer(report_text))
    if len(rates_matches) == 1:
        match = rates_matches[0]
        # Preserve the complete existing curve / real-yield line. The live
        # ^TNX observation is appended as a marked, idempotent suffix; the
        # downstream source-bound reducer remains responsible for selecting
        # the single canonical nominal US-10Y value.
        existing_value = report_text[
            match.start("prefix") + len(match.group("prefix")):match.end()
        ].rstrip()
        # Reprocessing the same report must replace only our own prior suffix,
        # not append another live observation or disturb the source narrative.
        existing_value = re.sub(
            r"\s*\|\s*Live-Snapshot \(\^TNX\):.*$",
            "",
            existing_value,
            flags=re.IGNORECASE,
        ).rstrip()
        snapshot_rate_value = f"Live-Snapshot (^TNX): {rates_line_value}"
        combined_value = (
            f"{existing_value} | {snapshot_rate_value}"
            if existing_value else snapshot_rate_value
        )
        report_text = (
            report_text[:match.start()] + match.group("prefix")
            + combined_value + report_text[match.end():]
        )
    elif not rates_matches:
        regime_line = re.search(
            r"(?im)^[ \t]*(?:[-*•][ \t]*)?(?:\*\*)?Marktregime(?:\*\*)?[ \t]*:[^\r\n]*$",
            report_text,
        )
        if regime_line:
            insertion_at = regime_line.end()
        else:
            breadth_line = re.search(
                r"(?im)^[ \t]*(?:[-*•][ \t]*)?(?:\*\*)?(?:Indizes/Marktbreite|Indizes und Marktbreite)(?:\*\*)?[ \t]*:[^\r\n]*$",
                report_text,
            )
            macro_heading = re.search(
                r"(?im)^[ \t]*(?:#{1,6}[ \t]*)?MAKROPHASE[ \t]*:?[ \t]*$",
                report_text,
            )
            section_two = re.search(
                r"(?im)^[ \t]*(?:#{1,6}[ \t]*)?2[ \t]*[.·][ \t]*",
                report_text,
            )
            anchor = breadth_line or macro_heading or section_two
            if anchor is None:
                return report_text, ["Markt-Snapshot vorhanden, aber kanonische Zinsen/Renditen-Einfügeposition fehlt."]
            insertion_at = anchor.end() if breadth_line else anchor.start()
        report_text = (
            report_text[:insertion_at] + "\nZinsen/Renditen: "
            + rates_line_value + "\n" + report_text[insertion_at:]
        )
    else:
        return report_text, [
            f"Markt-Snapshot nicht veröffentlicht: Zinsen/Renditen-Zeile ist nicht eindeutig (Anzahl={len(rates_matches)})."
        ]

    # Market breadth A+C: every sector ETF uses its own 50 valid adjusted
    # closes. Current coverage is independent per ETF; historical changes use
    # the exact XNYS reference session and an identical valid cohort at both ends.
    sector_etfs = ["XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY"]
    adjusted_sector_series = {
        symbol: adjusted_series_for(symbol) for symbol in sector_etfs
    }
    reference_dates = _xnys_reference_session_dates(session_cutoff, (5, 10))
    current_flags = {}
    historical_flags = {lookback: {} for lookback in (5, 10)}

    def sma50_state(series, endpoint):
        if series is None or endpoint is None:
            return None
        endpoint_mask = series.index.date == endpoint
        endpoint_rows = series.loc[endpoint_mask]
        if endpoint_rows.empty:
            return None
        history = series.loc[series.index.date <= endpoint]
        if len(history) < 50:
            return None
        close_value = float(endpoint_rows.iloc[-1])
        last_50 = history.iloc[-50:]
        if len(last_50) != 50 or not last_50.map(
            lambda value: pd.notna(value) and float(value) > 0
        ).all():
            return None
        sma_value = float(last_50.mean())
        if not (pd.notna(close_value) and close_value > 0 and pd.notna(sma_value) and sma_value > 0):
            return None
        return close_value > sma_value

    for symbol, values in adjusted_sector_series.items():
        current_state = sma50_state(values, session_cutoff)
        if current_state is not None:
            current_flags[symbol] = current_state
        for lookback in (5, 10):
            historical_state = sma50_state(values, reference_dates.get(lookback))
            if historical_state is not None:
                historical_flags[lookback][symbol] = historical_state

    current_valid = len(current_flags)
    current_above = sum(current_flags.values())
    breadth_sources = sorted({
        series_source_by_symbol.get(symbol, "Yahoo Finance Adj Close")
        for symbol in current_flags
    })
    breadth_missing_symbols = sorted(set(sector_etfs) - set(current_flags))
    breadth_observation = {
        "above": current_above,
        "valid": current_valid,
        "universe": len(sector_etfs),
        "coverage": f"{current_valid}/{len(sector_etfs)}",
        "date": session_cutoff.isoformat(),
        "source": " + ".join(breadth_sources) if breadth_sources else "NICHT VERFÜGBAR",
        "status": "COMPLETE" if current_valid == len(sector_etfs) else (
            "PARTIAL" if current_valid else "UNAVAILABLE"
        ),
        "missing_symbols": breadth_missing_symbols,
    }
    breadth_observation_text = (
        f"SMA50-Sektorbreite: {current_above}/{current_valid} gültige ETFs über SMA50; "
        f"Universum={len(sector_etfs)}; Coverage={current_valid}/{len(sector_etfs)}; "
        f"Quelle={breadth_observation['source']}; SMA50: {current_above}/{current_valid}; "
        f"XNYS-Stichtag={session_cutoff.isoformat()}; Status={breadth_observation['status']}; "
        f"nicht abgedeckt={','.join(breadth_missing_symbols) if breadth_missing_symbols else 'KEINE'}."
    )
    breadth_summary = {
        50: {
            "above": current_above,
            "total": current_valid,
            "universe": len(sector_etfs),
            "coverage": f"{current_valid}/11",
            "cutoff": session_cutoff.isoformat(),
            "deltas": {},
        }
    }
    for lookback in (5, 10):
        cohort = set(current_flags).intersection(historical_flags[lookback])
        if cohort:
            now_count = sum(current_flags[symbol] for symbol in cohort)
            then_count = sum(historical_flags[lookback][symbol] for symbol in cohort)
            breadth_summary[50]["deltas"][lookback] = {
                "current_above": now_count,
                "reference_above": then_count,
                "total": len(cohort),
                "current_percentage": now_count / len(cohort) * 100.0,
                "reference_percentage": then_count / len(cohort) * 100.0,
                "count": now_count - then_count,
                "percentage_points": (now_count - then_count) / len(cohort) * 100.0,
                "reference_date": (
                    reference_dates[lookback].isoformat()
                    if reference_dates.get(lookback) is not None else None
                ),
            }
        else:
            breadth_summary[50]["deltas"][lookback] = None

    def breadth_delta_text(lookback):
        delta = breadth_summary[50]["deltas"][lookback]
        if delta is None:
            reference = reference_dates.get(lookback)
            ref_text = reference.isoformat() if reference is not None else "NICHT VERFÜGBAR"
            return f"{lookback}S NICHT VERFÜGBAR (Referenz {ref_text}; Kohorte 0/11)"
        return (
            f"{lookback}S aktuell {delta['current_above']} von {delta['total']} "
            f"gültigen Kohorten-ETFs ({delta['current_percentage']:.1f}%) "
            f"am XNYS-Stichtag {session_cutoff.isoformat()} vs. Referenz "
            f"{delta['reference_above']} von {delta['total']} "
            f"({delta['reference_percentage']:.1f}%) am XNYS-Referenzstichtag "
            f"{delta['reference_date']}; Δ {delta['count']:+d}/{delta['total']} "
            f"({delta['percentage_points']:+.1f} Prozentpunkte; identische Kohorte "
            f"{delta['total']}/11)"
        )

    current_ratio_text = (
        f"{current_above} von {current_valid} gültigen ETFs über SMA50 "
        f"({current_above / current_valid * 100.0:.1f}%)"
        if current_valid else "NICHT VERFÜGBAR (keine gültigen ETFs)"
    )
    if current_valid < len(sector_etfs):
        lines.append(
            f"- WARNUNG Marktbreite: Adj-Close-Coverage {current_valid}/11 am aktuellen "
            "XNYS-Stichtag; ETFs ohne gültigen aktuellen Adj Close bleiben unberücksichtigt."
        )
    latest_sector_dates = [
        values.index[-1].date()
        for values in adjusted_sector_series.values()
        if values is not None and not values.empty
    ]
    if latest_sector_dates and (session_cutoff - max(latest_sector_dates)).days > 7:
        lines.append(
            f"- WARNUNG Marktbreite: letzter gültiger Sektor-Adj-Close "
            f"{max(latest_sector_dates).isoformat()} liegt mehr als 7 Kalendertage "
            f"vor dem erwarteten XNYS-Stichtag {session_cutoff.isoformat()}."
        )
    lines.append(
        f"- Marktbreite-Proxy: {current_above} von {current_valid} gültigen "
        f"Sektor-ETFs über eigenem SMA50; Coverage {current_valid}/11."
        if current_valid else
        "- Marktbreite-Proxy: NICHT VERFÜGBAR; Coverage 0/11."
    )
    # The report gate reads one structured SMA50 numerator/denominator from
    # the marked snapshot; the full provenance row remains in the canonical
    # Market-First field below.
    lines.append(
        f"- Marktbreite Sektor-ETFs SMA50: {current_above}/{current_valid}; XNYS-Stichtag={session_cutoff.isoformat()}; "
        f"Universum={len(sector_etfs)}; Coverage={current_valid}/{len(sector_etfs)}; "
        f"Quelle={breadth_observation['source']}; Status={breadth_observation['status']}."
        if current_valid else
        f"- Marktbreite Sektor-ETFs SMA50: NICHT VERFÜGBAR; XNYS-Stichtag={session_cutoff.isoformat()}; "
        f"Universum={len(sector_etfs)}; Coverage=0/{len(sector_etfs)}; "
        f"Quelle={breadth_observation['source']}; Status=UNAVAILABLE."
    )

    # S&P 500 comparison remains descriptive. It uses exact XNYS endpoints
    # and never feeds an operational gate.
    sp_values = series_for("^GSPC")
    sp_cutoff_value = None
    if sp_values is not None:
        exact_current = sp_values.loc[sp_values.index.date == session_cutoff]
        if not exact_current.empty:
            sp_cutoff_value = sp_values.loc[sp_values.index.date <= session_cutoff]
    if sp_cutoff_value is not None and not sp_cutoff_value.empty:
        sp_returns = {}
        for lookback in (5, 10):
            ref_date = reference_dates.get(lookback)
            current_row = sp_cutoff_value.loc[sp_cutoff_value.index.date == session_cutoff]
            ref_row = sp_cutoff_value.loc[sp_cutoff_value.index.date == ref_date] if ref_date else None
            if current_row is not None and not current_row.empty and ref_row is not None and not ref_row.empty:
                base = float(ref_row.iloc[-1])
                current = float(current_row.iloc[-1])
                sp_returns[lookback] = (current / base - 1) * 100.0 if base > 0 else None
            else:
                sp_returns[lookback] = None
        lines.append(
            f"- S&P-500-Trendstruktur (Stichtag {session_cutoff.isoformat()}): "
            f"5S {fmt(sp_returns[5], '%')}, 10S {fmt(sp_returns[10], '%')}."
        )
        divergence = []
        directions = {}
        for lookback in (5, 10):
            delta = breadth_summary[50]["deltas"][lookback]
            ret = sp_returns[lookback]
            if delta is None or ret is None:
                divergence.append(f"{lookback}S nicht beurteilbar")
                directions[lookback] = None
                continue
            opposite = (ret > 0 and delta["count"] < 0) or (ret < 0 and delta["count"] > 0)
            directions[lookback] = opposite
            direction_text = "gegenläufig" if opposite else "nicht gegenläufig"
            divergence.append(
                f"{lookback}S: S&P {ret:+.2f}%, Marktbreite {delta['count']:+d}/{delta['total']} "
                f"({delta['percentage_points']:+.1f} Prozentpunkte), {direction_text}"
            )
        if directions[5] is True and directions[10] is True:
            duration = "gegenläufig über beide geprüften Horizonte (5 und 10 Sitzungen)"
        elif directions[5] is True or directions[10] is True:
            duration = "gegenläufig nur in einem der geprüften Horizonte (5 oder 10 Sitzungen)"
        elif directions[5] is False and directions[10] is False:
            duration = "in beiden geprüften Horizonten keine Gegenläufigkeit"
        else:
            duration = "Dauer nicht vollständig beurteilbar"
        lines.append(
            "- S&P-500-/SMA50-Marktbreitenvergleich (deskriptiv, kein Signal; "
            + duration + "): " + "; ".join(divergence) + "."
        )
    else:
        lines.append(
            "- S&P-500-Trendstruktur/Divergenz: NICHT VERFÜGBAR "
            "(kein S&P-500-Schlusskurs exakt am aktuellen XNYS-Stichtag)."
        )

    # Rebuild Market-First index/risk fields from the same observation records
    # used by the live snapshot. Do not retain stale model-generated VIX/DXY
    # dates or duplicate index/breadth prose alongside the canonical snapshot.
    canonical_market_items = []
    for item in lines:
        if item.startswith(("- Index ", "- Volatilität VIX:", "- Dollar-Proxy DXY:", "- Anleihe-ETF ")):
            canonical_market_items.append(item.lstrip("- ").rstrip(". "))
    canonical_market_items.append(
        breadth_observation_text + " 5S-/10S-Dynamik: "
        + breadth_delta_text(5) + "; " + breadth_delta_text(10)
    )
    canonical_market_field = "; ".join(canonical_market_items)
    risk_cutoff_date = pd.Timestamp(risk_session_cutoff).date().isoformat()

    def _rebuild_market_field(match):
        body = match.group(2)
        brief_match = re.search(
            r"(?is)(Kurzbegründung\s*:\s*.*?)(?=;?\s*(?:Indizes und Marktbreite|Index\s+S&P\s+500|Volatilität VIX|Dollar-Proxy DXY)\b|$)",
            body,
        )
        brief = brief_match.group(1).strip(" ;.") if brief_match else ""
        value = (brief + "; " if brief else "") + canonical_market_field
        return match.group(1) + value

    report_text = re.sub(
        r"(?im)^(\s*(?:[-*•]\s*)?(?:\*\*)?Indizes/Marktbreite(?:\*\*)?\s*:\s*)([^\r\n]*)$",
        _rebuild_market_field,
        report_text,
    )
    report_text = re.sub(
        r"(?im)^(\s*(?:[-*•]\s*)?(?:\*\*)?Indizes und Marktbreite(?:\*\*)?\s*:\s*)([^\r\n]*)$",
        lambda m: m.group(1) + canonical_market_field,
        report_text,
    )

    def _insert_executive_field_before_macro(text, field_line):
        macro_heading = re.search(
            r"(?im)^[ \t]*(?:#{1,6}[ \t]*)?MAKROPHASE[ \t]*:?[ \t]*$", text
        )
        section_two_heading = re.search(
            r"(?im)^[ \t]*(?:#{1,6}[ \t]*)?2[ \t]*[.·][ \t]*"
            r"(?:Relative Stärke und Kapitalrotation|Thesen-Update)\b[^\r\n]*$", text
        )
        anchor = macro_heading or section_two_heading
        if anchor is None:
            return None
        return text[:anchor.start()].rstrip() + "\n" + field_line + "\n\n" + text[anchor.start():]

    # Gemini may omit the two mandatory Market-First fields entirely. They are
    # deterministic renderings of the just-built source observations, so add
    # them when absent; never leave the gates dependent on model compliance.
    breadth_field_pattern = re.compile(
        r"(?im)^[ \t]*(?:[-*•][ \t]*)?(?:\*\*)?(?:Indizes/Marktbreite|Indizes und Marktbreite)(?:\*\*)?[ \t]*:"
    )
    breadth_field_matches = list(breadth_field_pattern.finditer(report_text))
    if len(breadth_field_matches) == 0:
        inserted = _insert_executive_field_before_macro(
            report_text, "Indizes/Marktbreite: " + canonical_market_field
        )
        if inserted is None:
            return report_text, ["Markt-Snapshot vorhanden, aber Einfügeposition für Indizes/Marktbreite fehlt."]
        report_text = inserted
    elif len(breadth_field_matches) > 1:
        # Gemini can emit both legacy labels for the same market field. The
        # values above have already been rebuilt from this one immutable
        # snapshot, so retaining both copies would be duplication, not extra
        # evidence. Collapse them to one canonical field while preserving any
        # distinct Kurzbegründung prefix. Never choose between competing data:
        # the replacement contains only canonical_market_field.
        line_matches = []
        prefixes = []
        for match in breadth_field_matches:
            line_start = report_text.rfind("\n", 0, match.start()) + 1
            line_end = report_text.find("\n", match.end())
            if line_end < 0:
                line_end = len(report_text)
            raw_line = report_text[line_start:line_end]
            body = raw_line.split(":", 1)[1] if ":" in raw_line else ""
            prefix_match = re.match(
                r"(?is)\s*(Kurzbegründung\s*:\s*.*?)(?=;\s*(?:Index\s+|Volatilität\s+VIX|Dollar-Proxy\s+DXY|Anleihe-ETF|Marktbreite)\b|$)",
                body,
            )
            if prefix_match:
                prefix = prefix_match.group(1).strip(" ;.")
                if prefix and prefix not in prefixes:
                    prefixes.append(prefix)
            line_matches.append((line_start, line_end))
        indent_match = re.match(r"^[ \t]*", report_text[line_matches[0][0]:line_matches[0][1]])
        indent = indent_match.group(0) if indent_match else ""
        canonical_prefix = ("; ".join(prefixes) + "; ") if prefixes else ""
        replacement = indent + "Indizes/Marktbreite: " + canonical_prefix + canonical_market_field
        for index, (line_start, line_end) in reversed(list(enumerate(line_matches))):
            report_text = report_text[:line_start] + (replacement if index == 0 else "") + report_text[line_end:]

    risk_field_pattern = (
        r"(?im)^([ \t]*(?:[-*•]\s*)?(?:\*\*)?Dollar/Liquidität/Volatilität"
        r"(?:\*\*)?\s*:\s*)([^\r\n]*)$"
    )
    risk_field_matches = list(re.finditer(risk_field_pattern, report_text))
    if len(risk_field_matches) > 1:
        return report_text, [
            f"Markt-Snapshot nicht veröffentlicht: Dollar/Liquidität/Volatilität-Feld ist nicht eindeutig (Anzahl={len(risk_field_matches)})."
        ]
    if not risk_field_matches:
        dollar_risk_label = "DXY" if dxy_source_symbol == "DX-Y.NYB" else (
            "UUP (US-Dollar-ETF)" if dxy_source_symbol == "UUP" else "Dollarproxy"
        )
        risk_value = (
            f"VIX: {vix:.2f}" if vix is not None else "VIX: NICHT VERFÜGBAR"
        ) + "; " + (
            f"{dollar_risk_label}: {dxy:.2f}" if dxy is not None
            else "Dollarproxy: NICHT VERFÜGBAR"
        ) + "; gemeinsamer Datenstichtag: " + risk_cutoff_date
        inserted = _insert_executive_field_before_macro(
            report_text, "Dollar/Liquidität/Volatilität: " + risk_value
        )
        if inserted is None:
            return report_text, ["Markt-Snapshot vorhanden, aber Einfügeposition für Dollar/Liquidität/Volatilität fehlt."]
        report_text = inserted

    lines.append(
        f"- Quellen: Index-/Risikofelder gemäß Yahoo Finance; SPY/Sektor-ETFs: {adjusted_source_summary} "
        "(total-return-adjusted; Quelle je RS-Zeile)."
    )

    # M-07: only the canonical Zinsen/Renditen observation is a market source.
    # Thesis triggers, invalidation levels and other narrative percentages are
    # not observations and must never create a Treasury source conflict.
    for source_line in report_text.splitlines():
        canonical_rate_line = bool(re.match(
            r"(?i)^\s*(?:[-*•]\s*)?(?:\*\*)?Zinsen/Renditen(?:\*\*)?\s*:",
            source_line,
        ))
        # Also retain an explicitly labelled standalone Treasury observation
        # used by older report layouts; generic prose and thesis triggers remain
        # excluded because they do not begin with an observation label.
        legacy_explicit_observation = bool(re.match(
            r"(?i)^\s*(?:[-*•]\s*)?(?:10[- ]?jährige[rn]?\s+US[- ]?Treasury(?:[- ]?Rendite)?"
            r"|US[- ]?10Y(?:[- ]?Treasury)?(?:[- ]?Rendite)?"
            r"|10Y[- ]?US[- ]?Treasury)\s*[:=]",
            source_line,
        ))
        if not (canonical_rate_line or legacy_explicit_observation):
            continue
        # A mixed source row can contain a Yahoo ^TNX observation followed by
        # a separate FRED DGS10 observation. The generic Treasury label may
        # enclose the Yahoo value, so it must not be used to bind the first
        # number to the macro source. Prefer only values explicitly adjacent
        # to the FRED DGS10 identity whenever that identity occurs in the row.
        fred_identity_present = bool(re.search(r"(?i)(?<![A-Z0-9])FRED\s+DGS10(?![A-Z0-9])", source_line))
        if fred_identity_present:
            fred_value_patterns = (
                re.compile(
                    r"(?i)(?P<value>\d+(?:[,.]\d+)?)\s*%"
                    r"(?=\s*\(\s*(?:(?:Quelle|Source)\s*[:=]\s*)?FRED\s+DGS10(?![A-Z0-9]))"
                ),
                re.compile(
                    # A value after the series identity is accepted only when
                    # the report explicitly binds it with ":" or "=". A mere
                    # nearby percentage (e.g. CPI/Fed Funds later in the same
                    # row) is not sufficient source evidence.
                    r"(?i)(?<![A-Z0-9])FRED\s+DGS10(?![A-Z0-9])"
                    # The report's explicit nominal-series label may sit
                    # between the FRED identity and its bound value:
                    # "FRED DGS10 (US10Y_NOMINAL): 5.0800%".
                    # Accept only this exact instrument identity; a foreign or
                    # real-yield identity must remain unbound and fail closed.
                    r"(?:\s*\(\s*US10Y_NOMINAL\s*\))?"
                    r"\s*[:=]\s*(?P<value>\d+(?:[,.]\d+)?)\s*%"
                ),
            )
            fred_matches = []
            for pattern_index, pattern in enumerate(fred_value_patterns):
                for candidate in pattern.finditer(source_line):
                    if pattern_index == 0:
                        # The value-before-identity form is valid only when
                        # it follows an explicit US-10Y Treasury label, or is
                        # the first item after a separator whose preceding
                        # segment identifies US-10Y or an already-bound FRED
                        # observation. A bare separator is not source evidence:
                        # CPI/Fed Funds percentages must never become Treasury.
                        prefix_before_value = source_line[:candidate.start()]
                        separator_depths = []
                        parenthesis_depth = 0
                        for character in prefix_before_value:
                            separator_depths.append(parenthesis_depth)
                            if character == "(":
                                parenthesis_depth += 1
                            elif character == ")":
                                parenthesis_depth = max(0, parenthesis_depth - 1)
                        separators = [
                            match for match in re.finditer(r"\s+/\s+|[;|]", prefix_before_value)
                            if separator_depths[match.start()] == 0
                        ]
                        last_separator = separators[-1] if separators else None
                        preceding_segment = (
                            prefix_before_value[last_separator.end():].strip()
                            if last_separator else prefix_before_value.strip()
                        )
                        treasury_label_expression = (
                            r"(?:US\s*[- ]?\s*10Y(?:\s*[- ]?Treasury)?"
                            r"(?:\s*[- ]?Yield)?|10Y\s*[- ]?US\s*[- ]?Treasury"
                            r"|10\s*[- ]?year\s+US\s+Treasury(?:\s+Yield)?"
                            r"|10\s*[- ]?jährig(?:er|e|en)?\s+US\s*[- ]?(?:Treasury|Rendite)"
                            r"|US\s*[- ]?10J\s*[- ]?Rendite)"
                        )
                        if preceding_segment:
                            # FRED DGS10 values may be rendered with a nested
                            # ticker alias, e.g.:
                            # "US-10J-Rendite (US 10Y Treasury Yield (^TNX)) bei".
                            # The ticker is descriptive metadata, not a second
                            # instrument identity. Remove only this exact nested
                            # ^TNX token before applying the bounded label check;
                            # do not strip arbitrary parenthetical context.
                            normalized_preceding_segment = re.sub(
                                r"(?i)\(\s*\^TNX\s*\)",
                                "",
                                preceding_segment,
                            )
                            # The German report renderer may append the canonical
                            # nominal-series alias as a nested parenthetical:
                            # "US-10J-Rendite (US 10Y Treasury Yield (US10Y_NOMINAL))".
                            # Remove only this exact descriptive alias before the
                            # bounded instrument-label check; the DGS10 identity
                            # and its value/provenance remain independently validated.
                            normalized_preceding_segment = re.sub(
                                r"(?i)\(\s*US\s+10Y\s+Treasury\s+Yield\s*"
                                r"\(\s*US10Y_NOMINAL\s*\)\s*\)",
                                "",
                                normalized_preceding_segment,
                            )
                            valid_fred_context = bool(re.search(
                                r"(?i)" + treasury_label_expression
                                + r"(?:\s*\([^)]*\))*"
                                + r"(?:\s+bei)?\s*[:=]?$",
                                normalized_preceding_segment,
                            ))
                        else:
                            # An empty segment after a separator is only
                            # meaningful when the preceding segment identifies
                            # US-10Y or an already-bound FRED observation.
                            previous_separator = separators[-2] if len(separators) >= 2 else None
                            previous_segment = (
                                prefix_before_value[
                                    previous_separator.end():last_separator.start()
                                ].strip()
                                if previous_separator and last_separator
                                else (
                                    prefix_before_value[:last_separator.start()].strip()
                                    if last_separator else ""
                                )
                            )
                            previous_treasury_label = (
                                re.search(
                                    r"(?i)" + treasury_label_expression,
                                    previous_segment,
                                )
                                if last_separator else None
                            )
                            previous_segment_values = list(re.finditer(
                                r"\d+(?:[,.]\d+)?\s*%",
                                previous_segment,
                            ))
                            previous_segment_has_treasury_label = False
                            if previous_treasury_label and len(previous_segment_values) <= 1:
                                # If the previous segment contains a percentage,
                                # it must be the value directly bound to the Treasury
                                # label. Intervening metric text (e.g. CPI) invalidates
                                # the context even when no separator was printed.
                                value_start = (
                                    previous_segment_values[0].start()
                                    if previous_segment_values else len(previous_segment)
                                )
                                if not previous_segment_values or value_start >= previous_treasury_label.end():
                                    between_label_and_value = previous_segment[
                                        previous_treasury_label.end():value_start
                                    ]
                                    outside_parentheses = []
                                    nested_depth = 0
                                    for character in between_label_and_value:
                                        if character == "(":
                                            nested_depth += 1
                                        elif character == ")" and nested_depth:
                                            nested_depth -= 1
                                        elif nested_depth == 0:
                                            outside_parentheses.append(character)
                                    binding_gap = "".join(outside_parentheses)
                                    previous_segment_has_treasury_label = bool(re.fullmatch(
                                        r"(?i)\s*(?:bei\s*)?[:=]?\s*",
                                        binding_gap,
                                    ))
                            previous_segment_is_already_bound_fred = bool(
                                last_separator
                                and any(
                                    prior_match.end() <= last_separator.start()
                                    for prior_match in fred_matches
                                )
                                and re.search(
                                    r"(?i)(?<![A-Z0-9])FRED\s+DGS10(?![A-Z0-9])",
                                    previous_segment,
                                )
                            )
                            valid_fred_context = bool(
                                previous_segment_has_treasury_label
                                or previous_segment_is_already_bound_fred
                            )
                        if not valid_fred_context:
                            continue
                    fred_matches.append(candidate)
            # Do not fall back to a generic Treasury match when a FRED identity
            # exists but no value can be bound to it. Keep the uncertainty
            # visible; M-07 remains the authority for release eligibility.
            seen_fred_spans = set()
            unique_fred_matches = []
            for match in fred_matches:
                if match.span() not in seen_fred_spans:
                    seen_fred_spans.add(match.span())
                    unique_fred_matches.append(match)
            fred_identity_count = len(re.findall(
                r"(?i)(?<![A-Z0-9])FRED\s+DGS10(?![A-Z0-9])",
                source_line,
            ))
            if fred_identity_count != len(unique_fred_matches) or len(unique_fred_matches) != 1:
                if fred_identity_count != len(unique_fred_matches):
                    reason = (
                        "nicht jede FRED-DGS10-Identität ist einem eigenen "
                        "Prozentwert eindeutig zugeordnet"
                    )
                else:
                    reason = (
                        "kein eindeutig zugehöriger Prozentwert ist lokal gebunden"
                        if not unique_fred_matches
                        else "mehrere Prozentwerte sind an FRED DGS10 gebunden"
                    )
                lines.append(
                    "- US-10Y-Makro-Quellenbindung: NICHT EINDEUTIG "
                    f"(FRED DGS10 ist in der Zinszeile genannt, aber {reason}; "
                    "keine Makro-Beobachtung erzeugt)."
                )
                continue
            match = unique_fred_matches[0]
            try:
                observed_value = float(match.group("value").replace(",", "."))
            except (TypeError, ValueError):
                lines.append(
                    "- US-10Y-Makro-Quellenbindung: NICHT EINDEUTIG "
                    "(der gebundene FRED-DGS10-Prozentwert ist nicht numerisch; "
                    "keine Makro-Beobachtung erzeugt)."
                )
                continue
            continue

    # FRED identity checks above are diagnostic-only. The production report
    # enrichment uses the macro source to complete only an explicitly
    # value-bound FRED observation, then compares it with the live ^TNX close.
    # Alternate values are not emitted as a second Makro/Live report row.

    groups = {
        "Indizes": [("^GSPC", "S&P 500"), ("^IXIC", "Nasdaq"), ("^RUT", "Russell 2000")],
        "Regionen": [("SPY", "USA"), ("VGK", "Europa"), ("EEM", "Emerging Markets"), ("EWJ", "Japan")],
        "Sektoren": [(x, SECTOR_ETF_LABELS.get(x, "Sektor-ETF")) for x in sector_etfs],
        "Anlageklassen": [("GLD", "Gold"), ("SLV", "Silber"), ("USO", "Öl"),
                          ("TLT", "US-Anleihen"), ("UUP", "US-Dollar"), ("BTC-USD", "Bitcoin")],
    }
    all_series = {sym: series_for(sym) for rows in groups.values() for sym, _ in rows}
    # Keep all comparison series available, but do not let 24/7 crypto bars or
    # a differently timed asset-class feed move the equity-session cutoff to a
    # Sunday/holiday. The expected matrix date comes from the completed NYSE
    # session calendar, not from an intersection of observed ticker histories.
    # Every row must have an actual observation on that date or show a data gap.
    all_series["^VIX"] = series_for("^VIX")
    all_series["DX-Y.NYB"] = series_for("DX-Y.NYB")
    all_series = {sym: ser for sym, ser in all_series.items() if ser is not None and not ser.empty}
    # The expected session is determined independently from the observed
    # ticker histories. Never let one stale core instrument move the whole
    # matrix backwards to an older date shared by every remaining series.
    # Each instrument is checked below for an actual observation on this
    # completed NYSE session; missing/stale rows remain explicit data gaps.
    common_cutoff = pd.Timestamp(session_cutoff) if session_cutoff is not None else None

    risk_cutoff = pd.Timestamp(risk_session_cutoff)
    risk_cutoff_date = risk_cutoff.date().isoformat()

    def close_at_risk_cutoff(symbol):
        series = all_series.get(symbol)
        if series is None or risk_cutoff is None:
            return None
        eligible = series.loc[series.index.date == risk_cutoff.date()]
        if eligible.empty:
            return None
        try:
            return float(eligible.iloc[-1])
        except (TypeError, ValueError):
            return None

    # VIX and the dollar proxy must be observed on their common completed
    # Cboe/ICE risk date, which can lag the completed XNYS session. Prefer
    # spot DXY; if unavailable, use UUP only as a separately labelled ETF
    # proxy. The ETF proxy is never relabelled as spot DXY.
    vix = close_at_risk_cutoff("^VIX")
    dxy = None
    dxy_source_symbol = None
    for candidate in ("DX-Y.NYB", "UUP"):
        candidate_value = close_at_risk_cutoff(candidate)
        if candidate_value is not None:
            dxy = candidate_value
            dxy_source_symbol = candidate
            break
    dxy_descriptors = {
        "DX-Y.NYB": ("DXY (DX-Y.NYB)", "Indexpunkte"),
        "UUP": ("UUP (US-Dollar-ETF)", "USD je Anteil"),
    }
    dxy_descriptor, dxy_unit = dxy_descriptors.get(
        dxy_source_symbol, ("Dollarproxy", "NICHT VERFÜGBAR")
    )
    risk_cutoff_date = risk_cutoff.date().isoformat()
    for index, line in enumerate(lines):
        if line.startswith("- Volatilität VIX:"):
            lines[index] = (
                f"- Volatilität VIX: {vix:.2f} | Quelle: Yahoo Finance (^VIX); Abrufzeit: {now}; "
                f"Datenstichtag: {risk_cutoff_date}; Einheit: Indexpunkte; Verzögerung: Tages-Schlusskurs."
                if vix is not None else "- Volatilität VIX: NICHT VERFÜGBAR (kein Kurs exakt am gemeinsamen Datenstichtag)."
            )
        elif line.startswith("- Dollar-Proxy"):
            lines[index] = (
                f"- Dollar-Proxy {dxy_descriptor}: {dxy:.2f} | Quelle: Yahoo Finance ({dxy_source_symbol}); "
                f"Abrufzeit: {now}; Datenstichtag: {risk_cutoff_date}; Einheit: {dxy_unit}; "
                "Verzögerung: Tages-Schlusskurs."
                if dxy is not None and dxy_source_symbol is not None
                else "- Dollar-Proxy: NICHT VERFÜGBAR (keine bestätigte Beobachtung am gemeinsamen Datenstichtag)."
            )
    # M-02's regime label is specifically anchored to the common completed
    # VIX/DXY observation date. The relative-strength matrix and sector breadth
    # retain their independent XNYS session cutoff.
    if risk_cutoff is not None:
        cutoff_date = risk_cutoff.date().isoformat()
        report_text = re.sub(
            r"(?im)^\s*Marktregime-Datenstichtag\s*:[^\r\n]*\n?", "", report_text
        )
        regime_heading = re.search(
            r"(?im)^\s*(?:[-*•]\s*)?(?:\*\*)?Marktregime(?:\*\*)?\s*:",
            report_text,
        )
        if regime_heading:
            line_end = report_text.find("\n", regime_heading.start())
            if line_end < 0:
                line_end = len(report_text)
            report_text = (
                report_text[:line_end] + "\nMarktregime-Datenstichtag: " + cutoff_date
                + report_text[line_end:]
            )
    # The report gate validates one canonical risk field. Remove only numeric
    # values explicitly attached to VIX/DXY, never adjacent prose or numbers.
    def enrich_risk_line(match):
        context = match.group(2)
        context = re.sub(
            r"(?i)Name nicht aufgelöst\s*\(VIX\)|Name nicht aufgeloest\s*\(VIX\)",
            "", context,
        )
        for instrument in ("VIX", "DXY", "Dollarproxy"):
            # Older Gemini text may carry the source ticker between the label
            # and its value (e.g. "DXY (DX-Y.NYB): 105.51"). Remove that whole
            # stale observation before inserting the single current, sourced
            # live value below; otherwise M-02 sees two competing DXY values.
            instrument_label = instrument
            if instrument == "DXY":
                instrument_label += r"(?:\s*\(DX-Y\.NYB\))?"
            context = re.sub(
                rf"(?i)(?<![A-Z0-9]){instrument_label}\s*(?:[:=]\s*)?(?:NICHT VERFÜGBAR|NICHT VERFUEGBAR|UNBEKANNT|FEHLT)",
                "", context,
            )
            context = re.sub(
                rf"(?i)(?<![A-Z0-9]){instrument_label}\s*(?:[:=]\s*|\s+)[+-]?\d+(?:[.,]\d+)?",
                "", context,
            )
        # Do not leave a dangling descriptor after stripping the stale
        # "US-Dollar-Index DXY (ticker): value" observation.
        context = re.sub(
            r"(?i)(?<![A-Z0-9])US-Dollar-Index(?=\s*(?:[;|,]|$))", "", context
        )
        context = re.sub(
            r"(?i)(?:[;|,]\s*)?gemeinsamer Datenstichtag\s*:\s*\d{4}-\d{2}-\d{2}",
            "", context,
        )
        context = re.sub(r"(?:\s*[;|,]\s*){2,}", "; ", context)
        context = re.sub(r"^[\s;|,]+|[\s;|,]+$", "", context).strip(" ;,.\t")
        facts = [f"VIX: {vix:.2f}" if vix is not None else "VIX: NICHT VERFÜGBAR"]
        dollar_risk_label = "DXY" if dxy_source_symbol == "DX-Y.NYB" else "Dollarproxy"
        facts.append(
            f"{dollar_risk_label}: {dxy:.2f}" if dxy is not None
            else f"Dollarproxy: NICHT VERFÜGBAR"
        )
        facts.append(
            "gemeinsamer Datenstichtag: " + risk_cutoff_date
        )
        joined = "; ".join(part for part in (context, "; ".join(facts)) if part)
        return match.group(1) + joined.rstrip(" .;") + "."

    risk_field_pattern = (
        r"(?im)^([ \t]*(?:[-*•]\s*)?(?:\*\*)?Dollar/Liquidität/Volatilität"
        r"(?:\*\*)?\s*:\s*)([^\r\n]*)$"
    )
    if re.search(risk_field_pattern, report_text):
        report_text = re.sub(risk_field_pattern, enrich_risk_line, report_text, count=1)
    sector_rs_results = {}
    matrix_lines = [
        "Relative-Stärke-Matrix (Adj Close; Sektoren = AdjClose_Sektor / AdjClose_SPY; "
        "1M=21 vorherige gemeinsame Sitzungen, 3M=63):"
    ]
    matrix_lines.append(
        f"Gemeinsamer Datenstichtag: {session_cutoff.isoformat()}T00:00:00+00:00 (XNYS)"
    )
    spy_adjusted = adjusted_series_for("SPY")

    for group, rows in groups.items():
        row_text = []
        if group == "Sektoren":
            matrix_lines.append("Sektoren (SPY-relative Verhältnis-RS):")
        else:
            matrix_lines.append(f"{group} (absolute Adj-Close-Performance):")
        for sym, label in rows:
            if group == "Sektoren":
                sector_adjusted = adjusted_series_for(sym)
                if sector_adjusted is None or spy_adjusted is None:
                    row_text.append(
                        f"{label} ({sym}) 1M-RS NICHT VERFÜGBAR; 3M-RS NICHT VERFÜGBAR "
                        "(Adj Close fehlt)"
                    )
                    continue
                common = sector_adjusted.index.intersection(spy_adjusted.index).sort_values()
                common = common[common.date <= session_cutoff]
                if common.empty or common[-1].date() != session_cutoff:
                    row_text.append(
                        f"{label} ({sym}) 1M-RS NICHT VERFÜGBAR; 3M-RS NICHT VERFÜGBAR "
                        "(kein aktueller gemeinsamer Adj-Close-Stichtag)"
                    )
                    continue
                sector_values = sector_adjusted.reindex(common).astype(float)
                spy_values = spy_adjusted.reindex(common).astype(float)
                if (sector_values.isna().any() or spy_values.isna().any()
                        or (sector_values <= 0).any() or (spy_values <= 0).any()):
                    row_text.append(
                        f"{label} ({sym}) 1M-RS NICHT VERFÜGBAR; 3M-RS NICHT VERFÜGBAR "
                        "(ungültige gemeinsame Adj-Close-Werte)"
                    )
                    continue
                rs = sector_values / spy_values
                current_rs = float(rs.iloc[-1])
                r1 = (
                    (current_rs / float(rs.iloc[-22]) - 1.0) * 100.0
                    if len(rs) > 21 and float(rs.iloc[-22]) > 0 else None
                )
                r3 = (
                    (current_rs / float(rs.iloc[-64]) - 1.0) * 100.0
                    if len(rs) > 63 and float(rs.iloc[-64]) > 0 else None
                )
                if r3 is not None:
                    sector_rs_results[sym] = (r1, r3)
                row_text.append(
                    f"{label} ({sym}) "
                    + (f"1M-RS {r1:+.2f}%" if r1 is not None else "1M-RS NICHT VERFÜGBAR (weniger als 21 vorherige gemeinsame Sitzungen)")
                    + "; "
                    + (f"3M-RS {r3:+.2f}%" if r3 is not None else "3M-RS NICHT VERFÜGBAR (weniger als 63 vorherige gemeinsame Sitzungen)")
                    + f" (Quelle: {series_source_by_symbol.get(sym, 'Yahoo Finance Adj Close')}; "
                    + f"Datenstichtag: {session_cutoff.isoformat()})"
                )
                continue

            ser = all_series.get(sym)
            eligible = (
                ser.loc[ser.index.date <= common_cutoff.date()]
                if ser is not None and common_cutoff is not None else None
            )
            source_label = (
                f"Yahoo Finance ({sym})" if group == "Indizes"
                else series_source_by_symbol.get(sym, "Yahoo Finance Adj Close")
            )
            rejected_reason = market_rejections.get(sym)
            r1 = r3 = None
            reason1 = reason3 = "NONE"
            if rejected_reason in {"SOURCE_CONFLICT", "YF_SOURCE_CLOSE_CONFLICT"}:
                # The shared Yahoo fetcher emits the fully qualified reason.
                # Preserve the same root cause in both the Live-Snapshot and
                # the canonical RS matrix; never downgrade a source conflict
                # to a missing-session diagnosis.
                reason1 = reason3 = "SOURCE_CONFLICT"
            elif (eligible is None or eligible.empty or common_cutoff is None
                  or eligible.index[-1].date() != common_cutoff.date()):
                reason1 = reason3 = "NO_EXACT_SESSION_OR_NO_DATA"
            else:
                last = float(eligible.iloc[-1])
                if last <= 0:
                    reason1 = reason3 = "INVALID_OR_NON_POSITIVE_CLOSE"
                else:
                    if len(eligible) <= 21:
                        reason1 = "INSUFFICIENT_21_PRIOR_SESSIONS"
                    else:
                        base1 = float(eligible.iloc[-22])
                        if base1 <= 0:
                            reason1 = "INVALID_OR_NON_POSITIVE_1M_BASE_CLOSE"
                        else:
                            r1 = (last / base1 - 1) * 100
                    if len(eligible) <= 63:
                        reason3 = "INSUFFICIENT_63_PRIOR_SESSIONS"
                    else:
                        base3 = float(eligible.iloc[-64])
                        if base3 <= 0:
                            reason3 = "INVALID_OR_NON_POSITIVE_3M_BASE_CLOSE"
                        else:
                            r3 = (last / base3 - 1) * 100
            reason1_detail = (
                "YF_SOURCE_CLOSE_CONFLICT (Datenlücke: widersprüchliche Yahoo-Beobachtungen; keine Auswahl eines Endpunkts)"
                if reason1 == "SOURCE_CONFLICT" else
                "NO_EXACT_SESSION_OR_NO_DATA (Datenlücke: kein Kurs exakt am gemeinsamen Stichtag)"
                if reason1 == "NO_EXACT_SESSION_OR_NO_DATA" else reason1
            )
            reason3_detail = (
                "YF_SOURCE_CLOSE_CONFLICT (Datenlücke: widersprüchliche Yahoo-Beobachtungen; keine Auswahl eines Endpunkts)"
                if reason3 == "SOURCE_CONFLICT" else
                "NO_EXACT_SESSION_OR_NO_DATA (Datenlücke: kein Kurs exakt am gemeinsamen Stichtag)"
                if reason3 == "NO_EXACT_SESSION_OR_NO_DATA" else reason3
            )
            r1_text = f"{r1:+.2f}%" if r1 is not None else f"NICHT VERFÜGBAR (Grund={reason1_detail})"
            r3_text = f"{r3:+.2f}%" if r3 is not None else f"NICHT VERFÜGBAR (Grund={reason3_detail})"
            if r1 is not None and r3 is not None:
                row_status = "AVAILABLE"
            elif r1 is not None or r3 is not None:
                row_status = "PARTIAL"
            else:
                row_status = "NICHT VERFÜGBAR"
            row_text.append(
                f"{label} ({sym}) 1M {r1_text}; 3M {r3_text}; "
                f"Datenstichtag: {session_cutoff.isoformat()}; Quelle: {source_label}; "
                f"Status: {row_status}; Grund: 1M={reason1}; 3M={reason3}"
            )
        matrix_lines.extend(f"- {row}" for row in row_text)

    if sector_rs_results:
        winners, losers = _rank_sector_rs_results(sector_rs_results, limit=3)

        def display_matrix_symbol(symbol):
            label = SECTOR_ETF_LABELS.get(symbol)
            return f"{label} ({symbol})" if label else symbol

        finite_values = []
        for values in sector_rs_results.values():
            if not isinstance(values, (tuple, list)) or len(values) < 2:
                continue
            try:
                numeric_value = float(values[1])
            except (TypeError, ValueError, OverflowError):
                continue
            if math.isfinite(numeric_value):
                finite_values.append(numeric_value)
        if finite_values:
            winner_text = (
                ", ".join(
                    f"{display_matrix_symbol(sym)} ({value:+.2f}% 3M-RS)"
                    for sym, value in winners
                )
                if winners else "KEINE (keine positive 3M-RS)"
            )
            loser_text = (
                ", ".join(
                    f"{display_matrix_symbol(sym)} ({value:+.2f}% 3M-RS)"
                    for sym, value in losers
                )
                if losers else "KEINE (keine negative 3M-RS)"
            )
            divergence_text = (
                f"{max(finite_values)-min(finite_values):.2f} Prozentpunkte (3M-RS-Spannweite)"
            )
        else:
            winner_text = loser_text = "NICHT VERFÜGBAR (Datenlücke)"
            divergence_text = "NICHT VERFÜGBAR (Datenlücke)"
        matrix_lines.extend([
            "Sektor-RS-Gewinner: " + winner_text,
            "Sektor-RS-Verlierer: " + loser_text,
            "Sektor-RS-Divergenz: " + divergence_text,
        ])
    else:
        matrix_lines.extend([
            "Sektor-RS-Gewinner: NICHT VERFÜGBAR (Datenlücke)",
            "Sektor-RS-Verlierer: NICHT VERFÜGBAR (Datenlücke)",
            "Sektor-RS-Divergenz: NICHT VERFÜGBAR (Datenlücke)",
        ])
    snapshot_start = "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->"
    snapshot_end = "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->"
    block = snapshot_start + "\n" + "\n".join(lines) + "\n" + snapshot_end + "\n"
    matrix_block = "\n".join(matrix_lines) + "\n"

    # Idempotent replacement is bounded to the explicit snapshot markers.
    # The historical Basisszenario boundary is recognized only to avoid
    # consuming adjacent legacy content; it is not copied or used for insertion.
    marked_snapshot_pattern = re.compile(
        r"(?ms)^[ \t]*" + re.escape(snapshot_start)
        + r"\r?\n.*?^[ \t]*" + re.escape(snapshot_end)
        + r"[ \t]*(?:\r?\n)?"
    )
    report_text = marked_snapshot_pattern.sub("", report_text)
    legacy_snapshot_pattern = re.compile(
        r"(?ims)\n[ \t]*\*\*Live-Marktbelege "
        r"\((?:Yahoo Finance; Schlusskurse, keine Prognose|verifizierte Schlusskurse; keine Prognose)\):\*\*"
        r".*?(?=\n[ \t]*(?:[-*•]\s*)?Basisszenario\s*:"
        r"|\n[ \t]*(?:#{1,6}[ \t]*)?MAKROPHASE[ \t]*:?[ \t]*$"
        r"|\n[ \t]*(?:#{1,6}[ \t]*)?GESAMTMARKT[ \t]*/[ \t]*MARKTREGIME\b[^\r\n]*$"
        r"|\n[ \t]*(?:[-*•]\s*)?(?:\*\*|__)?(?:Indizes/Marktbreite|Zinsen/Renditen|Dollar/Liquidität/Volatilität|Marktregime|Marktregime-Datenstichtag|Hauptaussage|Hauptthese|Haupthese|Datenstand UTC)(?:\*\*|__)?[ \t]*:"
        r"|\n[ \t]*(?:#{1,6}[ \t]*)?2[ \t]*[.·][ \t]*(?:Thesen-Update|Relative Stärke und Kapitalrotation)\b[^\r\n]*$)"
    )
    report_text = legacy_snapshot_pattern.sub("", report_text, count=1)
    section_two_heading = (
        r"^[ \t]*(?:#{1,6}[ \t]*)?2[ \t]*[.·][ \t]*"
        r"(?:Thesen-Update|Relative Stärke und Kapitalrotation)\b[^\r\n]*$"
    )
    public_five_part = bool(re.search(
        r"(?im)^[ \t]*(?:#{1,6}[ \t]*)?2[ \t]*[.·][ \t]*Relative Stärke und Kapitalrotation\b",
        report_text,
    ))
    matrix_boundary = (
        r"(?=\n[ \t]*(?:#{1,6}[ \t]*)?3[ \t]*[.·][ \t]*[^\r\n]*$)"
        if public_five_part else
        r"(?=\n[ \t]*(?:#{1,6}[ \t]*)?5[ \t]*[.·][ \t]*Technische Kandidaten\b[^\r\n]*$)"
    )
    report_text = re.sub(
        r"(?ims)\nRelative-Stärke-Matrix \((?:Adj Close|adjusted close);.*?" + matrix_boundary,
        "", report_text, count=1,
    )
    section_two = re.search(section_two_heading, report_text, re.I | re.M)
    if not section_two:
        return report_text, ["Markt-Snapshot vorhanden, aber Abschnitt 2 für Einfügung nicht auffindbar"]
    # A legacy Basisszenario line may delimit historical input, but it is never
    # an insertion anchor: new snapshots are attached to the section boundary.
    insertion = section_two
    report_text = report_text[:insertion.start()] + block + "\n" + report_text[insertion.start():]
    if public_five_part:
        section3 = re.search(
            r"(?im)^[ \t]*(?:#{1,6}[ \t]*)?3[ \t]*[.·][ \t]*"
            r"Thesen, Szenarien und Vorschau\b[^\r\n]*$",
            report_text,
        )
        if not section3:
            return report_text, ["Markt-Snapshot eingefügt, aber Abschnitt 3 für Relative-Stärke-Matrix nicht auffindbar"]
        report_text = report_text[:section3.start()] + "\n" + matrix_block + "\n" + report_text[section3.start():]
    else:
        section4 = re.search(r"(?im)^[ \t]*(?:#{1,6}[ \t]*)?4[ \t]*[.·][ \t]*Assetklassenvergleich[^\r\n]*$", report_text)
        section5 = re.search(r"(?im)^[ \t]*(?:#{1,6}[ \t]*)?5[ \t]*[.·][ \t]*Technische Kandidaten[^\r\n]*$", report_text)
        if section4 and section5 and section4.start() < section5.start():
            report_text = report_text[:section5.start()] + "\n" + matrix_block + "\n" + report_text[section5.start():]
    try:
        from trading_radar_data_registry import get_registry
        registry = get_registry()
        if registry is not None:
            derived_payload = {
                "relative_strength_matrix": matrix_block,
                "market_breadth": breadth_observation,
                "market_breadth_summary": breadth_summary,
                "snapshot_sha256": snapshot_sha256,
                "xnys_session": session_cutoff.isoformat(),
                "risk_session": risk_session_cutoff.isoformat(),
            }
            stored = registry.record(
                "trading_radar:derived:rs_and_breadth", derived_payload,
                source="Trading Radar deterministic derivation",
                series_id="TRADING_RADAR_RS_MATRIX_AND_BREADTH",
                observation_date=session_cutoff.isoformat(), status="CALCULATED",
                metadata={"run_id": os.environ.get("GITHUB_RUN_ID"),
                          "as_of_date": session_cutoff.isoformat(),
                          "input_snapshot_sha256": snapshot_sha256,
                          "calculation_function": "append_live_market_snapshot"},
            )
            if stored.get("status") == "CONFLICT":
                raise RuntimeError(f"Derived RS/breadth registry conflict: {stored}")
    except Exception as exc:
        return report_text, [f"Canonicales Datenregister: RS-/Marktbreiten-Ergebnis konnte nicht registriert werden: {type(exc).__name__}: {exc}"]
    return report_text, []



def _contains_calendar_day_number(text: str, day: int) -> bool:
    """Match a standalone calendar day without mistaking clock digits for a date."""
    without_clock_times = re.sub(
        r"\b\d{1,2}(?::\d{2})?\s*(?:a|p)\s*\.?\s*m\.?\b",
        " ",
        str(text or ""),
        flags=re.I,
    )
    return bool(re.search(rf"(?<!\d){int(day)}(?!\d)", without_clock_times))


_FOMC_ENGLISH_MONTH_NAMES = (
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)


def _fomc_english_month_name(month_number: int) -> str:
    """Return the Federal Reserve calendar's English month name independent of locale."""
    month_number = int(month_number)
    if not 1 <= month_number <= 12:
        raise ValueError(f"Ungültiger FOMC-Monat: {month_number}")
    return _FOMC_ENGLISH_MONTH_NAMES[month_number - 1]


def _fomc_calendar_date_match(
    text: str, event_date: date, *, page_context: str = ""
) -> bool:
    """Match a single day or final day of an explicit range, using page month/year only as context."""
    month = _fomc_english_month_name(event_date.month)
    year = str(event_date.year)
    patterns = [
        re.compile(
            rf"\b{re.escape(month)}\s+(\d{{1,2}})\s*(?:[-–]\s*(\d{{1,2}}))?\s*,?\s+{year}\b",
            re.I,
        ),
    ]
    for pattern in patterns:
        for match in pattern.finditer(text):
            start_day = int(match.group(1))
            end_day = int(match.group(2) or match.group(1))
            if event_date.day == end_day and start_day <= end_day:
                return True
    # Some Fed table rows omit the year because it is present in the page title.
    page_has_month_year = bool(
        re.search(rf"\b{re.escape(month)}\s+{year}\b", page_context, re.I)
    )
    if page_has_month_year:
        no_year = re.compile(
            rf"\b{re.escape(month)}\s+(\d{{1,2}})\s*(?:[-–]\s*(\d{{1,2}}))?\b", re.I
        )
        for match in no_year.finditer(text):
            start_day = int(match.group(1))
            end_day = int(match.group(2) or match.group(1))
            if event_date.day == end_day and start_day <= end_day:
                return True
    return False


def _verify_fomc_month_calendar_text_fallback(
    event_date: date,
    event_kind: str,
    *,
    page_html: str,
    requested_url: str,
    final_url: str,
    status_code: int,
    retrieved_at: str,
) -> _EventVerificationEvidence:
    """Verify FOMC events with an independent text-order parser on the Fed month page.

    The Fed's News & Events landing page is a recent-news index, not a date-scoped
    event calendar. This fallback therefore re-parses the already validated
    official monthly calendar response, preserving its actual time/title/day
    ordering without inventing a second calendar source.
    """
    event_kind = str(event_kind or "").strip().upper()
    if event_kind not in {"DECISION", "PRESS_CONFERENCE"}:
        raise ValueError("event_kind must be DECISION or PRESS_CONFERENCE")
    expected_id, expected_name, expected_time, title_pattern = (
        ("FOMC_DECISION", "FOMC Zinsentscheid", "14:00", re.compile(r"(?i)^\s*FOMC Meeting\s*$"))
        if event_kind == "DECISION"
        else (
            "FOMC_PRESS_CONFERENCE", "FOMC Press Conference", "14:30",
            re.compile(r"(?i)^\s*FOMC Press Conference\s*$"),
        )
    )
    try:
        final = urlsplit(final_url)
        expected_month = _fomc_english_month_name(event_date.month)
        expected_path = f"/newsevents/{event_date.year}-{expected_month.lower()}.htm"
        if (
            int(status_code) != 200
            or final.scheme.lower() != "https"
            or (final.hostname or "").lower() != "www.federalreserve.gov"
            or final.path.lower() != expected_path
        ):
            raise ValueError(f"unzulässige Monatskalender-Antwort: HTTP {status_code}; {final_url}")

        raw = str(page_html or "")
        if not raw.strip():
            raise ValueError("leere HTML-Antwort")
        separated = re.sub(
            r"(?is)<script\b.*?</script>|<style\b.*?</style>", "\n", raw
        )
        separated = re.sub(
            r"(?i)</?(?:h[1-6]|p|div|li|article|section|tr|td|br|ul|ol)\b[^>]*>",
            "\n", separated,
        )
        plain = html.unescape(re.sub(r"<[^>]+>", " ", separated))
        page_lines = [
            re.sub(r"\s+", " ", line).strip()
            for line in plain.splitlines()
            if line.strip()
        ]
        page_text = " ".join(page_lines).casefold()
        if not re.search(
            rf"\b{re.escape(expected_month.casefold())}\s+{event_date.year}\b",
            page_text,
        ):
            raise ValueError("Monat/Jahr der offiziellen Fed-Kalenderseite stimmt nicht")

        heading_indices = [
            i for i, line in enumerate(page_lines)
            if re.fullmatch(r"(?i)FOMC Meetings", line)
        ]
        if len(heading_indices) != 1:
            raise ValueError(f"{len(heading_indices)} eindeutige FOMC-Meetings-Bereiche")
        section_start = heading_indices[0] + 1
        next_section = next(
            (
                i for i in range(section_start, len(page_lines))
                if re.fullmatch(
                    r"(?i)(?:Statistical Releases|Testimony|Speeches|Other|Press Releases)",
                    page_lines[i],
                )
            ),
            len(page_lines),
        )
        section_lines = page_lines[section_start:next_section]
        if not section_lines:
            raise ValueError("FOMC-Meetings-Bereich ist leer")

        clock_pattern = re.compile(
            r"(?i)\b(0?[1-9]|1[0-2]):([0-5]\d)\s*([ap])\.?\s*m\.?\b"
        )
        clock_indices = [
            (i, clock_pattern.search(line))
            for i, line in enumerate(section_lines)
        ]
        clock_indices = [(i, m) for i, m in clock_indices if m]
        segments = []
        for pos, (line_index, clock) in enumerate(clock_indices):
            segment_end = (
                clock_indices[pos + 1][0]
                if pos + 1 < len(clock_indices)
                else len(section_lines)
            )
            segment_lines = section_lines[line_index:segment_end]
            segments.append((clock, segment_lines, " ".join(segment_lines)))

        meeting_date_context = any(
            int(clock.group(1)) % 12 + (12 if clock.group(3).casefold() == "p" else 0) == 14
            and int(clock.group(2)) == 0
            and any(re.fullmatch(r"(?i)FOMC Meeting", line) for line in segment_lines)
            and _fomc_calendar_date_match(
                segment_text, event_date, page_context=page_text
            )
            for clock, segment_lines, segment_text in segments
        )

        matches = []
        expected_hour, expected_minute = map(int, expected_time.split(":"))
        for clock, segment_lines, segment_text in segments:
            hour = int(clock.group(1)) % 12
            if clock.group(3).casefold() == "p":
                hour += 12
            minute = int(clock.group(2))
            if (hour, minute) != (expected_hour, expected_minute):
                continue
            title_found = any(title_pattern.fullmatch(line) for line in segment_lines)
            if not title_found:
                continue
            if event_kind == "DECISION":
                date_matches = _fomc_calendar_date_match(
                    segment_text, event_date, page_context=page_text
                )
            else:
                date_matches = (
                    meeting_date_context
                    and _contains_calendar_day_number(segment_text, event_date.day)
                )
            if date_matches:
                matches.append(segment_text)

        if len(matches) != 1:
            raise ValueError(
                f"{len(matches)} exakte {expected_name}-Treffer am "
                f"{event_date.isoformat()} um {expected_time}"
            )

        response_hash = hashlib.sha256(raw.encode("utf-8")).hexdigest()
        detail = (
            f"HTTP 200; {expected_name}; Datum={event_date.isoformat()}; Zeit={expected_time} "
            f"America/New_York; unabhängiger Textparser des offiziellen Fed-Monatskalenders; "
            f"Final={final_url}; Abruf={requested_url}; Payload-SHA256={response_hash}"
        )
        evidence = _EventVerificationEvidence(
            kind="FOMC", event_id=expected_id, event_name=expected_name,
            event_date=event_date.isoformat(), event_time=expected_time,
            timezone="America/New_York", requested_url=requested_url,
            final_url=final_url, http_status=int(status_code),
            retrieved_at=retrieved_at, content_match=True,
            adapter="federal_reserve_month_calendar_text_fallback",
            response_sha256=response_hash, verified=True, detail=detail,
            time_verified=True,
        )
        return _register_verified_evidence(evidence)
    except Exception as exc:
        return _EventVerificationEvidence(
            kind="FOMC", event_id=expected_id, event_name=expected_name,
            event_date=event_date.isoformat(), event_time=expected_time,
            timezone="America/New_York", requested_url=requested_url,
            final_url=final_url, http_status=int(status_code or 0),
            retrieved_at=retrieved_at, content_match=False,
            adapter="federal_reserve_month_calendar_text_fallback",
            response_sha256="", verified=False,
            detail=f"Fed-Monatskalender-Textfallback fehlgeschlagen: {type(exc).__name__}: {exc}",
        )


def _verify_fomc_annual_calendar_date(
    event_date: date, *, requester=None, event_kind: str = "DECISION"
) -> tuple[_EventVerificationEvidence | None, str]:
    """Verify a tentative FOMC decision date from the official annual schedule.

    The annual schedule does not publish the exact decision/press-conference
    clock. This fallback is therefore deliberately date-only and is restricted
    to the second day of a regular FOMC meeting. Strategy-only meetings are
    explicitly rejected.
    """
    if str(event_kind or "").strip().upper() != "DECISION":
        return None, "Jahreskalender-Fallback bestätigt keine separate Pressekonferenz"
    if event_date.year != 2027:
        return None, "Jahreskalender-Fallback ist auf den offiziellen 2027-Schedule begrenzt"
    requested_url = "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"
    if requester is None:
        import requests
        requester = requests.get
    try:
        response = requester(
            requested_url,
            timeout=12,
            headers={"User-Agent": "TradingRadar/1.1 (official-event-verification)"},
        )
        status_code = int(getattr(response, "status_code", 0) or 0)
        final_url = str(getattr(response, "url", requested_url) or requested_url)
        if status_code != 200:
            return None, f"{requested_url} -> HTTP {status_code}"
        final = urlsplit(final_url)
        if (
            final.scheme.lower() != "https"
            or (final.hostname or "").lower() != "www.federalreserve.gov"
            or final.path.lower() != "/monetarypolicy/fomccalendars.htm"
        ):
            return None, f"{requested_url} -> unzulässige finale URL: {final_url}"
        raw_html = str(getattr(response, "text", "") or "")
        if not raw_html.strip():
            return None, f"{requested_url} -> HTTP 200, aber leerer Antworttext"

        separated = re.sub(
            r"(?is)<script\b.*?</script>|<style\b.*?</style>", "\n", raw_html
        )
        separated = re.sub(
            r"(?i)</?(?:h[1-6]|p|div|li|article|section|tr|td|br|ul|ol)\b[^>]*>",
            "\n",
            separated,
        )
        plain = html.unescape(re.sub(r"<[^>]+>", "\n", separated))
        page_lines = [
            re.sub(r"\s+", " ", line).strip()
            for line in plain.splitlines()
            if line.strip()
        ]
        year_heading = re.compile(
            rf"(?i)^{event_date.year}\s+FOMC\s+Meetings$"
        )
        heading_indices = [
            index for index, line in enumerate(page_lines)
            if year_heading.fullmatch(line)
        ]
        if len(heading_indices) != 1:
            return None, (
                f"{requested_url} -> {len(heading_indices)} eindeutige "
                f"Jahresbereiche für {event_date.year}"
            )
        section_start = heading_indices[0] + 1
        section_end = next(
            (
                index for index in range(section_start, len(page_lines))
                if re.fullmatch(r"(?i)20\d{2}\s+FOMC\s+Meetings", page_lines[index])
                or re.match(r"(?i)^Note\s*:", page_lines[index])
            ),
            len(page_lines),
        )
        section = page_lines[section_start:section_end]
        month_names = (
            "January", "February", "March", "April", "May", "June",
            "July", "August", "September", "October", "November", "December",
        )
        month_index = {
            name.casefold(): index
            for index, name in enumerate(month_names, start=1)
        }
        entries = []
        for index, line in enumerate(section):
            month_number = month_index.get(line.casefold())
            if month_number is None:
                continue
            next_month = next(
                (
                    candidate for candidate in range(index + 1, len(section))
                    if section[candidate].casefold() in month_index
                ),
                len(section),
            )
            date_line_index = next(
                (
                    candidate for candidate in range(index + 1, next_month)
                    if re.fullmatch(r"\d{1,2}\s*[-–]\s*\d{1,2}", section[candidate])
                ),
                None,
            )
            if date_line_index is None:
                continue
            date_match = re.fullmatch(
                r"(\d{1,2})\s*[-–]\s*(\d{1,2})", section[date_line_index]
            )
            if not date_match:
                continue
            end_day = int(date_match.group(2))
            strategy_only = any(
                re.search(r"(?i)\bMonetary Policy Strategy Meeting\b", item)
                for item in section[date_line_index + 1:next_month]
            )
            entries.append((month_number, end_day, strategy_only, section[index:next_month]))

        matching = [
            item for item in entries
            if item[0] == event_date.month and item[1] == event_date.day
        ]
        if len(matching) != 1:
            return None, (
                f"{requested_url} -> kein eindeutiger FOMC-Sitzungsendtag "
                f"für {event_date.isoformat()}"
            )
        month_number, end_day, strategy_only, entry_lines = matching[0]
        if strategy_only:
            return None, (
                f"{requested_url} -> {event_date.isoformat()} ist als "
                "Monetary Policy Strategy Meeting ausgewiesen, nicht als regulärer Zinsentscheid"
            )

        # The annual page lists meeting dates but not the decision-day rule.
        # Require the Fed's revised 2027 schedule release as independent
        # confirmation that policy decisions occur on day two, with the
        # October strategy-only exception.
        release_url = (
            "https://www.federalreserve.gov/newsevents/pressreleases/"
            "monetary20261112a.htm"
        )
        release_response = requester(
            release_url,
            timeout=12,
            headers={"User-Agent": "TradingRadar/1.1 (official-event-verification)"},
        )
        release_status = int(getattr(release_response, "status_code", 0) or 0)
        release_final_url = str(
            getattr(release_response, "url", release_url) or release_url
        )
        if release_status != 200:
            return None, f"{release_url} -> HTTP {release_status}"
        release_final = urlsplit(release_final_url)
        if (
            release_final.scheme.lower() != "https"
            or (release_final.hostname or "").lower() != "www.federalreserve.gov"
            or release_final.path.lower()
            != "/newsevents/pressreleases/monetary20261112a.htm"
        ):
            return None, f"{release_url} -> unzulässige finale URL: {release_final_url}"
        release_html = str(getattr(release_response, "text", "") or "")
        if not release_html.strip():
            return None, f"{release_url} -> HTTP 200, aber leerer Antworttext"
        release_text = html.unescape(re.sub(r"<[^>]+>", " ", release_html))
        release_text = re.sub(r"\s+", " ", release_text).strip()
        if not re.search(
            r"(?i)revised tentative schedule of Federal Open Market Committee meetings in 2027",
            release_text,
        ):
            return None, f"{release_url} -> offizieller 2027-FOMC-Schedule-Titel fehlt"
        if not re.search(
            r"(?i)announce its policy decision as usual on the second day of each meeting",
            release_text,
        ):
            return None, f"{release_url} -> Regel 'policy decision on second day' fehlt"
        if not re.search(
            r"(?i)except the October 26\s*[-–]\s*27 meeting",
            release_text,
        ):
            return None, f"{release_url} -> Strategie-Ausnahme Oktober 26-27 fehlt"
        month_name = month_names[event_date.month - 1]
        release_meeting = re.search(
            rf"(?i)\b{re.escape(month_name)}\s+(\d{{1,2}})\s*[-–]\s*(\d{{1,2}})\b",
            release_text,
        )
        if (
            not release_meeting
            or int(release_meeting.group(2)) != event_date.day
        ):
            return None, (
                f"{release_url} -> kein passender offizieller zweiter Sitzungstag "
                f"für {event_date.isoformat()}"
            )

        retrieved_at = datetime.now(timezone.utc).isoformat()
        response_hash = hashlib.sha256(
            (raw_html + "\n" + release_html).encode("utf-8")
        ).hexdigest()
        last_update_match = re.search(
            r"(?i)\bLast Update:\s*([A-Za-z]+\s+\d{1,2},\s+\d{4})",
            " ".join(page_lines),
        )
        update_detail = (
            f"; Last Update={last_update_match.group(1)}"
            if last_update_match else ""
        )
        evidence = _EventVerificationEvidence(
            kind="FOMC",
            event_id="FOMC_DECISION",
            event_name="FOMC Zinsentscheid",
            event_date=event_date.isoformat(),
            event_time=None,
            timezone=None,
            requested_url=requested_url,
            final_url=final_url,
            http_status=status_code,
            retrieved_at=retrieved_at,
            content_match=True,
            adapter="federal_reserve_annual_calendar_date_verifier",
            response_sha256=response_hash,
            verified=False,
            detail=(
                f"HTTP 200; FOMC-Sitzungsendtag {event_date.isoformat()} im offiziellen "
                f"Fed-Jahreskalender aufgeführt{update_detail}; bestätigt durch die "
                "revidierte Fed-Schedule-Mitteilung vom 12.11.2026 (Zinsentscheid am "
                "zweiten Sitzungstag; Strategie-Ausnahme Oktober geprüft); Termin bleibt "
                "vorläufig; beide Quellen weisen keine Uhrzeit für diesen zukünftigen "
                "Einzeltermin aus"
            ),
            date_listed=True,
            time_verified=False,
        )
        return _register_verified_evidence(evidence), evidence.detail
    except Exception as exc:
        return None, f"{requested_url} -> {type(exc).__name__}: {exc}"


def _verify_fomc_official_source(
    event_date: date, *, requester=None, event_kind: str = "DECISION"
) -> _EventVerificationEvidence:
    """Return opaque evidence for one specific FOMC event from a real Fed request."""
    event_kind = str(event_kind or "DECISION").strip().upper()
    if event_kind not in {"DECISION", "PRESS_CONFERENCE"}:
        raise ValueError("event_kind must be DECISION or PRESS_CONFERENCE")
    expected_id, expected_name, expected_time = (
        ("FOMC_DECISION", "FOMC Zinsentscheid", "14:00")
        if event_kind == "DECISION"
        else ("FOMC_PRESS_CONFERENCE", "FOMC Press Conference", "14:30")
    )
    month_name = _fomc_english_month_name(event_date.month)
    month_slug = f"{event_date.year}-{month_name.lower()}"
    urls = [
        f"https://www.federalreserve.gov/newsevents/{month_slug}.htm?view=calendar",
        f"https://www.federalreserve.gov/newsevents/{month_slug}.htm",
    ]
    if requester is None:
        import requests
        requester = requests.get

    errors = []
    responses = []
    for requested_url in urls:
        try:
            response = requester(
                requested_url, timeout=12,
                headers={"User-Agent": "TradingRadar/1.1 (official-event-verification)"},
            )
            status_code = int(getattr(response, "status_code", 0) or 0)
            final_url = str(getattr(response, "url", requested_url) or requested_url)
            if status_code != 200:
                errors.append(f"{requested_url} -> HTTP {status_code}")
                continue
            parsed_final = urlsplit(final_url)
            expected_final_path = f"/newsevents/{month_slug}.htm"
            if (parsed_final.scheme.lower() != "https"
                    or parsed_final.hostname != "www.federalreserve.gov"
                    or parsed_final.path.lower() != expected_final_path.lower()):
                errors.append(f"{requested_url} -> unzulässige finale URL: {final_url}")
                continue
            html = str(getattr(response, "text", "") or "")
            if not html.strip():
                errors.append(f"{requested_url} -> HTTP 200, aber leerer Antworttext")
                continue
            retrieved_at = datetime.now(timezone.utc).isoformat()
            responses.append((requested_url, final_url, html, status_code, retrieved_at))
        except Exception as exc:
            errors.append(f"{requested_url} -> {type(exc).__name__}: {exc}")

    def plain_text(fragment: str) -> str:
        fragment = re.sub(r"(?is)<script\b.*?</script>|<style\b.*?</style>", " ", fragment)
        fragment = re.sub(r"(?is)<[^>]+>", " ", fragment)
        return re.sub(r"\s+", " ", fragment).casefold()

    for requested_url, final_url, html, status_code, retrieved_at in responses:
        page_text = plain_text(html)
        blocks = re.findall(r"(?is)<tr\b[^>]*>.*?</tr\s*>", html)
        group_text = ""
        if not blocks:
            group_match = re.search(
                r"(?is)FOMC Meetings(.*?)(?=Beige Book|Statistical Releases|Speeches|Testimony|Other)",
                html,
            )
            if group_match:
                group_text = plain_text(group_match.group(1))
                # Keep the section only as date context. A section-wide text
                # match must never bind a clock to a different event title.
        meeting_date_context = any(
            re.search(r"\bfomc\s+meeting\b", plain_text(block))
            and re.search(r"\b2\s*:\s*00\s*p\.?m\.?\b", plain_text(block))
            and _fomc_calendar_date_match(plain_text(block), event_date, page_context=page_text)
            for block in blocks
        )
        page_month_year_ok = bool(
            re.search(rf"\b{re.escape(month_name)}\s+{event_date.year}\b", page_text, re.I)
        )
        matching = []
        for block in blocks:
            block_text = plain_text(block)
            has_fomc_meeting = bool(re.search(r"\bfomc\s+meeting\b", block_text))
            has_press_conference = bool(re.search(r"\bfomc\s+press\s+conference\b|\bpress\s+conference\b", block_text))
            block_date_matches = _fomc_calendar_date_match(
                block_text, event_date, page_context=page_text
            )
            if not block_date_matches:
                # A separate press row may contain only the day number. It is
                # accepted only when the same page has a matching FOMC meeting
                # row whose explicit range ends on this date and the page title
                # binds that day to the requested month/year.
                separate_press_day_matches = bool(
                    event_kind == "PRESS_CONFERENCE" and has_press_conference
                    and meeting_date_context and page_month_year_ok
                    and _contains_calendar_day_number(block_text, event_date.day)
                )
                group_day_matches = bool(
                    group_text
                    and _fomc_calendar_date_match(group_text, event_date, page_context=page_text)
                    and (event_kind != "PRESS_CONFERENCE"
                         or _contains_calendar_day_number(block_text, event_date.day))
                )
                if not (separate_press_day_matches or group_day_matches):
                    continue
            if event_kind == "DECISION":
                if has_fomc_meeting and re.search(r"\b2\s*:\s*00\s*p\.?m\.?\b", block_text):
                    matching.append(block_text)
            else:
                if has_press_conference and re.search(r"\b2\s*:\s*30\s*p\.?m\.?\b", block_text):
                    matching.append(block_text)
        # Deduplicate the same logical row if both table and group parsing saw it.
        matching = list(dict.fromkeys(matching))
        if len(matching) == 1:
            response_hash = hashlib.sha256(html.encode("utf-8")).hexdigest()
            detail = (
                f"HTTP 200; {expected_name}; Datum={event_date.isoformat()}; Zeit={expected_time} "
                f"America/New_York; offizieller Fed-Kalenderbereich; Final={final_url}; Abruf={requested_url}"
            )
            if errors:
                detail += "; vorherige Abrufversuche fehlgeschlagen: " + " | ".join(errors)
            evidence = _EventVerificationEvidence(
                kind="FOMC", event_id=expected_id, event_name=expected_name,
                event_date=event_date.isoformat(), event_time=expected_time,
                timezone="America/New_York", requested_url=requested_url, final_url=final_url,
                http_status=status_code, retrieved_at=retrieved_at, content_match=True,
                adapter="federal_reserve_month_calendar_verifier", response_sha256=response_hash,
                verified=True, detail=detail, time_verified=True,
            )
            return _register_verified_evidence(evidence)
        errors.append(
            f"{requested_url} -> {len(matching)} passende {expected_name}-Einträge für {event_date.isoformat()}"
        )

    # Some Fed monthly-calendar revisions render time, title and release day
    # in adjacent non-table nodes. Re-parse the same validated official month
    # page with a strict text-order parser; the News & Events landing page is
    # only a recent-news index and is not a date-scoped event calendar.
    if responses:
        requested_url, final_url, raw_html, status_code, retrieved_at = responses[-1]
        fallback_evidence = _verify_fomc_month_calendar_text_fallback(
            event_date,
            event_kind,
            page_html=raw_html,
            requested_url=requested_url,
            final_url=final_url,
            status_code=status_code,
            retrieved_at=retrieved_at,
        )
        if fallback_evidence.verified:
            if errors:
                fallback_evidence = replace(
                    fallback_evidence,
                    detail=(
                        fallback_evidence.detail
                        + "; vorherige Abrufversuche fehlgeschlagen: "
                        + " | ".join(errors)
                    ),
                )
                return _register_verified_evidence(fallback_evidence)
            return fallback_evidence
        errors.append(fallback_evidence.detail)

    if event_kind == "DECISION":
        annual_evidence, annual_detail = _verify_fomc_annual_calendar_date(
            event_date, requester=requester, event_kind=event_kind
        )
        if annual_evidence is not None:
            if errors:
                annual_evidence = replace(
                    annual_evidence,
                    detail=(
                        annual_evidence.detail
                        + "; Monatskalender-Prüfung: "
                        + " | ".join(errors)
                    ),
                )
                return _register_verified_evidence(annual_evidence)
            return annual_evidence
        if annual_detail:
            errors.append("Jahreskalender-Fallback: " + annual_detail)

    diagnostic = " | ".join(errors) if errors else "keine offizielle Kalenderantwort erhalten"
    return _EventVerificationEvidence(
        kind="FOMC", event_id=expected_id, event_name=expected_name,
        event_date=event_date.isoformat(), event_time=None, timezone=None,
        requested_url=urls[-1], final_url="", http_status=0,
        retrieved_at=datetime.now(timezone.utc).isoformat(), content_match=False,
        adapter="federal_reserve_month_calendar_verifier", response_sha256="",
        verified=False, detail=f"Fed-Kalenderprüfung fehlgeschlagen; {diagnostic}",
    )


def _fomc_cutoff_date(report_text: str, event_kind: str, *, today=None) -> date:
    """Return the first local calendar date on which this FOMC event can still occur."""
    from datetime import time as datetime_time, timezone
    from zoneinfo import ZoneInfo

    new_york = ZoneInfo("America/New_York")
    if isinstance(today, datetime):
        fallback = today.astimezone(new_york).date() if today.tzinfo else today.date()
    elif isinstance(today, date):
        fallback = today
    elif today:
        raw_today = str(today).strip()
        try:
            if "T" in raw_today or " " in raw_today:
                parsed_today = datetime.fromisoformat(raw_today.replace("Z", "+00:00"))
                fallback = (
                    parsed_today.astimezone(new_york).date()
                    if parsed_today.tzinfo else parsed_today.date()
                )
            else:
                fallback = date.fromisoformat(raw_today[:10])
        except ValueError:
            fallback = datetime.now(new_york).date()
    else:
        fallback = datetime.now(new_york).date()
    # A report can contain many historical date-only "Datenstand" labels.
    # Prefer the newest full timestamp (normally the live snapshot timestamp)
    # instead of the first date-only mention, which may be an older proxy.
    cutoff_pattern = re.compile(
        r"(?i)(?:Datenstand|Cutoff)[^\n]*?(\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2}(?::\d{2})?(?:Z|[+-]\d{2}:?\d{2})?)?)"
    )
    timestamp_values = []
    date_values = []
    for match in cutoff_pattern.finditer(str(report_text or "")):
        cutoff_value = match.group(1)
        try:
            if "T" in cutoff_value:
                cutoff_dt = datetime.fromisoformat(cutoff_value.replace("Z", "+00:00"))
                if cutoff_dt.tzinfo is None:
                    cutoff_dt = cutoff_dt.replace(tzinfo=timezone.utc)
                timestamp_values.append(cutoff_dt.astimezone(timezone.utc))
            else:
                date_values.append(date.fromisoformat(cutoff_value))
        except (ValueError, OverflowError):
            continue

    if timestamp_values:
        cutoff_dt = max(timestamp_values).astimezone(new_york)
        cutoff = cutoff_dt.date()
        scheduled_time = (
            datetime_time(14, 30)
            if str(event_kind).upper() == "PRESS_CONFERENCE"
            else datetime_time(14, 0)
        )
        if cutoff_dt.time().replace(tzinfo=None) >= scheduled_time:
            cutoff = date.fromordinal(cutoff.toordinal() + 1)
        return cutoff
    if date_values:
        # Date-only snapshots cannot establish an intraday event cutoff. Use
        # the later of their newest date and the local run date to avoid
        # carrying an already-past event forward as an upcoming appointment.
        return max(max(date_values), fallback)
    return fallback


def _enrich_fomc_event(
    body: str,
    report_text: str,
    calendar_path: str | Path = "fomc_termine.json",
    *,
    source_requester=None,
    verification_results: dict | None = None,
    today=None,
) -> str:
    """Enrich FOMC record, marking it verified only after a live official-source check."""
    event_kind = _fomc_event_kind_from_record(body)
    if event_kind not in {"DECISION", "PRESS_CONFERENCE"}:
        return body
    try:
        calendar_file = Path(calendar_path)
        if not calendar_file.is_absolute():
            calendar_file = Path(__file__).resolve().parent / calendar_file
        payload = json.loads(calendar_file.read_text(encoding="utf-8-sig"))
        dates = sorted(date.fromisoformat(str(value)) for value in payload.get("termine", []))
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return body + "\nQuellenprüfung: NICHT VERIFIZIERT (Projektkalender fehlt oder ist ungültig)\n"
    # Respect the report's local cutoff and the scheduled FOMC release time.
    # A past explicit date is not preserved as an upcoming event.
    cutoff = _fomc_cutoff_date(report_text, event_kind, today=today)
    event_date = next((value for value in dates if value >= cutoff), None)
    if event_date is None:
        return body + "\nQuellenprüfung: NICHT VERIFIZIERT (kein passender zukünftiger Termin im Projektkalender)\n"
    verification = _verify_fomc_official_source(
        event_date, requester=source_requester, event_kind=event_kind
    )
    verified, verification_detail = verification.verified, verification.detail
    date_listed = bool(
        verification.date_listed
        and _is_trusted_fomc_date_listing_evidence(
            verification,
            event_name=body,
            event_date=event_date.isoformat(),
        )
    )
    if verification_results is not None:
        verification_results[(event_date.isoformat(), event_kind)] = verification
    month_url = f"https://www.federalreserve.gov/newsevents/{event_date:%Y-%B}.htm?view=calendar".replace(
        event_date.strftime("%B"), event_date.strftime("%B").lower()
    )
    clean = []
    for line in body.splitlines():
        if re.match(r"(?i)^\s*(?:[-*•]\s*)?(?:Ereignis-Uhrzeit|Uhrzeit|Zeit|Zeitzone|Datum|Quelle|Kennzahl|Quellenprüfung|Event-ID|Event-Name(?:\s+nicht\s+aufgelöst\s*\(ID\))?)\s*[:=]", re.sub(r"\*\*", "", line)):
            continue
        if re.match(r"(?i)^\s*(?:[-*•]\s*)?(?:Ereignis(?:\s*\d*)?)\s*[:=]", re.sub(r"\*\*", "", line)):
            continue
        clean.append(line)
    values = "\n".join(clean).strip()
    if event_kind == "PRESS_CONFERENCE":
        title = "FOMC Pressekonferenz"
        identity = "FOMC_PRESS_CONFERENCE"
        metric = "FOMC Pressekonferenz / Erläuterung des Zinsentscheids"
    else:
        title = "FOMC-Zinsentscheid"
        identity = "FOMC_DECISION"
        metric = "FOMC-Zinsentscheid / Zielkorridor Fed Funds Rate"
    if verified:
        event_time = verification.event_time
        event_timezone = verification.timezone
        source_line = f"Federal Reserve, offizieller Monatskalender ({verification.final_url})"
        verification_line = "LIVE_VERIFIZIERT — " + verification_detail
    elif date_listed:
        event_time = "NICHT VERFÜGBAR (im vorläufigen Jahreskalender nicht ausgewiesen)"
        event_timezone = "NICHT VERFÜGBAR (keine verifizierte Uhrzeit)"
        source_line = (
            "Federal Reserve, vorläufiger Jahreskalender "
            f"({verification.final_url})"
        )
        verification_line = (
            "DATUM_OFFIZIELL_VORLÄUFIG_AUFGEFÜHRT; "
            "UHRZEIT_NICHT_VERIFIZIERT — " + verification_detail
        )
    else:
        event_time = "NICHT VERFÜGBAR (nicht live verifiziert)"
        event_timezone = "NICHT VERFÜGBAR (keine verifizierte Uhrzeit)"
        source_line = (
            "Federal Reserve, Projektkalender; Monatskalender-Prüfung nicht erfolgreich "
            f"({month_url})"
        )
        verification_line = "NICHT VERIFIZIERT — " + verification_detail
    fields = [
        f"Event-ID: {identity}",
        f"Datum: {event_date.isoformat()}",
        f"Uhrzeit: {event_time}",
        f"Zeitzone: {event_timezone}",
        f"Kennzahl: {metric}",
        f"Quelle: {source_line}",
        f"Quellenprüfung: {verification_line}",
    ]
    decision_or_press_record = f"- Ereignis: {title}\n" + "\n".join(fields) + "\n" + values + "\n"
    return decision_or_press_record



def _canonicalize_fomc_identity_fields(body: str) -> str:
    """Remove unresolved name placeholders and attach the canonical FOMC event ID."""
    event_kind = _fomc_event_kind_from_record(body)
    if event_kind not in {"DECISION", "PRESS_CONFERENCE", "MINUTES"}:
        return body
    event_id = {
        "DECISION": "FOMC_DECISION",
        "PRESS_CONFERENCE": "FOMC_PRESS_CONFERENCE",
        "MINUTES": "FOMC_MINUTES",
    }[event_kind]
    body = re.sub(
        r"(?im)^\s*(?:[-*•]\s*)?Event-Name\s+nicht\s+aufgelöst\s*\(ID\)\s*[:=].*(?:\r?\n|$)",
        "", body,
    )
    event_id_line = re.compile(r"(?im)^\s*(?:[-*•]\s*)?Event-ID\s*[:=].*$")
    if event_id_line.search(body):
        body = event_id_line.sub("Event-ID: " + event_id, body, count=1)
    else:
        event_header = re.search(
            r"(?im)^(\s*(?:[-*•]\s*)?(?:Ereignis\s*[:=]|Ereignis[- ]Uhrzeit\s*[:=]|Event-Name\s*[:=])[^\r\n]*)(?:\r?\n|$)", body
        )
        if event_header:
            body = body[:event_header.end()] + "Event-ID: " + event_id + "\n" + body[event_header.end():]
    return body


def deduplicate_event_section_records(report_text: str) -> tuple[str, list[str]]:
    """Deduplicate repeated event records without changing verification status.

    Records are merged only when explicit Event-ID, date and clock match.
    If one duplicate carries LIVE_VERIFIZIERT evidence, that complete record
    is retained; missing descriptive fields may be copied from the weaker
    duplicate, but its source/verification fields never replace stronger
    provenance. Distinct event IDs (notably FOMC_DECISION vs
    FOMC_PRESS_CONFERENCE) are never merged.
    """
    import re

    headings = list(re.finditer(
        r"(?im)^\s*(?:#{1,6}\s*)?3\s*[.·]\s*Ereignisradar\s*$",
        str(report_text or ""),
    ))
    if len(headings) != 1:
        return report_text, [f"Ereignisradar-Abschnitt nicht eindeutig auffindbar (Anzahl={len(headings)})"]
    start = headings[0].end()
    next_heading = re.search(
        r"(?im)^\s*(?:#{1,6}\s*)?4\s*[.·]\s*Assetklassenvergleich\s*$",
        report_text[start:],
    )
    if not next_heading:
        return report_text, ["Ereignisradar-Ende nicht eindeutig auffindbar"]
    end = start + next_heading.start()
    body = report_text[start:end]
    lines = body.splitlines()
    starts = [
        index for index, line in enumerate(lines)
        if re.match(
            r"(?i)^\s*(?:[-*•]\s+|\d+[.)]\s+)(?:Ereignis|Termin|Event)\s*[:=]",
            re.sub(r"\*\*([^*]+)\*\*", r"\1", line),
        )
    ]
    if len(starts) < 2:
        return report_text, []

    records = []
    for number, record_start in enumerate(starts):
        record_end = starts[number + 1] if number + 1 < len(starts) else len(lines)
        record_lines = lines[record_start:record_end]
        record_text = "\n".join(record_lines)

        def field_value(label_pattern):
            for line in record_lines:
                clean = re.sub(r"\*\*([^*]+)\*\*", r"\1", line)
                clean = re.sub(r"^\s*[-*•]\s*", "", clean).strip()
                match = re.match(rf"(?i)^(?:{label_pattern})\s*[:=]\s*(.*?)\s*$", clean)
                if match:
                    return match.group(1).strip()
            return None

        event_id = field_value(r"Event-ID")
        event_date = field_value(r"Datum|Date")
        event_time = field_value(r"Uhrzeit")
        zone = field_value(r"Zeitzone|Time\s*Zone")
        if not (event_id and re.fullmatch(r"20\d{2}-\d{2}-\d{2}", event_date or "")
                and re.fullmatch(r"(?:[01]?\d|2[0-3]):[0-5]\d", event_time or "")):
            records.append({"start": record_start, "end": record_end, "lines": record_lines, "key": None})
            continue
        zone_base = re.split(r"[ (]", zone or "", maxsplit=1)[0].strip().casefold()
        # Verification is ranked only from the dedicated verification field.
        # A status token elsewhere (e.g. quoted in a source description) is not
        # evidence that this event record itself was verified.
        verification_value = field_value(
            r"Quellenprüfung|Quellenpruefung|Source\s*Verification"
        ) or ""
        verification_rank = (
            3 if re.search(r"(?i)\bLIVE_VERIFIZIERT\b", verification_value)
            else 2 if (
                re.search(r"(?i)\bVERIFIZIERT\b", verification_value)
                and not re.search(r"(?i)\bNICHT\s+VERIFIZIERT\b", verification_value)
            )
            else 0
        )
        records.append({
            "start": record_start, "end": record_end, "lines": record_lines,
            "key": (event_id.strip().upper(), event_date, event_time),
            "zone": zone_base, "rank": verification_rank,
            "quality": (verification_rank, sum(bool(line.strip()) for line in record_lines), len(record_text)),
        })

    def normalized_field_label(value: str) -> str:
        value = str(value or "").casefold().translate(str.maketrans({
            "ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss",
        }))
        return re.sub(r"[^a-z0-9]+", "", value)

    # These fields carry provenance or verification state. They must never be
    # copied from a weaker duplicate into the selected record.
    provenance_labels = {
        "quelle", "source", "quellenpruefung", "sourceverification",
        "verification", "verificationstatus", "status",
    }

    groups = {}
    for index, record in enumerate(records):
        if record["key"] is not None:
            groups.setdefault(record["key"], []).append(index)

    remove_indices = set()
    replacements = {}
    findings = []
    for key, indices in groups.items():
        if len(indices) < 2:
            continue
        zones = {records[index].get("zone") for index in indices if records[index].get("zone")}
        if len(zones) > 1:
            findings.append(
                f"Doppelte Ereignis-ID {key[0]} am {key[1]} {key[2]} mit widersprüchlichen Zeitzonen; Datensätze bleiben getrennt"
            )
            continue
        # Prefer verified provenance; then the most complete record. On a
        # tie, preserve the first occurrence for stable output ordering.
        winner = max(indices, key=lambda index: (records[index]["quality"], -index))
        winner_lines = list(records[winner]["lines"])
        winner_labels = set()
        for line in winner_lines:
            clean = re.sub(r"\*\*([^*]+)\*\*", r"\1", line)
            clean = re.sub(r"^\s*[-*•]\s*", "", clean).strip()
            label_match = re.match(r"(?i)^([^:=]+)\s*[:=]", clean)
            if label_match:
                winner_labels.add(normalized_field_label(label_match.group(1)))
        for loser in indices:
            if loser == winner:
                continue
            for line in records[loser]["lines"]:
                clean = re.sub(r"\*\*([^*]+)\*\*", r"\1", line)
                clean = re.sub(r"^\s*[-*•]\s*", "", clean).strip()
                label_match = re.match(r"(?i)^([^:=]+)\s*[:=]", clean)
                if not label_match:
                    continue
                label = normalized_field_label(label_match.group(1))
                if label in winner_labels or label in provenance_labels:
                    continue
                winner_lines.append(line)
                winner_labels.add(label)
            remove_indices.add(loser)
        replacements[winner] = winner_lines

    if not remove_indices:
        return report_text, findings
    output_lines = []
    for index, record in enumerate(records):
        if index in remove_indices:
            continue
        output_lines.extend(replacements.get(index, record["lines"]))
    # Preserve preamble lines before the first record.
    intro = lines[:starts[0]]
    clean_body = "\n".join(intro + output_lines)
    if body.endswith("\n"):
        clean_body += "\n"
    normalized = report_text[:start] + clean_body + report_text[end:]
    return normalized, findings


def normalize_event_section(report_text: str, *, forexfactory_requester=None, fomc_requester=None, fed_speaker_requester=None, ecb_requester=None, bls_jolts_requester=None, today=None) -> tuple[str, list[str]]:
    """Canonicalize event records in report section 3 and remove duplicates.

    This is intentionally conservative: it does not invent values or infer dates.
    If the section is not parseable, it is left intact and a finding is returned.
    """
    import re
    events_begin = "[[TRADING_RADAR_EVENTS_BEGIN]]"
    events_end = "[[TRADING_RADAR_EVENTS_END]]"
    if events_begin in report_text or events_end in report_text:
        if report_text.count(events_begin) != 1 or report_text.count(events_end) != 1:
            return report_text, ["Markierter Ereignis-Subblock ist nicht eindeutig"]
        marker_start = report_text.index(events_begin) + len(events_begin)
        marker_end = report_text.index(events_end)
        if marker_end < marker_start:
            return report_text, ["Markierter Ereignis-Subblock ist falsch angeordnet"]
        event_body = report_text[marker_start:marker_end]
        # The public five-part report can contain explanatory narrative bullets
        # (e.g. "Markterwartung", "Wirtschaftsdaten-Veröffentlichungen") between
        # structured event records. Only explicit event headers and their
        # immediately attached field lines are event records. Orphaned
        # NICHT-VERFÜGBAR placeholders beneath narrative bullets must not be
        # promoted into fictitious undated events.
        event_lines = event_body.splitlines(keepends=True)
        event_start_pattern = re.compile(
            r"(?i)^\s*(?:(?:[-*•]\s+)|(?:\d+[.)]\s*))?"
            r"(?:Ereignis\s*\d*|Termin|Event|Ereignis[- ]Uhrzeit)\s*[:=]"
        )
        event_field_pattern = re.compile(
            r"(?i)^\s*(?:[-*•]\s*)?(?:\*\*)?"
            r"(?:Event-ID|Event-Name|Datum|Date|Uhrzeit/Zeitzone|Uhrzeit|Zeit|Zeitzone|"
            r"Kennzahl|Indikator|Berichtszeitraum|Zeitraum|Vorwert|Letzter Wert|"
            r"Konsens|Istwert|Quelle|Source|Quellenprüfung|Quellenpruefung|Status|"
            r"Betroffene These(?:\s*/\s*Assetklasse(?:\s*/\s*(?:konkrete\s+)?offene Position(?:en)?)?)?|"
            r"Betroffene Thesen/Assetklassen/Positionen|"
            r"Szenarien(?:\s+(?:unter/entsprechend/über|unter|entsprechend|über|ueber)\s+Konsens)?|"
            r"(?:Unter|Entsprechend|Über|Ueber) (?:Konsens|Erwartung)(?:/Erwartung)?|"
            r"Unveränderter Zins(?:\s*/\s*Hold)?|Zinsschritt(?:\s*/\s*\d+\s*bp\s*(?:Hike|Cut))?|"
            r"Bestätigung/Widerlegung|Bestaetigung/Widerlegung|Reaktionskanäle|Wirkung|Auswirkung|Erwartung|"
            r"Was die These bestätigen/widerlegen würde|Wert-Provenienz|Ereigniswerte-Provenienz|"
            r"Unverifizierter Vorwert|Unverifizierte Markterwartung)"
            r"(?:\*\*)?\s*[:=]"
        )
        records = []
        current_start = None
        current_lines = []
        for index, raw_line in enumerate(event_lines):
            line = raw_line.rstrip("\r\n")
            if event_start_pattern.match(line):
                if current_start is not None:
                    records.append((current_start, index, current_lines))
                current_start = index
                current_lines = [raw_line]
            elif current_start is not None and event_field_pattern.match(line):
                current_lines.append(raw_line)
            elif current_start is not None:
                records.append((current_start, index, current_lines))
                current_start = None
                current_lines = []
        if current_start is not None:
            records.append((current_start, len(event_lines), current_lines))

        explicit_no_events = bool(re.search(
            r"(?im)^\s*(?:[-*•]\s*)?keine\s+(?:relevanten\s+)?"
            r"(?:anstehenden\s+)?ereignisse\b",
            event_body,
        ))
        if not records and not explicit_no_events:
            return report_text, [
                "Markierter Ereignis-Subblock enthält keinen strukturierten Ereignisdatensatz oder ausdrückliche Leer-Markierung"
            ]
        if explicit_no_events and not records:
            # Preserve the established canonical empty-event rendering.
            isolated = "3. Ereignisradar\n" + event_body + "\n4. Assetklassenvergleich\n"
            normalized, findings = normalize_event_section(
                isolated,
                forexfactory_requester=forexfactory_requester,
                fomc_requester=fomc_requester,
                fed_speaker_requester=fed_speaker_requester,
                ecb_requester=ecb_requester,
                bls_jolts_requester=bls_jolts_requester,
                today=today,
            )
            match = re.search(
                r"(?is)^3[ \t]*[.·][ \t]*Ereignisradar[ \t]*\r?\n(.*?)\r?\n4[ \t]*[.·][ \t]*Assetklassenvergleich[ \t]*\r?\n\Z",
                normalized,
            )
            if not match:
                return report_text, findings + ["Leerer Ereignis-Subblock konnte nicht zurückgeführt werden"]
            return report_text[:marker_start] + match.group(1) + report_text[marker_end:], findings

        findings = []
        replacements = []
        for start_index, end_index, record_lines in records:
            isolated = (
                "3. Ereignisradar\n"
                + "".join(record_lines).strip("\r\n")
                + "\n4. Assetklassenvergleich\n"
            )
            normalized, record_findings = normalize_event_section(
                isolated,
                forexfactory_requester=forexfactory_requester,
                fomc_requester=fomc_requester,
                fed_speaker_requester=fed_speaker_requester,
                ecb_requester=ecb_requester,
                bls_jolts_requester=bls_jolts_requester,
                today=today,
            )
            findings.extend(record_findings)
            match = re.search(
                r"(?is)^3[ \t]*[.·][ \t]*Ereignisradar[ \t]*\r?\n(.*?)\r?\n4[ \t]*[.·][ \t]*Assetklassenvergleich[ \t]*\r?\n\Z",
                normalized,
            )
            if not match:
                findings.append("Isolierter strukturierter Ereignisdatensatz konnte nicht zurückgeführt werden")
                continue
            # This public-marker path is audit-only. The source-bound event
            # record was already rendered by the production producer; a local
            # or transient calendar-fetch failure must not overwrite its
            # official preliminary source/date with a weaker fallback. Findings
            # are returned, but the public event bytes remain unchanged.
        return report_text, list(dict.fromkeys(findings))

    headings = list(re.finditer(r"(?im)^[ \t]*(?:#{1,6}[ \t]*)?3[ \t]*[.·][ \t]*Ereignisradar[ \t]*$", report_text))
    if len(headings) != 1:
        return report_text, [f"Ereignisradar-Abschnitt nicht eindeutig auffindbar (Anzahl={len(headings)})"]
    start = headings[0].end()
    next_heading = re.search(r"(?im)^[ \t]*(?:#{1,6}[ \t]*)?4[ \t]*[.·][ \t]*Assetklassenvergleich[ \t]*$", report_text[start:])
    if not next_heading:
        return report_text, ["Ereignisradar-Ende nicht eindeutig auffindbar"]
    end = start + next_heading.start()
    body = report_text[start:end]
    no_events = bool(re.search(
        r"(?im)^\s*[-*•]?\s*keine\s+(?:relevanten\s+)?(?:anstehenden\s+)?ereignisse[^\r\n]*$",
        body,
    ))
    if no_events:
        # A no-events statement must not be followed by orphaned event-field
        # placeholders; they otherwise get misread as a malformed event record.
        # Explanatory preamble text before the marker is safe to retain, provided
        # it contains no event boundary or event identity/date fields.
        nonempty = [line.strip() for line in body.splitlines() if line.strip()]
        allowed = re.compile(
            r"(?i)^(?:[-*•]\s*)?(?:Uhrzeit/Zeitzone|Uhrzeit|Zeit|Zeitzone|Kennzahl|Indikator|"
            r"Berichtszeitraum|Zeitraum|Vorwert|Letzter Wert|Konsens|Istwert|Quelle)\s*[:=]\s*"
            r"(?:NICHT VERFÜGBAR(?:\s*\([^)]*\))?|[-–—]|TBD|TBA|N/?A|NA|UNBEKANNT|FEHLT|UNKLAR).*$"
        )
        marker_index = next(
            index for index, line in enumerate(nonempty)
            if re.search(
                r"(?i)^[-*•]?\s*keine\s+(?:relevanten\s+)?(?:anstehenden\s+)?ereignisse",
                line,
            )
        )
        preamble = nonempty[:marker_index]
        trailing = nonempty[marker_index + 1:]
        # Preserve the old cleanup behavior for orphaned placeholder fields
        # that appeared before the no-events marker; they are not explanatory
        # prose and must not be retained in the canonical empty state.
        preserved_preamble = [
            line for line in preamble
            if not allowed.fullmatch(line) and line not in {"---"}
        ]
        preamble_has_event_content = any(
            re.match(r"(?i)^(?:[-*•]\s+|\d+[.)]\s+)", line)
            or re.match(
                r"(?i)^(?:Ereignis\s*\d*|Termin|Event|Ereignis[- ]Uhrzeit|"
                r"Event-ID|Datum|Date|Kennzahl|Quelle|Source|Quellenprüfung)\s*[:=]",
                line,
            )
            or re.search(
                r"(?i)\bFOMC\s+Member\s+[A-Z][A-Za-z.\'-]+(?:\s+[A-Z][A-Za-z.\'-]+)*\s+Speaks?\b",
                line,
            )
            for line in preserved_preamble
        )
        trailing_is_safe = all(
            allowed.fullmatch(line)
            or line in {"---"}
            or re.search(
                r"(?i)^[-*•]?\s*keine\s+(?:relevanten\s+)?(?:anstehenden\s+)?ereignisse",
                line,
            )
            for line in trailing
        )
        if not preamble_has_event_content and trailing_is_safe:
            clean_body = (
                "\n\n" + "\n".join(preserved_preamble) + "\n\n"
                if preserved_preamble
                else "\n\n"
            ) + "* Keine relevanten Ereignisse im geprüften Zeitraum.\n\n"
            return report_text[:start] + clean_body + report_text[end:], []
    if re.fullmatch(r"(?is)\s*(?:keine\s+(?:relevanten\s+)?(?:anstehenden\s+)?ereignisse[^\n]*\s*)?", body):
        return report_text, []
    # A single FOMC event can be enriched as one block. When both the rate
    # decision and press conference are present, their event clocks differ;
    # date cutoffs must therefore be evaluated per record after segmentation.
    fomc_verification_results = {}
    # Detect mixed FOMC events from complete record blocks. Production reports
    # may use either named event bullets or "Ereignis-Uhrzeit" + "Kennzahl".
    pre_lines = body.splitlines()
    pre_starts = []
    for index, line in enumerate(pre_lines):
        plain_line = re.sub(r"\*\*([^*]+)\*\*", r"\1", line)
        if re.match(
            r"(?i)^\s*(?:(?:[-*•]\s+)|(?:\d+[.)]\s*))?"
            r"(?:Ereignis\s*\d*|Termin|Event|Ereignis[- ]Uhrzeit)\s*[:=]",
            plain_line,
        ):
            pre_starts.append(index)
    fomc_record_kinds = set()
    for number, record_start in enumerate(pre_starts):
        record_end = pre_starts[number + 1] if number + 1 < len(pre_starts) else len(pre_lines)
        record_text = "\n".join(pre_lines[record_start:record_end])
        record_kind = _fomc_event_kind_from_record(record_text)
        if record_kind in {"DECISION", "PRESS_CONFERENCE", "MINUTES"}:
            fomc_record_kinds.add(record_kind)
    mixed_fomc_records = len(fomc_record_kinds) > 1
    if not mixed_fomc_records:
        body = _canonicalize_fomc_identity_fields(body)
        fomc_date_match = re.search(
            r"(?is)\bFOMC\b.{0,1200}?^\s*(?:[-*•]\s*)?(?:Datum|Date)\s*[:=]\s*(20\d{2}-\d{2}-\d{2})",
            body, re.MULTILINE,
        )
        body_fomc_kind = _fomc_event_kind_from_record(body)
        fomc_kind = body_fomc_kind
        if fomc_kind is None:
            first_fomc_header = re.search(
                r"(?im)^\s*(?:[-*•]\s*)?Ereignis\s*[:=]\s*([^\r\n]*FOMC[^\r\n]*)",
                body,
            )
            if first_fomc_header:
                fomc_kind = _fomc_event_kind(first_fomc_header.group(1))
        fomc_explicit_date_is_current = False
        if fomc_date_match and fomc_kind in {"DECISION", "PRESS_CONFERENCE"}:
            try:
                explicit_date = date.fromisoformat(fomc_date_match.group(1))
                fomc_explicit_date_is_current = explicit_date >= _fomc_cutoff_date(
                    report_text, fomc_kind, today=today,
                )
            except ValueError:
                fomc_explicit_date_is_current = False
        if not fomc_explicit_date_is_current:
            stale_fomc_date = fomc_date_match.group(1) if fomc_date_match else None
            if body_fomc_kind is None and stale_fomc_date:
                body = re.sub(
                    r"(?im)^(\s*(?:[-*•]\s*)?(?:Datum|Date)\s*[:=]\s*)" + re.escape(stale_fomc_date) + r"[^\r\n]*$",
                    r"\1NICHT VERFÜGBAR (kein verifizierbarer zukünftiger FOMC-Termin)",
                    body,
                )
                body = re.sub(
                    r"(?im)^\s*(?:[-*•]\s*)?(?:Zeitraum|Berichtszeitraum)\s*[:=][^\r\n]*\b"
                    + re.escape(stale_fomc_date) + r"\b[^\r\n]*(?:\r?\n|$)",
                    "",
                    body,
                )
            else:
                body = _enrich_fomc_event(
                    body, report_text, source_requester=fomc_requester,
                    verification_results=fomc_verification_results, today=today,
                )
                if stale_fomc_date:
                    current_date_match = re.search(
                        r"(?im)^\s*(?:[-*•]\s*)?(?:Datum|Date)\s*[:=]\s*(20\d{2}-\d{2}-\d{2})",
                        body,
                    )
                    if current_date_match and current_date_match.group(1) == stale_fomc_date:
                        body = re.sub(
                            r"(?im)^(\s*(?:[-*•]\s*)?(?:Datum|Date)\s*[:=]\s*)" + re.escape(stale_fomc_date) + r"[^\r\n]*$",
                            r"\1NICHT VERFÜGBAR (kein verifizierbarer zukünftiger FOMC-Termin)",
                            body,
                            count=1,
                        )
                    body = re.sub(
                        r"(?im)^\s*(?:Zeitraum|Berichtszeitraum)\s*[:=][^\r\n]*\b"
                        + re.escape(stale_fomc_date) + r"\b[^\r\n]*(?:\r?\n|$)",
                        "",
                        body,
                    )
    # A record starts at a bullet or numbered line that is not a field label.
    lines = body.splitlines()
    # A prior normalization pass can leave an orphaned failure stub after a
    # horizontal rule. It is not a second event: it has no event identity and
    # its unavailable clock must not override the real clock in the event header.
    separator_indices = [
        index for index, line in enumerate(lines)
        if line.strip() in {"---", "***", "___"}
    ]
    for separator_position in range(len(separator_indices) - 1, -1, -1):
        separator_index = separator_indices[separator_position]
        next_separator_index = (
            separator_indices[separator_position + 1]
            if separator_position + 1 < len(separator_indices)
            else len(lines)
        )
        # Bound the candidate stub by the next separator. Content after that
        # separator belongs to the following report section and must not make
        # an otherwise exact three-line duplicate look non-exact.
        tail = [
            line for line in lines[separator_index + 1:next_separator_index]
            if line.strip()
        ]
        tail_plain = [re.sub(r"^\s*[-*•]\s*", "", line).strip() for line in tail]
        has_unverified_stub = any(re.match(
            r"(?i)^Quellenprüfung\s*[:=]\s*NICHT VERIFIZIERT\b", line
        ) for line in tail_plain)
        has_unavailable_clock = any(re.match(
            r"(?i)^Uhrzeit\s*[:=]\s*NICHT VERFÜGBAR\b", line
        ) for line in tail_plain)
        has_event_identity = any(
            re.match(
                r"(?i)^(?:Ereignis(?:-Uhrzeit)?|Termin|Event|Kennzahl|Indikator|Event-Name)\s*[:=]",
                line,
            )
            and not (
                re.match(r"(?i)^Kennzahl\s*[:=]", line)
                and re.search(r"(?i)NICHT VERFÜGBAR|NICHT VERFUEGBAR|UNBEKANNT|FEHLT", line)
            )
            for line in tail_plain
        )
        tail_labels = [
            match.group(1).casefold()
            for line in tail_plain
            if (match := re.match(
                r"(?i)^(Quellenprüfung|Datum|Uhrzeit|Zeitzone|Kennzahl|Zeitraum|Letzter Wert|Konsens)\s*[:=]",
                line,
            ))
        ]
        prior_header = "\n".join(lines[:separator_index])
        prior_dates = re.findall(
            r"(?im)^\s*(?:[-*•]\s*)?Ereignis-Uhrzeit\s*[:=][^\r\n]*?\b(20\d{2}-\d{2}-\d{2})\b",
            prior_header,
        )
        prior_date = prior_dates[-1] if prior_dates else None
        tail_date = next(
            (match.group(1) for line in tail_plain
             if (match := re.match(r"(?i)^Datum\s*[:=]\s*(20\d{2}-\d{2}-\d{2})\b", line))),
            None,
        )
        is_exact_duplicate_stub = (
            len(tail_plain) == 3
            and sorted(tail_labels) == ["datum", "quellenprüfung", "uhrzeit"]
            and prior_date is not None
            and tail_date == prior_date
        )
        metadata_only_tail = bool(tail_plain) and all(
            re.match(
                r"(?i)^(?:Quellenprüfung|Datum|Uhrzeit|Zeitzone|Kennzahl|Zeitraum|"
                r"Letzter Wert|Konsens|Berichtszeitraum|Betroffene These(?:\s*/\s*Assetklasse(?:\s*/\s*(?:konkrete\s+)?offene Positionen)?)?|"
                r"Betroffene Thesen/Assetklassen/Positionen|Szenarien|Reaktionskanäle)\s*[:=]",
                line,
            )
            for line in tail_plain
        )
        is_orphaned_placeholder_stub = (
            metadata_only_tail and tail_date is None
            and {"quellenprüfung", "datum", "uhrzeit"}.issubset(set(tail_labels))
        )
        if (
            has_unverified_stub and has_unavailable_clock and not has_event_identity
            and (is_exact_duplicate_stub or is_orphaned_placeholder_stub)
        ):
            # Keep one horizontal rule and discard only the duplicate stub
            # plus its closing rule (when present).
            if next_separator_index < len(lines):
                lines = lines[:separator_index + 1] + lines[next_separator_index + 1:]
            else:
                lines = lines[:separator_index + 1]
            break

    # Markdown labels (including "- **Quelle:**") are continuation fields,
    # not new event records. Strip formatting before classifying each line.
    field_labels = (
        "Ereignis-Uhrzeit|Ereignis Uhrzeit|Datum|Date|Event-ID|Event-Name|Uhrzeit/Zeitzone|Uhrzeit|Zeit|Zeitzone|"
        "Kennzahl|Indikator|Berichtszeitraum|Zeitraum|Datenquelle|Vorwert|Letzter Wert|"
        "Konsens|Istwert|Quelle|Source|Betroffene These|Betroffene These/Assetklasse/konkrete offene Positionen|"
        r"Betroffene These\s*/\s*Assetklasse\s*/\s*(?:konkrete\s+)?offene Positionen|"
        "Szenarien(?:\\s+(?:unter/entsprechend/über|unter|entsprechend|über|ueber)\\s+Konsens)?|"
        "(?:Unter|Entsprechend|Über|Ueber) (?:Konsens|Erwartung)(?:/Erwartung)?(?:\\s*\\([^:\\r\\n]*\\))?(?:\\s*/\\s*[^:\\r\\n]+)?|"
        "Unveränderter Zins(?:\\s*/\\s*Hold)?|"
        "Zinsschritt\\s*/\\s*\\d+\\s*bp\\s*(?:Hike|Cut)|"
        "Bestätigung\\s*/\\s*Invalidierung|Bestaetigung\\s*/\\s*Invalidierung|"
        "Bestätigung\\s*/\\s*Widerlegung|Bestaetigung\\s*/\\s*Widerlegung|"
        "Betroffene These\\s*/\\s*Assetklasse\\s*/\\s*(?:konkrete\\s+)?offene Position(?:en)?|"
        "Betroffene Thesen/Assetklassen/Positionen|"
        "Zinsschritt(?:\\s*\\+?\\d+\\s*bp)?|Pause(?:\\s*\\([^)]*\\))?|Hold|Hike|Reaktionskanäle|Wirkung|Auswirkung|Erwartung|Bestätigung/Widerlegung|Bestaetigung/Widerlegung|"
        "Was die These bestätigen/widerlegen würde|Wert-Provenienz|Ereigniswerte-Provenienz|Unverifizierter Vorwert|Unverifizierte Markterwartung|Quellenprüfung|Quellenpruefung|Status"
    )
    field = re.compile(rf"(?i)^\s*(?:{field_labels})\s*[:=]")
    def is_field_line(line: str) -> bool:
        normalized = re.sub(r"^\s*[-*•]\s*", "", line).strip()
        normalized = normalized.replace("**", "").replace("__", "")
        return bool(field.match(normalized))
    def fomc_event_kind(value: str) -> str | None:
        """Use explicit FOMC identity fields before descriptive record prose."""
        return _fomc_event_kind_from_record(value)

    starts = []
    has_event_clock_headers = any(
        bool(re.match(
            r"(?i)^\s*(?:(?:[-*•]\s+)|(?:\d+[.)]\s*))?Ereignis[- ]Uhrzeit\s*[:=]",
            line,
        ))
        for line in lines
    )
    has_named_event_bullets = any(
        re.match(
            r"(?i)^\s*(?:[-*•]\s+|\d+[.)]\s+)(?:Ereignis|Termin|Event)\s*[:=]",
            line,
        )
        or bool(re.match(
            r"(?i)^\s*(?:[-*•]\s+|\d+[.)]\s+)[^|]+\|\s*20\d{2}-\d{2}-\d{2}\s*\|\s*(?:[01]?\d|2[0-3]):[0-5]\d\b",
            line,
        ))
        or bool(re.match(r"^\s*(?:[-*•]\s+|\d+[.)]\s+)", line) and not is_field_line(line))
        for line in lines
    )
    for i, line in enumerate(lines):
        m = re.match(r"^\s*(?:[-*•]\s+|\d+[.)]\s+)(.+)$", line)
        is_event_header = bool(
            (m and not has_named_event_bullets
             and re.match(r"(?i)^Ereignis[- ]Uhrzeit\s*[:=]", m.group(1).strip()))
            or (not m and re.match(r"(?i)^\s*Ereignis[- ]Uhrzeit\s*[:=]", line))
        )
        # Legacy report layout: if no explicit Ereignis-/Termin-/Event header
        # exists, each dated bullet begins one record; following labels remain
        # fields of that record (including the combined Uhrzeit/Zeitzone field).
        is_date_record = bool(
            m and not has_named_event_bullets and not has_event_clock_headers
            and re.match(r"(?i)^Datum\s*[:=]", m.group(1).strip())
        )
        is_same_fomc_event = False
        if m and starts:
            current_text = "\n".join(lines[starts[-1]:i])
            candidate_end = next(
                (
                    candidate_index for candidate_index in range(i + 1, len(lines))
                    if re.match(r"^\s*(?:[-*•]\s+|\d+[.)]\s+)", lines[candidate_index])
                    and not is_field_line(lines[candidate_index])
                ),
                len(lines),
            )
            candidate_text = "\n".join(lines[i:candidate_end])
            current_date = re.search(r"\b20\d{2}-\d{2}-\d{2}\b", current_text)
            summary_date = re.search(r"\b20\d{2}-\d{2}-\d{2}\b", candidate_text)
            current_kind = fomc_event_kind(current_text)
            summary_kind = fomc_event_kind(candidate_text)
            current_clock = re.search(
                r"(?im)^\s*(?:[-*•]\s*)?Uhrzeit\s*[:=]\s*([0-2]?\d:[0-5]\d)", current_text
            )
            summary_clock = re.search(
                r"(?im)^\s*(?:[-*•]\s*)?Uhrzeit\s*[:=]\s*([0-2]?\d:[0-5]\d)", candidate_text
            )
            clocks_compatible = not (
                current_clock and summary_clock
                and current_clock.group(1) != summary_clock.group(1)
            )
            is_same_fomc_event = bool(
                current_date and summary_date
                and current_date.group(0) == summary_date.group(0)
                and current_kind in {"DECISION", "PRESS_CONFERENCE"}
                and current_kind == summary_kind
                and clocks_compatible
            )
            if is_same_fomc_event:
                # Drop only the repeated event header. Its following fields
                # remain in the canonical record and are independently
                # normalized/verified below.
                lines[i] = ""
        if ((m and (is_event_header or is_date_record or not is_field_line(line)))
                or (is_event_header and not m)) and not is_same_fomc_event:
            starts.append(i)
    if not starts:
        # Unbulleted event headers are also valid record boundaries. Include
        # Ereignis-Uhrzeit because that is the compact production layout.
        fallback_header = re.compile(
            r"(?i)^\s*(?:[-*•]\s*)?(?:Ereignis\s*\d*|Termin|Event|Ereignis[- ]Uhrzeit)\s*[:=]"
        )
        if not any(fallback_header.match(line) for line in lines):
            return report_text, ["Ereignisradar enthält keine eindeutig abgrenzbaren Ereignisdatensätze"]
        starts = [i for i, line in enumerate(lines) if fallback_header.match(line)]
    records = []
    if starts:
        if starts[0] > 0 and any(x.strip() for x in lines[:starts[0]]):
            intro = lines[:starts[0]]
        else:
            intro = []
        for n, idx in enumerate(starts):
            stop = starts[n+1] if n+1 < len(starts) else len(lines)
            records.append(lines[idx:stop])
    else:
        intro, records = [], []
    if mixed_fomc_records:
        normalized_records = []
        for rec_lines in records:
            record_text = _canonicalize_fomc_identity_fields("\n".join(rec_lines).strip())
            record_kind = _fomc_event_kind_from_record(record_text)
            if record_kind in {"DECISION", "PRESS_CONFERENCE"}:
                date_match = re.search(
                    r"(?im)^\s*(?:[-*•]\s*)?(?:Datum|Date)\s*[:=]\s*(20\d{2}-\d{2}-\d{2})",
                    record_text,
                )
                old_date = date_match.group(1) if date_match else None
                date_is_current = False
                if old_date:
                    try:
                        date_is_current = date.fromisoformat(old_date) >= _fomc_cutoff_date(
                            report_text, record_kind, today=today,
                        )
                    except ValueError:
                        date_is_current = False
                if not date_is_current:
                    record_text = _enrich_fomc_event(
                        record_text, report_text, source_requester=fomc_requester,
                        verification_results=fomc_verification_results, today=today,
                    )
                    if old_date:
                        current_date_match = re.search(
                            r"(?im)^\s*(?:[-*•]\s*)?(?:Datum|Date)\s*[:=]\s*(20\d{2}-\d{2}-\d{2})",
                            record_text,
                        )
                        if current_date_match and current_date_match.group(1) == old_date:
                            record_text = re.sub(
                                r"(?im)^(\s*(?:[-*•]\s*)?(?:Datum|Date)\s*[:=]\s*)" + re.escape(old_date) + r"[^\r\n]*$",
                                r"\1NICHT VERFÜGBAR (kein verifizierbarer zukünftiger FOMC-Termin)",
                                record_text,
                                count=1,
                            )
                            record_text = re.sub(
                                r"(?im)^\s*(?:[-*•]\s*)?(?:Zeitraum|Berichtszeitraum)\s*[:=][^\r\n]*\b"
                                + re.escape(old_date) + r"\b[^\r\n]*(?:\r?\n|$)",
                                "",
                                record_text,
                            )
                    record_text = _canonicalize_fomc_identity_fields(record_text)
            normalized_records.append(record_text.splitlines())
        records = normalized_records

    seen = set(); unique = []; findings = []
    discarded_unverifiable_events = 0
    for rec_lines in records:
        rec = "\n".join(rec_lines).strip()
        name_m = re.search(r"(?im)^\s*(?:[-*•]\s*)?(?:Ereignis|Termin|Event|Kennzahl|Indikator)?\s*[:=]?\s*(.+?)\s*$", rec_lines[0])
        name = (name_m.group(1) if name_m else rec_lines[0]).strip()
        # Some generators emit one compact, pipe-delimited event row instead
        # of separate Datum/Uhrzeit/Zeitzone fields. Promote only a strict
        # ISO-date + clock tuple from that structured row. It is still only a
        # lookup key: ForexFactory must independently verify the event identity
        # and date before the source can be marked LIVE_VERIFIZIERT.
        header_parts = [part.strip() for part in rec_lines[0].split("|")]
        header_date = re.search(r"\b(20\d{2}-\d{2}-\d{2})\b", rec_lines[0])
        header_clock = re.search(r"\b([01]?\d|2[0-3]):([0-5]\d)\b", rec_lines[0])
        if len(header_parts) >= 3 and header_date and header_clock:
            header_name = re.sub(r"^\s*(?:[-*•]\s*|\d+[.)]\s*)", "", header_parts[0]).strip()
            header_name = re.sub(r"(?i)^(?:Ereignis|Termin|Event)\s*[:=]\s*", "", header_name).strip()
            if header_name:
                name = header_name
            def upsert_header_field(record: str, label: str, value: str) -> str:
                field_pattern = re.compile(
                    rf"(?im)^([ \t]*(?:[-*•][ \t]*)?(?:\*\*)?{re.escape(label)}(?:\*\*)?[ \t]*[:=][ \t]*)([^\r\n]*)$"
                )
                matches = list(field_pattern.finditer(record))
                if not matches:
                    return record.rstrip() + f"\n- {label}: {value}"
                first = matches[0]
                current = first.group(2).strip()
                is_placeholder = bool(re.fullmatch(
                    r"(?i)(?:NICHT VERFÜGBAR(?:\s*\([^)]*\))?|NICHT VERFUEGBAR|TBD|TBA|N/?A|NA|UNBEKANNT|FEHLT|UNKLAR|[-–—])",
                    current,
                ))
                if is_placeholder:
                    record = record[:first.start()] + first.group(1) + value + record[first.end():]
                    # Remove only duplicate placeholders after the valid value;
                    # unrelated explanatory fields remain byte-for-byte intact.
                    matches = list(field_pattern.finditer(record))
                    for duplicate in reversed(matches[1:]):
                        duplicate_value = duplicate.group(2).strip()
                        if re.fullmatch(
                            r"(?i)(?:NICHT VERFÜGBAR(?:\s*\([^)]*\))?|NICHT VERFUEGBAR|TBD|TBA|N/?A|NA|UNBEKANNT|FEHLT|UNKLAR|[-–—])",
                            duplicate_value,
                        ):
                            start, end = duplicate.span()
                            record = record[:start] + record[end:]
                return record

            upserted_date = re.search(
                r"(?im)^\s*(?:[-*•]\s*)?(?:Datum|Date)\s*[:=]\s*([^\r\n]+)", rec
            )
            if not upserted_date or re.match(r"(?i)\s*(?:NICHT VERFÜGBAR|NICHT VERFUEGBAR|TBD|TBA|N/?A|NA|UNBEKANNT|FEHLT|UNKLAR)", upserted_date.group(1)):
                rec = upsert_header_field(rec, "Datum", header_date.group(1))
            rec = upsert_header_field(rec, "Uhrzeit", header_clock.group(0))
            zone_match = re.search(r"(?i)\b(MEZ|MESZ|CET|CEST|ET|UTC)\b", rec_lines[0])
            if zone_match:
                zone = "Europe/Berlin" if zone_match.group(1).upper() in {"MEZ", "MESZ", "CET", "CEST"} else (
                    "America/New_York" if zone_match.group(1).upper() == "ET" else "UTC"
                )
                rec = upsert_header_field(rec, "Zeitzone", zone)
        # Strip markdown emphasis before extracting labels. Both **Quelle:** and
        # **Quelle**: are common generator outputs and mean the same field.
        plain_rec = re.sub(r"\*\*([^*]+)\*\*", r"\1", rec)
        date_led_record = bool(re.match(
            r"(?i)^\s*(?:[-*•]\s*)?(?:Datum|Date)\s*[:=]", rec_lines[0]
        ))
        event_clock_header = bool(re.match(
            r"(?i)^\s*(?:[-*•]\s*)?Ereignis-Uhrzeit\s*[:=]", rec_lines[0]
        ))
        generic_numbered_heading = bool(re.match(
            r"(?i)^\s*(?:[-*•]\s*)?(?:Ereignis|Termin|Event)\s+\d+\s*[:：]?\s*$",
            re.sub(r"\*\*([^*]+)\*\*", r"\1", rec_lines[0]).strip(),
        ))
        if date_led_record or event_clock_header or generic_numbered_heading:
            metric_identity = re.search(
                r"(?im)(?:^|[|;\n])\s*(?:[-*•]\s*)?(?:Kennzahl|Indikator)\s*[:=]\s*([^\r\n|;]+)",
                plain_rec,
            )
            if metric_identity:
                name = metric_identity.group(1).strip()
        date_field_pattern = re.compile(
            r"(?im)^\s*(?:[-*•]\s*)?(?:Datum|Date)\s*[:=]\s*([^\r\n|;]+)"
        )
        date_field_matches = list(date_field_pattern.finditer(plain_rec))
        valid_date_fields = [
            match for match in date_field_matches
            if _is_valid_calendar_event_date(match.group(1).strip())
        ]

        def canonical_event_date(value: str) -> str:
            candidate = re.sub(
                r"\s+(?:UTC|GMT)$", "+00:00", value.strip(), flags=re.I
            ).replace("Z", "+00:00")
            if re.fullmatch(r"\d{2}\.\d{2}\.\d{4}", candidate):
                return date.fromisoformat(
                    f"{candidate[6:10]}-{candidate[3:5]}-{candidate[0:2]}"
                ).isoformat()
            return datetime.fromisoformat(candidate).date().isoformat()

        distinct_valid_dates = {
            canonical_event_date(match.group(1))
            for match in valid_date_fields
        }
        date_conflict = len(distinct_valid_dates) > 1
        # A leading unavailable placeholder must not shadow a later explicit
        # event date in the same record. Multiple distinct real dates fail closed.
        date_m = (
            None if date_conflict
            else valid_date_fields[0] if valid_date_fields
            else date_field_matches[0] if date_field_matches
            else None
        )
        if not date_m and not date_conflict:
            # A date inside the structured event-time field is explicit event
            # data. Dates embedded only in a narrative event title are not.
            event_time_line = re.search(
                r"(?im)^\s*(?:[-*•]\s*)?Ereignis-Uhrzeit\s*[:=]\s*([^\r\n]+)",
                plain_rec,
            )
            event_time_date = (
                re.search(r"\b(20\d{2}-\d{2}-\d{2})\b", event_time_line.group(1))
                if event_time_line else None
            )
            if event_time_date:
                date_m = event_time_date
        source_m = re.search(
            r"(?im)(?:^|[|;\n])\s*(?:[-*•]\s*)?(?:Quelle|Source)\s*[:=]\s*([^\r\n|;]+)",
            plain_rec,
        )
        key = (name, (date_m.group(1).strip().casefold() if date_m else ""), (source_m.group(1).strip().casefold() if source_m else ""))
        if key in seen:
            continue
        seen.add(key)
        # Remove only duplicate unavailable placeholders. Never splice from the
        # first placeholder to the last: valid values/scenarios between them are
        # meaningful event evidence and must survive normalization.
        rec_lines = rec.splitlines()
        for label in ("Datum", "Uhrzeit", "Zeitzone", "Kennzahl", "Berichtszeitraum", "Zeitraum", "Letzter Wert", "Konsens"):
            label_pattern = re.compile(
                rf"(?i)^\s*(?:[-*•]\s*)?(?:\*\*)?{re.escape(label)}(?:\*\*)?\s*[:=]\s*(.*)$"
            )
            indexed = [(i, label_pattern.match(line)) for i, line in enumerate(rec_lines)]
            indexed = [(i, m) for i, m in indexed if m]
            if not indexed:
                continue
            placeholder_indices = []
            valid_indices = []
            for i, match in indexed:
                value = match.group(1).strip().strip("* ")
                if re.fullmatch(
                    r"(?i)(?:NICHT VERFÜGBAR(?:\s*\([^)]*\))?|[-–—]|TBD|TBA|N/?A|NA|UNBEKANNT|FEHLT|UNKLAR)",
                    value,
                ):
                    placeholder_indices.append(i)
                else:
                    valid_indices.append(i)
            remove = set(placeholder_indices if valid_indices else placeholder_indices[1:])
            if remove:
                rec_lines = [line for i, line in enumerate(rec_lines) if i not in remove]
        rec = "\n".join(rec_lines)
        source_value = source_m.group(1).strip() if source_m else ""
        verification_m = re.search(
            r"(?im)^\s*(?:[-*•]\s*)?(?:Quellenprüfung|Quellenpruefung)\s*[:=]\s*([^\r\n]+)",
            plain_rec,
        )
        verification_value = verification_m.group(1).strip() if verification_m else ""
        if not source_value and len(records) == 1:
            # In a single-event section, tolerate a source line retained in
            # the section body even if malformed markdown confused record slicing.
            fallback_source = re.search(
                r"(?im)^\s*(?:[-*•]\s*)?(?:Quelle|Source)\s*[:=]\s*([^\r\n|;]+)",
                re.sub(r"\*\*([^*]+)\*\*", r"\1", body),
            )
            source_value = fallback_source.group(1).strip() if fallback_source else ""
        source_is_placeholder = bool(re.fullmatch(
            r"(?i)(?:NICHT VERFÜGBAR(?:\s*\([^)]*\))?|[-–—]|TBD|TBA|N/?A|NA|UNBEKANNT|FEHLT|UNKLAR)",
            source_value,
        ))
        date_value = date_m.group(1).strip() if date_m and not date_conflict else ""
        if date_conflict:
            findings.append("Ereignis mit widersprüchlichen Datumsangaben")
        period_m = re.search(
            r"(?im)^\s*(?:[-*•]\s*)?(?:Zeitraum|Berichtszeitraum)\s*[:=]\s*([^\r\n|;]+)",
            plain_rec,
        )
        period_value = period_m.group(1).strip() if period_m else None
        time_m = re.search(
            r"(?im)^\s*(?:[-*•]\s*)?(?:Uhrzeit|Zeit)\s*[:=]\s*([^\r\n|;]+)",
            plain_rec,
        )
        time_value = time_m.group(1).strip() if time_m else None
        # The canonical event header itself may carry the only supplied clock,
        # e.g. "Ereignis-Uhrzeit: 10:00 (EST) / 2026-12-01". Use it as
        # verification input instead of silently verifying only the date.
        event_header_clock = None
        event_header_line = ""
        if event_clock_header:
            event_header_line = re.sub(r"\*\*([^*]+)\*\*", r"\1", rec_lines[0])
            event_header_clock = re.search(
                r"\b([01]?\d|2[0-3]):([0-5]\d)\b", event_header_line
            )
        event_header_timezones = (
            re.findall(
                r"(?i)\b(EST|EDT|ET|UTC\s*[+-]\s*\d{1,2}(?::?\d{2})?|"
                r"Eastern Time|America/New_York)\b",
                event_header_line,
            )
            if event_header_line else []
        )
        time_conflict = False
        if event_header_clock:
            if time_value:
                field_clock = re.search(
                    r"\b([01]?\d|2[0-3]):([0-5]\d)\b", time_value
                )
                if field_clock and field_clock.groups() != event_header_clock.groups():
                    time_conflict = True
            else:
                time_value = event_header_clock.group(0)
        timezone_m = re.search(
            r"(?im)^\s*(?:[-*•]\s*)?Zeitzone\s*[:=]\s*([^\r\n|;]+)",
            plain_rec,
        )
        timezone_value = timezone_m.group(1).strip() if timezone_m else None
        if event_header_timezones:
            header_zone = " ".join(event_header_timezones)
            timezone_value = (
                f"{timezone_value} {header_zone}" if timezone_value else header_zone
            )
        evidence = None
        event_fomc_kind = _fomc_event_kind_from_record(plain_rec)
        if date_conflict:
            source_live_verified = False
            verification_value = "NICHT VERIFIZIERT (widersprüchliche Ereignisdaten)"
        elif _is_ecb_council_event(name):
            evidence, adapter_detail = _verify_ecb_governing_council_event(
                name,
                date_value if date_value and _is_valid_calendar_event_date(date_value) else None,
                requester=ecb_requester,
                today=today,
            )
            source_live_verified = bool(evidence is not None)
            if evidence is None:
                verification_value = "NICHT VERIFIZIERT (" + adapter_detail + ")"
        elif event_fomc_kind == "MINUTES":
            # Minutes are a separate publication, not a rate decision or
            # press conference. No decision/press verifier may approve them.
            source_live_verified = False
            verification_value = (
                "NICHT VERIFIZIERT (FOMC Minutes/Protokoll ist ein separates Ereignis "
                "und wird nicht über den Zinsentscheid- oder Pressekonferenz-Adapter freigegeben)"
            )
        elif event_fomc_kind in {"DECISION", "PRESS_CONFERENCE"} and date_value and _is_valid_calendar_event_date(date_value):
            evidence = fomc_verification_results.get((date_value[:10], event_fomc_kind))
            if evidence is None:
                try:
                    evidence = _verify_fomc_official_source(
                        date.fromisoformat(date_value[:10]), requester=fomc_requester,
                        event_kind=event_fomc_kind,
                    )
                except ValueError:
                    evidence = None
            source_live_verified = _has_live_verification(
                verification_value, source_value, event_name=plain_rec,
                event_date=date_value, evidence=evidence,
            )
        elif _is_fed_waller_speaker_event(name):
            evidence, adapter_detail = _verify_fed_waller_speaker_event(
                name, date_value if date_value and _is_valid_calendar_event_date(date_value) else None,
                requester=fed_speaker_requester, today=today,
            )
            source_live_verified = bool(evidence is not None)
            if evidence is None:
                verification_value = "NICHT VERIFIZIERT (" + adapter_detail + ")"
        elif re.search(r"(?i)\bFOMC\b", plain_rec):
            source_live_verified = False
        elif _is_jolts_event(name) and date_value and _is_valid_calendar_event_date(date_value):
            if time_conflict:
                evidence = None
                adapter_detail = (
                    "BLS-JOLTS-Adapter: widersprüchliche Uhrzeiten zwischen Ereigniskopf "
                    "und separatem Uhrzeit-Feld"
                )
            else:
                evidence, adapter_detail = _verify_bls_jolts_event(
                    name, date_value, reporting_period=period_value, event_time=time_value,
                    timezone_value=timezone_value, requester=bls_jolts_requester,
                )
            source_live_verified = bool(evidence is not None)
            if evidence is None:
                verification_value = "NICHT VERIFIZIERT (" + adapter_detail + ")"
        elif _is_forexfactory_source(source_value):
            evidence, adapter_detail = _verify_forexfactory_event(
                name,
                date_value if date_value and _is_valid_calendar_event_date(date_value) else None,
                requester=forexfactory_requester,
                today=today,
            )
            source_live_verified = _has_live_verification(
                verification_value, source_value, event_name=name,
                event_date=date_value, evidence=evidence,
            )
            if evidence is None:
                verification_value = "NICHT VERIFIZIERT (" + adapter_detail + ")"
        else:
            source_live_verified = _has_live_verification(
                verification_value, source_value, event_name=name, event_date=date_value
            )
        if evidence is not None and evidence.kind == "FOREXFACTORY":
            # Bind the date established by the fresh, unique live calendar match
            # before validating the opaque evidence object against this record.
            date_value = evidence.event_date
        if evidence is not None and evidence.kind in {"FED_SPEAKER", "ECB_COUNCIL"}:
            date_value = evidence.event_date
            date_m = re.search(
                r"(?im)^\s*(?:[-*•]\s*)?(?:Datum|Date)\s*[:=]\s*([^\r\n|;]+)",
                plain_rec,
            )
            date_line = re.compile(
                r"(?im)^(\s*(?:[-*•]\s*)?(?:Datum|Date)\s*[:=\s]+)"
                r"(?:NICHT VERFÜGBAR(?:\s*\([^\r\n]*?\))?|NICHT VERFUEGBAR|TBD|TBA|N/?A|NA|UNBEKANNT|FEHLT|UNKLAR)[^\r\n]*$"
            )
            if date_line.search(rec):
                rec = date_line.sub(lambda match: match.group(1) + evidence.event_date, rec, count=1)
            else:
                rec = rec.rstrip() + f"\n- Datum: {evidence.event_date}"
            plain_rec = re.sub(r"\*\*([^*]+)\*\*", r"\1", rec)
            date_m = re.search(
                r"(?im)^\s*(?:[-*•]\s*)?(?:Datum|Date)\s*[:=]\s*([^\r\n|;]+)",
                plain_rec,
            )

        structured_fomc_verified = bool(
            evidence is not None and _is_trusted_event_evidence(
                evidence, kind="FOMC", event_name=plain_rec, event_date=date_value
            )
        )
        structured_fomc_date_listed = bool(
            evidence is not None and _is_trusted_fomc_date_listing_evidence(
                evidence, event_name=plain_rec, event_date=date_value
            )
        )
        structured_ecb_verified = bool(
            evidence is not None and _is_trusted_event_evidence(
                evidence, kind="ECB_COUNCIL", event_name=name, event_date=date_value
            )
        )
        structured_forexfactory_verified = bool(
            evidence is not None and _is_trusted_event_evidence(
                evidence, kind="FOREXFACTORY", event_name=name, event_date=date_value
            )
        )
        structured_bls_jolts_verified = bool(
            evidence is not None and _is_trusted_event_evidence(
                evidence, kind="BLS_JOLTS", event_name=name, event_date=date_value
            )
        )
        structured_fed_speaker_verified = bool(
            evidence is not None and _is_trusted_event_evidence(
                evidence, kind="FED_SPEAKER", event_name=name, event_date=date_value
            )
        )
        if _is_ecb_council_event(name):
            source_present = structured_ecb_verified
        elif _is_jolts_event(name):
            source_present = structured_bls_jolts_verified
        elif event_fomc_kind:
            source_present = structured_fomc_verified or structured_fomc_date_listed
        elif _is_fed_waller_speaker_event(name):
            source_present = structured_fed_speaker_verified
        elif re.search(r"(?i)\bFOMC\b", plain_rec):
            source_present = structured_fomc_verified or structured_fomc_date_listed
        elif _is_forexfactory_source(source_value):
            source_present = structured_forexfactory_verified
        else:
            legacy_fred_source = bool(
                re.search(r"(?i)\bfred\b", source_value)
                and not re.search(r"(?i)https://api\.stlouisfed\.org/fred/series/observations", source_value)
            )
            source_present = bool(
                not source_is_placeholder
                and not re.search(r"(?i)\b(?:CACHE|CACHED|STALE|VERALTET)\b", source_value)
                and (legacy_fred_source or (
                    source_live_verified if verification_value else _legacy_event_source_evidence(source_value)
                ))
            )
        if evidence is not None and (
            evidence.verified or structured_fomc_date_listed
        ):
            canonical_source = (
                (
                    f"Federal Reserve preliminary annual meeting calendar "
                    f"(date listed; time not listed) ({evidence.final_url})"
                    if structured_fomc_date_listed
                    else f"Federal Reserve official calendar ({evidence.final_url})"
                )
                if evidence.kind in {"FOMC", "FED_SPEAKER"}
                else (
                    f"ECB official calendar ({evidence.final_url})"
                    if evidence.kind == "ECB_COUNCIL"
                    else (
                        f"BLS official JOLTS release schedule ({evidence.final_url})"
                        if evidence.kind == "BLS_JOLTS"
                        else f"ForexFactory LIVE adapter ({evidence.final_url})"
                    )
                )
            )
            source_line_pattern = re.compile(r"(?im)^\s*(?:[-*•]\s*)?(?:Quelle|Source)\s*[:=].*$")
            inline_source_pattern = re.compile(r"(?i)(\|\s*(?:Quelle|Source)\s*[:=]\s*)[^|;\r\n]*")
            if evidence.kind == "FOMC":
                source_values = [
                    re.sub(
                        r"(?i)^\s*(?:[-*•]\s*)?(?:Quelle|Source)\s*[:=]\s*",
                        "",
                        line,
                    ).strip()
                    for line in rec.splitlines()
                    if source_line_pattern.match(line)
                ]
                source_values.extend(
                    value.strip()
                    for value in re.findall(
                        r"(?i)\|\s*(?:Quelle|Source)\s*[:=]\s*([^|;\r\n]*)",
                        rec,
                    )
                )
                distinct_sources = {
                    _fomc_source_identity(value)
                    for value in source_values
                }
                if len(distinct_sources) > 1:
                    findings.append(
                        "FOMC-Datensatz enthält widersprüchliche Quellenangaben"
                    )
                else:
                    if source_line_pattern.search(rec):
                        rec = source_line_pattern.sub("- Quelle: " + canonical_source, rec)
                    if inline_source_pattern.search(rec):
                        rec = inline_source_pattern.sub(
                            lambda match: match.group(1) + canonical_source, rec
                        )
                    if not source_values:
                        rec = rec.rstrip() + "\n- Quelle: " + canonical_source
            elif source_line_pattern.search(rec):
                # Preserve the pre-existing single-source normalization for
                # non-FOMC events; this change must not alter other adapters.
                rec = source_line_pattern.sub(
                    "- Quelle: " + canonical_source, rec, count=1
                )
            elif inline_source_pattern.search(rec):
                rec = inline_source_pattern.sub(lambda match: match.group(1) + canonical_source, rec, count=1)
            else:
                rec = rec.rstrip() + "\n- Quelle: " + canonical_source
            verification_line_pattern = re.compile(r"(?im)^\s*(?:[-*•]\s*)?(?:Quellenprüfung|Quellenpruefung)\s*[:=].*$")
            verified_detail = (
                (
                    "DATUM_OFFIZIELL_VORLÄUFIG_AUFGEFÜHRT; "
                    "UHRZEIT_NICHT_VERIFIZIERT — "
                )
                if structured_fomc_date_listed
                else "LIVE_VERIFIZIERT — "
            ) + evidence.detail
            if verification_line_pattern.search(rec):
                rec = verification_line_pattern.sub("- Quellenprüfung: " + verified_detail, rec)
            else:
                rec = rec.rstrip() + "\n- Quellenprüfung: " + verified_detail

            event_header_pattern = re.compile(
                r"(?im)^(\s*(?:[-*•]\s*)?Ereignis-Uhrzeit\s*[:=]\s*)([^|\r\n]*)(.*)$"
            )
            generic_heading = re.compile(
                r"(?im)^(\s*(?:[-*•]\s*)?)(?:\*\*)?(?:Ereignis|Termin|Event)\s+\d+(?:\*\*)?\s*[:：]\s*$"
            ) if evidence.kind == "FOREXFACTORY" else None
            if event_header_pattern.search(rec):
                if generic_heading and generic_heading.search(rec):
                    # The generic numbered heading already identifies the record.
                    # Keep the nested field as a time field, not a second event
                    # header (the report gate splits on Ereignis-Uhrzeit).
                    rec = event_header_pattern.sub(
                        lambda match: (
                            re.sub(r"(?i)Ereignis-Uhrzeit", "Uhrzeit", match.group(1))
                            + (evidence.event_time or "NICHT VERFÜGBAR (Kalenderfeed ohne Uhrzeit)")
                            + match.group(3)
                        ),
                        rec,
                        count=1,
                    )
                else:
                    rec = event_header_pattern.sub(
                        lambda match: (
                            match.group(1) + f"{evidence.event_name} ({evidence.event_date})" + match.group(3)
                        ),
                        rec,
                        count=1,
                    )
            if generic_heading:
                rec = generic_heading.sub(
                    lambda match: match.group(1) + "Ereignis: " + evidence.event_name,
                    rec,
                    count=1,
                )

            def upsert_verified_event_field(record: str, label: str, value: str) -> str:
                if not value:
                    return record
                inline_pattern = re.compile(
                    rf"(?i)(\|\s*(?:\*\*)?{re.escape(label)}(?:\*\*)?\s*[:=]\s*)[^|;\r\n]*"
                )
                if inline_pattern.search(record):
                    return inline_pattern.sub(lambda match: match.group(1) + value, record, count=1)
                field_pattern = re.compile(
                    rf"(?im)^(\s*(?:[-*•]\s*)?(?:\*\*)?{re.escape(label)}(?:\*\*)?\s*[:=]\s*)[^\r\n]*$"
                )
                if field_pattern.search(record):
                    return field_pattern.sub(
                        lambda match: match.group(1) + value, record, count=1
                    )
                return record.rstrip() + f"\n- {label}: {value}"

            if evidence.kind == "FOMC" and not evidence.verified:
                if structured_fomc_date_listed:
                    rec = upsert_verified_event_field(rec, "Datum", evidence.event_date)
                    rec = upsert_verified_event_field(
                        rec, "Uhrzeit",
                        "NICHT VERFÜGBAR (im vorläufigen Jahreskalender nicht ausgewiesen)",
                    )
                    rec = upsert_verified_event_field(
                        rec, "Zeitzone",
                        "NICHT VERFÜGBAR (keine verifizierte Uhrzeit)",
                    )
                else:
                    # Do not keep model/project-calendar clocks when the official
                    # month page did not verify them.
                    rec = upsert_verified_event_field(
                        rec, "Uhrzeit", "NICHT VERFÜGBAR (nicht live verifiziert)"
                    )
                    rec = upsert_verified_event_field(
                        rec, "Zeitzone",
                        "NICHT VERFÜGBAR (keine verifizierte Uhrzeit)",
                    )
            if evidence.kind == "FOREXFACTORY":
                rec = upsert_verified_event_field(rec, "Datum", evidence.event_date)
                date_value = evidence.event_date
                date_m = re.search(
                    r"(?im)^\s*(?:[-*•]\s*)?(?:Datum|Date)\s*[:=]\s*([^\r\n|;]+)",
                    re.sub(r"\*\*([^*]+)\*\*", r"\1", rec),
                )
                # A data-month label describes the previous observation, not
                # the upcoming release. Keep it, but never let it stand in for
                # the independently verified release/reporting period.
                previous_month_pattern = re.compile(
                    r"(?im)^(\s*(?:[-*•]\s*)?)(?:Zeitraum)\s*[:=](\s*Datenmonat\b[^\r\n]*)$"
                )
                rec = previous_month_pattern.sub(
                    lambda match: re.sub(r"[-*•]\s*$", "", match.group(1))
                    + "Vorwert-Datenmonat:" + match.group(2),
                    rec,
                    count=1,
                )
            rec = upsert_verified_event_field(rec, "Uhrzeit", evidence.event_time)
            rec = upsert_verified_event_field(rec, "Zeitzone", evidence.timezone)
            if evidence.kind == "BLS_JOLTS":
                rec = upsert_verified_event_field(
                    rec, "Berichtszeitraum", evidence.reporting_period or "NICHT VERFÜGBAR"
                )
                if source_value:
                    rec = upsert_verified_event_field(
                        rec, "Datenquelle",
                        source_value + " (bestehende Wertquellenangabe; Werte nicht durch BLS-Terminprüfung verifiziert)",
                    )
            elif evidence.kind == "ECB_COUNCIL":
                rec = upsert_verified_event_field(
                    rec, "Berichtszeitraum", evidence.reporting_period
                )
            elif evidence.kind == "FOMC":
                last_value_match = re.search(
                    r"(?im)^\s*(?:[-*•]\s*)?Letzter Wert\s*[:=]\s*([^\r\n]+)", rec
                )
                consensus_match = re.search(
                    r"(?im)^\s*(?:[-*•]\s*)?Konsens\s*[:=]\s*([^\r\n]+)", rec
                )
                if last_value_match and not re.match(
                    r"(?i)NICHT VERFÜGBAR", last_value_match.group(1).strip()
                ):
                    rec = upsert_verified_event_field(
                        rec, "Unverifizierter Vorwert", last_value_match.group(1).strip()
                    )
                if consensus_match and not re.match(
                    r"(?i)NICHT VERFÜGBAR", consensus_match.group(1).strip()
                ):
                    rec = upsert_verified_event_field(
                        rec, "Unverifizierte Markterwartung", consensus_match.group(1).strip()
                    )
                rec = upsert_verified_event_field(
                    rec, "Letzter Wert",
                    "NICHT VERFÜGBAR (Fed-Kalender bestätigt keinen vorherigen Zielkorridor)",
                )
                rec = upsert_verified_event_field(
                    rec, "Konsens",
                    "NICHT VERFÜGBAR (keine separat live verifizierte Futures-Quelle)",
                )
                no_statistical_period = (
                    "NICHT VERFÜGBAR (Sitzungstermin; kein statistischer Berichtszeitraum)"
                )
                existing_period_labels = [
                    label for label in ("Zeitraum", "Berichtszeitraum")
                    if re.search(
                        rf"(?im)(?:^|[|;]\s*)(?:[-*•]\s*)?{label}\s*[:=]",
                        rec,
                    )
                ]
                for period_label in existing_period_labels or ["Zeitraum"]:
                    rec = upsert_verified_event_field(
                        rec, period_label, no_statistical_period
                    )
            elif evidence.kind == "FOREXFACTORY":
                rec = upsert_verified_event_field(
                    rec, "Berichtszeitraum",
                    evidence.reporting_period
                    or "NICHT VERFÜGBAR (ForexFactory-Feed enthält keinen Berichtszeitraum)",
                )
                rec = upsert_verified_event_field(
                    rec, "Letzter Wert",
                    evidence.previous
                    or "NICHT VERFÜGBAR (ForexFactory-Feed enthält keinen Vorwert)",
                )
                rec = upsert_verified_event_field(
                    rec, "Konsens",
                    evidence.consensus
                    or "NICHT VERFÜGBAR (ForexFactory-Feed enthält keinen Konsens)",
                )
                rec = upsert_verified_event_field(
                    rec, "Istwert",
                    evidence.actual
                    or "NICHT VERFÜGBAR (ForexFactory-Feed enthält keinen Istwert)",
                )
                value_fields = [
                    name for name, value in (
                        ("Berichtszeitraum", evidence.reporting_period),
                        ("Vorwert", evidence.previous),
                        ("Konsens", evidence.consensus),
                        ("Istwert", evidence.actual),
                    ) if value
                ]
                rec = upsert_verified_event_field(
                    rec,
                    "Wert-Provenienz",
                    (
                        f"ForexFactory JSON; Felder={','.join(value_fields) or 'keine Wertfelder geliefert'}; "
                        f"URL={evidence.final_url}; Payload-SHA256={evidence.response_sha256}"
                    ),
                )
        if event_fomc_kind and not structured_fomc_verified:
            # An unsuccessful or impossible verification (for example because
            # the event date is missing) must never leave assumed 14:00/14:30
            # clocks in the final report. This also covers FOMC Minutes, which
            # require their own publication verifier and cannot borrow the
            # decision/press-conference calendar evidence.
            if structured_fomc_date_listed:
                unavailable_time = (
                    "NICHT VERFÜGBAR (im vorläufigen Jahreskalender nicht ausgewiesen)"
                )
            else:
                unavailable_time = "NICHT VERFÜGBAR (nicht live verifiziert)"
            unavailable_zone = "NICHT VERFÜGBAR (keine verifizierte Uhrzeit)"
            for label, value in (
                ("Uhrzeit", unavailable_time),
                ("Zeitzone", unavailable_zone),
            ):
                field_pattern = re.compile(
                    rf"(?im)^(\s*(?:[-*•]\s*)?{label}\s*[:=]\s*)[^\r\n]*$"
                )
                if field_pattern.search(rec):
                    rec = field_pattern.sub(
                        lambda match, replacement=value: match.group(1) + replacement,
                        rec,
                        count=1,
                    )
                else:
                    rec = rec.rstrip() + f"\n- {label}: {value}"
            no_statistical_period = (
                "NICHT VERFÜGBAR (Sitzungstermin; kein statistischer Berichtszeitraum)"
            )
            period_labels_found = False
            for period_label in ("Zeitraum", "Berichtszeitraum"):
                period_pattern = re.compile(
                    rf"(?im)^(\s*(?:[-*•]\s*)?{period_label}\s*[:=]\s*)[^\r\n]*$"
                )
                if period_pattern.search(rec):
                    rec = period_pattern.sub(
                        lambda match, replacement=no_statistical_period: (
                            match.group(1) + replacement
                        ),
                        rec,
                        count=1,
                    )
                    period_labels_found = True
            if not period_labels_found:
                rec = rec.rstrip() + "\n- Zeitraum: " + no_statistical_period
            # Compact production records may encode the assumed clock in the
            # record header itself ("Ereignis-Uhrzeit: 09.12.2026 14:00").
            # When no trusted event evidence exists, preserve the record boundary
            # but replace that header with the event identity, not an unverified
            # date/time pair. The separate Datum field remains authoritative.
            event_header_pattern = re.compile(
                r"(?im)^(\s*(?:[-*•]\s*)?Ereignis-Uhrzeit\s*[:=]\s*)[^\r\n]*$"
            )
            event_header_label = {
                "DECISION": "FOMC Zinsentscheid",
                "PRESS_CONFERENCE": "FOMC Pressekonferenz",
                "MINUTES": "FOMC Minutes / Sitzungsprotokoll",
            }.get(event_fomc_kind, "FOMC-Ereignis")
            rec = event_header_pattern.sub(
                lambda match: match.group(1) + event_header_label,
                rec,
                count=1,
            )
            if not structured_fomc_date_listed:
                source_field_pattern = re.compile(
                    r"(?im)^(\s*(?:[-*•]\s*)?(?:Quelle|Source)\s*[:=]\s*)[^\r\n]*$"
                )
                replacement_source = (
                    "Federal Reserve, Projektkalender "
                    "(nicht live verifiziert; Monatskalender-Prüfung fehlgeschlagen)"
                )
                if source_field_pattern.search(rec):
                    rec = source_field_pattern.sub(
                        lambda match: match.group(1) + replacement_source,
                        rec,
                        count=1,
                    )

        date_is_placeholder = bool(re.match(
            r"(?i)^(?:NICHT VERFÜGBAR|NICHT VERFUEGBAR|NICHT BEKANNT|UNBEKANNT|FEHLT|UNKLAR|TBD|TBA|N/?A|NA)(?:\b|\s*\()",
            date_value,
        ))
        date_present = bool(date_value) and not date_is_placeholder and _is_valid_calendar_event_date(date_value)
        # A named event with neither a valid date surviving the existing
        # calendar checks nor a verifiable source is unsupported, not an
        # actionable calendar entry. A merely supplied but unverified date
        # (for example, for a FOMC speaker) is not sufficient evidence.
        # Remove that record instead of letting a model-generated placeholder
        # downgrade an otherwise complete analysis. Records with a verified
        # date or trusted source evidence remain subject to the existing
        # fail-closed checks below.
        event_id_match = re.search(
            r"(?im)^\s*(?:[-*•]\s*)?Event-ID\s*[:=]\s*(FOMC_[A-Z0-9_]*_SPEAKS)\s*$",
            plain_rec,
        )
        is_unverified_fomc_speaker_placeholder = bool(
            re.search(
                r"(?i)\bFOMC\s+Member\s+[A-Z][A-Za-z.\'-]+(?:\s+[A-Z][A-Za-z.\'-]+)*\s+Speaks?\b",
                plain_rec,
            )
            or event_id_match
        )
        if (
            is_unverified_fomc_speaker_placeholder
            and not date_present
            and not source_present
        ):
            discarded_unverifiable_events += 1
            findings.append(
                "Ereignis ohne Datum und verifizierte Quelle entfernt"
            )
            continue
        if not source_present and not event_fomc_kind:
            findings.append("Ereignis ohne verifizierte Quelle")
        if not date_present:
            findings.append("Ereignis ohne Datum")
        if not date_present and not date_m:
            # Make the missing date explicit in the report rather than leaving
            # the reader to infer it from a finding or from the period text.
            rec = rec.rstrip() + "\n- Datum: NICHT VERFÜGBAR"
        if not source_present or not date_present:
            reason = []
            if not date_present:
                reason.append("Datum nicht belegt")
            if not source_present:
                reason.append("Quelle fehlt, ist nicht vertrauenswürdig oder nicht live verifiziert")
                if event_fomc_kind and evidence is not None and not evidence.verified:
                    verifier_detail = str(getattr(evidence, "detail", "") or "").strip()
                    if verifier_detail:
                        reason.append("Fed-Verifikationsdiagnose: " + verifier_detail)
            status_pattern = re.compile(
                r"(?im)^(\s*(?:[-*•]\s*)?(?:\*\*(?:Quellenprüfung|Quellenpruefung):\*\*|\*\*(?:Quellenprüfung|Quellenpruefung)\*\*|(?:Quellenprüfung|Quellenpruefung))\s*[:=]?\s*)[^\r\n]*$"
            )
            downgraded_status = "NICHT VERIFIZIERT (" + "; ".join(reason) + ")"
            if status_pattern.search(rec):
                # Normalize every duplicate status field. A later LIVE_VERIFIZIERT
                # marker must not contradict the authoritative downgrade.
                rec = status_pattern.sub(
                    lambda match: match.group(1) + downgraded_status,
                    rec,
                )
            else:
                rec = rec.rstrip() + "\n- Quellenprüfung: " + downgraded_status
        # Re-evaluate the normalized record, not the pre-normalization copy;
        # an earlier LIVE_VERIFIZIERT marker may have been downgraded above.
        plain_rec = re.sub(r"\*\*([^*]+)\*\*", r"\1", rec)
        if event_fomc_kind == "MINUTES" and not structured_fomc_verified:
            findings.append(
                "FOMC-Minutes/Protokoll nicht über eine eigene offizielle "
                "Veröffentlichungsquelle verifiziert"
            )
        elif event_fomc_kind and not structured_fomc_verified:
            if structured_fomc_date_listed:
                findings.append(
                    "FOMC-Uhrzeit nicht live verifiziert; Datum im vorläufigen "
                    "Fed-Jahreskalender aufgeführt"
                )
            else:
                findings.append(
                    "FOMC-Ereignis nicht live gegen den offiziellen Fed-Kalender verifiziert"
                )
        if _fomc_event_kind_from_record(plain_rec):
            # When repeated same-event blocks were merged, collapse only exact
            # duplicate identity/source/status fields. Conflicting values are
            # deliberately retained so the report remains fail-closed.
            seen_fomc_fields = {}
            cleaned_fomc_lines = []
            for field_line in rec.splitlines():
                field_match = re.match(
                    r"(?i)^\s*(?:[-*•]\s*)?(Event-ID|Datum|Uhrzeit|Zeitzone|Kennzahl|Quelle|Quellenprüfung)\s*[:=]\s*(.*)$",
                    field_line,
                )
                if field_match:
                    field_key = field_match.group(1).casefold()
                    field_value = re.sub(r"\s+", " ", field_match.group(2)).strip().casefold()
                    if field_key in seen_fomc_fields:
                        if seen_fomc_fields[field_key] == field_value:
                            continue
                        findings.append(
                            f"FOMC-Datensatz enthält widersprüchliche Werte für Feld '{field_match.group(1)}'"
                        )
                    seen_fomc_fields[field_key] = field_value
                cleaned_fomc_lines.append(field_line)
            rec = "\n".join(cleaned_fomc_lines)
        unique.append(rec)
    rebuilt = "\n".join(intro + ([""] if intro and unique else []) + [r for r in unique])
    if not unique and discarded_unverifiable_events:
        # If every concrete record was unsupported, leave a clear empty-state
        # declaration. Preserve any explanatory text that preceded the first
        # event record; it is not part of the discarded placeholder.
        # This exact wording is recognized by the downstream report gate as
        # an explicit no-events result.
        preserved_intro = rebuilt.rstrip()
        clean_body = (
            "\n" + preserved_intro + "\n\n"
            if preserved_intro
            else "\n\n"
        ) + "* Keine relevanten Ereignisse im geprüften Zeitraum.\n\n"
        return (
            report_text[:start] + clean_body + report_text[end:],
            sorted(set(findings)),
        )
    if not unique and body.strip():
        findings.append("Ereignisradar konnte nicht sicher normalisiert werden")
        return report_text, findings
    return report_text[:start] + "\n" + rebuilt.rstrip() + "\n\n" + report_text[end:], sorted(set(findings))



def _trading_radar_candidate_section_bounds(report_text: str) -> tuple[int, int] | None:
    """Locate the candidate section through the canonical public contract or legacy layout."""
    if not isinstance(report_text, str):
        return None
    from trading_radar_five_part import (
        FIVE_SECTION_NAMES, _mask_fenced_code, public_section_matches,
    )

    public_matches = public_section_matches(report_text)
    public_candidates = [
        match for match in public_matches
        if match.group("title").strip().casefold() == FIVE_SECTION_NAMES[3].casefold()
    ]
    if public_candidates:
        if len(public_candidates) != 1:
            return None
        candidate_match = public_candidates[0]
        later_public = [
            match for match in public_matches if match.start() > candidate_match.start()
        ]
        if not later_public or later_public[0].group("title").strip().casefold() != FIVE_SECTION_NAMES[4].casefold():
            return None
        return candidate_match.end(), later_public[0].start()

    masked_report = _mask_fenced_code(report_text)
    legacy = re.search(
        r"(?im)^[ \t]{0,3}(?:#{1,6}\s*)?5\s*[.·]\s*Technische Kandidaten[^\r\n]*\r?\n",
        masked_report,
    )
    if legacy:
        start = legacy.end()
        # A Markdown section heading numbered 6 is a hard boundary even when
        # its legacy title is "Fazit" rather than "Portfolio & Risiko".
        # Keep the unmarked legacy boundary strict to avoid mistaking numbered
        # narrative lines for section headings.
        next_heading = re.search(
            r"(?im)^[ \t]{0,3}(?:"
            r"#{1,6}[ \t]*6\s*[.·][ \t]+[^\r\n]*"
            r"|6\s*[.·][ \t]+Portfolio\s*&\s*Risiko[^\r\n]*"
            r")$",
            masked_report[start:],
        )
        return (start, start + next_heading.start()) if next_heading else (start, len(report_text))
    return None


def get_candidate_section_body(report_text: str) -> str:
    """Return the candidate-section body from either supported report layout."""
    bounds = _trading_radar_candidate_section_bounds(report_text)
    if not bounds:
        return ""
    start, end = bounds
    return report_text[start:end]


def _candidate_group_bodies(candidate_section: str):
    from trading_radar_five_part import _mask_fenced_code
    candidate_section = _mask_fenced_code(candidate_section)
    required_groups = (
        "JETZT TECHNISCH PRÜFEN",
        "AUF TRIGGER WARTEN",
        "EREIGNIS ABWARTEN",
        "NICHT HANDELBAR",
    )
    group_pattern = re.compile(
        r"(?im)^[ \t]*(?:#{1,6}[ \t]*)?(?:[-*•][ \t]*)?(?:\*\*)?("
        + "|".join(re.escape(group) for group in sorted(required_groups, key=len, reverse=True))
        + r")(?:\*\*)?[ \t]*[:：][ \t]*([^\r\n]*)$"
    )
    matches = list(group_pattern.finditer(candidate_section))
    if len(matches) != len(required_groups):
        return None
    by_group = {}
    for match in matches:
        group = re.sub(r"\s+", " ", match.group(1)).strip().upper()
        by_group.setdefault(group, []).append(match)
    if set(by_group) != set(required_groups) or any(len(items) != 1 for items in by_group.values()):
        return None
    bodies = {}
    ordered = sorted(matches, key=lambda match: match.start())
    for index, match in enumerate(ordered):
        group = re.sub(r"\s+", " ", match.group(1)).strip().upper()
        end = ordered[index + 1].start() if index + 1 < len(ordered) else len(candidate_section)
        inline = (match.group(2) or "").strip()
        remainder = candidate_section[match.end():end].strip()
        bodies[group] = "\n".join(part for part in (inline, remainder) if part).strip()
    return bodies


def report_explicitly_declares_no_technical_candidates(report_text: str) -> bool:
    """True only if all actionable groups are explicitly empty and every remaining record is non-tradable."""
    return report_has_explicit_empty_candidate_groups(report_text)


def report_has_explicit_empty_candidate_groups(report_text: str) -> bool:
    """Validate all four groups: three actionable groups empty; non-tradable records fully classified."""
    body = get_candidate_section_body(report_text)
    if not body:
        return False
    groups = _candidate_group_bodies(body)
    if groups is None:
        return False
    empty_marker = re.compile(
        r"(?i)^(?:keine kandidaten(?: in dieser gruppe)?|0 kandidaten|explizit leer|leer)[ \t.!—-]*$"
    )
    candidate_start = re.compile(r"(?im)^[ \t]*[-*•][ \t]+Asset/Ticker\s*[:：=]")
    # No actionable candidate may be hidden inside a group declared empty.
    for group in (
        "JETZT TECHNISCH PRÜFEN",
        "AUF TRIGGER WARTEN",
        "EREIGNIS ABWARTEN",
    ):
        group_body = groups[group]
        if candidate_start.search(group_body) or not empty_marker.fullmatch(group_body):
            return False
    # The non-tradable group may legitimately contain records. Every such record
    # must explicitly remain in that group; no actionable record is accepted here.
    nontradable_body = groups["NICHT HANDELBAR"]
    starts = list(candidate_start.finditer(nontradable_body))
    if not starts:
        return bool(empty_marker.fullmatch(nontradable_body))
    for index, match in enumerate(starts):
        end = starts[index + 1].start() if index + 1 < len(starts) else len(nontradable_body)
        chunk = nontradable_body[match.start():end]
        status = re.search(
            r"(?im)^[ \t]*(?:[-*•][ \t]*)?Statusgruppe\s*[:：=]\s*([^\r\n]+)",
            chunk,
        )
        normalized_status = (
            re.sub(r"\s+", " ", status.group(1)).strip().upper()
            if status else ""
        )
        if normalized_status not in {
            "NICHT HANDELBAR",
            "VERWERFEN / INVALIDIERT",
            "VERWORFEN / INVALIDIERT",
        }:
            return False
    return True


def downgrade_ohlcv_affected_candidates(report_text: str, audit: Mapping[str, Any]) -> str:
    """Mark only affected candidates non-tradable in either report layout."""
    affected = {
        str(t).strip().upper()
        for key in ("missing_tickers", "stale_tickers", "recent_invalid_ohlcv_tickers")
        for t in (audit.get(key) or [])
    }
    if not affected:
        return report_text
    bounds = _trading_radar_candidate_section_bounds(report_text)
    if not bounds:
        return report_text
    start, end = bounds
    section = report_text[start:end]
    from trading_radar_five_part import _mask_fenced_code
    scan_section = _mask_fenced_code(section)
    starts = list(re.finditer(r"(?im)^[ \t]*[-*•][ \t]+.*Asset/Ticker\s*[:：]", scan_section))
    if not starts:
        starts = list(re.finditer(r"(?im)^[ \t]*[-*•][ \t]+.*(?:Asset/Ticker|Ticker|Asset)\s*[:：=]", scan_section))
    if not starts:
        return report_text
    chunks = []
    cursor = 0
    for index, match in enumerate(starts):
        chunks.append(section[cursor:match.start()])
        block_end = starts[index + 1].start() if index + 1 < len(starts) else len(section)
        block = section[match.start():block_end]
        scan_block = scan_section[match.start():block_end]
        ticker_values = set(re.findall(r"\(([A-Z0-9.^=!-]+(?:\.[A-Z0-9]+)?)\)", scan_block, re.I))
        ticker_values.update(re.findall(r"(?i)(?:Ticker|Asset/Ticker)\s*[:：=]\s*([A-Z0-9.^=!-]+)", scan_block))
        matched_affected = sorted(t.upper() for t in ticker_values if t.upper() in affected)
        plain_block = re.sub(r"\*\*([^*]+):\*\*", r"\1:", scan_block)
        existing_nontradable = re.search(
            r"(?i)(?:Regel[-/ ]*Datenstatus|Regelstatus|Datenstatus)\s*[:：=]\s*NICHT HANDELBAR",
            plain_block,
        )
        if matched_affected and not existing_nontradable:
            status_pattern = re.compile(
                r"(?im)^[ \t]*(?:[-*•][ \t]*)?(?:Regel[-/ ]*Datenstatus|Regelstatus|Datenstatus)\s*[:：=].*$"
            )
            note = "OHLCV für " + ", ".join(matched_affected) + " nicht aktuell/vollständig; Setup bis zur Datenprüfung nicht handelbar"
            if status_pattern.search(plain_block):
                lines = block.splitlines()
                scan_lines = scan_block.splitlines()
                for line_index, line in enumerate(lines):
                    scan_line = scan_lines[line_index] if line_index < len(scan_lines) else ""
                    plain_line = re.sub(r"\*\*([^*]+):\*\*", r"\1:", scan_line)
                    if re.match(r"(?i)^\s*(?:[-*•]\s*)?(?:Regel[-/ ]*Datenstatus|Regelstatus|Datenstatus)\s*[:：=]", plain_line):
                        prefix = re.split(r"[:：=]", plain_line, maxsplit=1)[0].strip().lstrip("-*• ").strip()
                        lines[line_index] = "  - " + prefix + ": NICHT HANDELBAR"
                        break
                block = "\n".join(lines)
            else:
                block = block.rstrip() + "\n  - Regel-/Datenstatus: NICHT HANDELBAR\n"
            if "OHLCV-Datenhinweis:" not in scan_block:
                block = block.rstrip() + "\n  - OHLCV-Datenhinweis: " + note + "\n"
        chunks.append(block)
        cursor = block_end
    chunks.append(section[cursor:])
    new_section = "".join(chunks)
    return report_text[:start] + new_section + report_text[end:]


def validate_ohlcv_audit(audit: Mapping[str, Any], *, explicit_no_candidates: bool = False) -> list[str]:
    """Validate audit integrity; universe-wide gaps are disclosed, not an automatic report veto.

    Candidate-specific consequences belong to the candidate's own tradeability status.
    """
    findings = []
    universe, covered = audit.get("universe_count"), audit.get("covered_count")
    if not isinstance(universe, int) or isinstance(universe, bool) or not isinstance(covered, int) or isinstance(covered, bool):
        return ["OHLCV-Prüfung ohne gültige Universums-/Abdeckungszahlen"]
    if universe < 0 or covered < 0 or covered > universe:
        return ["Widersprüchliche OHLCV-Abdeckungszahlen"]
    status = str(audit.get("status", "unavailable")).casefold()
    if status == "unavailable":
        return [str(audit.get("error") or "OHLCV-Datenbank oder Audit nicht verfügbar")]
    if status == "complete" and covered != universe:
        findings.append("OHLCV-Status complete widerspricht den aktuellen Abdeckungszahlen")
        findings.append(f"OHLCV-Abdeckung nicht vollständig: {covered}/{universe} Symbole abgedeckt")
        return findings
    if covered < universe or status in {"gaps", "partial", "incomplete"}:
        # Universe-Lücken dürfen nur dann rein dokumentarisch bleiben, wenn
        # das Audit eine tatsächlich nichtleere, verwertbare Kandidatenbewertung
        # mitliefert. Ein vorhandener Schlüssel mit []/None/falschem Typ ist
        # kein Nachweis, dass Kandidatenfolgen geprüft wurden.
        affected_candidates = audit.get("affected_candidates")
        has_affected_rows = (
            isinstance(affected_candidates, (list, tuple, set))
            and any(
                (isinstance(item, str) and item.strip())
                or (
                    isinstance(item, Mapping)
                    and any(
                        isinstance(item.get(key), str) and item.get(key).strip()
                        for key in ("ticker", "symbol", "asset", "candidate")
                    )
                )
                for item in affected_candidates
            )
        )
        # A complete candidate mapping with an explicitly empty affected list is
        # a valid assessment: the named candidates were checked and none overlaps
        # current missing/stale/recent-invalid OHLCV symbols. Universe-wide gaps
        # remain disclosed; they must not block unrelated, fully mapped candidates.
        checked = audit.get("candidate_tickers_checked")
        unmapped = audit.get("unmapped_candidate_tickers")
        has_complete_zero_impact_assessment = (
            audit.get("candidate_mapping_complete") is True
            and isinstance(checked, (list, tuple, set))
            and any(isinstance(item, str) and item.strip() for item in checked)
            and isinstance(unmapped, (list, tuple, set))
            and not any(isinstance(item, str) and item.strip() for item in unmapped)
            and isinstance(affected_candidates, (list, tuple, set))
            and len(affected_candidates) == 0
        )
        has_candidate_assessment = has_affected_rows or has_complete_zero_impact_assessment
        if not has_candidate_assessment and not explicit_no_candidates:
            if covered < universe:
                findings.append(
                    f"OHLCV-Symbolabdeckung nicht vollständig: {covered}/{universe} Symbole abgedeckt"
                )
            else:
                # Symbol coverage and candle quality are separate dimensions:
                # all symbols may exist while stale/invalid/gapped history still
                # requires disclosure. Never call 862/862 "not fully covered".
                findings.append(
                    f"OHLCV-Datenqualitätsstatus '{status}' trotz Symbolabdeckung "
                    f"{covered}/{universe}; Datenlücken/Veraltung/ungültige Kerzen separat prüfen"
                )
            findings.append(
                "OHLCV-Kandidatenfolgen fehlen: affected_candidates ist leer/ungültig "
                "und es liegt kein vollständiger Kandidaten-Mapping-Nachweis vor"
            )
    # Kandidatenbezogene Auswirkungen werden zusätzlich einzeln markiert; eine
    # globale Datenlücke darf nicht dazu führen, dass betroffene Kandidaten
    # stillschweigend als handelbar erscheinen.
    return findings
