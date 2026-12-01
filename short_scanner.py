"""
short_scanner.py

Vierte, eigenstaendige Scanner-Kategorie: spiegelt die vier Setup-Muster
des Trendfolge-Scanners (analyse.py) als BAERISCHE Varianten fuer
Short-Positionen (Put-Optionsscheine/KO statt Call).

Architektur-Entscheidung (Stand 21.07.2026):
  - Universum: gleiches ~370er-Sektoren-Universum wie die anderen Scanner,
    aber die BOTTOM-Sektoren (schwaechste Rotation) statt der Top-Sektoren -
    Short-Kandidaten liegen typischerweise in aktuell schwachen Sektoren.
  - Separater, frueherer Workflow (ca. 04:00 Uhr MESZ, siehe short_check.yml)
    - laedt sein Ergebnis wie die anderen Scanner zu Drive hoch.
    gemini_auswertung.py laedt die Dateien von dort automatisch nach (siehe
    lade_short_dateien_von_drive dort) - kein gemeinsames Dateisystem noetig.
  - Gespiegelte Muster (alle vier; fuer Short wird keine Buchstabennote vergeben):
      EMA-Breakdown       <-> EMA-Breakout
      Pullback-Zone short <-> Pullback-Zone
      Trendlinien-Bruch   <-> Trendlinien-Ausbruch
      Kumo-Ausbruch unten <-> Kumo-Ausbruch
  - RS-Filter INVERTIERT: verwirft Titel mit RS_vs_Benchmark > +10% (nur
    Nachzuegler shorten, keine Marktfuehrer).
  - Stop OBERHALB des Einstiegs, Kursziele UNTERHALB (Widerstaende von oben
    werden zu Zielen, siehe potenzial_targets_unterhalb).

TRENDLINIEN-ARCHITEKTUR (GEAENDERT 10.08.2026):
Die Long- und Short-Erkennung verwendet jetzt dieselbe zentrale Implementierung
aus trendline_utils.py. Nur die Richtung ist gespiegelt:
Long = fallende Widerstandslinie / Ausbruch nach oben,
Short = steigende Stuetzlinie / Ausbruch nach unten.
Dadurch gibt es keine driftenden Doppelimplementierungen mehr.

Voraussetzungen: dieselben Umgebungsvariablen wie analyse.py
(ALPACA_KEY, ALPACA_SECRET, GROQ_API_KEY - Import von analyse.py fuehrt
dessen kompletten Modul-Code aus, siehe main.yml-Erfahrung beim
Trendwende-Scanner). Muss im selben Verzeichnis wie analyse.py liegen.
"""

import datetime
import re
import math
import numpy as np
import pandas as pd
import yfinance as yf
from concurrent.futures import ThreadPoolExecutor
from scipy.signal import argrelextrema
from trendline_utils import check_trendline_breakdown

from analyse import (
    alpaca_client,
    sektoren_aktien,
    dax_aktien,
    sektoren_map,
    eu_sektoren_etf,
    get_perf,
    get_perf_yf,
    clean_num,
    get_benchmark_close,
    get_eu_benchmark_close,
    check_rsi_divergence,
    get_earnings_warnung,
    get_news_headlines,
    get_ideal_delta,
    berechne_fundamental_ampel,
    get_golden_cross_status,
    get_safe_rsi,
)
from collections import Counter

# Beinahe-Treffer der letzten Stufe (NEU 30.07.2026) - siehe Kommentar
# an der Sammelstelle in _pruefe_short_setup.
BEINAHE_SHORT = []
from alpaca.data.enums import Adjustment, DataFeed
from alpaca.data.requests import StockBarsRequest
from alpaca.data.timeframe import TimeFrame
from market_data import fetch_us_batch_robust

# ---------------------------------------------------------------------------
# KONFIGURATION
# ---------------------------------------------------------------------------

BOTTOM_SEKTOREN_US = 8   # spiegelt Top-8 beim Long-Scanner
BOTTOM_SEKTOREN_EU = 5   # spiegelt Top-5 beim Long-Scanner
FRISCHE_TAGE = 3         # gleiches Fenster wie bei Kumo/EMA im Long-Scanner
CHUNK_SIZE = 100         # Sammel-Abrufe wie beim Trendwende-Scanner
RS_MAX = 10.0            # verwirft Titel mit RS_vs_Benchmark > +10%


def _chunks(liste, groesse):
    for i in range(0, len(liste), groesse):
        yield liste[i:i + groesse]


def _funnel_universum_kennzahlen(us_tasks, eu_tasks, us_daten, eu_daten):
    """Liefert Funnel-Bezugsgrößen getrennt nach Sektor-Mitgliedschaft und Ticker.

    Der Short-Funnel prüft jedes (Ticker, Sektor)-Paar separat. Deshalb bleiben
    seine Ablehnungs- und Kandidatenzahlen sektorbezogene Mitgliedschaften.
    Diese Kennzahlen ergänzen die eindeutigen Tickerzahlen, ohne den Funnel
    oder die Sektorzuordnung umzudeuten.
    """
    us_ticker = {ticker for ticker, _sektor in us_tasks}
    eu_ticker = {ticker for ticker, _sektor in eu_tasks}
    us_ohne_daten = {ticker for ticker in us_ticker if ticker not in us_daten}
    eu_ohne_daten = {ticker for ticker in eu_ticker if ticker not in eu_daten}
    keine_daten_mitgliedschaften = (
        sum(1 for ticker, _sektor in us_tasks if ticker not in us_daten)
        + sum(1 for ticker, _sektor in eu_tasks if ticker not in eu_daten)
    )
    return {
        "us_mitgliedschaften": len(us_tasks),
        "eu_mitgliedschaften": len(eu_tasks),
        "us_eindeutige_ticker": len(us_ticker),
        "eu_eindeutige_ticker": len(eu_ticker),
        "us_mehrfachmitgliedschaften": len(us_tasks) - len(us_ticker),
        "eu_mehrfachmitgliedschaften": len(eu_tasks) - len(eu_ticker),
        "gesamt_mitgliedschaften": len(us_tasks) + len(eu_tasks),
        "gesamt_eindeutige_markt_ticker": len(us_ticker) + len(eu_ticker),
        "gesamt_mehrfachmitgliedschaften": (
            len(us_tasks) - len(us_ticker) + len(eu_tasks) - len(eu_ticker)
        ),
        "keine_daten_mitgliedschaften": keine_daten_mitgliedschaften,
        "keine_daten_eindeutige_markt_ticker": len(us_ohne_daten) + len(eu_ohne_daten),
    }


# ---------------------------------------------------------------------------
# SAMMEL-ABRUFE (identisches Prinzip wie trendwende_scanner.py - ein
# Request pro Chunk statt einem Request pro Ticker)
# ---------------------------------------------------------------------------

