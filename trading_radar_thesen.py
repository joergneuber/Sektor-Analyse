"""Validierung und persistente Ablage strukturierter Trading-Radar-Thesen.

Die Langtext-Historie bleibt unverändert. Dieses Register ist ein kompakter,
maschinenlesbarer Zusatz und wird nur aus einem explizit markierten JSON-Block
in einer echten Gemini-Auswertung aktualisiert.
"""
from __future__ import annotations

import json
import math
import os
import re
import tempfile
import hashlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

BLOCK_RE = re.compile(r"```TRADING_RADAR_THESEN_JSON\s*(.*?)\s*```", re.S)
CANONICAL_STATUSES = frozenset({
    "NEU", "BESTÄTIGT", "ABGESCHWÄCHT", "WARTET AUF EREIGNIS",
    "INVALIDIERT", "ERSETZT",
})
TERMINAL_STATUSES = frozenset({"INVALIDIERT", "ERSETZT"})
# Historical values are tolerated only on already archived persisted records;
# they are not valid states for incoming JSON or active theses.
LEGACY_ARCHIVE_STATUSES = frozenset({"VERSTAERKT", "WIDERLEGT", "UNKLAR", "ARCHIVIERT"})
# Exact marker emitted by the pre-lifecycle implementation when it archived a
# thesis merely because the model omitted it from the current report. Such
# records must remain inactive, but must not block every later register update.
LEGACY_OMISSION_ARCHIVE_REASON = (
    "Im aktuellen Thesenblock nicht enthalten; nicht stillschweigend gelöscht."
)
MIGRATED_LEGACY_OMISSION_ARCHIVE_REASON = (
    "Legacy-Archivierung durch frühere Auslassungslogik; keine explizite "
    "Invalidierung oder Ersetzung belegt."
)
# These spellings are accepted only as legacy input aliases and are always
# normalized before validation/persistence. Prompts must emit canonical Unicode.
STATUS_ALIASES = {
    "BESTAETIGT": "BESTÄTIGT",
    "ABGESCHWAECHT": "ABGESCHWÄCHT",
    "WARTET_AUF_EVENT": "WARTET AUF EREIGNIS",
}
VALID_STATUS = CANONICAL_STATUSES | frozenset(STATUS_ALIASES)

REQUIRED = {
    "thesis_id", "thesis", "horizon", "alternative", "evidence", "counter_evidence",
    "confidence", "confirm_triggers", "invalidate_triggers",
    "event_dependencies", "asset_classes", "candidates", "status", "replaced_by",
}


def canonicalize_thesis_status(value: Any) -> str:
    """Normalize only the three documented legacy ASCII aliases."""
    raw = re.sub(r"\s+", " ", str(value or "").strip()).upper()
    return STATUS_ALIASES.get(raw, raw)



def _find_thesis_json_block(report: str):
    """Find one canonical thesis fence or one unambiguous legacy JSON fence."""
    text = str(report or "")
    canonical = list(BLOCK_RE.finditer(text))
    if len(canonical) > 1:
        raise ValueError("Mehrere TRADING_RADAR_THESEN_JSON-Blöcke sind nicht zulässig")
    if canonical:
        match = canonical[0]
        payload = json.loads(match.group(1))
        if not isinstance(payload, dict) or not isinstance(payload.get("theses"), list):
            raise ValueError("TRADING_RADAR_THESEN_JSON muss ein Objekt mit theses[] sein")
        return match, payload

    # Backward compatibility for Gemini's plain ```json fence. Limit recovery
    # to section 2 and require a single object with the thesis-register shape;
    # unrelated JSON elsewhere in the report is never adopted as a register.
    section2_matches = list(re.finditer(
        r"(?im)^[ \t]*(?:#{1,6}\s*)?2\s*[.·]\s*Thesen-Update[^\r\n]*$", text
    ))
    section3_matches = list(re.finditer(
        r"(?im)^[ \t]*(?:#{1,6}\s*)?3\s*[.·]\s*Ereignisradar[^\r\n]*$", text
    ))
    # Fail closed: a generic JSON fence is recoverable only inside a complete,
    # unambiguous section-2 body. Missing/duplicate/out-of-order boundaries must
    # never widen the search to the entire report or into later sections.
    if len(section2_matches) != 1 or len(section3_matches) != 1:
        return None
    section2, section3 = section2_matches[0], section3_matches[0]
    if section2.start() >= section3.start():
        return None
    region_start, region_end = section2.end(), section3.start()
    generic_pattern = re.compile(
        r"(?ms)^```json(?:[ \t]+TRADING_RADAR_THESEN_JSON)?[ \t]*\r?\n(.*?)^```[ \t]*$",
        re.IGNORECASE,
    )
    inline_generic_pattern = re.compile(
        r"(?ms)(?<=\S)(`{3,})json(?:[ \t]+TRADING_RADAR_THESEN_JSON)?[ \t]*\r?\n"
        r"(.*?)^`{3,}[ \t]*$",
        re.IGNORECASE,
    )
    candidates = []
    for pattern in (generic_pattern, inline_generic_pattern):
        for match in pattern.finditer(text, region_start, region_end):
            try:
                payload = json.loads(match.group(1 if pattern is generic_pattern else 2).strip())
            except (TypeError, ValueError):
                continue
            if isinstance(payload, dict) and isinstance(payload.get("theses"), list):
                candidates.append((match, payload))
    if len(candidates) > 1:
        raise ValueError("Mehrere generische JSON-Blöcke mit theses[] sind nicht eindeutig")
    if not candidates:
        return None
    return candidates[0]


