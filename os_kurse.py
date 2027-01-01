#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Echte Optionsschein-Kursversorgung ueber die Boerse Stuttgart.

Fuer gehaltene Optionsscheine wird der Geldkurs (Bid) bevorzugt. Der letzte
Preis ist ein gekennzeichneter Fallback; ein Briefkurs allein ist kein
Verkaufskurs. Kurse ohne explizite, parsebare Quell-Kurszeit werden verworfen.
"""
from __future__ import annotations

import math
import re
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from email.utils import parsedate_to_datetime
from typing import Optional

import pandas as pd
import requests

STUTTGART_URL = (
    "https://www.boerse-stuttgart.de/de-de/produkte/hebelprodukte/"
    "optionsscheine/stuttgart/{wkn}/"
)
REQUEST_TIMEOUT = 20
MAX_REQUEST_ATTEMPTS = 3
MAX_RETRY_DELAY = 5.0
MAX_QUOTE_AGE = timedelta(hours=48)
FUTURE_QUOTE_TOLERANCE = timedelta(minutes=5)
QUELLE = "Börse Stuttgart"
NICHT_VERFUEGBAR = "nicht_verfügbar"
TRANSIENT_HTTP_STATUSES = {429, 500, 502, 503, 504}

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/140.0 Safari/537.36"
    ),
    "Accept-Language": "de-DE,de;q=0.9,en;q=0.8",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}


class OptionsscheinAbrufFehler(RuntimeError):
    """Fehler beim Abruf oder Parsen eines Optionsscheins."""


@dataclass(frozen=True)
class OptionsscheinKurs:
    wkn: str
    aktueller_kurs: float
    kurszeit: str
    quelle: str = QUELLE
    url: str = ""
    geldkurs: Optional[float] = None
    briefkurs: Optional[float] = None
    letzter_kurs: Optional[float] = None
    kursart: str = "Geldkurs"


def _normalisiere_text(text: str) -> str:
    text = re.sub(r"<script\b[^>]*>.*?</script>", " ", text, flags=re.I | re.S)
    text = re.sub(r"<style\b[^>]*>.*?</style>", " ", text, flags=re.I | re.S)
    text = re.sub(r"<[^>]+>", " ", text)
    text = text.replace("\xa0", " ")
    return re.sub(r"\s+", " ", text).strip()


def _zahl_de(value: object) -> Optional[float]:
    if value is None:
        return None
    s = str(value).strip().replace("\xa0", " ").replace(" ", "")
    if not re.fullmatch(r"[+]?(?:\d{1,3}(?:\.\d{3})+|\d+)(?:,\d+)?", s):
        if not re.fullmatch(r"[+]?\d+(?:\.\d+)?", s):
            return None
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    try:
        number = float(s)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) and number > 0 else None


def _find_exact_wkn(text: str, wkn: str) -> bool:
    return bool(re.search(rf"\bWKN\s*[:|]?\s*{re.escape(wkn)}\b", text, re.I))


def _find_label_price(text: str, label: str) -> Optional[float]:
    match = re.search(rf"\b{label}\s*[:|]?\s*([0-9][0-9.,]*)\b", text, re.I)
    return _zahl_de(match.group(1)) if match else None


def _find_geldkurs(text: str) -> Optional[float]:
    return _find_label_price(text, "Geld")


def _find_briefkurs(text: str) -> Optional[float]:
    return _find_label_price(text, "Brief")


def _find_last_price(text: str) -> Optional[float]:
    patterns = (
        r"\bLetzter\s+Preis\s*[:|]?\s*([0-9][0-9.,]*)\b",
        r"\bLetzter\s+Kurs\s*[:|]?\s*([0-9][0-9.,]*)\b",
        r"\bLast\s+Price\s*[:|]?\s*([0-9][0-9.,]*)\b",
    )
    for pattern in patterns:
        match = re.search(pattern, text, re.I)
        if match:
            value = _zahl_de(match.group(1))
            if value is not None:
                return value
    return None


def _find_kurszeit(text: str) -> Optional[str]:
    """Liest und validiert ausschliesslich eine explizite Quell-Kurszeit."""
    pattern = (
        r"\b(?:Kurszeit|Kurs\s*zeit)\s*[:|]?\s*"
        r"(\d{1,2}\.\d{1,2}\.\d{4})\s*/?\s*"
        r"(\d{1,2}:\d{2}(?::\d{2})?)\s*(?:Uhr)?\b"
    )
    match = re.search(pattern, text, re.I)
    if not match:
        return None
    date_part, time_part = match.groups()
    parsed = None
    for fmt in ("%d.%m.%Y %H:%M:%S", "%d.%m.%Y %H:%M"):
        try:
            parsed = datetime.strptime(f"{date_part} {time_part}", fmt)
            break
        except ValueError:
            continue
    if parsed is None:
        return None
    now_local = datetime.now(ZoneInfo("Europe/Berlin")).replace(tzinfo=None)
    age = now_local - parsed
    if age < -FUTURE_QUOTE_TOLERANCE or age > MAX_QUOTE_AGE:
        return None
    return f"{date_part} / {time_part}"
    return None


def parse_stuttgart_html(html: str, wkn: str) -> OptionsscheinKurs:
    wkn = str(wkn).strip().upper()
    if not re.fullmatch(r"[A-Z0-9]{6}", wkn):
        raise OptionsscheinAbrufFehler(
            f"Ungültige WKN {wkn!r}: exakt sechs alphanumerische Zeichen erwartet."
        )
    text = _normalisiere_text(html)
    if not _find_exact_wkn(text, wkn):
        raise OptionsscheinAbrufFehler(
            f"WKN {wkn} nicht als Instrument-WKN auf der Stuttgart-Seite gefunden."
        )

    kurszeit = _find_kurszeit(text)
    if kurszeit is None:
        raise OptionsscheinAbrufFehler(
            f"Keine gueltige Quell-Kurszeit fuer {wkn}; Kurs wird verworfen."
        )

    geld = _find_geldkurs(text)
    brief = _find_briefkurs(text)
    letzter = _find_last_price(text)
    if geld is not None and brief is not None and geld > brief:
        raise OptionsscheinAbrufFehler(
            f"Unplausibler Geld-/Briefkurs fuer {wkn}: Geldkurs liegt ueber Briefkurs."
        )

    if geld is not None:
        kurs, kursart = geld, "Geldkurs"
    elif letzter is not None:
        kurs, kursart = letzter, "Letzter Preis"
    else:
        raise OptionsscheinAbrufFehler(
            f"Kein verwertbarer Verkaufskurs fuer {wkn} gefunden "
            "(Geldkurs oder zeitgestempelter letzter Preis)."
        )

    return OptionsscheinKurs(
        wkn=wkn,
        aktueller_kurs=kurs,
        kurszeit=kurszeit,
        quelle=QUELLE,
        url=STUTTGART_URL.format(wkn=wkn),
        geldkurs=geld,
        briefkurs=brief,
        letzter_kurs=letzter,
        kursart=kursart,
    )


def _retry_delay(response: object, attempt: int) -> float:
    headers = getattr(response, "headers", {}) or {}
    retry_after = headers.get("Retry-After") if hasattr(headers, "get") else None
    if retry_after:
        try:
            return min(MAX_RETRY_DELAY, max(0.0, float(retry_after)))
        except (TypeError, ValueError):
            try:
                retry_at = parsedate_to_datetime(str(retry_after))
                if retry_at.tzinfo is None:
                    retry_at = retry_at.replace(tzinfo=timezone.utc)
                seconds = (retry_at - datetime.now(timezone.utc)).total_seconds()
                return min(MAX_RETRY_DELAY, max(0.0, seconds))
            except (TypeError, ValueError, OverflowError):
                pass
    return min(MAX_RETRY_DELAY, 0.5 * (2 ** attempt))


def hole_optionsschein_kurs(wkn: str) -> OptionsscheinKurs:
    wkn = str(wkn).strip().upper()
    if not re.fullmatch(r"[A-Z0-9]{6}", wkn):
        raise OptionsscheinAbrufFehler(
            f"Ungültige WKN {wkn!r}: exakt sechs alphanumerische Zeichen erwartet."
        )
    url = STUTTGART_URL.format(wkn=wkn)
    last_error: Optional[Exception] = None

    for attempt in range(MAX_REQUEST_ATTEMPTS):
        response = None
        try:
            response = requests.get(url, headers=HEADERS, timeout=REQUEST_TIMEOUT)
            response.raise_for_status()
            return parse_stuttgart_html(response.text, wkn)
        except requests.HTTPError as exc:
            last_error = exc
            status = getattr(getattr(exc, "response", None), "status_code", None)
            if status not in TRANSIENT_HTTP_STATUSES or attempt == MAX_REQUEST_ATTEMPTS - 1:
                raise OptionsscheinAbrufFehler(
                    f"HTTP-Abruf fuer {wkn} fehlgeschlagen: {exc}"
                ) from exc
            delay = _retry_delay(response, attempt)
        except (requests.Timeout, requests.ConnectionError) as exc:
            last_error = exc
            if attempt == MAX_REQUEST_ATTEMPTS - 1:
                break
            delay = _retry_delay(response, attempt)
        except requests.RequestException as exc:
            raise OptionsscheinAbrufFehler(
                f"HTTP-Abruf fuer {wkn} fehlgeschlagen: {exc}"
            ) from exc
        finally:
            close = getattr(response, "close", None)
            if callable(close):
                close()
        time.sleep(delay)

    raise OptionsscheinAbrufFehler(
        f"HTTP-Abruf fuer {wkn} nach {MAX_REQUEST_ATTEMPTS} Versuchen fehlgeschlagen: "
        f"{last_error}"
    ) from last_error


def berechne_os_performance(einstieg: object, aktuell: object) -> Optional[float]:
    try:
        if einstieg is None or aktuell is None or pd.isna(einstieg) or pd.isna(aktuell):
            return None
        entry = float(str(einstieg).replace(",", "."))
        current = float(str(aktuell).replace(",", "."))
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(entry) or not math.isfinite(current) or entry <= 0 or current < 0:
        return None
    return round(((current - entry) / entry) * 100.0, 2)


def _validiere_manuelle_kurszeit(value: object) -> Optional[str]:
    """Validiert einen manuell gepflegten Zeitstempel gegen dieselben Altersgrenzen."""
    if value is None or pd.isna(value):
        return None
    raw = str(value).strip()
    if not raw:
        return None

    # Google Sheets/CSV kann den Zeitstempel in mehreren üblichen Formaten liefern.
    formats = (
        "%d.%m.%Y / %H:%M:%S",
        "%d.%m.%Y / %H:%M",
        "%d.%m.%Y %H:%M:%S",
        "%d.%m.%Y %H:%M",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%dT%H:%M",
    )
    parsed = None
    for fmt in formats:
        try:
            parsed = datetime.strptime(raw, fmt)
            break
        except ValueError:
            continue
    if parsed is None:
        return None

    now_local = datetime.now(ZoneInfo("Europe/Berlin")).replace(tzinfo=None)
    age = now_local - parsed
    if age < -FUTURE_QUOTE_TOLERANCE or age > MAX_QUOTE_AGE:
        return None
    return parsed.strftime("%d.%m.%Y / %H:%M:%S")


def aktualisiere_optionsscheine(df: pd.DataFrame) -> pd.DataFrame:
    """Aktualisiert OS-Kurse; gueltige manuelle Kurse haben Vorrang und bleiben erhalten."""
    required = [
        "Produkt_Typ", "Status", "OS_WKN", "OS_Einstiegskurs",
        "OS_Aktueller_Kurs", "OS_Performance%", "OS_Quelle", "OS_Kurszeit",
    ]
    for column in required:
        if column not in df.columns:
            df[column] = ""
    for column in ("OS_Aktueller_Kurs", "OS_Performance%", "OS_Quelle", "OS_Kurszeit"):
        df[column] = df[column].astype(object)

    for idx, row in df.iterrows():
        status = str(row.get("Status", "")).strip().lower()
        if status not in {"offen", "verkauft"}:
            continue
        if str(row.get("Produkt_Typ", "")).strip().lower() != "optionsschein":
            continue

        quelle_raw = str(row.get("OS_Quelle", "") or "").strip()
        if quelle_raw.casefold() == "manuell":
            manueller_kurs = _zahl_de(row.get("OS_Aktueller_Kurs"))
            manuelle_kurszeit = _validiere_manuelle_kurszeit(row.get("OS_Kurszeit"))
            wkn = str(row.get("OS_WKN", "")).strip().upper()
            if (
                manueller_kurs is not None
                and manuelle_kurszeit is not None
                and re.fullmatch(r"[A-Z0-9]{6}", wkn)
            ):
                df.at[idx, "OS_WKN"] = wkn
                df.at[idx, "OS_Aktueller_Kurs"] = round(float(manueller_kurs), 6)
                df.at[idx, "OS_Kurszeit"] = manuelle_kurszeit
                df.at[idx, "OS_Quelle"] = "Manuell"
                performance = berechne_os_performance(
                    row.get("OS_Einstiegskurs"), manueller_kurs
                )
                df.at[idx, "OS_Performance%"] = performance if performance is not None else ""
                print(
                    f"DEBUG: {row.get('Ticker', '')} / {wkn} ({status}) -> "
                    f"manueller OS-Kurs {manueller_kurs} | Performance "
                    f"{performance if performance is not None else '-'}% | "
                    f"Kurszeit {manuelle_kurszeit}"
                )
                continue

            # Ungültige/unvollständige manuelle Angaben werden fail-closed verworfen.
            df.at[idx, "OS_Aktueller_Kurs"] = ""
            df.at[idx, "OS_Performance%"] = ""
            df.at[idx, "OS_Kurszeit"] = ""
            df.at[idx, "OS_Quelle"] = NICHT_VERFUEGBAR
            print(
                f"WARNUNG: {row.get('Ticker', '')} / {wkn} -> manueller Kurs "
                "oder Kurszeit fehlt/ist ungueltig; Kurs verworfen."
            )
            continue

        # Fail-closed für automatische Kurse: Ein fehlgeschlagener Abruf darf
        # keinen alten automatisch bezogenen Kurs stehen lassen.
        df.at[idx, "OS_Aktueller_Kurs"] = ""
        df.at[idx, "OS_Performance%"] = ""
        df.at[idx, "OS_Kurszeit"] = ""
        df.at[idx, "OS_Quelle"] = NICHT_VERFUEGBAR

        wkn = str(row.get("OS_WKN", "")).strip().upper()
        ticker = str(row.get("Ticker", "")).strip()
        if not re.fullmatch(r"[A-Z0-9]{6}", wkn):
            print(f"DEBUG: {ticker} -> Optionsschein ohne gueltige OS_WKN; kein Kurs verfuegbar.")
            continue

        df.at[idx, "OS_WKN"] = wkn
        try:
            quote = hole_optionsschein_kurs(wkn)
        except OptionsscheinAbrufFehler as exc:
            print(f"DEBUG: {ticker} / {wkn} -> kein Stuttgart-Kurs: {exc}")
            continue
        except Exception as exc:
            print(
                f"DEBUG: {ticker} / {wkn} -> unerwarteter OS-Fehler: "
                f"{type(exc).__name__}: {exc}"
            )
            continue

        df.at[idx, "OS_Aktueller_Kurs"] = round(float(quote.aktueller_kurs), 6)
        df.at[idx, "OS_Quelle"] = QUELLE
        df.at[idx, "OS_Kurszeit"] = quote.kurszeit
        performance = berechne_os_performance(
            row.get("OS_Einstiegskurs"), quote.aktueller_kurs
        )
        if performance is not None:
            df.at[idx, "OS_Performance%"] = performance

        print(
            f"DEBUG: {ticker} / {wkn} ({status}) -> OS-Kurs {quote.aktueller_kurs} "
            f"({quote.kursart}) | Performance "
            f"{performance if performance is not None else '-'}% | "
            f"Quelle {QUELLE} | Kurszeit {quote.kurszeit}"
        )

    return df