def fetch_us_batch(ticker_liste):
    """US-Primärabruf plus gezielter historischer SIP-Nachabruf.

    Sektor-Mitgliedschaften werden für die Scanner-Zuordnung nicht verändert.
    Für den Marktdatenabruf zählt jedoch jeder Ticker genau einmal. So werden
    Mehrfachmitgliedschaften nicht als fehlende Daten interpretiert und jeder
    eindeutige Request erhält genau einen Primärstatus.
    """
    ticker_eingaben = list(ticker_liste)
    gueltige_mitgliedschaften = []
    for ticker in ticker_eingaben:
        # Das Universum besteht aus Ticker-Strings. None, NaN, Zahlen und
        # andere Nicht-Strings dürfen nicht durch str() zu API-Symbolen werden.
        if not isinstance(ticker, str):
            continue
        ticker_normalisiert = ticker.strip()
        if ticker_normalisiert:
            gueltige_mitgliedschaften.append(ticker_normalisiert)
    sektor_mitgliedschaften = len(gueltige_mitgliedschaften)
    ungueltige_mitgliedschaften = len(ticker_eingaben) - sektor_mitgliedschaften
    angefordert = list(dict.fromkeys(gueltige_mitgliedschaften))
    mehrfachmitgliedschaften = sektor_mitgliedschaften - len(angefordert)

    ergebnis = {}
    status = {}
    start_date = datetime.datetime.now() - datetime.timedelta(days=365)

    for chunk in _chunks(angefordert, CHUNK_SIZE):
        try:
            request = StockBarsRequest(
                symbol_or_symbols=chunk,
                start=start_date,
                timeframe=TimeFrame.Day,
                adjustment=Adjustment.SPLIT,
            )
            df_alle = alpaca_client.get_stock_bars(request).df
        except Exception as exc:
            for ticker in chunk:
                status[ticker] = "request_error"
            print(f"FEHLER beim Sammel-Abruf US-Chunk ({len(chunk)} Ticker): {exc}")
            continue

        try:
            primaerantwort_leer = df_alle is None or df_alle.empty
        except Exception as exc:
            for ticker in chunk:
                status[ticker] = "symbol_error"
            print(
                f"WARNUNG-US-CHUNK-ANTWORT: Antwort für {len(chunk)} Ticker "
                f"konnte nicht geprüft werden ({type(exc).__name__}: {exc})."
            )
            continue
        if primaerantwort_leer:
            for ticker in chunk:
                status[ticker] = "no_bars"
            continue

        for ticker in chunk:
            # Nur ein fehlender Indexeintrag bedeutet "nicht in Response".
            # Andere Fehler beim Zugriff auf die Provider-Antwort sind echte
            # tickerbezogene Verarbeitungsfehler und müssen in den SIP-Fallback.
            try:
                if ticker not in df_alle.index:
                    status[ticker] = "not_in_response"
                    continue
                data = df_alle.loc[ticker].copy()
            except Exception as exc:
                status[ticker] = "symbol_error"
                print(
                    f"WARNUNG-US-SYMBOL-VERARBEITUNG: {ticker} konnte nicht "
                    f"aus der Primärantwort gelesen werden "
                    f"({type(exc).__name__}: {exc})."
                )
                continue

            try:
                if data.empty:
                    status[ticker] = "no_bars"
                    continue

                data = data.rename(
                    columns={
                        "close": "Close",
                        "high": "High",
                        "low": "Low",
                        "open": "Open",
                        "volume": "Volume",
                    }
                )
                from ohlcv_quality_gate import quality_checked_frame
                checked = quality_checked_frame(
                    data, ticker, window_sessions=252, require_structure=True
                )
                if checked is not None and not checked.empty:
                    ergebnis[ticker] = checked
                    status[ticker] = "accepted_primary"
                else:
                    status[ticker] = "quality_rejected"
                    quality = getattr(checked, "attrs", {}).get("ohlcv_quality", {})
                    print(
                        f"WARNUNG-OHLCV-QUALITY: {ticker} Primärabruf gesperrt: "
                        f"{quality.get('reason_codes', ['INCOMPLETE'])}"
                    )
            except Exception as exc:
                status[ticker] = "symbol_error"
                print(
                    f"WARNUNG-US-SYMBOL-VERARBEITUNG: {ticker} konnte nicht "
                    f"normalisiert/geprüft werden "
                    f"({type(exc).__name__}: {exc})."
                )
                continue

    # Vollständige, disjunkte Primärbilanz über eindeutige angeforderte Symbole.
    # Die Mengenprüfung verhindert, dass fehlende/unerwartete Statusschlüssel
    # durch eine bloße Zählung verdeckt werden.
    status_counts = Counter(status.values())
    klassifiziert = sum(status_counts.values())
    angefordert_set = set(angefordert)
    if (
        set(status) != angefordert_set
        or klassifiziert != len(angefordert_set)
        or not set(ergebnis).issubset(angefordert_set)
    ):
        nicht_klassifiziert = sorted(angefordert_set - set(status))
        unerwartete_status = sorted(set(status) - angefordert_set)
        unerwartete_ergebnisse = sorted(set(ergebnis) - angefordert_set)
        raise RuntimeError(
            "US-Primärstatus/Bilanz inkonsistent: "
            f"{klassifiziert}/{len(angefordert_set)} klassifiziert; "
            f"ohne Status={nicht_klassifiziert}; "
            f"unerwartete Status={unerwartete_status}; "
            f"unerwartete Ergebnisse={unerwartete_ergebnisse}."
        )

    fehlend = [ticker for ticker in angefordert if ticker not in ergebnis]
    print(
        "DEBUG-US-UNIVERSE: "
        f"Sektor-Mitgliedschaften={sektor_mitgliedschaften}, "
        f"eindeutige US-Ticker={len(angefordert)}, "
        f"Mehrfachmitgliedschaften={mehrfachmitgliedschaften}, "
        f"ungültig/leer={ungueltige_mitgliedschaften}."
    )
    print(
        "DEBUG-US-PRIMARY-STATUS: "
        f"akzeptiert={status_counts.get('accepted_primary', 0)}, "
        f"ohne Bars={status_counts.get('no_bars', 0)}, "
        f"nicht in Response={status_counts.get('not_in_response', 0)}, "
        f"Quality-Gate gesperrt={status_counts.get('quality_rejected', 0)}, "
        f"Request-Fehler={status_counts.get('request_error', 0)}, "
        f"Symbolfehler={status_counts.get('symbol_error', 0)}; "
        f"Bilanz={klassifiziert}/{len(angefordert)}."
    )
    print(
        f"DEBUG: US-Primärabruf (Short) lieferte Daten fuer "
        f"{len(ergebnis)}/{len(angefordert)} eindeutige Ticker; "
        f"SIP-Nachabruf fuer {len(fehlend)} fehlende Titel."
    )

    sip_akzeptiert = 0
    if fehlend:
        print("DEBUG-US-SIP-FALLBACK-TICKER: " + ", ".join(fehlend))
        # Alpaca Basic erlaubt historische SIP-Abfragen, sofern der angefragte
        # Zeitraum mindestens 15 Minuten zurückliegt. UTC-Tagesbeginn ist ein
        # stabiler Stichtag und schließt die laufende Sitzung bewusst aus.
        sip_end = datetime.datetime.now(datetime.timezone.utc).replace(
            hour=0, minute=0, second=0, microsecond=0, tzinfo=None
        )
        try:
            sip_daten = fetch_us_batch_robust(
                alpaca_client,
                fehlend,
                chunk_size=CHUNK_SIZE,
                days=365,
                end=sip_end,
                feed=DataFeed.SIP,
            )
        except Exception as exc:
            print(
                f"WARNUNG-US-SIP-FALLBACK: Nachabruf fehlgeschlagen "
                f"({type(exc).__name__}: {exc}); Primärergebnisse bleiben erhalten."
            )
            sip_daten = {}

        wiederhergestellt = [
            ticker for ticker in fehlend
            if ticker in sip_daten and ticker not in ergebnis
        ]
        # Nur zuvor fehlende Ticker übernehmen; akzeptierte Primärdaten bleiben
        # unverändert und können durch SIP niemals überschrieben werden.
        for ticker in wiederhergestellt:
            ergebnis[ticker] = sip_daten[ticker]
            status[ticker] = "accepted_sip"
        sip_akzeptiert = len(wiederhergestellt)
        weiterhin_fehlend = [ticker for ticker in fehlend if ticker not in ergebnis]
        print(
            f"DEBUG-US-SIP-FALLBACK: {sip_akzeptiert}/{len(fehlend)} "
            f"fehlende Titel nach Quality-Gate wiederhergestellt; "
            f"weiterhin fehlend: {len(weiterhin_fehlend)}."
        )
        if weiterhin_fehlend:
            print("DEBUG-US-SIP-REST: " + ", ".join(weiterhin_fehlend))

    final_akzeptiert_ticker = set(ergebnis).intersection(angefordert_set)
    final_fehlend_ticker = angefordert_set - final_akzeptiert_ticker
    if (
        set(ergebnis) - angefordert_set
        or final_akzeptiert_ticker & final_fehlend_ticker
        or final_akzeptiert_ticker | final_fehlend_ticker != angefordert_set
    ):
        raise RuntimeError("US-Datenbilanz nach SIP-Fallback ist inkonsistent.")
    final_akzeptiert = len(final_akzeptiert_ticker)
    final_fehlend = len(final_fehlend_ticker)

    print(
        "DEBUG-US-FINAL-STATUS: "
        f"Primär akzeptiert={status_counts.get('accepted_primary', 0)}, "
        f"SIP akzeptiert={sip_akzeptiert}, "
        f"weiterhin fehlend={final_fehlend}; "
        f"Bilanz={final_akzeptiert}+{final_fehlend}={len(angefordert)}."
    )
    print(
        f"DEBUG: US-Sammel-Abruf (Short) lieferte Daten fuer "
        f"{final_akzeptiert}/{len(angefordert)} eindeutige Ticker "
        f"(bei {sektor_mitgliedschaften} Sektor-Mitgliedschaften)."
    )
    return ergebnis


def fetch_eu_batch(ticker_liste):
    ergebnis = {}
    for chunk in _chunks(ticker_liste, CHUNK_SIZE):
        try:
            df_alle = yf.download(tickers=" ".join(chunk), period="1y", group_by='ticker', threads=True, auto_adjust=False, progress=False)
        except Exception as e:
            print(f"FEHLER beim Sammel-Abruf EU-Chunk ({len(chunk)} Ticker): {e}")
            continue
        if df_alle.empty:
            continue
        for ticker in chunk:
            try:
                data = df_alle[ticker].copy() if isinstance(df_alle.columns, pd.MultiIndex) else df_alle.copy()
            except KeyError:
                continue
            from ohlcv_quality_gate import quality_checked_frame
            checked = quality_checked_frame(data, ticker, window_sessions=252, require_structure=True)
            if checked.empty:
                continue
            ergebnis[ticker] = checked
    print(f"DEBUG: EU-Sammel-Abruf (Short) lieferte Daten fuer {len(ergebnis)}/{len(ticker_liste)} Ticker.")
    return ergebnis


# ---------------------------------------------------------------------------
# INDIKATOREN (identisch zum Trendwende-Scanner)
# ---------------------------------------------------------------------------


def _letzter_kontiguierlicher_ohlcv_abschnitt(data):
    """Begrenzt Berechnungen auf den lueckenfreien OHLCV-Abschnitt seit dem letzten Ausschluss.

    Fehlende erwartete Sessions bleiben als NaN-Zeilen erhalten und werden
    weder komprimiert noch als Nullbewegung interpretiert. Volume ist nur dann
    Teil der Kontiguitaetspruefung, wenn echte Volumenwerte vorliegen; damit
    bleiben volumenlose Instrumente weiterhin preisanalysierbar.
    """
    if data is None or data.empty:
        return data
    required = [column for column in ("Open", "High", "Low", "Close") if column in data.columns]
    if len(required) != 4:
        return data.iloc[0:0].copy()
    numeric = data[required].apply(pd.to_numeric, errors="coerce")
    valid = np.isfinite(numeric.to_numpy(dtype=float)).all(axis=1)
    if "Volume" in data.columns:
        raw_volume = data["Volume"]
        # Eine komplett fehlende Volumenspalte bleibt fuer volumenlose
        # Instrumente zulaessig. Vorhandene, aber nicht numerische Werte
        # duerfen dagegen nicht faelschlich als "kein Volumen verfuegbar"
        # behandelt werden.
        if raw_volume.notna().any():
            volume = pd.to_numeric(raw_volume, errors="coerce")
            valid &= np.isfinite(volume.to_numpy(dtype=float))
    invalid_positions = np.flatnonzero(~valid)
    start = int(invalid_positions[-1] + 1) if len(invalid_positions) else 0
    return data.iloc[start:].copy()


