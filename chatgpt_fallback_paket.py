#!/usr/bin/env python3
"""Erzeugt bei Gemini-Ausfall ein kostenloses, manuell in ChatGPT nutzbares Fallback-Paket.

Die Datei verwendet ausschließlich die Python-Standardbibliothek. Sie ruft keine
LLM-API auf und verändert keine Trading-/Setup-Dateien.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import os
import json
import csv
import re
import io
import math
from pathlib import Path
import zipfile

ROOT = Path(__file__).resolve().parent
MASTER = ROOT / "Sicherung_Gemini_Engine_Trading-Setups_Automatisierung.md"

DATA_PATTERNS = [
    "Briefing(*).txt", "briefing.txt",
    "Setups(*).csv",
    "Trade_Story_Setup_Rohuniversum(*).csv",
    "Trade_Story_Bitcoin(*).json",
    "Performance(*).csv", "Performance_EU(*).csv",
    "Offene Positionen+Check.csv", "Offene Positionen+Check.xlsx",
    "Offene_Positionen.csv", "Offene_Positionen(*).csv", "Offene_Positionen.xlsx",
    "Geschlossene Positionen_Tab2.csv",
    "NICHT_HANDELBAR_168*.csv", "NICHT_HANDELBAR_168*.json",
    "Trendwende_Setups(*).csv", "Trendwende_Briefing(*).txt",
    "Short_Setups(*).csv", "Short_Briefing(*).txt",
    "Einzel_Check_Aufstiege(*).txt", "Einzel_Check_A_Meldungen(*).txt",
    "hebeltrader_einzel_check.json", "einzel_check_historie.jsonl",
    "Edelmetalle_Setups(*).csv", "Edelmetalle_Briefing(*).txt",
    "Langfrist_Bewertung(*).csv", "Langfrist_Briefing(*).txt",
    "Makro_Briefing(*).txt",
    "Struktur_Trend_Briefing(*).txt",
    "Bitcoin_Trading_DE_Briefing.txt",
    "Gold_Trading_DE_Briefing.txt",
    "Silber_Trading_DE_Briefing.txt",
    "Benchmark_Live.txt",
    "Trade_Story_Universum(*).json",
    "einzel_check_beobachtung.json",
]

FIVE_PHASE_REPORT_CONTRACT = r"""KANONISCHER FÜNF-WIRTSCHAFTSPHASEN-REPORTVERTRAG (verbindlich):
Gib in Abschnitt 1 genau einen eigenständigen Block mit der Überschrift "MAKROPHASE" und exakt diesen Feldern in dieser Reihenfolge aus:
MAKROPHASE
Status: <EINDEUTIG|ÜBERGANG|GEMISCHT|NICHT EINDEUTIG>
Phase: <Aufschwung|Hochkonjunktur|Abschwung|Tiefpunkt|Erholung oder leer>
Sonderzustand: <STAGFLATION|KEINER>
Übergang nach: <eine der fünf Kernphasen oder leer>
Kurzbegründung: <quellengebundene Einordnung>
Stützende Evidenz: <konkrete Beobachtungen mit Messwert, Einheit, Zeitraum und Quelle soweit verfügbar>
Gegenbelege: <konkrete widersprechende Beobachtungen oder ausdrückliche Feststellung, dass keine belastbaren Gegenbelege vorliegen>
Datenlücken und Revisionen: <konkrete fehlende, vorläufige oder revidierte Daten und ihre Auswirkung oder ausdrückliche Feststellung, dass keine bekannt sind>
Makro-Gate: <FREIGEGEBEN|GESPERRT – exakt aus dem autoritativen Python-Makro-Datenpaket übernehmen>

ZULÄSSIGE KERNPHASEN (ausschließlich exakt diese fünf): Aufschwung; Hochkonjunktur; Abschwung; Tiefpunkt; Erholung.
STAGFLATION ist ein separat auszuweisender, überlappender Sonderzustand und niemals eine sechste Phase oder ein Wert des Feldes "Phase". Er kann parallel zu einer Kernphase ausgewiesen werden.
ZULÄSSIGE STATUS (ausschließlich exakt diese vier): EINDEUTIG; ÜBERGANG; GEMISCHT; NICHT EINDEUTIG. "SCHWEBE" ist nur eine organisatorische Oberkategorie für ÜBERGANG und GEMISCHT, niemals ein Feldwert für Status.
FELDKONSISTENZ:
- EINDEUTIG: Phase enthält genau eine zulässige Kernphase; Übergang nach bleibt leer.
- ÜBERGANG: Phase enthält die weiterhin durch Evidenz gestützte Ausgangs-Kernphase; Übergang nach enthält genau eine davon verschiedene, noch nicht bestätigte Kernphase.
- GEMISCHT: Phase und Übergang nach bleiben beide leer; konkurrierende Evidenz wird in Kurzbegründung, Stützende Evidenz und Gegenbelege erläutert.
- NICHT EINDEUTIG: Phase und Übergang nach bleiben beide leer; die unzureichende oder widersprüchliche Datenlage wird konkret erläutert.
- Sonderzustand ist unabhängig vom Phasenstatus entweder STAGFLATION oder KEINER; er ersetzt niemals die Kernphase.