def extract_thesis_payload(report: str) -> dict[str, Any] | None:
    """Read one canonical thesis block or one unambiguous legacy JSON fence."""
    found = _find_thesis_json_block(report)
    return found[1] if found else None


def validate_theses(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Validate the canonical thesis payload and its replacement references."""
    theses = payload.get("theses")
    if not isinstance(theses, list):
        raise ValueError("theses muss eine Liste sein")
    checked: list[dict[str, Any]] = []
    by_id: dict[str, dict[str, Any]] = {}
    seen: set[str] = set()
    for index, thesis in enumerate(theses):
        if not isinstance(thesis, dict):
            raise ValueError(f"These {index}: Eintrag muss ein Objekt sein")
        # Backward-compatible, deterministic migration: for every non-ERSETZT
        # legacy thesis, the only valid replacement value is null.
        if (
            "replaced_by" not in thesis
            and canonicalize_thesis_status(thesis.get("status")) != "ERSETZT"
        ):
            thesis["replaced_by"] = None
        missing = REQUIRED - thesis.keys()
        if missing:
            raise ValueError(f"These {index}: Pflichtfelder fehlen: {', '.join(sorted(missing))}")
        tid = thesis["thesis_id"]
        if not isinstance(tid, str) or not tid.strip():
            raise ValueError(f"These {index}: thesis_id muss ein nichtleerer Text sein")
        if tid != tid.strip():
            raise ValueError(
                f"These {index}: thesis_id darf keine umgebenden Leerzeichen enthalten"
            )
        if tid in seen:
            raise ValueError(f"Doppelte thesis_id im Lauf: {tid}")
        seen.add(tid)
        by_id[tid] = thesis
        thesis["status"] = canonicalize_thesis_status(thesis["status"])
        status = thesis["status"]
        if status not in CANONICAL_STATUSES:
            raise ValueError(f"These {tid}: ungueltiger Status {status!r}")
        successor = thesis["replaced_by"]
        if status == "ERSETZT":
            if not isinstance(successor, str) or not successor.strip():
                raise ValueError(f"These {tid}: ERSETZT benötigt eine nichtleere replaced_by-ID")
            if successor != successor.strip():
                raise ValueError(f"These {tid}: replaced_by darf keine umgebenden Leerzeichen enthalten")
            if successor == tid:
                raise ValueError(f"These {tid}: replaced_by darf nicht auf dieselbe thesis_id zeigen")
        elif successor is not None:
            raise ValueError(f"These {tid}: replaced_by muss bei Status {status} null sein")
        for field in ("evidence", "counter_evidence", "confirm_triggers", "invalidate_triggers", "event_dependencies", "asset_classes", "candidates"):
            if not isinstance(thesis[field], list):
                raise ValueError(f"These {tid}: {field} muss eine Liste sein")
        for field in ("thesis", "horizon", "alternative", "confidence"):
            if not isinstance(thesis[field], str) or not thesis[field].strip():
                raise ValueError(f"These {tid}: {field} darf nicht leer sein")
        for field in ("evidence", "counter_evidence", "confirm_triggers", "invalidate_triggers", "asset_classes"):
            if not thesis[field] or any(not isinstance(item, str) or not item.strip() for item in thesis[field]):
                raise ValueError(f"These {tid}: {field} benötigt konkrete, nichtleere Einträge")
        checked.append(thesis)

    for thesis in checked:
        if thesis["status"] != "ERSETZT":
            continue
        successor_id = thesis["replaced_by"]
        successor = by_id.get(successor_id)
        if successor is None:
            raise ValueError(
                f"These {thesis['thesis_id']}: replaced_by {successor_id!r} "
                "muss im selben Thesenpayload vorhanden sein"
            )
        successor_status = canonicalize_thesis_status(successor.get("status"))
        if successor_status in TERMINAL_STATUSES:
            raise ValueError(
                f"These {thesis['thesis_id']}: replaced_by {successor_id!r} "
                "muss auf eine aktive Nachfolger-ID zeigen (aktiven Nachfolger-ID-Nachweis erforderlich)"
            )
    return checked



def synchronize_report_versions(report: str, register_result: dict[str, Any]) -> str:
    """Align readable thesis prose, JSON and compact records with persisted canonical values."""
    versions = {
        str(item.get("thesis_id")): int(item["version"])
        for item in register_result.get("thesis_versions", [])
        if isinstance(item, dict)
        and item.get("thesis_id")
        and isinstance(item.get("version"), int)
        and not isinstance(item.get("version"), bool)
        and item.get("version", 0) >= 1
    }
    if not versions:
        return report

    text = str(report or "")
    structured_by_id: dict[str, dict[str, Any]] = {}
    found = _find_thesis_json_block(text)
    if found:
        block_match, payload = found
        structured_by_id = {
            str(item.get("thesis_id")): item
            for item in payload.get("theses", [])
            if isinstance(item, dict) and item.get("thesis_id")
        }
        changed = False
        existing_ids = {
            str(item.get("thesis_id", "")) for item in payload["theses"]
            if isinstance(item, dict)
        }
        for carried in register_result.get("carried_forward_theses", []):
            if not isinstance(carried, dict):
                continue
            thesis_id = str(carried.get("thesis_id", ""))
            if not thesis_id or thesis_id in existing_ids:
                continue
            # Only canonical thesis content and lifecycle version are copied
            # into the report. Persistence-only timestamps/flags stay in the
            # register file and are not promoted to model-authored content.
            carried_payload = {key: carried[key] for key in REQUIRED if key in carried}
            if isinstance(carried.get("version"), int):
                carried_payload["version"] = carried["version"]
            for key in ("updated_at", "data_cutoff"):
                if isinstance(carried.get(key), str) and carried[key].strip():
                    carried_payload[key] = carried[key]
            payload["theses"].append(carried_payload)
            existing_ids.add(thesis_id)
            changed = True
        for thesis in payload["theses"]:
            if not isinstance(thesis, dict):
                continue
            version = versions.get(str(thesis.get("thesis_id", "")))
            if version is not None and thesis.get("version") != version:
                thesis["version"] = version
                changed = True
        if changed:
            replacement = "```TRADING_RADAR_THESEN_JSON\n" + json.dumps(
                payload, ensure_ascii=False, indent=2
            ) + "\n```"
            text = text[:block_match.start()] + replacement + text[block_match.end():]

    five_part_sections = __import__("trading_radar_five_part").extract_public_sections(text)
    if "thesen_szenarien_vorschau" in five_part_sections:
        section2 = re.search(
            r"(?im)^[ \t]*(?:#{1,6}\s*)?3\s*[.·]\s*Thesen, Szenarien und Vorschau[^\r\n]*$",
            text,
        )
        section3 = re.search(
            r"(?im)^[ \t]*(?:#{1,6}\s*)?4\s*[.·]\s*Technische Kandidaten und Trading[^\r\n]*$",
            text,
        )
    else:
        section2 = re.search(
            r"(?im)^[ \t]*(?:#{1,6}\s*)?2\s*[.·]\s*Thesen-Update[^\r\n]*$",
            text,
        )
        section3 = re.search(
            r"(?im)^[ \t]*(?:#{1,6}\s*)?3\s*[.·]\s*Ereignisradar[^\r\n]*$",
            text,
        )
    if not section2 or not section3 or section2.start() >= section3.start():
        return text
    body_start, body_end = section2.end(), section3.start()
    body = text[body_start:body_end]
    compact_heading = re.search(
        r"(?im)^[ \t]*Thesenregister\s*[–-]\s*kompakte Übersicht\s*:",
        body,
    )
    if compact_heading:
        compact_body = body[compact_heading.end():]
        compact_header_pattern = re.compile(
            r"(?im)^(?P<prefix>[ \t]*(?:[-*•][ \t]*)?)"
            r"(?:(?:Thesen-ID)[ \t]*:[ \t]*)?"
            r"(?P<id>[A-Z0-9][A-Z0-9._-]{0,127})"
            r"(?P<version_prefix>[ \t]*\|[ \t]*Version[ \t]*:?[ \t]*)"
            r"(?P<version>\d+)"
        )
        existing_compact_ids = {
            match.group("id") for match in compact_header_pattern.finditer(compact_body)
        }
        rendered_records = []
        for carried in register_result.get("carried_forward_theses", []):
            if not isinstance(carried, dict):
                continue
            thesis_id = str(carried.get("thesis_id", "")).strip()
            version = versions.get(thesis_id)
            if not thesis_id or thesis_id in existing_compact_ids or version is None:
                continue
            def compact_scalar(value: Any) -> str:
                return " ".join(str(value or "").split()).replace("|", "/")
            def compact_values(value: Any) -> str:
                if not isinstance(value, list) or not value:
                    return "keine"
                return "; ".join(compact_scalar(item) for item in value if compact_scalar(item)) or "keine"
            rendered = [
                f"- Thesen-ID: {thesis_id} | Version {version} | Status {compact_scalar(carried.get('status'))} "
                f"| Konfidenz {compact_scalar(carried.get('confidence'))}",
                f"  - Datenstichtag: {compact_scalar(carried.get('data_cutoff')) or 'NICHT VERIFIZIERT'}",
                "  - Aktualisierungsstatus: NICHT AKTUALISIERT (aktive These unverändert übernommen)",
                f"  - Aktualisiert: {compact_scalar(carried.get('updated_at'))}",
                f"  - These: {compact_scalar(carried.get('thesis'))}",
                f"  - Horizont: {compact_scalar(carried.get('horizon'))}",
                f"  - Alternative: {compact_scalar(carried.get('alternative'))}",
                f"  - Belege: {compact_values(carried.get('evidence'))}",
                f"  - Gegenbelege: {compact_values(carried.get('counter_evidence'))}",
                f"  - Bestätigungstrigger: {compact_values(carried.get('confirm_triggers'))}",
                f"  - Invalidierungstrigger: {compact_values(carried.get('invalidate_triggers'))}",
                f"  - Ereignisabhängigkeiten: {compact_values(carried.get('event_dependencies'))}",
                f"  - Assetklassen: {compact_values(carried.get('asset_classes'))}",
                f"  - Verknüpfte Kandidaten: {compact_values(carried.get('candidates'))}",
            ]
            if carried.get("replaced_by"):
                rendered.append(f"  - Ersetzt durch: {compact_scalar(carried.get('replaced_by'))}")
            rendered_records.append("\n".join(rendered))
            existing_compact_ids.add(thesis_id)
        if rendered_records:
            evidence_marker = re.search(
                r"(?im)^[ \t]*THESENREGISTER-(?:VERGLEICH|GRUND)\s*:",
                compact_body,
            )
            insertion = evidence_marker.start() if evidence_marker else len(compact_body)
            prefix = compact_body[:insertion].rstrip()
            suffix = compact_body[insertion:]
            compact_body = (
                prefix + "\n\n" + "\n\n".join(rendered_records) + "\n" + suffix
            )
        # Refresh existing compact records from the same structured thesis
        # payload used for the primary prose. Version-only synchronization left
        # stale Belege/Gegenbelege in the compact view after a canonical register
        # update, creating a second contradictory representation in the report.
        def compact_field_value(value: Any) -> str:
            if isinstance(value, list):
                rendered = [" ".join(str(item or "").split()).replace("|", "/") for item in value]
                return "; ".join(item for item in rendered if item) or "keine"
            return " ".join(str(value or "").split()).replace("|", "/") or "keine"

        compact_fields = (
            ("These", "thesis"),
            ("Horizont", "horizon"),
            ("Alternative", "alternative"),
            ("Belege", "evidence"),
            ("Gegenbelege", "counter_evidence"),
            ("Bestätigungstrigger", "confirm_triggers"),
            ("Invalidierungstrigger", "invalidate_triggers"),
            ("Ereignisabhängigkeiten", "event_dependencies"),
            ("Assetklassen", "asset_classes"),
            ("Verknüpfte Kandidaten", "candidates"),
        )
        compact_matches = list(compact_header_pattern.finditer(compact_body))
        for compact_index, compact_match in reversed(list(enumerate(compact_matches))):
            thesis_id = compact_match.group("id")
            canonical = structured_by_id.get(thesis_id)
            if not isinstance(canonical, dict):
                continue
            record_end = (
                compact_matches[compact_index + 1].start()
                if compact_index + 1 < len(compact_matches)
                else len(compact_body)
            )
            record = compact_body[compact_match.start():record_end]
            for label, field in compact_fields:
                value = canonical.get(field)
                if value is None:
                    continue
                field_pattern = re.compile(
                    r"(?im)^(?P<prefix>[ \t]*[-*•][ \t]*"
                    + re.escape(label) + r"[ \t]*:[ \t]*).*$"
                )
                record = field_pattern.sub(
                    lambda item, value=value: item.group("prefix") + compact_field_value(value),
                    record,
                    count=1,
                )
            compact_body = (
                compact_body[:compact_match.start()] + record + compact_body[record_end:]
            )

        # Keep visible compact versions aligned with the persisted register.
        def replace_compact_version(match: re.Match[str]) -> str:
            version = versions.get(match.group("id"))
            if version is None:
                return match.group(0)
            # An explicit label keeps hyphenated stable IDs auditable by the
            # strict readable-text ↔ JSON identity comparison.
            return (
                match.group("prefix") + "Thesen-ID: " + match.group("id")
                + " | Version: " + str(version)
            )
        compact_body = compact_header_pattern.sub(replace_compact_version, compact_body)
        compact_body = re.sub(
            r"(?im)(\|[ \t]*Status)\s*:?\s*([^|\r\n]+)",
            r"\1: \2",
            compact_body,
        )
        compact_body = re.sub(
            r"(?im)(\|[ \t]*Konfidenz)\s*:?\s*([^|\r\n]+)",
            r"\1: \2",
            compact_body,
        )
        body = body[:compact_heading.end()] + compact_body
    # Primary thesis prose can render its lifecycle version inline as
    # "Thesis ID: <id> (Version N)". The older synchronizer only updated
    # standalone "Version:" fields and the compact register, leaving the
    # readable header/explanation stale after a register increment.
    compact_marker = re.search(
        r"(?im)^[ \t]*Thesenregister\s*[–-]\s*kompakte Übersicht\s*:",
        body,
    )
    primary_end = compact_marker.start() if compact_marker else len(body)
    primary_body = body[:primary_end]
    primary_headers = list(re.finditer(
        r"(?im)^[ \t]*(?:[-*•][ \t]*)?Thesis ID\s*:\s*"
        r"(?P<id>[A-Za-z0-9][A-Za-z0-9._-]{0,127})"
        r"(?:[ \t]*\([ \t]*Version[ \t]+(?P<version>\d+)[ \t]*\))?",
        primary_body,
    ))
    for index in reversed(range(len(primary_headers))):
        header = primary_headers[index]
        thesis_id = header.group("id")
        version = versions.get(thesis_id)
        if version is None:
            continue
        record_end = (
            primary_headers[index + 1].start()
            if index + 1 < len(primary_headers)
            else len(primary_body)
        )
        record = primary_body[header.start():record_end]
        if header.group("version") is not None:
            record = re.sub(
                r"(?im)(^.*?Thesis ID\s*:\s*" + re.escape(thesis_id)
                + r"\s*\([ \t]*Version[ \t]+)\d+([ \t]*\))",
                lambda match: match.group(1) + str(version) + match.group(2),
                record,
                count=1,
            )
        else:
            record = re.sub(
                r"(?im)(^.*?Thesis ID\s*:\s*" + re.escape(thesis_id) + r")",
                lambda match: match.group(1) + f" (Version {version})",
                record,
                count=1,
            )
        record = re.sub(
            r"(?i)(hochgezählt\s+auf\s+Version\s+)\d+",
            lambda match: match.group(1) + str(version),
            record,
        )
        # Model prose may repeat the current lifecycle version in an explanatory
        # parenthetical (e.g. "unter stabiler ID (Version 21)"). Keep that
        # explicit current-version reference aligned with the persisted record;
        # historical references such as "Vorversion 21" remain untouched.
        record = re.sub(
            r"(?i)(\b(?:stabilen|stabile|stabiler|gleichen|gleicher|bestehenden)"
            r"\s+ID\s*\(\s*Version\s+)\d+(\s*\))",
            lambda match: match.group(1) + str(version) + match.group(2),
            record,
        )

        # The structured JSON is the canonical thesis payload. Keep any
        # corresponding human-readable fields synchronized; otherwise a report
        # can carry contradictory Gegenbelege/Trigger values while the register
        # comparison itself is technically valid.
        structured = structured_by_id.get(thesis_id)
        if structured:
            readable_fields = (
                ("These", "thesis"), ("Hauptthese", "thesis"),
                ("Horizont", "horizon"), ("Zeithorizont", "horizon"),
                ("Alternative", "alternative"),
                ("Belege", "evidence"),
                ("Gegenbelege", "counter_evidence"),
                ("Bestätigungstrigger", "confirm_triggers"),
                ("Invalidierungstrigger", "invalidate_triggers"),
                ("Konfidenz", "confidence"),
            )
            for label, field_name in readable_fields:
                raw_value = structured.get(field_name)
                if isinstance(raw_value, list):
                    value = "; ".join(
                        str(item).strip() for item in raw_value
                        if isinstance(item, str) and item.strip()
                    )
                elif isinstance(raw_value, str):
                    value = raw_value.strip()
                else:
                    value = ""
                if not value:
                    continue
                field_pattern = re.compile(
                    r"(?im)^([ \t]*(?:[-*•][ \t]*)?(?:\*\*|__)?"
                    + re.escape(label)
                    + r"(?:\*\*|__)?[ \t]*:[ \t]*)([^\r\n]*)$"
                )
                field_matches = list(field_pattern.finditer(record))
                # Ambiguous repeated labels are left untouched and remain
                # visible to independent validators; never pick one silently.
                if len(field_matches) == 1:
                    match = field_matches[0]
                    if match.group(2).strip() != value:
                        record = (
                            record[:match.start(2)] + value + record[match.end(2):]
                        )
        primary_body = primary_body[:header.start()] + record + primary_body[record_end:]
    body = primary_body + body[primary_end:]

    heading_pattern = re.compile(
        r"(?im)^[ \t]*(?:[-*•][ \t]*)?(?:\*\*|__)?"
        r"(?:These(?:s)?(?:\s+\d+)?|Thesen(?:\s+\d+)?|Thesis|Thesen-Name)"
        r"(?:\*\*|__)?\s*[:=]"
    )
    id_pattern = re.compile(
        r"(?im)^[ \t]*(?:[-*•][ \t]*)?(?:\*\*|__)?"
        r"Thesen-ID(?:\*\*|__)?\s*:\s*([^\r\n]+)"
    )
    boundaries = []
    current_has_id = False
    for line_match in re.finditer(r"(?m)^.*$", body):
        line = line_match.group(0)
        heading = heading_pattern.match(line)
        id_match = id_pattern.match(line)
        if heading:
            boundaries.append((line_match.start(), None))
            current_has_id = False
        elif id_match:
            if not boundaries or current_has_id:
                boundaries.append((line_match.start(), id_match.group(1).strip()))
                current_has_id = True
            else:
                # First ID field after a heading belongs to that heading record.
                current_has_id = True

    for index, (record_start, boundary_id) in reversed(list(enumerate(boundaries))):
        record_end = boundaries[index + 1][0] if index + 1 < len(boundaries) else len(body)
        block = body[record_start:record_end]
        if boundary_id is None:
            id_match = id_pattern.search(block)
            thesis_id = id_match.group(1).strip() if id_match else ""
        else:
            thesis_id = boundary_id
        version = versions.get(thesis_id)
        if version is None:
            continue
        updated_block, count = re.subn(
            r"(?im)^([ \t]*(?:[-*•][ \t]*)?(?:\*\*|__)?Version(?:\*\*|__)?\s*:\s*)\d+",
            lambda match: match.group(1) + str(version),
            block,
            count=1,
        )
        if count:
            body = body[:record_start] + updated_block + body[record_end:]
    return text[:body_start] + body + text[body_end:]

def _validate_register_snapshot(payload: Any, *, label: str) -> list[dict[str, Any]]:
    """Validate a persisted register, including terminal replacement links."""
    if (
        not isinstance(payload, dict)
        or type(payload.get("schema_version")) is not int
        or payload.get("schema_version") != 1
    ):
        raise ValueError(f"{label}: ungueltiges Register-Schema")
    theses = payload.get("theses")
    if not isinstance(theses, list) or not theses:
        raise ValueError(f"{label}: theses[] fehlt oder ist leer")
    seen = set()
    by_id: dict[str, dict[str, Any]] = {}
    active_count = 0
    for index, item in enumerate(theses):
        if not isinstance(item, dict):
            raise ValueError(f"{label}: These[{index}] ist kein Objekt")
        thesis_id = item.get("thesis_id")
        version = item.get("version")
        if not isinstance(thesis_id, str) or not thesis_id.strip():
            raise ValueError(f"{label}: These[{index}] besitzt keine thesis_id")
        if thesis_id != thesis_id.strip():
            raise ValueError(
                f"{label}: These[{index}] thesis_id darf keine umgebenden Leerzeichen enthalten"
            )
        if thesis_id in seen:
            raise ValueError(f"{label}: doppelte thesis_id {thesis_id}")
        seen.add(thesis_id)
        by_id[thesis_id] = item
        if type(version) is not int or version < 1:
            raise ValueError(f"{label}: {thesis_id} besitzt keine positive Version")
        active = item.get("active", True)
        if type(active) is not bool:
            raise ValueError(f"{label}: {thesis_id} besitzt keinen booleschen active-Status")
        if active:
            active_count += 1
        status = canonicalize_thesis_status(item.get("status")) if item.get("status") else ""
        successor = item.get("replaced_by")
        legacy_omission_archive = (
            active is False
            and status in CANONICAL_STATUSES - TERMINAL_STATUSES
            and successor is None
            and (
                item.get("archive_reason") == LEGACY_OMISSION_ARCHIVE_REASON
                or (
                    item.get("legacy_archive") is True
                    and item.get("archive_reason") == MIGRATED_LEGACY_OMISSION_ARCHIVE_REASON
                )
            )
        )
        if status not in CANONICAL_STATUSES and not (
            active is False and status in LEGACY_ARCHIVE_STATUSES
        ):
            raise ValueError(f"{label}: {thesis_id} besitzt einen nicht vertragskonformen Status {status!r}")
        if (
            active is False
            and status not in TERMINAL_STATUSES
            and status not in LEGACY_ARCHIVE_STATUSES
            and not legacy_omission_archive
        ):
            raise ValueError(f"{label}: nichtterminale These {thesis_id} darf nicht archiviert sein")
        if status == "ERSETZT":
            if not isinstance(successor, str) or not successor.strip() or successor.strip() == thesis_id:
                raise ValueError(f"{label}: {thesis_id} besitzt keinen gültigen replaced_by-Nachfolger")
            if active:
                raise ValueError(f"{label}: terminale These {thesis_id} darf nicht aktiv sein")
        elif successor is not None:
            raise ValueError(f"{label}: {thesis_id} darf bei Status {status or 'ALT'} keinen replaced_by-Wert besitzen")
        if status == "INVALIDIERT" and active:
            raise ValueError(f"{label}: terminale These {thesis_id} darf nicht aktiv sein")
    for thesis_id, item in by_id.items():
        status = canonicalize_thesis_status(item.get("status")) if item.get("status") else ""
        if status == "ERSETZT":
            successor = by_id.get(item.get("replaced_by"))
            if successor is None or successor.get("active", True) is not True:
                raise ValueError(f"{label}: {thesis_id} verweist nicht auf eine aktive Nachfolger-These")
    return [
        {"thesis_id": item["thesis_id"], "version": item["version"],
         "active": item.get("active", True),
         "status": canonicalize_thesis_status(item.get("status")) if item.get("status") else "",
         "replaced_by": item.get("replaced_by")}
        for item in theses
    ]



def _register_comparison_sha256(previous_sha256: str, current_sha256: str) -> str:
    payload = {
        "previous_sha256": previous_sha256,
        "current_sha256": current_sha256,
        "schema": "trading-radar-thesis-register-comparison-v1",
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()



def _validate_metric_snapshot(value: Any, thesis_id: str) -> dict[str, dict[str, Any]]:
    """Validate source-bound metric observations; null values remain explicit unknowns."""
    if not isinstance(value, dict):
        raise ValueError(f"These {thesis_id}: metric_snapshot muss ein Objekt sein")
    if not value:
        raise ValueError(f"These {thesis_id}: neue These benötigt mindestens eine Kennzahl in metric_snapshot")
    checked: dict[str, dict[str, Any]] = {}
    for name, observation in value.items():
        if not isinstance(name, str) or not name.strip() or not isinstance(observation, dict):
            raise ValueError(f"These {thesis_id}: ungültiger metric_snapshot-Eintrag")
        required = {"value", "unit", "source", "data_cutoff"}
        missing = required - observation.keys()
        if missing:
            raise ValueError(f"These {thesis_id}: Kennzahl {name} fehlen Felder: {', '.join(sorted(missing))}")
        metric_value = observation.get("value")
        if metric_value is not None and (
            isinstance(metric_value, bool)
            or not isinstance(metric_value, (int, float))
            or (isinstance(metric_value, float) and not math.isfinite(metric_value))
        ):
            raise ValueError(f"These {thesis_id}: Kennzahl {name} besitzt einen ungültigen Wert")
        for field in ("unit", "source", "data_cutoff"):
            if not isinstance(observation.get(field), str) or not observation[field].strip():
                raise ValueError(f"These {thesis_id}: Kennzahl {name} benötigt {field}")
        try:
            dt = datetime.fromisoformat(observation["data_cutoff"].replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError(f"These {thesis_id}: Kennzahl {name} benötigt ISO-8601 data_cutoff") from exc
        if dt.tzinfo is None:
            raise ValueError(f"These {thesis_id}: Kennzahl {name} benötigt Zeitzone im data_cutoff")
        normalized_name = name.strip()
        if normalized_name in checked:
            raise ValueError(
                f"These {thesis_id}: doppelte Kennzahl nach Normalisierung: {normalized_name}"
            )
        checked[normalized_name] = {
            "value": metric_value,
            "unit": observation["unit"].strip(),
            "source": observation["source"].strip(),
            "data_cutoff": dt.isoformat(timespec="seconds"),
        }
    return checked

def update_register(report: str, register_path: str, *, data_cutoff: str | None = None) -> dict[str, Any]:
    """Validiert und schreibt Register atomar; ohne Block bleibt Datei unangetastet."""
    payload = extract_thesis_payload(report)
    if payload is None:
        return {"updated": False, "reason": "kein strukturierter Thesenblock"}
    cutoff = data_cutoff or payload.get("data_cutoff")
    if not isinstance(cutoff, str) or not cutoff.strip():
        # A processing timestamp is not evidence of the market-data cutoff.
        # Fail closed and leave the existing register untouched.
        return {"updated": False, "reason": "kein Daten-Cutoff aus den verwendeten Daten"}
    try:
        parsed_cutoff = datetime.fromisoformat(cutoff.strip().replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("data_cutoff muss ein ISO-8601-Zeitstempel sein") from exc
    if parsed_cutoff.tzinfo is None:
        raise ValueError("data_cutoff muss eine Zeitzone enthalten")
    cutoff = parsed_cutoff.isoformat(timespec="seconds")
    # Validate model-supplied records before consulting the persisted baseline.
    # Omitted active IDs are added below from that baseline, never inferred from
    # model prose and never converted into an invalidation/archive transition.
    theses = validate_theses(payload)
    path = Path(register_path)
    previous: dict[str, Any] = {"schema_version": 1, "theses": []}
    previous_exists = path.is_file()
    previous_sha256 = None
    previous_thesis_versions: list[dict[str, Any]] = []
    previous_thesis_count = 0
    previous_active_count = 0
    # An absent register is not evidence that the historical thesis set was
    # empty. The first substantive snapshot is a bootstrap only, never PASS.
    if not previous_exists and not theses:
        return {
            "updated": False,
            "reason": "Vorzustand fehlt; leeres theses[] darf nicht als leeres Register-Baseline ausgegeben werden",
            "comparison_status": "BASELINE_MISSING",
        }
    if previous_exists:
        previous_bytes = path.read_bytes()
        previous_sha256 = hashlib.sha256(previous_bytes).hexdigest()
        try:
            previous = json.loads(previous_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"bestehendes Register ist nicht lesbares JSON: {exc}") from exc
        previous_thesis_versions = _validate_register_snapshot(
            previous, label="Vorzustand"
        )
        previous_thesis_count = len(previous_thesis_versions)
        previous_active_count = sum(1 for item in previous_thesis_versions if item["active"])
    old_by_id = {item.get("thesis_id"): item for item in previous["theses"] if isinstance(item, dict)}
    # New identities must arrive with their own source-bound metric snapshot.
    # Existing identities may omit the extension; their persisted observation is retained.
    for thesis in theses:
        old = old_by_id.get(thesis["thesis_id"])
        supplied = thesis.get("metric_snapshot")
        if old is None:
            thesis["metric_snapshot"] = _validate_metric_snapshot(supplied, thesis["thesis_id"])
        elif supplied is None or supplied == {}:
            thesis["metric_snapshot"] = dict(old.get("metric_snapshot") or {})
        else:
            thesis["metric_snapshot"] = _validate_metric_snapshot(supplied, thesis["thesis_id"])
    incoming_ids = {item["thesis_id"] for item in theses}
    carried_forward_ids: list[str] = []
    # Omission is not evidence of invalidation. Preserve every omitted active
    # thesis byte-for-byte at the content-field level, keep its stable ID/status
    # and version, and expose it in the current structured payload as unchanged.
    # An actual lifecycle transition still requires an explicit INVALIDIERT or
    # ERSETZT record supplied under the same ID.
    for old_id, old in old_by_id.items():
        if old.get("active", True) is True and old_id not in incoming_ids:
            carried = dict(old)
            if "replaced_by" not in carried:
                carried["replaced_by"] = None
            payload["theses"].append(carried)
            carried_forward_ids.append(str(old_id))
    if carried_forward_ids:
        theses = validate_theses(payload)
    carried_forward_id_set = set(carried_forward_ids)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    current = []
    new_ids: list[str] = []
    updated_ids: list[str] = []
    unchanged_ids: list[str] = []
    inactive_unchanged_ids: list[str] = []
    inactive_updated_ids: list[str] = []
    archived_ids: list[str] = []
    current_ids = {item["thesis_id"] for item in theses}
    current_status_by_id = {item["thesis_id"]: item.get("status") for item in theses}
    for item in theses:
        old = old_by_id.get(item["thesis_id"], {})
        entry = dict(item)
        if old and old.get("active", True) is False:
            raise ValueError(
                f"Archivierte These {entry['thesis_id']} darf nicht reaktiviert werden; "
                "eine neue These benötigt eine neue thesis_id und Status NEU"
            )
        if (
            old and entry.get("status") == "NEU"
            and entry["thesis_id"] not in carried_forward_id_set
        ):
            raise ValueError(
                f"Bestehende These {entry['thesis_id']} darf nicht erneut Status NEU erhalten; "
                "NEU ist ausschließlich für eine bislang unbekannte thesis_id zulässig"
            )
        if previous_exists and not old and entry.get("status") != "NEU":
            raise ValueError(
                f"Neue These {entry['thesis_id']} muss gegenüber dem vorhandenen Register "
                "explizit Status NEU und Version 1 erhalten; BESTÄTIGT/andere Status "
                "dürfen keine neue Identität kaschieren"
            )
        # Versionen repraesentieren fachliche Aenderungen, nicht jeden Lauf.
        # Vergleich nur ueber den inhaltlichen Thesen-Payload; Laufzeitfelder
        # und Daten-Cutoff werden separat aktualisiert.
        content_fields = (
            "thesis", "expected_movement", "horizon", "time_horizon", "alternative", "evidence",
            "counter_evidence", "confidence", "confirm_triggers",
            "invalidate_triggers", "event_dependencies", "asset_classes",
            "candidates", "status", "replaced_by", "metric_snapshot",
        )
        changed = not old or any(old.get(field) != entry.get(field) for field in content_fields)
        old_version = int(old.get("version", 0) or 0)
        entry["version"] = old_version + 1 if changed else max(1, old_version)
        is_new_archive_transition = bool(
            old
            and old.get("active", True) is True
            and entry.get("status") in TERMINAL_STATUSES
        )
        if not old:
            new_ids.append(entry["thesis_id"])
        elif is_new_archive_transition:
            # ARCHIVIERT is its own lifecycle-diff category. A terminal
            # transition may also increment the stored version, but must not
            # appear in AKTUALISIERT as well.
            archived_ids.append(str(entry["thesis_id"]))
        elif changed:
            updated_ids.append(entry["thesis_id"])
        else:
            unchanged_ids.append(entry["thesis_id"])
        entry["created_at"] = old.get("created_at", now)
        entry["updated_at"] = now if changed else old.get("updated_at", now)
        # Omitted active theses are carried forward as historical snapshots,
        # not refreshed observations. Preserve their original data cutoff so
        # time-sensitive values in evidence/counter_evidence cannot appear
        # current merely because this register was processed again.
        if entry["thesis_id"] in carried_forward_id_set:
            entry["data_cutoff"] = old.get("data_cutoff")
        else:
            entry["data_cutoff"] = cutoff
        terminal_status = entry.get("status") in TERMINAL_STATUSES
        if entry.get("status") == "ERSETZT":
            successor = entry.get("replaced_by")
            if (
                not isinstance(successor, str) or not successor.strip()
                or successor == entry["thesis_id"]
                or successor not in current_ids
                or current_status_by_id.get(successor) in TERMINAL_STATUSES
            ):
                raise ValueError(
                    f"These {entry['thesis_id']}: ERSETZT benötigt replaced_by "
                    "mit einer aktiven Nachfolger-ID im aktuellen Thesenblock"
                )
        entry["active"] = not terminal_status
        if terminal_status:
            entry["archived_at"] = old.get("archived_at", now) if old.get("active", True) is False else now
            entry["archive_reason"] = old.get("archive_reason") if old.get("active", True) is False else (
                "Expliziter Status INVALIDIERT" if entry["status"] == "INVALIDIERT"
                else f"Explizit ersetzt durch {entry['replaced_by']}"
            )
        else:
            entry.pop("archived_at", None)
            entry.pop("archive_reason", None)
        entry["last_seen_at"] = now
        current.append(entry)
    # Already inactive historical records remain in the register unchanged;
    # they are not re-archived or assigned a new archive timestamp each run.
    for old_id, old in old_by_id.items():
        if old_id not in current_ids:
            if old.get("active", True) is True:
                # Defensive assertion: the fail-closed check above should make
                # this branch unreachable for active records.
                raise ValueError(f"Aktive These {old_id} darf nicht automatisch archiviert werden")
            archived = dict(old)
            archived_status = canonicalize_thesis_status(archived.get("status"))
            if archived_status in VALID_STATUS:
                archived["status"] = archived_status
            if "replaced_by" not in archived and archived_status != "ERSETZT":
                archived["replaced_by"] = None
            if (
                archived.get("active", True) is False
                and archived_status in CANONICAL_STATUSES - TERMINAL_STATUSES
                and archived.get("archive_reason") == LEGACY_OMISSION_ARCHIVE_REASON
                and archived.get("replaced_by") is None
            ):
                # Preserve the historical status and inactive identity. Make
                # the old omission-based archive explicit without pretending
                # that INVALIDIERT or ERSETZT was ever established.
                archived["legacy_archive"] = True
                archived["historical_status"] = archived_status
                archived["status"] = "ARCHIVIERT"
                archived["archive_reason"] = MIGRATED_LEGACY_OMISSION_ARCHIVE_REASON
            if archived == old:
                # Historical inactive records remain persisted, but they are
                # not current unchanged theses in the report-level M-05 diff.
                inactive_unchanged_ids.append(str(old_id))
            else:
                # Metadata migrations of an already inactive record are
                # historical maintenance, not a current active-thesis update.
                inactive_updated_ids.append(str(old_id))
            current.append(archived)
    merged = {"schema_version": 1, "updated_at": now, "theses": current}
    _validate_register_snapshot(merged, label="Nachzustand")
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_name = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, prefix=f".{path.name}.", suffix=".tmp", delete=False) as handle:
            temp_name = handle.name
            json.dump(merged, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, path)
        temp_name = None
    finally:
        if temp_name and os.path.exists(temp_name):
            os.unlink(temp_name)
    current_bytes = path.read_bytes()
    current_payload = json.loads(current_bytes.decode("utf-8"))
    current_thesis_versions = _validate_register_snapshot(
        current_payload, label="Nachzustand"
    )
    current_sha256 = hashlib.sha256(current_bytes).hexdigest()
    comparison_sha256 = (
        _register_comparison_sha256(previous_sha256, current_sha256)
        if previous_exists and previous_sha256 else None
    )
    return {
        "updated": True, "count": len(current), "path": str(path),
        "comparison_status": "PASS" if comparison_sha256 else "BASELINE_MISSING",
        "previous_sha256": previous_sha256,
        "current_sha256": current_sha256,
        "comparison_sha256": comparison_sha256,
        "previous_thesis_count": previous_thesis_count,
        "previous_active_count": previous_active_count,
        "previous_thesis_versions": previous_thesis_versions,
        "current_thesis_count": len(current_thesis_versions),
        "active_count": sum(1 for item in current_thesis_versions if item["active"]),
        "inactive_count": sum(1 for item in current_thesis_versions if not item["active"]),
        "new_theses": sorted(new_ids),
        "updated_theses": sorted(updated_ids),
        "unchanged_theses": sorted(unchanged_ids),
        "inactive_unchanged_theses": sorted(inactive_unchanged_ids),
        "inactive_updated_theses": sorted(inactive_updated_ids),
        "archived_theses": sorted(archived_ids),
        "thesis_versions": current_thesis_versions,
        "carried_forward_theses": [
            dict(item) for item in current if item.get("thesis_id") in carried_forward_id_set
        ],
    }