def _indikatoren_berechnen(data):
    data['EMA8'] = data['Close'].ewm(span=8, adjust=False).mean()
    data['EMA20'] = data['Close'].ewm(span=20, adjust=False).mean()
    data['EMA50'] = data['Close'].ewm(span=50, adjust=False).mean()
    data['EMA100'] = data['Close'].ewm(span=100, adjust=False).mean()
    data['EMA200'] = data['Close'].ewm(span=200, adjust=False).mean()
    data['WMA200'] = data['Close'].rolling(200).apply(
        lambda p: np.dot(p, np.arange(1, 201)) / np.sum(np.arange(1, 201)), raw=True
    )
    if 'Volume' in data.columns and data['Volume'].notna().any():
        data['Vol_SMA20'] = data['Volume'].rolling(20).mean()
        data['Vol_Ratio'] = (data['Volume'] / data['Vol_SMA20']).replace([np.inf, -np.inf], np.nan)
    else:
        # Edelmetalle: fehlendes Handelsvolumen ist neutral und darf keine
        # preisbasierte Short-Logik blockieren.
        data['Vol_SMA20'] = np.nan
        data['Vol_Ratio'] = 1.0

    data['RSI'] = get_safe_rsi(data)

    exp1 = data['Close'].ewm(span=12, adjust=False).mean()
    exp2 = data['Close'].ewm(span=26, adjust=False).mean()
    macd = exp1 - exp2
    signal = macd.ewm(span=9, adjust=False).mean()
    data['MACD_Trend'] = "Bullisch" if macd.iloc[-1] > signal.iloc[-1] else "Baerisch"

    data['Tenkan'] = (data['High'].rolling(9).max() + data['Low'].rolling(9).min()) / 2
    data['Kijun'] = (data['High'].rolling(26).max() + data['Low'].rolling(26).min()) / 2
    data['SenkouA'] = ((data['Tenkan'] + data['Kijun']) / 2).shift(26)
    data['SenkouB'] = ((data['High'].rolling(52).max() + data['Low'].rolling(52).min()) / 2).shift(26)

    # Stochastik (14,3) - fehlte bisher, ist aber Teil von Setups.csv
    low_min = data['Low'].rolling(14).min()
    high_max = data['High'].rolling(14).max()
    data['Stoch_K'] = 100 * ((data['Close'] - low_min) / (high_max - low_min + 1e-9))

    return data


# ---------------------------------------------------------------------------
# GESPIEGELTE SETUP-MUSTER (baerische Varianten der 4 Long-Muster)
# ---------------------------------------------------------------------------

def check_ema_breakdown(data, require_volume=True):
    """Spiegelbild zu EMA-Breakout: EMA8 kreuzt EMA20 von oben nach unten,
    mit Volumen-Bestaetigung, Ausbruch innerhalb der letzten FRISCHE_TAGE."""
    if len(data) < 25:
        return False
    for i in range(0, FRISCHE_TAGE + 1):
        idx, idx_prev = -1 - i, -2 - i
        if abs(idx_prev) > len(data):
            break
        crossover = data['EMA8'].iloc[idx] < data['EMA20'].iloc[idx] and data['EMA8'].iloc[idx_prev] >= data['EMA20'].iloc[idx_prev]
        vol_ok = (data['Vol_Ratio'].iloc[idx] > 1.0) if require_volume else True
        if crossover and vol_ok and data['EMA8'].iloc[-1] < data['EMA20'].iloc[-1]:
            return True
    return False


def check_pullback_zone_short(data, ticker=None, require_volume=True):
    """Spiegelbild zu Pullback-Zone: Kurs testet EMA20/50/Kijun von UNTEN
    (Widerstandstest im Abwaertstrend), Lower-High bestaetigt (statt
    Higher-Low). Mindest-Volumen (GEÄNDERT 27.07.2026, zweite Iteration nach
    Nutzerfeedback, analog zu analyse.py/edelmetalle_scanner.py): bewusst nur
    ein Mindest-BODEN (heutiges Vol_Ratio >= 0.7) statt einer Pflicht-Spitze -
    ein gesunder Pullback/Widerstandstest laeuft klassischerweise auf
    abnehmendem statt steigendem Volumen, eine Spitzen-Pflicht waere hier
    fachlich unpassend. ticker (optional): nur fuers Debug-Logging, aendert
    die Logik nicht."""
    if len(data) < 30:
        return False
    close = data['Close'].iloc[-1]
    zonen = [data['EMA20'].iloc[-1], data['EMA50'].iloc[-1], data['Kijun'].iloc[-1]]
    in_zone = any(pd.notna(z) and 0 <= (z - close) / close <= 0.02 for z in zonen)
    if not in_zone:
        if ticker:
            print(f"DEBUG-SHORT-PULLBACK: {ticker} -> InZone: False (Grund: EMA-Zone nicht erfüllt)")
        return False
    vol_ratio_heute = data['Vol_Ratio'].iloc[-1]
    volumen_ausreichend = bool(vol_ratio_heute >= 0.7) if require_volume else True
    if not volumen_ausreichend:
        if ticker:
            print(f"DEBUG-SHORT-PULLBACK: {ticker} -> InZone: False (Grund: Volumen zu duenn ({vol_ratio_heute:.2f}x < 0.7))")
        return False
    pullback_highs = data['High'].tail(20).to_numpy(dtype=float)
    if not np.isfinite(pullback_highs).all():
        return False
    ilocs_max = argrelextrema(
        pullback_highs, np.greater_equal, order=3
    )[0]
    # scipy mode="clip" kann Randpunkte trotz fehlender rechter Kerzen
    # als Extremum melden; nur voll bestaetigte Pivot-Indizes verwenden.
    ilocs_max = ilocs_max[
        (ilocs_max >= 3) & (ilocs_max < len(pullback_highs) - 3)
    ]
    if len(ilocs_max) < 2:
        if ticker:
            print(f"DEBUG-SHORT-PULLBACK: {ticker} -> InZone: False (Grund: zu wenig Swing-Hochs fuer Lower-High-Pruefung)")
        return False
    lower_high = data['High'].tail(20).iloc[ilocs_max[-1]] < data['High'].tail(20).iloc[ilocs_max[-2]]
    return bool(lower_high)


def check_kumo_breakdown(data, require_volume=True):
    """Spiegelbild zu check_kumo_breakout in analyse.py: Kurs muss die
    KOMPLETTE Wolke von oben nach unten durchbrochen haben (unter BEIDEN
    Grenzen), Bruch innerhalb der letzten FRISCHE_TAGE, Pflicht-Volumen."""
    if len(data) < 5 or 'SenkouA' not in data.columns or 'SenkouB' not in data.columns:
        return False, None
    kumo_unter = data[['SenkouA', 'SenkouB']].min(axis=1)
    kumo_ober = data[['SenkouA', 'SenkouB']].max(axis=1)
    heute_unter = kumo_unter.iloc[-1]
    close_heute = data['Close'].iloc[-1]
    if pd.isna(heute_unter) or close_heute >= heute_unter:
        return False, None
    # Ein frischer Breakdown muss von OBERHALB der gesamten Wolke kommen.
    # Ein vorheriger Schlusskurs innerhalb der Wolke reicht nicht.
    frischer_bruch = any(
        pd.notna(kumo_ober.iloc[-1 - i])
        and data['Close'].iloc[-1 - i] >= kumo_ober.iloc[-1 - i]
        for i in range(1, FRISCHE_TAGE + 1) if abs(-1 - i) < len(data)
    )
    if not frischer_bruch:
        return False, None
    vol_ok = (
        any(data['Vol_Ratio'].iloc[-1 - i] > 1.0 for i in range(0, FRISCHE_TAGE) if abs(-1 - i) <= len(data))
        if require_volume else True
    )
    if not vol_ok:
        return False, None
    return True, round(float(heute_unter), 2)


def berechne_atr14(data):
    """Wilder-nahe ATR14 aus OHLC; liefert None bei unzureichenden/ungueltigen Daten."""
    if len(data) < 15 or not {"High", "Low", "Close"}.issubset(data.columns):
        return None
    high = pd.to_numeric(data["High"], errors="coerce")
    low = pd.to_numeric(data["Low"], errors="coerce")
    close = pd.to_numeric(data["Close"], errors="coerce")
    previous_close = close.shift(1)
    required_ohlc = pd.concat([high, low, close], axis=1)
    if not np.isfinite(required_ohlc.to_numpy(dtype=float)).all():
        return None
    if not np.isfinite(previous_close.iloc[1:].to_numpy(dtype=float)).all():
        return None
    true_range = pd.concat(
        [
            high - low,
            (high - previous_close).abs(),
            (low - previous_close).abs(),
        ],
        axis=1,
    ).max(axis=1, skipna=True)
    atr = true_range.ewm(
        alpha=1 / 14, adjust=False, min_periods=14
    ).mean().iloc[-1]
    if pd.isna(atr) or not np.isfinite(float(atr)) or float(atr) <= 0:
        return None
    return float(atr)


def get_swing_highs_above(data, entry, lookback=120, order=5):
    """Nur bestaetigte Pivot-Hochs oberhalb des Einstiegs (order Folgekerzen)."""
    fenster = data.iloc[-lookback:] if len(data) > lookback else data.copy()
    if len(fenster) < (2 * order + 1):
        return []
    highs = pd.to_numeric(fenster["High"], errors="coerce").to_numpy(dtype=float)
    if not np.isfinite(highs).all():
        return []
    idx_swings = argrelextrema(highs, np.greater, order=order)[0]
    # Explizite Randbegrenzung: ein Pivot benoetigt order Kerzen links UND
    # rechts; scipy mode="clip" allein garantiert diese Bestaetigung nicht.
    idx_swings = idx_swings[
        (idx_swings >= order) & (idx_swings < len(highs) - order)
    ]
    kandidaten = sorted(
        {
            float(highs[i])
            for i in idx_swings
            if np.isfinite(highs[i]) and highs[i] > float(entry)
        }
    )
    return kandidaten