Keine drei Szenarien in einem festen Base-/Bull-/Bear-Schema erzwingen; keine schematische Base-/Bull-/Bear-Matrix und keine Pflicht zu drei Szenarien ausgeben. Abschnitt 3 darf ein wahrscheinlichstes Szenario und eine oder mehrere klar begründete Alternativen beschreiben; keine festen Szenariolabels, Scores, Punkteschwellen, Gewichte, numerischen oder erfundenen Wahrscheinlichkeiten und keine künstlichen Mindestzahlen von Indikatoren einführen. Fehlende Werte bleiben unbekannt und werden nicht imputiert. Makrophase, SPY-relative Sektorstärke und deskriptive Marktbreite sind drei unabhängige Analyseachsen; Divergenzen dürfen erläutert werden, aber weder eine Phase bestimmen noch ein operatives Gate oder eine Handelsfreigabe auslösen. Das Feld Makro-Gate ist keine Modellentscheidung: Status ausschließlich unverändert aus dem bestehenden Python-Makro-Gate übernehmen; niemals selbst berechnen, umdeuten, herab- oder heraufstufen.
Quantitative 10Y-TIPS-Realrenditen dürfen nur mit eindeutiger Serienkennung (FRED: DFII10) und dem zugehörigen Datenstand als Evidenz verwendet werden. Fehlt diese Bindung, Wert nicht als Stütze/Gegenbeleg verwenden und die Datenlücke benennen."""

FIVE_PHASE_MASTER_CONTRACT = FIVE_PHASE_REPORT_CONTRACT

MARKET_AXIS_CONTRACT = r"""UNABHÄNGIGE ANALYSEACHSEN: SPY-RELATIVE SEKTORSTÄRKE UND MARKTBREITE

SPY-RELATIVE SEKTORSTÄRKE (bindender Datenvertrag):
- SPY ist der verbindliche RS-Benchmark.
- Berechnungsbasis sind bereinigte Schlusskurse (AdjClose) von Sektor-ETF und SPY.
- Je ETF nur identische, gültige Handelstage gemeinsam verwenden; RS_t = AdjClose_Sektor,t / AdjClose_SPY,t.
- 1M-RS = (RS_t / RS_(t-21) - 1) × 100; 3M-RS = (RS_t / RS_(t-63) - 1) × 100.
- Vergleichspunkte sind exakt 21 bzw. 63 vorherige gültige gemeinsame Sitzungen.
- Keine Forward-Fills, Interpolation, Ersatzkurse oder künstliche Max-Age-Grenze. Fehlender aktueller Stichtag/Vergleichspunkt bleibt unbekannt.
- Absolute ETF-Performance ist keine SPY-relative Stärke.

DESKRIPTIVE MARKTBREITE (bindender Datenvertrag):
- Festes Universum: XLB, XLC, XLE, XLF, XLI, XLK, XLP, XLRE, XLU, XLV, XLY.
- Jeder ETF erhält seinen eigenen SMA50 aus seinen eigenen 50 gültigen Sitzungen.
- Aktuelle Breite = ETFs über eigenem SMA50 / ETFs mit gültigem aktuellem Datenstand.
- Coverage stets zusätzlich als gültige ETFs / 11 ausweisen.
- 5-/10-Sitzungs-Veränderungen verwenden XNYS-Referenztermine und ausschließlich die identische ETF-Kohorte mit gültigem Schlusskurs und SMA50-Zustand an beiden Endpunkten; Kohortengröße n/11 ausweisen.
- Keine Mindestgröße, keine Imputation, kein Forward-Fill. Leere Kohorte bzw. fehlende Werte bleiben unbekannt.
- Marktbreite ist rein deskriptiv: keine Schwelle, kein Gate, keine Handelsfreigabe und keine Phasenbedingung. XLV-/XLE-RS bleibt ebenfalls ein Marktindikator und kein Phasengate.

Die drei Achsen dürfen sich widersprechen. Solche Divergenzen sind transparent zu beschreiben; sie dürfen nicht zu einem künstlichen Gesamtscore oder einer operativen Sperre zusammengezogen werden."""

FALLBACK_INSTRUCTION = """CHATGPT-FALLBACK-ANWEISUNG

Zweck:
Erzeuge aus den im Paket enthaltenen aktuellen Eingabedateien die vollständige
Auswertung entsprechend der beigefügten Master-Anweisung. Dieses Paket wird
nur verwendet, wenn Gemini technisch nicht verfügbar war.

VERBINDLICHE ARBEITSREIHENFOLGE:
1. Lies zuerst CHATGPT_FALLBACK_BERICHTSSTRUKTUR.txt. Diese Datei legt die
   konkrete Schreibweise und Reihenfolge des Fallback-Berichts fest.
2. Lies danach die vollständige Sicherung_Gemini_Engine_Trading-Setups_Automatisierung.md.
   Sie bleibt für Datenbasis, fachliche Methodik, Quellenregeln, Handelsregeln
   und Risikogrenzen maßgeblich. Für die Gliederung des veröffentlichten
   Trading-Radar-Berichts gilt jedoch ausdrücklich die nachfolgende fünfteilige
   öffentliche Struktur; ältere Abschnittsnummern und Kapitel der Masterdatei
   sind interne Inhaltsreferenzen und dürfen die fünf Hauptabschnitte nicht
   ersetzen oder zusätzliche Hauptabschnitte erzeugen.
3. Verwende ausschließlich die tatsächlich beigefügten aktuellen Daten.