def get_swing_high_candidates(data, entry, lookback=120, order=5):
    """Return every confirmed local high in the window with its pivot date.

    Diagnostic-only companion to get_swing_highs_above. The same window,
    strict-extremum comparison and left/right confirmation are used.
    """
    fenster = data.iloc[-lookback:] if len(data) > lookback else data.copy()
    if len(fenster) < (2 * order + 1):
        return []
    highs = pd.to_numeric(fenster["High"], errors="coerce").to_numpy(dtype=float)
    if not np.isfinite(highs).all():
        return []
    idx_swings = argrelextrema(highs, np.greater, order=order)[0]
    idx_swings = idx_swings[
        (idx_swings >= order) & (idx_swings < len(highs) - order)
    ]
    candidates = []
    for i in idx_swings:
        price = float(highs[i])
        if not np.isfinite(price):
            continue
        stamp = pd.Timestamp(fenster.index[i])
        candidates.append({
            "pivot_date": stamp.date().isoformat(),
            "price": price,
            "window_index": int(i),
            "eligible_for_stop": price > float(entry),
            "selected": False,
        })
    candidates.sort(key=lambda item: (item["price"], item["pivot_date"], item["window_index"]))
    eligible = [item for item in candidates if item["eligible_for_stop"]]
    if eligible:
        # The stop rule selects the lowest distinct eligible price. For ties,
        # mark the earliest pivot as the representative diagnostic pivot.
        eligible[0]["selected"] = True
    return candidates


def berechne_strukturellen_stop_short(
    data, entry, atr_puffer=0.5, lookback=120, order=5
):
    """Stop oberhalb des naechsten bestaetigten Swing-Hochs plus ATR-Puffer.

    Kein synthetischer Ersatzstop: ohne bestaetigte Struktur oder ATR kein Setup.
    """
    if pd.isna(entry) or not np.isfinite(float(entry)) or float(entry) <= 0:
        return None
    swing_highs = get_swing_highs_above(
        data, float(entry), lookback=lookback, order=order
    )
    atr = berechne_atr14(data)
    if not swing_highs or atr is None:
        return None
    stop = swing_highs[0] + (float(atr_puffer) * atr)
    if not np.isfinite(stop) or stop <= float(entry):
        return None
    return round(float(stop), 2)


def get_fib_levels_short(data):
    """Abwaerts-Pendant zu get_fib_levels in analyse.py (dort: Extension-Level
    UEBER dem Kurs fuer Long-Kursziele). Hier: Retracement/Extension-Level
    UNTERHALB des aktuellen Kurses, gleiche Basis (Hoch/Tief der letzten 60
    Tage)."""
    recent_data = data.iloc[-60:]
    required = ["High", "Low"]
    if len(recent_data) < 60 or not np.isfinite(
        recent_data[required].apply(pd.to_numeric, errors="coerce").to_numpy(dtype=float)
    ).all():
        return None, None
    swing_high = recent_data['High'].max()
    swing_low = recent_data['Low'].min()
    span = swing_high - swing_low

    fib_0618 = swing_high - (span * 0.618)   # Retracement-Ziel nach unten
    fib_1000 = swing_low - (span * 0.618)    # Extension unter das bisherige Tief

    return fib_0618, fib_1000


def get_swing_lows_below(data, entry, lookback=120, order=5, max_n=3):
    """Echte Pivot-Tiefs (lokale Kurstiefs) aus der juengeren Kurshistorie als
    zusaetzliche Abwaerts-Ziel-Kandidaten, gefiltert auf < entry. Gleiches
    Fenster/Prinzip wie check_trendline_breakdown weiter unten."""
    fenster = data.iloc[-lookback:] if len(data) > lookback else data.copy()
    if len(fenster) < 10:
        return []
    lows = pd.to_numeric(fenster['Low'], errors="coerce").to_numpy(dtype=float)
    if not np.isfinite(lows).all():
        return []
    idx_swings = argrelextrema(lows, np.less_equal, order=order)[0]
    idx_swings = idx_swings[
        (idx_swings >= order) & (idx_swings < len(lows) - order)
    ]
    kandidaten = sorted(
        {round(float(lows[i]), 4) for i in idx_swings if pd.notna(lows[i]) and lows[i] < entry},
        reverse=True,
    )
    return kandidaten[:max_n]


def get_round_number_targets(entry, anzahl=2):
    """Psychologische runde Kursmarken UNTERHALB des Einstiegs als
    zusaetzliche Ziel-Kandidaten - an runden Zahlen (glatte Euro-/Dollar-
    Betraege) haeufen sich erfahrungsgemaess Limit-/Stop-Orders, was sie zu
    plausiblen Unterstuetzungszonen macht. Die Rundungs-Schrittweite skaliert
    mit der Kursgroessenordnung (z.B. 5$-Schritte bei einer 100$-Aktie,
    0,1$-Schritte bei einer 3$-Aktie)."""
    if entry >= 1000:
        schritt = 50
    elif entry >= 100:
        schritt = 5
    elif entry >= 10:
        schritt = 1
    elif entry >= 1:
        schritt = 0.1
    else:
        schritt = 0.01

    marken = []
    naechste_runde = math.floor(entry / schritt) * schritt
    if naechste_runde >= entry:
        naechste_runde -= schritt
    aktuell = naechste_runde
    while len(marken) < anzahl and aktuell > 0:
        marken.append(round(aktuell, 4))
        aktuell -= schritt
    return marken


def sammle_abwaerts_ziele_mit_quellen(
    data, entry, mindest_abstand_perc=1.0, dedupe_abstand_perc=1.5
):
    """Wie sammle_abwaerts_ziele, erhaelt aber fuer Diagnosezwecke die Level-Quellen.

    Die Filter-, Rundungs- und Dedupe-Reihenfolge entspricht der bisherigen
    Zielauswahl. Der Rueckgabewert enthaelt nur die tatsaechlich verwendbaren
    Ziele nach Mindestabstand und Deduplizierung.
    """
    fib1, fib2 = get_fib_levels_short(data)
    kumo_werte = [data['SenkouA'].iloc[-1], data['SenkouB'].iloc[-1]]
    tief_52w = float(data['Low'].min())
    swing_lows = get_swing_lows_below(data, entry)
    ema_werte = [
        data['EMA20'].iloc[-1], data['EMA50'].iloc[-1], data['EMA100'].iloc[-1],
        data['EMA200'].iloc[-1], data['WMA200'].iloc[-1],
    ]
    runde_zahlen = get_round_number_targets(entry)

    kandidaten_mit_quelle = [
        (fib1, "Fib-Retracement-0.618"),
        (fib2, "Fib-Extension-0.618"),
        (tief_52w, "52-Wochen-Tief"),
        (kumo_werte[0], "Ichimoku-Senkou-A"),
        (kumo_werte[1], "Ichimoku-Senkou-B"),
        *[(v, "Pivot-Swing-Tief") for v in swing_lows],
        *[(v, name) for v, name in zip(
            ema_werte,
            ("EMA20", "EMA50", "EMA100", "EMA200", "WMA200"),
        )],
        *[(v, "Runde Kursmarke") for v in runde_zahlen],
    ]

    quellen_pro_wert = {}
    for wert, quelle in kandidaten_mit_quelle:
        if pd.isna(wert) or not np.isfinite(float(wert)):
            continue
        wert = round(float(wert), 4)
        if 0 < wert < float(entry):
            quellen_pro_wert.setdefault(wert, set()).add(quelle)

    roh = sorted(quellen_pro_wert, reverse=True)
    mindest_wert = entry * (1 - mindest_abstand_perc / 100)
    gefiltert = [v for v in roh if v <= mindest_wert]

    ziele = []
    for wert in gefiltert:
        if not ziele or (ziele[-1]["wert"] - wert) / entry * 100 >= dedupe_abstand_perc:
            ziele.append({
                "wert": wert,
                "quellen": sorted(quellen_pro_wert[wert]),
            })
    return ziele


def sammle_abwaerts_ziele(data, entry, mindest_abstand_perc=1.0, dedupe_abstand_perc=1.5):
    """NEU (24.07.2026, erweitert 25.07.2026): ersetzt die zuvor 1:1 aus
    analyse.py uebernommenen Long-Zielfunktionen (EMA20/50/100/200/WMA200 +
    get_fib_levels), die bei einem Short praktisch nutzlos waren: die
    Grundvoraussetzung fuer ein Short-Setup ist entry < WMA200, d.h. der Kurs
    liegt bereits UNTER all seinen eigenen EMAs/der WMA200 - diese Levels
    lagen damit fast immer UEBER dem Einstieg statt darunter.
    Sammelt jetzt alle plausiblen charttechnischen Abwaerts-Ziel-Kandidaten:
    Fib-Retracement/Extension nach unten, 52-Wochen-Tief, echte Pivot-Tiefs,
    die Ichimoku-Wolke, gleitende Durchschnitte (nur falls sie ausnahmsweise
    doch unter dem Kurs liegen, z.B. bei einem besonders scharfen Einbruch)
    und psychologische runde Kursmarken. Zwei Filter sorgen dafuer, dass
    daraus verwertbare TP1/TP2 statt Rauschen werden:
    - mindest_abstand_perc: Kandidaten, die weniger als X% unter dem Kurs
      liegen, werden verworfen (sonst waere TP1 z.B. 0,1% unter dem Kurs -
      kein sinnvolles erstes Kursziel).
    - dedupe_abstand_perc: liegen zwei Kandidaten weniger als Y% auseinander,
      wird nur der naeher am Kurs liegende behalten (sonst koennten TP1 und
      TP2 praktisch identisch werden, z.B. eine runde Zahl direkt neben einem
      Swing-Tief)."""
    return [
        eintrag["wert"]
        for eintrag in sammle_abwaerts_ziele_mit_quellen(
            data, entry,
            mindest_abstand_perc=mindest_abstand_perc,
            dedupe_abstand_perc=dedupe_abstand_perc,
        )
    ]


def check_bearish_confirmation(df):
    """Spiegelbild zu check_bullish_confirmation in analyse.py: Shooting
    Star (langer oberer Docht, kleiner Koerper) oder Bearish Engulfing."""
    if len(df) < 3:
        return None
    last, prev = df.iloc[-1], df.iloc[-2]
    body = abs(last['Close'] - last['Open'])
    upper_wick = last['High'] - max(last['Open'], last['Close'])
    lower_wick = min(last['Open'], last['Close']) - last['Low']

    if upper_wick > (2 * body) and lower_wick < body:
        return "Shooting-Star"

    is_prev_bullish = prev['Close'] > prev['Open']
    is_last_bearish = last['Close'] < last['Open']
    engulfs = last['Open'] > prev['Close'] and last['Close'] < prev['Open']
    if is_prev_bullish and is_last_bearish and engulfs:
        return "Bearish-Engulfing"
    return None


# ---------------------------------------------------------------------------
# SETUP-QUALITAETS-MATRIX (gespiegelt, siehe Modul-Docstring)
# ---------------------------------------------------------------------------

def waehle_short_ziele(data, entry):
    """Liefert TP1/TP2 nur, wenn zwei echte Abwaertsziele vorhanden sind."""
    ziele = sammle_abwaerts_ziele(data, entry)
    if len(ziele) < 2:
        return None
    return ziele[0], ziele[1]


def berechne_short_crv(entry, stop, tp1, tp2):
    """Liefert ungerundete CRVs oder None bei ungueltiger Geometrie."""
    werte = (entry, stop, tp1, tp2)
    if any(pd.isna(v) or not np.isfinite(float(v)) for v in werte):
        return None
    entry, stop, tp1, tp2 = map(float, werte)
    if entry <= 0 or stop <= entry or not (0 < tp2 < tp1 < entry):
        return None
    risiko = stop - entry
    return (entry - tp1) / risiko, (entry - tp2) / risiko


def short_crv_erfuellt(crv1, crv2):
    """Beide ungerundeten CRVs muessen strikt groesser als 1,0 sein."""
    werte = (crv1, crv2)
    return all(
        not pd.isna(v) and np.isfinite(float(v)) and float(v) > 1.0
        for v in werte
    )


def _pruefe_short_setup(ticker, sektor, markt, data, bench_close=None, require_volume=True):
    """Prueft ein Short-Setup und gibt (Ergebnis, Funnel-Grund) zurueck.

    Die Sektor-Rotation bestimmt nur das Short-Universum (Bottom-Sektoren),
    nicht die Bewertung einzelner Kandidaten. Short-Setups erhalten keine
    Buchstabennote.
    """
    data = _letzter_kontiguierlicher_ohlcv_abschnitt(data)
    if data is None or len(data) < 60:
        return None, "zu_wenig_daten"

    # Namensaufloesung VORGEZOGEN (BUGFIX 31.07.2026, Nutzerwunsch: Beinahe-
    # Kandidaten sollen wie ueberall sonst mit vollem Namen erscheinen, nicht
    # nur Ticker). longName bevorzugt, shortName als Rueckfall, sonst Ticker -
    # gleiche Logik wie in analyse.py.
    try:
        _info = yf.Ticker(ticker).info
        firma_name = _info.get('longName') or _info.get('shortName') or ticker
        firma_name = re.sub(r'\s+', ' ', str(firma_name)).strip()
        firma_name = re.sub(r'\s+[A-Za-z]$', '', firma_name).strip(' ,;-')
        if not firma_name:
            firma_name = ticker
        analysten_kursziel = _info.get('targetMeanPrice')
    except Exception:
        firma_name = ticker
        analysten_kursziel = None

    data = _indikatoren_berechnen(data)
    entry = data['Close'].iloc[-1]

    # Grundvoraussetzung (gespiegelt): Kurs UNTER WMA200 (Abwaertstrend)
    if pd.isna(data['WMA200'].iloc[-1]) or entry >= data['WMA200'].iloc[-1]:
        return None, "kein_abwaertstrend"

    pfade = []
    trendlinien_bruch, _ = check_trendline_breakdown(data, require_volume=require_volume)
    if trendlinien_bruch:
        pfade.append("Trendlinien-Bruch")
    kumo_bruch, kumo_level = check_kumo_breakdown(data, require_volume=require_volume)
    if kumo_bruch:
        pfade.append("Kumo-Ausbruch unten")
    if check_ema_breakdown(data, require_volume=require_volume):
        pfade.append("EMA-Breakdown")
    pullback_short = check_pullback_zone_short(data, ticker=ticker, require_volume=require_volume)
    muster = check_bearish_confirmation(data)
    if pullback_short and muster:
        pfade.append("Pullback-Zone short")

    if not pfade:
        return None, "kein_setup_muster"
    setup_typ = " + ".join(pfade)

    # Divergenz (NEU): echte check_rsi_divergence-Funktion wiederverwendet
    # (deckt beide Richtungen ab). Bärische Divergenz validiert das Setup
    # analog zur Long-Logik unabhängig von anderen ACHTUNG-Kriterien.
    divergenz = check_rsi_divergence(data)  # "Bullisch"/"Bärisch"/None
    divergenz_bearish = (divergenz == "Bärisch")

    # NEU (23.07.2026): Bullischer MACD widerspricht der Short-These direkt
    # und wird nur durch eine bärische Divergenz aufgehoben (die validiert
    # staerker, als der MACD widerspricht) - vorher wurde das Setup nur mit
    # Status2=ACHTUNG markiert und trotzdem ausgegeben, jetzt wird es an
    # dieser Stelle komplett verworfen.
    if data['MACD_Trend'].iloc[-1] == "Bullisch" and not divergenz_bearish:
        return None, "macd_bullisch_ohne_divergenz"

    # Status2/Status_Grund (GEÄNDERT 23.07.2026): der bullische-MACD-Fall
    # wird jetzt schon weiter oben komplett verworfen (return None), taucht
    # hier also nicht mehr auf - übrig bleibt nur noch schwaches Volumen als
    # ACHTUNG-Grund, AUSSER bärische Divergenz validiert automatisch
    # (gespiegelt zur Long-Logik in analyse.py).
    if divergenz_bearish:
        status2, status_grund = "VALIDE", "Alles ok"  # Divergenz steht separat in eigener Spalte (wie bei Setups.csv), nicht im Grund-Text
    elif require_volume and data['Vol_Ratio'].iloc[-1] < 0.5:
        status2, status_grund = "ACHTUNG", "Schwaches Volumen"
    else:
        status2, status_grund = "VALIDE", "Kein Störfaktor erkannt"

    rel_staerke = None
    if bench_close is not None and len(bench_close) > 60 and len(data) > 60:
        stock_perf_60 = ((data['Close'].iloc[-1] / data['Close'].iloc[-60]) - 1) * 100
        bench_perf_60 = ((bench_close.iloc[-1] / bench_close.iloc[-60]) - 1) * 100
        rel_staerke = round(stock_perf_60 - bench_perf_60, 2)
        # RS-Filter INVERTIERT: nur Nachzuegler shorten (siehe Modul-Docstring)
        if rel_staerke > RS_MAX:
            print(f"DEBUG-SHORT-VERWORFEN: {ticker} -> RS zu stark fuer Short ({rel_staerke}% > {RS_MAX}%)")
            return None, "rs_zu_stark"

    # Struktureller Stop: naechstes bestaetigtes Swing-Hoch oberhalb des
    # Einstiegs plus 0,5 ATR14 Puffer. Ohne belastbare Struktur kein Setup.
    stop = berechne_strukturellen_stop_short(data, entry)
    if stop is None:
        return None, "kein_struktureller_stop"
    risk_perc = round(((stop - entry) / entry) * 100, 2)

    # Ausschliesslich echte, positive Abwaerts-Zielkandidaten. TP1 und TP2
    # muessen beide aus der Zielstruktur kommen; keine Prozent-Fallbacks.
    short_ziele = waehle_short_ziele(data, entry)
    if short_ziele is None:
        return None, "zu_wenig_abwaertsziele"
    tp1, tp2 = short_ziele
    tech_kursziel = tp1

    crv_werte = berechne_short_crv(entry, stop, tp1, tp2)
    if crv_werte is None:
        return None, "ungueltige_crv_basis"
    crv1_roh, crv2_roh = crv_werte
    # Ungerundete Werte entscheiden; Rundung ist ausschliesslich Anzeigeformat.
    crv1 = round(crv1_roh, 2)
    crv2 = round(crv2_roh, 2)
    chance1_perc = round(((entry - tp1) / entry) * 100, 2)
    chance2_perc = round(((entry - tp2) / entry) * 100, 2)

    # NEU (25.07.2026): Risiko-Filter, analog zur bestehenden Konvention bei
    # Long-Setups und Edelmetalle-Setups ("CRV muss bei TP1 UND TP2 jeweils
    # > 1.0 sein") - vorher gab es diesen Filter bei Shorts noch nicht,
    # wodurch auch Setups mit deutlich schlechterem Chance/Risiko-Verhaeltnis
    # ausgegeben wurden.
    if not short_crv_erfuellt(crv1_roh, crv2_roh):
        print(f"DEBUG-SHORT-VERWORFEN: {ticker} -> CRV zu niedrig (CRV1={crv1}, CRV2={crv2})")
        # BEINAHE-KANDIDAT (NEU 30.07.2026): beim Short faellt seit Wochen
        # praktisch alles an dieser Stufe - dann soll wenigstens sichtbar sein,
        # WIE knapp und bei welchen Titeln.
        # GEAENDERT (30.07.2026, Nutzerwunsch): Eintrag als Dict statt reinem
        # String - crv_sortier haelt den BINDENDEN (kleineren) CRV fest, damit
        # die Ausgabe absteigend danach sortiert werden kann (knappste
        # Beinahe-Treffer zuerst, statt alphabetisch nach Ticker verstreut).
        # BUGFIX (31.07.2026): 'risiko' existierte in dieser Funktion nicht -
        # der Short-Scanner nennt die Kennzahl 'risk_perc' (Zeile oben, bereits
        # berechnet) und sie ist ein PROZENTWERT (Groessenordnung ~0-20), nicht
        # ein Kursbetrag wie 'entry'/'tp1' - deshalb hier .2f mit Prozentzeichen
        # statt wie bei Kursen. Fehler brach den kompletten Lauf ab (NameError
        # in einem ThreadPoolExecutor-Future reisst main() komplett mit), sobald
        # der ERSTE Short-Titel am CRV-Filter scheiterte - traf also praktisch
        # jeden Lauf, da CRV-Ablehnungen der Normalfall sind (siehe Funnel-
        # Statistik der letzten Tage).
        # Reine Diagnose: dieselben Struktur-/ATR-/Zielwerte offenlegen, die
        # den unveraenderten CRV-Filter gespeist haben. Keine Handelsregel wird
        # durch diese Zusatzberechnung oder Ausgabe veraendert.
        swing_highs_diag = get_swing_highs_above(data, entry)
        swing_high_diag = swing_highs_diag[0] if swing_highs_diag else None
        swing_candidates_diag = get_swing_high_candidates(data, entry)
        selected_pivot = next(
            (item for item in swing_candidates_diag if item["selected"]), None
        )
        atr14_diag = berechne_atr14(data)
        ziel_diag = sammle_abwaerts_ziele_mit_quellen(data, entry)
        tp1_quellen = next(
            (z["quellen"] for z in ziel_diag if abs(z["wert"] - tp1) < 0.00011), []
        )
        tp2_quellen = next(
            (z["quellen"] for z in ziel_diag if abs(z["wert"] - tp2) < 0.00011), []
        )
        puffer_diag = (0.5 * atr14_diag) if atr14_diag is not None else None
        abstand_tp1 = ((entry - tp1) / entry * 100) if entry else 0.0
        abstand_tp2 = ((entry - tp2) / entry * 100) if entry else 0.0
        kandidaten_text = "; ".join(
            f"{'[AUSGEWAEHLT] ' if item['selected'] else ''}"
            f"{'[oberhalb Einstieg] ' if item['eligible_for_stop'] else '[unter Einstieg] '}"
            f"{item['pivot_date']}={item['price']:.4f}"
            for item in swing_candidates_diag
        ) or "keine bestaetigten Kandidaten"
        pivot_datum_text = selected_pivot["pivot_date"] if selected_pivot else "N/A"
        diagnose_text = (
            f"{firma_name} ({ticker}): CRV-Filter -> Einstieg={entry:.4f} | "
            f"Stop-Struktur-SwingHigh={swing_high_diag:.4f} | "
            f"SwingHigh-Pivot-Datum={pivot_datum_text} | "
            f"SwingHigh-Kandidaten-120S={kandidaten_text} | "
            f"ATR14={atr14_diag:.4f} | ATR-Puffer(0.5x)={puffer_diag:.4f} | "
            f"Stop={stop:.4f} | Stop-Abstand={risk_perc:.2f}% | "
            f"TP1={tp1:.4f} ({abstand_tp1:.2f}% unter Einstieg; "
            f"Quelle={', '.join(tp1_quellen) if tp1_quellen else 'nicht zugeordnet'}) | "
            f"CRV1 roh={crv1_roh:.4f} / Anzeige={crv1} | "
            f"TP2={tp2:.4f} ({abstand_tp2:.2f}% unter Einstieg; "
            f"Quelle={', '.join(tp2_quellen) if tp2_quellen else 'nicht zugeordnet'}) | "
            f"CRV2 roh={crv2_roh:.4f} / Anzeige={crv2}"
        )
        BEINAHE_SHORT.append({
            "ticker": ticker,
            "text": diagnose_text,
            "crv_sortier": min(crv1, crv2),
        })
        return None, "crv_unter_1"

    # Abstand_52W_Tief% (NEU, gespiegelt zu Abstand_52W_Hoch% bei Long):
    # wie weit über dem 52-Wochen-Tief - Raum, den der Kurs noch fallen
    # könnte, bevor der bisherige Tiefpunkt erreicht wird.
    tief_52w = data['Low'].min()
    abstand_52w_tief = round(((entry / tief_52w) - 1) * 100, 2) if tief_52w > 0 else None

    return {
        "Ticker": ticker, "Name": firma_name, "Sektor": sektor, "Markt": markt,
        "Waehrung": "EUR" if markt == "EU" else "USD",
        "Trend": "OK",  # Grundvoraussetzung (Kurs < WMA200) bereits weiter oben geprüft
        "Setup_Typ": setup_typ, "Pattern": muster or "Kein",
        "Tech-Kursziel": round(clean_num(tech_kursziel), 2),
        "Analysten-Kursziel": round(clean_num(analysten_kursziel), 2) if analysten_kursziel else None,
        "Upside_%_vs_Aktuell": chance1_perc,  # Pendant zu Long: % bis Tech-Kursziel
        "Status2": status2, "Status_Grund": status_grund,
        "RSI": round(clean_num(data['RSI'].iloc[-1]), 2),
        "MACD_Trend": data['MACD_Trend'].iloc[-1],
        "CRV1": crv1, "CRV2": crv2,
        "Chance1_Perc": chance1_perc, "Chance2_Perc": chance2_perc,
        "Kurs": round(clean_num(entry), 2),
        "Einstieg": round(clean_num(entry), 2),
        "Einstieg2(EMA 20)": round(clean_num(data['EMA20'].iloc[-1]), 2),
        "Stop": stop, "Risk_Perc": risk_perc,
        "TP1": round(clean_num(tp1), 2), "TP2": round(clean_num(tp2), 2),
        "Stoch_K": round(clean_num(data['Stoch_K'].iloc[-1]), 2),
        "Vol_Ratio": round(clean_num(data['Vol_Ratio'].iloc[-1]), 2),
        "Ideales_Delta": get_ideal_delta(chance1_perc),
        "RS_vs_Benchmark%": rel_staerke,
        "Abstand_52W_Tief%": abstand_52w_tief,
        "Divergenz": divergenz or "Keine",
        "Golden_Cross_Status": get_golden_cross_status(data),
        "Richtung": "SHORT",
        "Risikohinweis": (
            "Short-Setup - setzt auf fallende Kurse (Put-Optionsschein/KO). "
            "Theoretisch unbegrenztes Verlustrisiko bei Kursanstieg (anders als bei Long, "
            "wo maximal der Einsatz verloren geht) - Positionsgroesse entsprechend konservativ waehlen."
        ),
    }, "kandidat"