VERBINDLICHER FÜNF-PHASEN-VERTRAG:
__FIVE_PHASE_REPORT_CONTRACT__

VERBINDLICHE MARKTACHSEN:
__MARKET_AXIS_CONTRACT__

VERBINDLICH:
1. Die Master-Anweisung ist vollständig einzuhalten.
2. Den Positionsabgleich im FALLBACK_MANIFEST.txt verbindlich beachten.
   Bei Abweichungen keinen Bestand stillschweigend als aktuell bezeichnen.
3. Keine Zahlen, Kurse, Termine, Quellenwerte oder Statusangaben erfinden.
4. Das bestehende autoritative Makro-Szenario-Gate und die Makro-Datenqualität
   exakt aus dem aktuellen Makro-Datenpaket übernehmen. Im Reportfeld
   "Makro-Gate" unverändert FREIGEGEBEN oder GESPERRT ausweisen; nicht selbst
   berechnen, umdeuten oder durch TIER-2-/TIER-3-Lücken verändern.
5. Lithium TE: Falls vorhanden, Wert, Datum und Einheit ausschließlich aus dem
   aktuellen Datenpaket übernehmen. Es gibt keinen festen Sollwert in dieser
   Anweisung. Lithium TE niemals mit dem LIT-Proxy gleichsetzen.
6. ADP berücksichtigen, sofern im aktuellen Datenpaket vorhanden.
7. Für Tradingideen sowohl Chancen-Konvergenz als auch Risiko-/Gegensignal-
   Konvergenz prüfen. Ziel ist die frühe Identifikation potenziell profitabler
   Tradingideen. Mehrere unabhängige Datenebenen müssen die These stützen;
   Gegensignale sind ausdrücklich zu nennen.
8. Eine Discovery ist kein valides Setup, kein Kauf und kein Entry. Die
   bestehenden technischen Setup-Regeln bleiben maßgeblich.
9. Keine eigenen Scores, künstlichen Wahrscheinlichkeiten oder Crash-
   Prognosen erzeugen.
10. Vor der finalen Ausgabe intern die zehn Pre-Output-Checks der
    Master-Anweisung durchführen.
11. Gib anschließend nur die vollständige Auswertung gemäß Master-Anweisung aus.
""".replace("__FIVE_PHASE_REPORT_CONTRACT__", FIVE_PHASE_MASTER_CONTRACT).replace(
    "__MARKET_AXIS_CONTRACT__", MARKET_AXIS_CONTRACT
)


REPORT_WRITING_SPEC = r"""CHATGPT-FALLBACK-BERICHTSSTRUKTUR
KONKRETE SCHREIB- UND GLIEDERUNGSANWEISUNG

ZWECK UND RANGFOLGE
Diese Datei ist die konkrete Arbeitsanweisung für die Erstellung des vollständigen
Trading-Radar-Berichts im technischen Gemini-Fallback.

Verbindliche Rangfolge:
1. Sicherung_Gemini_Engine_Trading-Setups_Automatisierung.md
   = übergeordnete und inhaltlich bindende Master-Spezifikation.
2. Diese Datei
   = konkrete Schreib-, Reihenfolge- und Strukturhilfe für den Fallback-Bericht.
3. CHATGPT_FALLBACK_ANWEISUNG.txt
   = Ausführungsauftrag für den Fallback.

Die Master-Spezifikation bleibt für Datenbasis, Quellen, fachliche Methodik,
Kennzahlen, Filterbedingungen, Handelsregeln und Risikogrenzen maßgeblich.
Für die Gliederung des veröffentlichten Trading-Radar-Berichts ist dagegen
die nachfolgende fünfteilige Struktur verbindlich und hat Vorrang vor älteren
Kapitel- und Abschnittsnummern der Masterdatei. Deren Inhalte bleiben erhalten
und werden den fünf Hauptabschnitten zugeordnet; sie erzeugen keine zusätzlichen
Hauptabschnitte. Diese Strukturhilfe ändert keine fachliche Bedeutung oder
operative Handelsregel der Master-Spezifikation.

DATENBASIS
Verwende ausschließlich die im ZIP enthaltenen Original-Eingabedateien sowie
GEMINI_INPUT_MANIFEST.json und FALLBACK_MANIFEST.txt.
Keine externen Daten, keine Web-Recherche und keine Werte aus früheren Berichten
als Ersatz für fehlende aktuelle Werte verwenden.
Originaldateien nicht umschreiben, bereinigen, zusammenführen oder neu erzeugen.
Werte, Namen, Ticker, Einheiten, Datenstände und Statusangaben aus der jeweiligen
Quelle übernehmen. Fehlende Werte als fehlend kennzeichnen oder gemäß
Master-Spezifikation weglassen. Niemals schätzen oder erfinden.

AUSGABEFORMAT
Erstelle genau einen vollständigen Bericht als Klartext (.txt).
Keine Markdown-Syntax: keine Markdown-Überschriften mit #, keine Sternchen für
Fett/Kursiv, keine Markdown-Tabellen und keine Markdown-Aufzählungen mit "-"
oder "*". Verwende gut lesbare GROSSGESCHRIEBENE Abschnittsüberschriften,
Leerzeilen und einfache Label: Wert-Zeilen. Einfache Aufzählungszeichen wie
"•" sind nur dort zu verwenden, wo die Master-Spezifikation Listen verlangt.
Keine zusätzlichen Vorbemerkungen, keine separate Zusammenfassung außerhalb
der vorgeschriebenen Berichtsstruktur.

VERBINDLICHE REIHENFOLGE DES BERICHTS

DOKUMENTENKOPF
Neuber Macro & Markets
Datum der Auswertung: TT.MM.JJJJ
Tägliche Markt- und Setup-Auswertung

Vor dem Titel steht nichts.
Eine Zeile "Handelstag (Datenstand dieser Auswertung): ..." und eine Zeile
"Erstellt am: ..." nur übernehmen, wenn sie in den Eingabedateien ausdrücklich
vorhanden sind. Nicht aus Dateizeitstempeln oder Kursdaten ableiten.

VERBINDLICHE FÜNFTEILIGE BERICHTSSTRUKTUR

Gib exakt diese fünf nummerierten Hauptabschnitte in dieser Reihenfolge aus.
Keine weiteren nummerierten Hauptabschnitte. Der Dokumentenkopf darf vor Abschnitt 1 stehen.

1. GESAMTMARKT UND MARKTREGIME
Indizes, Marktbreite, Volatilität, nominale/reale Renditen, Dollar, Liquidität,
Konjunktur-/Makrophase und relevante Ereignisse zu einem quellengebundenen
Marktbild verbinden. Die Makrophase folgt dem vollständig eingefügten Fünf-Phasen-
Reportvertrag. Ereignisse heute/morgen in einem klar abgegrenzten Subblock ausgeben;
diesen Subblock mit exakt [[TRADING_RADAR_EVENTS_BEGIN]] und
[[TRADING_RADAR_EVENTS_END]] begrenzen. Der Event-Normalizer darf nur diesen
Subblock verarbeiten, nicht den gesamten Abschnitt 1. Keine Ereigniswerte erfinden.

2. RELATIVE STÄRKE UND KAPITALROTATION
Eine vergleichbare RS-Matrix für Märkte, Regionen, Sektoren und Assetklassen
mit identischem Stichtag und den verfügbaren Zeitfenstern ausgeben. Zunehmende
Stärke, Divergenzen, Gewinner/Verlierer und mögliche Trendwechsel mit konkreten
Messwerten und Gegenargumenten erläutern. Keine Scores und keine künstlichen
Rangfolgen ohne Datenbasis.

3. THESEN, SZENARIEN UND VORSCHAU
Wahrscheinlichstes Szenario und belastbare Alternativen beschreiben; kein fixes
Base/Bull/Bear-Schema und keine erfundenen Wahrscheinlichkeiten. Profiteure und
Verlierer, Zeithorizont, Belege/Gegenbelege sowie konkrete Bestätigungs- und
Invalidierungsauslöser nennen. Bestehende Thesen-IDs/Versionen gemäß Register
fortführen. Der strukturierte TRADING_RADAR_THESEN_JSON-Block muss vollständig
und valide enthalten sein.

4. TECHNISCHE KANDIDATEN UND TRADING
Scanner-Ergebnisse und Chancen außerhalb des Portfolios unabhängig prüfen.
Chancen außerhalb des Portfolios müssen sichtbar bleiben; das Portfolio darf
Suchraum und Kandidatenliste nicht begrenzen. Alle vier Statusgruppen ausdrücklich und getrennt ausgeben: JETZT TECHNISCH
PRÜFEN, AUF TRIGGER WARTEN, EREIGNIS ABWARTEN und NICHT HANDELBAR. Watchlist
klar von bestätigten Setups trennen. Jeder Kandidat benötigt Identität, Quelle,
Status/Begründung, Trigger und Gegenargument. Einstieg, Stop, TP1, TP2 und CRV
nur übernehmen, wenn sie aus den Originalquellen belegt oder nach unveränderter
bestehender Regel berechnet sind. Fehlende Werte niemals erfinden. Die 168 NICHT-HANDELBAR-Datensätze des
Hebeltrader-Bereichs sind Nicht-A-Kandidaten und keine fehlenden A-Kandidaten.
Wenn sie im aktuellen Tagesbericht unter NICHT HANDELBAR einzeln mit Asset/Ticker,
Setup-ID, Quelle, Quellzeile und Statusgruppe ausgewiesen sind, müssen genau diese
168 Datensätze unverändert als aktuelle Berichtsevidenz in die technische Anlage
übernommen werden. Sie dürfen nicht allein wegen ihrer Statusgruppe das
Vollständigkeits-Gate sperren und dürfen niemals zu handelbaren Kandidaten
hochgestuft werden. Nicht aus älteren Berichten rekonstruieren. Nur wenn der
aktuelle Bericht diese 168 eindeutig identifizierbaren Datensätze nicht vollständig
enthält, die konkrete Vollständigkeitslücke benennen.