# ---------------------------------------------------------------------------
# HAUPTPROGRAMM
# ---------------------------------------------------------------------------

def _bereite_rotation_scores_vor(df_perf, markt, anzahl, *, allow_empty=False):
    """Bereitet Rotation-Scores numerisch auf und verhindert stille Fehlselektion.

    Fehlende/ungueltige Scores bleiben fuer das Momentum-Briefing erhalten,
    werden aber niemals in die Bottom-Sektor-Auswahl aufgenommen. Mit
    ``allow_empty=True`` darf ein einzelner Markt ohne gueltige Scores leer
    zurueckgegeben werden, damit der jeweils andere Markt weiterlaufen kann.
    """
    erforderliche_spalten = {"Sektor", "Rotation-Score"}
    fehlend = erforderliche_spalten.difference(df_perf.columns)
    if fehlend:
        meldung = (
            f"Short-Scanner: {markt}-Sektorperformance ohne Pflichtspalten "
            f"{sorted(fehlend)}."
        )
        if not allow_empty:
            raise RuntimeError(meldung)
        print(f"WARNUNG-SHORT-MARKT-UEBERSPRUNGEN: {meldung} Markt wird uebersprungen.")
        return pd.DataFrame(columns=["Sektor", "5T", "12T", "Rotation-Score"]), pd.DataFrame(
            columns=["Sektor", "5T", "12T", "Rotation-Score"]
        )

    df_perf = df_perf.copy()
    scores = pd.to_numeric(df_perf["Rotation-Score"], errors="coerce")
    endliche_scores = scores.notna() & np.isfinite(scores.to_numpy(dtype=float, na_value=np.nan))
    scores = scores.where(endliche_scores, np.nan)
    df_perf["Rotation-Score"] = scores
    gueltig = df_perf.loc[endliche_scores].copy()

    if gueltig.empty:
        ticker_anzahl = len(df_perf)
        meldung = (
            f"Short-Scanner: keine gueltigen numerischen Rotation-Scores fuer "
            f"{markt} ({ticker_anzahl} Sektor-ETFs geprueft). "
            "Sektorperformance/Quality-Gate und Datenquellen-Logs pruefen."
        )
        if not allow_empty:
            raise RuntimeError(meldung + " Bottom-Sektor-Auswahl wird sicher abgebrochen.")
        print(f"WARNUNG-SHORT-MARKT-UEBERSPRUNGEN: {meldung} Markt wird uebersprungen.")

    if len(gueltig) < int(anzahl):
        print(
            f"WARNUNG-SHORT-SEKTOR-SCORES: {markt} nur {len(gueltig)} "
            f"gueltige Rotation-Scores fuer angeforderte {anzahl} Bottom-Sektoren."
        )

    return df_perf.sort_values("Rotation-Score", ascending=False), gueltig


def bestimme_bottom_sektoren():
    """Analog zu Top-8/Top-5 im Long-Scanner, aber die SCHWAECHSTEN Sektoren
    (nlargest -> nsmallest). Gibt Bottom-Sektoren und separate Momentum-Dicts
    zurueck. Die Rotation bestimmt die Universumsauswahl, nicht die Bewertung
    einzelner Short-Kandidaten.
    """
    df_perf = pd.DataFrame([get_perf(t, n) for t, n in sektoren_map.items()])
    df_perf_eu = pd.DataFrame([get_perf_yf(t, n) for t, n in eu_sektoren_etf.items()])

    # US und EU werden unabhaengig voneinander bewertet. Ein vollstaendiger
    # Datenausfall in einem Markt darf den gueltigen anderen Markt nicht stoppen.
    # Ungueltige Scores bleiben ausgeschlossen; es werden keine Ersatzwerte erzeugt.
    df_perf, gueltige_us_scores = _bereite_rotation_scores_vor(
        df_perf, "US", BOTTOM_SEKTOREN_US, allow_empty=True
    )
    df_perf_eu, gueltige_eu_scores = _bereite_rotation_scores_vor(
        df_perf_eu, "EU", BOTTOM_SEKTOREN_EU, allow_empty=True
    )

    if gueltige_us_scores.empty and gueltige_eu_scores.empty:
        raise RuntimeError(
            "Short-Scanner: weder US noch EU verfuegen ueber gueltige numerische "
            "Rotation-Scores. Beide Markt-Scans werden sicher abgebrochen; "
            "Sektorperformance/Quality-Gate und Datenquellen-Logs pruefen."
        )

    bottom_us = (
        gueltige_us_scores.nsmallest(BOTTOM_SEKTOREN_US, "Rotation-Score")["Sektor"].tolist()
        if not gueltige_us_scores.empty else []
    )
    bottom_eu = (
        gueltige_eu_scores.nsmallest(BOTTOM_SEKTOREN_EU, "Rotation-Score")["Sektor"].tolist()
        if not gueltige_eu_scores.empty else []
    )

    momentum_us = df_perf.set_index('Sektor')[['5T', '12T', 'Rotation-Score']].to_dict('index')
    momentum_eu = df_perf_eu.set_index('Sektor')[['5T', '12T', 'Rotation-Score']].to_dict('index')

    print(f"DEBUG: Bottom-{BOTTOM_SEKTOREN_US}-US-Sektoren laut Rotation-Score: {bottom_us}")
    print(f"DEBUG: Bottom-{BOTTOM_SEKTOREN_EU}-EU-Sektoren laut Rotation-Score: {bottom_eu}")
    return bottom_us, bottom_eu, momentum_us, momentum_eu


def sammle_universum(bottom_us_sektoren, bottom_eu_sektoren):
    # BUGFIX (21.07.2026): sektoren_aktien nutzt ETF-TICKER als Schlüssel
    # (z. B. "XLK", "SOXX"), waehrend bottom_us_sektoren LESBARE NAMEN
    # enthaelt (z. B. "Halbleiter" - kommt aus get_perf()). Ohne dieses
    # Mapping matcht kein einziger US-Sektor (0 US-Ticker im Testlauf vom
    # 21.07.2026) - bei dax_aktien sind die Schluessel zufaellig schon
    # Namen, deshalb ist der EU-Teil davon nicht betroffen.
    name_zu_ticker = {name: ticker for ticker, name in sektoren_map.items()}
    bottom_us_ticker_keys = [name_zu_ticker[n] for n in bottom_us_sektoren if n in name_zu_ticker]

    us_tasks, eu_tasks = [], []
    for sektor_ticker, aktien in sektoren_aktien.items():
        if sektor_ticker in bottom_us_ticker_keys:
            sektor_name_lesbar = sektoren_map.get(sektor_ticker, sektor_ticker)
            us_tasks.extend([(t, sektor_name_lesbar) for t in aktien])
    for sektor_name, aktien in dax_aktien.items():
        if sektor_name in bottom_eu_sektoren:
            eu_tasks.extend([(t, sektor_name) for t in aktien])
    print(f"DEBUG: Short-Universum (nur Bottom-Sektoren) -> US: {len(us_tasks)} | EU: {len(eu_tasks)}")
    return us_tasks, eu_tasks