INHALTLICHE PFLICHTEN AUS DER UNVERÄNDERTEN MASTER-SPEZIFIKATION
Die folgenden bisherigen Master-Bausteine bleiben inhaltlich erhalten, sind
aber keine zusätzlichen Hauptkapitel. Die Zeichenfolgen dienen nur als
Inhalts-/Prüfreferenz und dürfen im Bericht nicht als zusätzliche nummerierte
Hauptüberschriften ausgegeben werden. Ihre Inhalte werden an passender Stelle
in die fünf öffentlichen Hauptabschnitte integriert:
- DOKUMENTENKOPF
- BLICK AUF WICHTIGE INDIZES
- LIVE-PERFORMANCE VS. MSCI WORLD
- KURZ-ZUSAMMENFASSUNG
- RISIKO-WATCH
- WOCHENAUSBLICK
- 1. MARKTUMFELD & GLOBALE RISIKOLAGE
- 2. MAKROPHASE UND PHASENENTWICKLUNG
- 3. TRENDFOLGE-SETUPS
- 4. TRENDWENDE-SETUPS
- 5. HEBELTRADER-SETUPS
- 6. SHORT-SETUPS
- 7. EDELMETALLE-SETUPS
- OFFENE POSITIONEN
- GESCHLOSSENE POSITIONEN
- METHODIK & LESEHILFE
Die bisherigen Inhalte werden nicht gestrichen oder in ihrer fachlichen
Bedeutung geändert. Sie werden nur den fünf neuen Hauptabschnitten zugeordnet;
keine alten Masterdateien werden hierfür verändert.

5. PORTFOLIO-AUSWIRKUNG
Erst nach der unabhängigen Markt-/Thesen-/Kandidatenanalyse alle offenen
Positionen aus der autoritativen Quelle vollständig aufführen. Geschlossene
Positionen nur aus den letzten zehn tatsächlichen Handelstagen bis zum
Reportstichtag aufführen; Börsenkalender/Datenbasis je Instrument verwenden,
keine zehn Kalendertage. Benchmark- und Performancevergleich hier als
nachgelagerte Portfolioauswirkung integrieren. Das Portfolio darf Marktuniversum,
Thesen oder Kandidaten nicht begrenzen. Keine Positionswerte aus der sekundären
Backend-Datei über die führende Drive-Checkquelle überschreiben.

TECHNISCHE ANLAGE
Die vollständige maschinenprüfbare Anlage wird durch den Python-Lauf erzeugt.
Sie umfasst die vollständigen offenen und geschlossenen Positionen, Kandidaten-
und Rohuniversumsquellen, vorhandene OHLCV-/Datenqualitäts-/Provenienzbelege,
Original-Trade-Story-JSON/CSV sowie Run-/Commit-/Hash-/Count-Manifest. Die
Originalquellen bleiben bytegetreu. Eine fehlende Originalquelle bleibt eine
explizite Lücke und sperrt den Vollständigkeitsnachweis. Im Bericht keine
Anlagen-Hashes, Datensatzanzahlen oder Vollständigkeit erfinden.

FÜNF-PHASEN-REPORTVERTRAG
__FIVE_PHASE_REPORT_CONTRACT__

__MARKET_AXIS_CONTRACT__

NAMENSREGEL (VERBINDLICH, GLOBAL): Bei jeder Erwähnung eines konkreten
Unternehmens, ETF, Rohstoffinstruments, Indexinstruments oder Kryptoassets
immer vollständiger Name (Ticker) verwenden. Bei nicht auflösbarem Namen:
"Name nicht aufgelöst (TICKER)" und Datenlücke benennen.

QUALITÄTSREGEL: Fakten, Interpretation und Hypothesen sichtbar trennen.
Fehlende Werte bleiben fehlend. Keine Schätzungen, Imputation, Forward-Fills,
Interpolation oder Look-ahead. Keine Handelsregeln oder Portfolioverwaltung
ändern. Keine automatische Kauf-/Verkaufsfreigabe.

ABSCHLUSSPRÜFUNG VOR AUSGABE
Vor dem Ausgeben den vollständigen Bericht gegen die Master-Spezifikation prüfen:
1. Genau fünf Hauptabschnitte in der verbindlichen Reihenfolge?
2. Ereignis-Subblock in Abschnitt 1 mit beiden Markern abgegrenzt?
3. Alle Zahlen, Kurse, Datenstände, Einheiten, Namen und Ticker quellengetreu?
4. Keine Werte aus unterschiedlichen Datenständen vermischt?
5. Keine fehlenden Werte ergänzt oder erfunden?
6. Setup-Status und Discovery strikt getrennt?
7. Watchlist-Grenzen, Reihenfolgen und Ausnahmen eingehalten?
8. Alle offenen Positionen vollständig und geschlossene nur aus den letzten zehn tatsächlichen Handelstagen?
9. Chancen außerhalb des Portfolios sichtbar und Kandidatenstatus korrekt getrennt?
10. Fehlende Originalquellen und Datenlücken ausdrücklich benannt?

AUSGABE
Gib ausschließlich den vollständigen Bericht als Klartext aus.
Keine Testprotokolle, keine technischen Paketdetails und keine zusätzliche
Erklärung außerhalb des Berichts.
""".replace("__FIVE_PHASE_REPORT_CONTRACT__", FIVE_PHASE_MASTER_CONTRACT).replace(
    "__MARKET_AXIS_CONTRACT__", MARKET_AXIS_CONTRACT
)

def _matches(path: Path, pattern: str) -> bool:
    # pathlib.PurePath.match unterstützt * auch in Dateinamen und bleibt
    # unabhängig von Shell-/Glob-Eigenheiten.
    return path.name == pattern or path.match(pattern)

def collect_files():
    """Liest den exakten Eingabebestand des Gemini-Laufs aus dem Manifest."""
    manifest_path = ROOT / ".gemini_input_manifest.json"
    if not manifest_path.is_file():
        raise SystemExit(
            "FEHLER: .gemini_input_manifest.json fehlt. "
            "Fallback wird nicht aus einer separaten Dateimusterliste rekonstruiert."
        )
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise SystemExit(f"FEHLER: Gemini-Input-Manifest nicht lesbar: {exc}")

    paths = []
    master_path = ROOT / manifest.get("master_instruction", MASTER.name)
    if master_path.is_file():
        paths.append(master_path)
    else:
        raise SystemExit("FEHLER: Im Gemini-Manifest referenzierte Master-Anweisung fehlt.")

    for entry in manifest.get("files", []):
        raw = entry.get("path") or entry.get("filename")
        p = Path(raw)
        if not p.is_absolute():
            p = ROOT / p
        if not p.is_file():
            raise SystemExit(
                f"FEHLER: Im Gemini-Manifest referenzierte Eingabedatei fehlt: {p}"
            )
        paths.append(p)

    return sorted(set(paths), key=lambda p: p.name.lower())

def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _manifest_entry(manifest: dict, logical_name: str):
    """Findet einen Manifest-Eintrag über logischen Namen oder Dateinamen."""
    wanted = logical_name.casefold()
    for entry in manifest.get("files", []):
        logical = str(entry.get("logical_name") or "").strip().casefold()
        filename = Path(str(entry.get("filename") or entry.get("path") or "")).name.casefold()
        if logical == wanted or filename == wanted:
            return entry
    return None


def _entry_path(entry: dict) -> Path:
    raw = entry.get("path") or entry.get("filename")
    if not raw:
        raise ValueError("Manifest-Eintrag enthält weder path noch filename")
    path = Path(str(raw))
    return path if path.is_absolute() else ROOT / path


def _parse_position_number(value: object) -> float | None:
    """Spiegelt parse_number() aus offene_positionen_check.py fuer Zahlenwerte."""
    if value is None:
        return None
    # parse_number() behandelt Python-Zahlen und numpy.number getrennt vom
    # Textpfad und verwirft dort alle nicht-endlichen Werte. Die numpy-
    # Erkennung erfolgt ohne numpy-Import, damit das Fallback stdlib-only bleibt.
    is_numpy_number = any(
        base.__module__.split(".", 1)[0] == "numpy" and base.__name__ == "number"
        for base in type(value).__mro__
    )
    if isinstance(value, (int, float)) or is_numpy_number:
        try:
            number = float(value)
            return number if math.isfinite(number) else None
        except Exception:
            return None
    text = str(value).strip()
    if not text or text.lower() in {"nan", "none", "nat"}:
        return None
    text = text.replace("%", "").replace("€", "").replace("$", "").strip()
    if "," in text and "." in text:
        if text.rfind(",") > text.rfind("."):
            text = text.replace(".", "").replace(",", ".")
        else:
            text = text.replace(",", "")
    else:
        text = text.replace(",", ".")
    try:
        return float(text)
    except Exception:
        return None


def _position_key(row: dict, columns: dict[str, str], line_number: int) -> tuple:
    """Port des bestehenden _position_key() aus offene_positionen_check.py."""
    name = re.sub(r"\s+", " ", str(row.get(columns["name"], "")).strip()).casefold()
    ticker = str(row.get(columns["ticker"], "")).strip().upper()
    entry_raw = str(row.get(columns["entry"], "")).strip()
    date = str(row.get(columns["date"], "")).strip()
    if not name or not ticker or not entry_raw or not date:
        raise ValueError(
            f"Zeile {line_number}: Positionsschlüssel nicht bildbar; "
            "Name, Ticker, Einstieg und Einstiegsdatum müssen vorhanden sein."
        )
    entry = _parse_position_number(entry_raw)
    if entry is None:
        raise ValueError(
            f"Zeile {line_number}: Einstieg ist nicht numerisch: {entry_raw!r}"
        )
    return (name, ticker, round(float(entry), 10), date)


def _read_open_positions(path: Path, label: str) -> set[tuple]:
    """Liest offene Positionen nach denselben Identitätsregeln wie die Positionsverwaltung."""
    try:
        raw = path.read_text(encoding="utf-8-sig")
        if not raw.strip():
            raise ValueError("CSV ist vollständig leer")
        try:
            dialect = csv.Sniffer().sniff(raw[:8192], delimiters=";,|\t")
            reader = csv.DictReader(io.StringIO(raw), dialect=dialect)
        except csv.Error:
            header = raw.splitlines()[0]
            delimiter = max((";", ",", "|", "\t"), key=header.count)
            reader = csv.DictReader(io.StringIO(raw), delimiter=delimiter)
        if not reader.fieldnames:
            raise ValueError("CSV enthält keine Kopfzeile")

        def norm(value):
            return "".join(ch for ch in str(value or "").strip().casefold() if ch.isalnum())

        fields = {norm(name): name for name in reader.fieldnames if name}
        columns = {
            "ticker": next((fields[key] for key in ("ticker", "yahooticker", "symbol") if key in fields), None),
            "name": fields.get("name"),
            "entry": fields.get("einstieg"),
            "date": fields.get("einstiegsdatum"),
            "status": fields.get("status"),
        }
        missing = [key for key, value in columns.items() if value is None]
        if missing:
            labels = {"ticker": "Ticker", "name": "Name", "entry": "Einstieg",
                      "date": "Einstiegsdatum", "status": "Status"}
            raise ValueError("Positionsspalten fehlen: " + ", ".join(labels[key] for key in missing))

        closed_statuses = {
            "geschlossen", "closed", "verkauft", "sold", "ausgestoppt",
            "gestoppt", "stopped", "beendet", "exit", "exited",
        }
        positions: set[tuple] = set()
        for line_number, row in enumerate(reader, start=2):
            if not any(str(value or "").strip() for value in row.values()):
                continue
            ticker = str(row.get(columns["ticker"]) or "").strip().upper()
            # Die feste Anleitungsvorlage ist keine Position und wird wie im
            # normalen Positionscheck ausdrücklich übersprungen.
            if ticker == "ANLEITUNG":
                continue
            status = str(row.get(columns["status"]) or "").strip().casefold()
            if status == "offen":
                key = _position_key(row, columns, line_number)
                if key in positions:
                    raise ValueError(
                        f"Zeile {line_number}: doppelter identischer Positionsschlüssel "
                        f"für {ticker}; normale Positionsverwaltung würde ebenfalls abbrechen."
                    )
                positions.add(key)
            elif status in closed_statuses:
                continue
            else:
                raise ValueError(
                    f"Zeile {line_number}: leerer oder unbekannter Status "
                    f"'{row.get(columns['status']) or ''}' für {ticker or 'ohne Ticker'}"
                )
        return positions
    except Exception as exc:
        raise SystemExit(f"FEHLER: {label} nicht sicher prüfbar ({path.name}): {exc}")


def _format_position_keys(positions: set[tuple]) -> str:
    if not positions:
        return "keine"
    return "; ".join(
        f"{ticker} | {name} | Einstieg={entry:.10g} | Einstiegsdatum={date}"
        for name, ticker, entry, date in sorted(positions, key=lambda item: (item[1], item[3], item[0], item[2]))
    )


def _positions_reconciliation(manifest: dict) -> tuple[str, list[Path]]:
    """Vergleicht Drive-Checkquelle und optionale Backend-CSV über vollständige Positionsschlüssel."""
    check_entry = _manifest_entry(manifest, "Offene Positionen+Check.csv")
    backend_entry = _manifest_entry(manifest, "Offene_Positionen.csv")
    if not check_entry:
        raise SystemExit(
            "FEHLER: Die verpflichtende Drive-Checkquelle "
            "'Offene Positionen+Check.csv' fehlt im Gemini-Input-Manifest. "
            "Fallback-Paket wird nicht erstellt."
        )

    try:
        check_path = _entry_path(check_entry)
        if not check_path.is_file():
            raise FileNotFoundError(check_path)
        check_positions = _read_open_positions(check_path, "Drive-Checkbestand")
    except Exception as exc:
        raise SystemExit(f"FEHLER: Drive-Checkquelle nicht verfügbar: {exc}")

    created_at = manifest.get("created_at") or "nicht im Manifest dokumentiert"
    drive_name = (
        check_entry.get("drive_name")
        or check_entry.get("filename")
        or check_path.name
    )
    drive_id = check_entry.get("drive_file_id") or "im Gemini-Input-Manifest nicht gespeichert"
    drive_modified = check_entry.get("drive_modified_time") or "im Gemini-Input-Manifest nicht gespeichert"
    drive_retrieved = check_entry.get("drive_retrieved_at")
    local_mtime = dt.datetime.fromtimestamp(
        check_path.stat().st_mtime, dt.timezone.utc
    ).isoformat()

    lines = [
        "POSITIONSABGLEICH – Fallback-Sicherheitsprüfung",
        "",
        "IDENTITÄTSREGEL: Name normalisiert + Ticker + numerischer Einstieg + Einstiegsdatum.",
        "STATUSREGEL: Ausschließlich Status 'Offen' zählt; ANLEITUNG-Zeile wird ignoriert.",
        "",
        f"Drive-Quelle laut Gemini-Input-Manifest: {drive_name}",
        f"Logischer Quellenname: {check_entry.get('logical_name') or 'nicht separat gespeichert'}",
        f"Drive-Datei-ID: {drive_id}",
        f"Drive-modifiedTime: {drive_modified}",
        (
            f"Drive-Abrufzeitpunkt (explizite Metadaten): {drive_retrieved}"
            if drive_retrieved
            else "Drive-Abrufzeitpunkt: im Quellmanifest nicht separat erfasst"
        ),
        f"Gemini-Input-Snapshot erstellt (UTC): {created_at}",
        f"Lokaler Datei-Zeitstempel (UTC, kein belegter Drive-Abrufzeitpunkt): {local_mtime}",
        f"Datei im Runner: {check_path.name}",
        f"SHA-256 Drive-Checkquelle: {sha256(check_path)}",
        f"Offene Positionen Drive-Checkquelle: {len(check_positions)}",
        f"Positionsschlüssel Drive-Checkquelle: {_format_position_keys(check_positions)}",
        "",
    ]

    position_files = [check_path]
    if not backend_entry:
        lines.extend([
            "ERGEBNIS: NICHT VERGLEICHBAR – Backend-CSV fehlt im Gemini-Input-Manifest.",
            "Die Drive-Checkquelle wird unverändert als Check-Snapshot beigefügt.",
            "Es wird keine Aussage getroffen, dass ein zweiter Bestand identisch oder abweichend ist.",
        ])
    else:
        try:
            backend_path = _entry_path(backend_entry)
            if not backend_path.is_file():
                raise FileNotFoundError(backend_path)
            backend_positions = _read_open_positions(backend_path, "Backend-Bestand")
        except Exception as exc:
            raise SystemExit(
                "FEHLER: Backend-CSV ist im Manifest enthalten, aber nicht sicher prüfbar: "
                f"{exc}"
            )
        position_files.append(backend_path)
        only_check = check_positions - backend_positions
        only_backend = backend_positions - check_positions
        lines.extend([
            f"Backend-Datei: {backend_path.name}",
            f"SHA-256 Backend-CSV: {sha256(backend_path)}",
            f"Offene Positionen Backend-CSV: {len(backend_positions)}",
            f"Positionsschlüssel Backend-CSV: {_format_position_keys(backend_positions)}",
            "",
        ])
        if only_check or only_backend:
            lines.extend([
                "ERGEBNIS: ABWEICHUNG – KEIN BESTAND WIRD AUTOMATISCH ALS AKTUELL AUSGEWÄHLT.",
                f"Nur/zusätzlich in Drive-Checkquelle: {_format_position_keys(only_check)}",
                f"Nur/zusätzlich in Backend-CSV: {_format_position_keys(only_backend)}",
                "Die Drive-Checkquelle wird als Check-Snapshot vollständig beigefügt; "
                "die Backend-CSV bleibt eine getrennte Vergleichsquelle.",
            ])
        else:
            lines.extend([
                "ERGEBNIS: POSITIONSBESTÄNDE IDENTISCH (anhand des vollständigen Positionsschlüssels).",
                "Die Identität bezieht sich auf Name, Ticker, Einstieg und Einstiegsdatum; "
                "andere Positionsfelder und die Aktualität werden dadurch nicht bestätigt.",
            ])
    return "\n".join(lines) + "\n", position_files

def build(output: Path) -> Path:
    files = collect_files()
    source_manifest = json.loads((ROOT / ".gemini_input_manifest.json").read_text(encoding="utf-8"))
    positions_report, position_files = _positions_reconciliation(source_manifest)
    files = sorted(set(files + position_files), key=lambda p: p.name.lower())
    master_path = ROOT / source_manifest.get("master_instruction", MASTER.name)
    if not master_path.is_file():
        raise SystemExit("FEHLER: Im Gemini-Manifest referenzierte Master-Anweisung nicht gefunden.")
    if not files:
        raise SystemExit("FEHLER: Keine Eingabedateien gefunden.")

    date = dt.date.today().isoformat()
    manifest = [
        "CHATGPT-FALLBACK-MANIFEST",
        f"DATUM={date}",
        f"DATEIEN={len(files)}",
        "QUELLE=GEMINI-INPUT-MANIFEST",
        "",
    ]
    for p in files:
        manifest.append(f"{p.name}\t{p.stat().st_size}\t{sha256(p)}")

    # Der Positionsabgleich steht im bereits vorhandenen Manifest; es wird
    # keine zusätzliche Positionsdatei erzeugt. Die Original-CSV-Dateien
    # werden separat und bytegetreu aus den Manifest-Eingaben übernommen.
    manifest.extend(["", positions_report.rstrip()])

    # Vor dem Verpacken sicherstellen, dass keine Eingabedatei seit dem
    # Gemini-Upload stillschweigend verändert wurde.
    expected = {}
    for entry in source_manifest.get("files", []):
        raw = entry.get("path") or entry.get("filename")
        if raw:
            expected[Path(str(raw)) if Path(str(raw)).is_absolute()
                    else (ROOT / str(raw)).resolve()] = entry.get("sha256")
    master_path = ROOT / source_manifest.get("master_instruction", MASTER.name)
    master_expected = source_manifest.get("master_sha256")
    if master_expected and sha256(master_path) != master_expected:
        raise SystemExit("FEHLER: Gemini-Master-Anweisung seit Manifest-Erstellung veraendert.")
    for p in files:
        if p.resolve() == master_path.resolve():
            continue
        expected_hash = expected.get(p.resolve())
        if not expected_hash:
            raise SystemExit(
                f"FEHLER: Kein SHA-256-Eintrag im Gemini-Input-Manifest für: {p}"
            )
        if expected_hash != sha256(p):
            raise SystemExit(f"FEHLER: Gemini-Eingabedatei seit Manifest-Erstellung veraendert: {p}")

    output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for p in files:
            zf.write(p, arcname=p.name)
        zf.write(ROOT / ".gemini_input_manifest.json", arcname="GEMINI_INPUT_MANIFEST.json")
        zf.writestr("CHATGPT_FALLBACK_ANWEISUNG.txt", FALLBACK_INSTRUCTION)
        zf.writestr("CHATGPT_FALLBACK_BERICHTSSTRUKTUR.txt", REPORT_WRITING_SPEC)
        zf.writestr("FALLBACK_MANIFEST.txt", "\n".join(manifest) + "\n")

    print(f"CHATGPT_FALLBACK_PAKET={output}")
    print(f"CHATGPT_FALLBACK_DATEIEN={len(files)}")
    return output

if __name__ == "__main__":
    today = dt.date.today().isoformat()
    build(ROOT / f"CHATGPT_FALLBACK_{today}.zip")