def main():
    today = datetime.datetime.now().strftime("%Y-%m-%d")
    print("Short-Scanner gestartet...")

    spy_close = get_benchmark_close()
    eu_bench_close = get_eu_benchmark_close()

    # Benchmark-Reihen bleiben als objektive Vergleichsdaten erhalten.
    # Es wird daraus kein globales Marktumfeld vorinterpretiert.

    bottom_us, bottom_eu, _momentum_us, _momentum_eu = bestimme_bottom_sektoren()
    us_tasks, eu_tasks = sammle_universum(bottom_us, bottom_eu)
    us_tickers = [t for t, _ in us_tasks]
    eu_tickers = [t for t, _ in eu_tasks]

    print("Hole US-Kursdaten (Sammel-Abruf)...")
    us_daten = fetch_us_batch(us_tickers)
    print("Hole EU-Kursdaten (Sammel-Abruf)...")
    eu_daten = fetch_eu_batch(eu_tickers)

    ergebnisse = []
    # Funnel-Statistik (NEU 28.07.2026): zaehlt je Ablehnungsstufe, wie viele
    # Ticker dort rausfallen - macht "0 Kandidaten" interpretierbar.
    funnel = Counter()
    funnel_universum = _funnel_universum_kennzahlen(
        us_tasks, eu_tasks, us_daten, eu_daten
    )
    # Die Funnel-Stufen zählen (Ticker, Sektor)-Mitgliedschaften, weil jedes
    # Paar separat geprüft wird. Die eindeutigen Tickerzahlen werden daneben
    # ausgewiesen und nicht mit den sektorbezogenen Stufen vermischt.
    funnel["keine_kursdaten"] = funnel_universum["keine_daten_mitgliedschaften"]
    with ThreadPoolExecutor(max_workers=10) as executor:
        futures = [
            executor.submit(_pruefe_short_setup, t, s, "US", us_daten[t], spy_close)
            for t, s in us_tasks if t in us_daten
        ]
        for f in futures:
            r, grund = f.result()
            funnel[grund] += 1
            if r:
                ergebnisse.append(r)

    with ThreadPoolExecutor(max_workers=10) as executor:
        futures = [
            executor.submit(_pruefe_short_setup, t, s, "EU", eu_daten[t], eu_bench_close)
            for t, s in eu_tasks if t in eu_daten
        ]
        for f in futures:
            r, grund = f.result()
            funnel[grund] += 1
            if r:
                ergebnisse.append(r)

    print(f"DEBUG: {len(ergebnisse)} Short-Kandidaten gefunden.")

    # Funnel für Konsole + Briefing aufbereiten (Reihenfolge = Pruefstufen)
    gesamt_universum = funnel_universum["gesamt_mitgliedschaften"]
    funnel_stufen = [
        ("keine_kursdaten", "Keine Kursdaten geliefert (API)"),
        ("zu_wenig_daten", "Zu wenig Kurshistorie"),
        ("kein_abwaertstrend", "Kein Abwaertstrend (Kurs nicht unter WMA200)"),
        ("kein_setup_muster", "Keines der 4 gespiegelten Setup-Muster erfuellt"),
        ("macd_bullisch_ohne_divergenz", "Bullischer MACD ohne baerische Divergenz (widerspricht Short-These)"),
        ("rs_zu_stark", f"Relative Staerke > +{RS_MAX}% (Marktfuehrer werden nicht geshortet)"),
        ("kein_struktureller_stop", "Kein bestaetigter struktureller Stop oberhalb des Einstiegs"),
        ("zu_wenig_abwaertsziele", "Weniger als zwei belastbare Abwaertsziele"),
        ("ungueltige_crv_basis", "Ungueltige Kurs-/Stop-/Zielgeometrie"),
        ("crv_unter_1", "CRV-Filter (CRV1 und CRV2 muessen jeweils > 1.0 sein)"),
        ("kandidat", "KANDIDAT (vor Dedupe/Status-Split)"),
    ]
    funnel_zeilen = [
        f"Universum: {gesamt_universum} Sektor-Mitgliedschaften",
        "Eindeutige Markt-Ticker: "
        f"{funnel_universum['gesamt_eindeutige_markt_ticker']} "
        f"(US: {funnel_universum['us_eindeutige_ticker']}, "
        f"EU: {funnel_universum['eu_eindeutige_ticker']})",
        "Mehrfachmitgliedschaften: "
        f"{funnel_universum['gesamt_mehrfachmitgliedschaften']} "
        f"(US: {funnel_universum['us_mehrfachmitgliedschaften']}, "
        f"EU: {funnel_universum['eu_mehrfachmitgliedschaften']})",
        "Keine Kursdaten: "
        f"{funnel_universum['keine_daten_mitgliedschaften']} fehlende "
        "Sektor-Mitgliedschaften bei "
        f"{funnel_universum['keine_daten_eindeutige_markt_ticker']} "
        "eindeutigen Markt-Tickern",
        "Hinweis: Ablehnungsstufen und Kandidaten zählen Sektor-Mitgliedschaften; "
        "Kandidaten vor Ticker-Deduplizierung.",
    ]
    verbleibend = gesamt_universum
    for _key, _beschreibung in funnel_stufen:
        _anzahl = funnel.get(_key, 0)
        if _key == "kandidat":
            funnel_zeilen.append(f"=> KANDIDATEN: {_anzahl}")
        else:
            verbleibend -= _anzahl
            funnel_zeilen.append(f"- {_beschreibung}: -{_anzahl} (verbleiben {verbleibend})")
    funnel_text = "\n".join(funnel_zeilen)
    print("FUNNEL-STATISTIK:\n" + funnel_text)

    # Fundamental-Ampel (NEU, wie bei Setups.csv): nur für die finale, kleine
    # Kandidatenliste berechnen (API-schonend, siehe analyse.py-Vorbild)
    for r in ergebnisse:
        ampel, hinweis = berechne_fundamental_ampel(r["Ticker"], r["Sektor"], r["Markt"], richtung="short")
        r["Fundamental_Ampel"] = ampel
        r["Fundamental_Hinweis"] = hinweis

    # NEU (25.07.2026): Ticker-Deduplizierung - ein Ticker kann gleichzeitig
    # in mehreren Bottom-Sektoren gelistet sein (z.B. HUBS unter "Software"
    # UND "Cloud Computing"), wodurch derselbe Titel mit identischen
    # Handelswerten (Kurs/Einstieg/Stop/TP1/TP2/CRV, da rein technisch
    # ermittelt) aber unterschiedlichem Sektor-Label mehrfach im Ergebnis
    # auftauchte - fuer die Auswertung redundant, da man denselben Titel
    # nicht zweimal traden wuerde. Alle Sektor-Treffer werden jetzt zu einem
    # Eintrag zusammengefasst (Sektor-Feld als Komma-Liste), der erste
    # Treffer (samt seiner dort berechneten Fundamental-Ampel) bleibt
    # bestehen - die Ampel wurde bewusst VOR dem Zusammenfassen berechnet,
    # damit der Sektor-Median-Vergleich noch auf einem einzelnen, echten
    # Sektornamen basiert statt auf der kombinierten Komma-Liste.
    zusammengefasst = {}
    for r in ergebnisse:
        ticker = r["Ticker"]
        if ticker not in zusammengefasst:
            eintrag = dict(r)
            eintrag["_sektoren"] = [r["Sektor"]]
            zusammengefasst[ticker] = eintrag
        else:
            zusammengefasst[ticker]["_sektoren"].append(r["Sektor"])
    for eintrag in zusammengefasst.values():
        eintrag["Sektor"] = ", ".join(dict.fromkeys(eintrag.pop("_sektoren")))
    vor_dedup = len(ergebnisse)
    ergebnisse = list(zusammengefasst.values())
    if len(ergebnisse) < vor_dedup:
        print(f"DEBUG: {vor_dedup - len(ergebnisse)} doppelte Ticker zusammengefasst (mehrere Bottom-Sektoren) -> {len(ergebnisse)} Short-Kandidaten.")

    # Spaltenreihenfolge EXAKT wie Setups.csv (siehe analyse.py), Ticker
    # vorangestellt (fehlt dort, da index=False - hier bewusst behalten,
    # nuetzlicher Bezug), Abstand_52W_Hoch% -> Abstand_52W_Tief% (gespiegelt),
    # Richtung/Risikohinweis als Short-spezifische Zusatzfelder ans Ende.
    SPALTEN = [
        "Ticker", "Name", "Sektor", "Markt", "Waehrung", "Trend", "Setup_Typ", "Pattern",
        "Tech-Kursziel", "Analysten-Kursziel", "Upside_%_vs_Aktuell", "Status2", "Status_Grund",
        "RSI", "MACD_Trend", "CRV1", "CRV2", "Chance1_Perc", "Chance2_Perc", "Kurs",
        "Einstieg", "Einstieg2(EMA 20)", "Stop", "Risk_Perc", "TP1", "TP2", "Stoch_K",
        "Vol_Ratio", "Ideales_Delta", "RS_vs_Benchmark%", "Abstand_52W_Tief%", "Divergenz",
        "Golden_Cross_Status",
        "Fundamental_Ampel", "Fundamental_Hinweis", "Risikohinweis", "Richtung",
    ]
    df = pd.DataFrame(ergebnisse, columns=SPALTEN)
    if not df.empty:
        # Sortierung exakt wie in analyse.py (Setups.csv): erst Status2
        # (VALIDE vor ACHTUNG), dann Chance1_Perc absteigend (Pendant zu
        # Upside-Potenzial% beim Long-Scanner - der Prozentsatz bis zum
        # Tech-Kursziel/TP1), dann CRV1 absteigend.
        df['_status_order'] = df['Status2'].map({'VALIDE': 0, 'ACHTUNG': 1}).fillna(2)
        df = df.sort_values(by=['_status_order', 'Chance1_Perc', 'CRV1'], ascending=[True, False, False])
        df = df.drop(columns=['_status_order'])

    dateiname_csv = f"Short_Setups({today}).csv"
    df.to_csv(dateiname_csv, index=False, sep=';', encoding='utf-8-sig')
    print(f"Gespeichert: {dateiname_csv}")

    dateiname_briefing = f"Short_Briefing({today}).txt"
    with open(dateiname_briefing, "w", encoding="utf-8") as f:
        f.write(f"SHORT-SCAN {today}\n" + "=" * 50 + "\n\n")
        f.write("STRATEGIE-ANSATZ (Short, separat vom Trendfolge-/Trendwende-/Langfrist-Scanner)\n")
        f.write("-" * 50 + "\n")
        f.write("- Grundidee: Spiegelbild des Trendfolge-Scanners - setzt auf FALLENDE statt\n")
        f.write("  steigende Kurse (Put-Optionsscheine/KO statt Call).\n")
        f.write(f"- Universum: Bottom-{BOTTOM_SEKTOREN_US}-US- und Bottom-{BOTTOM_SEKTOREN_EU}-EU-Sektoren\n")
        f.write("  (schwaechste Rotation), nicht die Top-Sektoren wie beim Long-Scanner.\n")
        f.write("- Vier gespiegelte Muster: EMA-Breakdown, Pullback-Zone short, Trendlinien-\n")
        f.write("  Bruch, Kumo-Ausbruch nach unten (Details: siehe Gemini-Anleitung Abschnitt 9).\n")
        f.write(f"- RS-Filter invertiert: Titel mit RS vs. Benchmark > +{RS_MAX}% werden verworfen\n")
        f.write("  (nur Nachzuegler shorten, keine Marktfuehrer).\n")
        f.write("- Sektor-Rotation: Der Rotation-Score dient der Auswahl der Bottom-Sektoren\n")
        f.write("  und als separater Kontext; er veraendert weder Setup-Erkennung noch\n")
        f.write("  Kandidatenbewertung und fuehrt zu keiner Buchstabennote.\n")
        f.write("- RISIKOHINWEIS: Short-Positionen haben ein theoretisch unbegrenztes Verlust-\n")
        f.write("  risiko bei Kursanstieg (anders als Long, wo maximal der Einsatz verloren geht).\n")
        f.write("- Risiko: CRV (Chance/Risiko) muss bei TP1 und TP2 jeweils > 1.0 sein.\n")
        f.write("  Ziele (TP1/TP2) kommen aus echten Abwaerts-Levels (Fib, 52-Wochen-Tief, Pivot-Tiefs,\n")
        f.write("  Ichimoku, gleitende Durchschnitte und runde Zahlen), keine synthetischen Fallbacks.\n")
        f.write("  Stop: bestaetigtes Swing-Hoch plus 0,5 ATR14. Ohne Stop oder zwei Ziele kein Setup.\n")
        f.write("- Sektor-Momentum: NICHT in dieser Datei enthalten (genau wie bei Setups.csv) -\n")
        f.write("  wird aus Performance.csv/Performance_EU.csv per Sektor-Name nachgeschlagen (dort\n")
        f.write("  stehen ALLE Sektoren, nicht nur die Top-Sektoren, die Bottom-Sektoren sind also\n")
        f.write("  ebenfalls vorhanden).\n\n")

        # Funnel-Statistik (NEU 28.07.2026): macht insbesondere "0 Kandidaten"
        # interpretierbar - an welcher Pruefstufe faellt wie viel raus?
        f.write("FUNNEL-STATISTIK (Ablehnungsgruende je Pruefstufe)\n")
        f.write("-" * 50 + "\n")
        f.write(funnel_text + "\n")
        if BEINAHE_SHORT:
            f.write("\nCRV-DIAGNOSE / BEINAHE-KANDIDATEN (Muster erfuellt, am CRV-Filter gescheitert)\n")
            f.write("-" * 70 + "\n")
            f.write("Nur Diagnose und Beobachtung, KEINE Setups. Stop-Struktur, ATR14, ")
            f.write("SwingHigh-Pivot-Daten/Kandidaten, Zielquellen und ungerundete CRVs; Filter unveraendert.\n")
            # Leerzeile zwischen den Eintraegen (NEU 31.07.2026, Nutzerwunsch
            # "Uebersichtlichkeit") - analog zur Watchlist im Hauptscanner.
            # Dedupe wie bei den echten Short-Kandidaten: ein Ticker nur einmal,
            # auch wenn er in mehreren Bottom-Sektoren vorkommt.
            beinahe_zusammengefasst = {}
            for eintrag in BEINAHE_SHORT:
                ticker = eintrag["ticker"]
                if ticker not in beinahe_zusammengefasst:
                    beinahe_zusammengefasst[ticker] = eintrag
            vor_dedup_beinahe = len(BEINAHE_SHORT)
            beinahe_short_dedup = list(beinahe_zusammengefasst.values())
            if len(beinahe_short_dedup) < vor_dedup_beinahe:
                print(f"DEBUG: {vor_dedup_beinahe - len(beinahe_short_dedup)} doppelte Beinahe-Kandidaten zusammengefasst -> {len(beinahe_short_dedup)}")
            for eintrag in sorted(beinahe_short_dedup, key=lambda x: -x["crv_sortier"]):
                f.write(eintrag["text"] + "\n\n")
        if not df.empty:
            f.write(f"=> Nach Dedupe: {len(df)} | davon VALIDE: {int((df['Status2'] == 'VALIDE').sum())} | ACHTUNG: {int((df['Status2'] == 'ACHTUNG').sum())}\n")
        f.write("\n")

        if df.empty:
            f.write("Keine Short-Kandidaten gefunden.\n")
        else:
            for _, row in df.iterrows():
                f.write(
                    f"{row['Ticker']} ({row['Name']}) | Markt: {row['Markt']} | Sektor: {row['Sektor']} | Status: {row['Status2']} ({row['Status_Grund']})\n"
                    f"Kurs: {row['Kurs']}\n"
                    f"Technisches Kursziel: {row['Tech-Kursziel']} | Analysten-Kursziel: {row['Analysten-Kursziel'] if pd.notna(row['Analysten-Kursziel']) else 'N/A'}\n"
                    f"Stop: {row['Stop']} (oberhalb) | Risiko: {row['Risk_Perc']}%\n"
                    f"TP1: {row['TP1']} (Chance: {row['Chance1_Perc']}%) | CRV1: {row['CRV1']} | "
                    f"TP2: {row['TP2']} (Chance: {row['Chance2_Perc']}%) | CRV2: {row['CRV2']}\n"
                    f"RSI: {row['RSI']} | MACD-Trend: {row['MACD_Trend']} | Vol-Ratio: {row['Vol_Ratio']} | Divergenz: {row['Divergenz']}\n"
                    f"RS vs. Benchmark: {row['RS_vs_Benchmark%']}% | Abstand 52W-Tief: {row['Abstand_52W_Tief%']}%\n"
                    f"Fundamental-Ampel: {row['Fundamental_Ampel']} ({row['Fundamental_Hinweis']})\n"
                    f"Golden-/Death-Cross (nur Info, keine Bewertung): {row['Golden_Cross_Status']}\n"
                    f"Setup-Typ: {row['Setup_Typ']} | Muster: {row['Pattern']} | Richtung: {row['Richtung']}\n"
                )
                earnings = get_earnings_warnung(row['Ticker'])
                if earnings:
                    f.write(f"{earnings}\n")
                for headline in get_news_headlines(row['Ticker']):
                    f.write(f"News {headline}\n")
                f.write(f"Risikohinweis: {row['Risikohinweis']}\n\n")

    print(f"Gespeichert: {dateiname_briefing}")
    print("Short-Scanner abgeschlossen.")


if __name__ == "__main__":
    main()
