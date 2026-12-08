# HEBELTRADER – Forensischer Pipeline- und Ergebnisbericht

**Erstellt:** 08.12.2026  
**Repository:** `joergneuber/Sektor-Analyse`  
**Branch:** `main`  
**Gelesener GitHub-HEAD:** `c166977c9ac1cc11b52102509c7b31349ec648de`  
**Umfang:** ausschließlich HEBELTRADER-Pipeline und deren unmittelbar aufgerufener Einzel-Check. Keine Änderungen an Produktionscode, Workflows oder JSON-Daten.

## 1. Prüfauftrag und Abgrenzung

Untersucht wurden:
- HEBELTRADER-Ausgabenverarbeitung in `hebeltrader_einzel_check.py`;
- der davon aufgerufene eigenständige `einzel_check.py`;
- unmittelbar relevante interne HEBELTRADER-Kriterien in `analyse.py`;
- die bereitgestellten Laufartefakte vom 08.12.2026.

Nicht Gegenstand dieser Prüfung sind andere Strategiebereiche oder allgemeine Scanner, außer soweit `einzel_check.py` sie ausdrücklich als technische Setup-Quelle aufruft. Es wurden keine Dateien auf GitHub verändert und keine Workflows gestartet.

## 2. Evidenz- und Statuskonvention

- **BESTÄTIGT:** unmittelbar durch aktuellen Quellcode oder untersuchte Daten belegt.
- **BEOBACHTET:** in den bereitgestellten Laufartefakten enthalten.
- **ABGELEITET:** logische Folge der belegten Implementierung.
- **OFFEN:** mit den vorliegenden Quellen nicht abschließend verifizierbar.
- **FEHLER:** reproduzierbarer Defekt. In diesem Bericht wird ein Risiko nicht ohne Reproduktion als Fehler bezeichnet.

## 3. Byte-/Dateiebene – GitHub-Baseline

| Datei | GitHub-Blob-SHA | Größe des abgerufenen Inhalts |
|---|---|---:|
| `einzel_check.py` | `2d9ad2233144c32223bf79c1f0e6ff0a2b5d77d8` | 68.694 Zeichen |
| `hebeltrader_einzel_check.py` | `a9b763cf49d10454e77e7b2a398598409d2716d5` | 35.783 Zeichen |
| `analyse.py` | `b0de5c5c27035e6154ddc3872cae69fe1ab74c21` | 279.787 Zeichen |

Diese Prüfung vergleicht den aktuellen GitHub-Quellstand mit den beschriebenen Laufartefakten. Es lag kein separates neues Code-ZIP zur Diff-Prüfung vor. Daher gibt es keine behaupteten Dateiänderungen, keinen künstlichen Unified Diff und keine erfundenen Vorher-/Nachher-Hashes.

## 4. Struktureller Ablauf der HEBELTRADER-Pipeline

### 4.1 Ausgabe und Kandidatengewinnung

**BESTÄTIGT:** `hebeltrader_einzel_check.py` verarbeitet eine neue HEBELTRADER-Ausgabe, extrahiert aus dem Teaser Kandidaten mehrstufig per LLM, validiert die Ticker anschließend deterministisch gegen Yahoo Finance und ruft `einzel_check.py` gesammelt als Subprozess auf.

Die Rollen `primary`, `peer`, `supplier`, `beneficiary` und `thematic` beschreiben die inhaltliche Beziehung zur Ausgabe. Die Konfidenz der Story-Zuordnung ist keine technische Kaufwahrscheinlichkeit.

### 4.2 Technische Einzelprüfung

**BESTÄTIGT:** `einzel_check.py` ist ein eigenständiges A/B/C-Prüfsystem. Es lädt die persistente Beobachtungsliste und führt die geprüften Ticker mit den manuell/default vorgegebenen Tickern zusammen. Dadurch kann seine Gesamtausgabe mehr Symbole enthalten als nur die Kandidaten der aktuellen HEBELTRADER-Ausgabe.

Die vier Momentum-Kriterien sind:
1. Stochastik über 80;
2. Abstand zum 3-Monats-Hoch höchstens 1 %;
3. Volumen größer als 1,5 × SMA20;
4. EMA50-Abstand mindestens +5 %.

Die Sektor-Relative-Stärke wird separat berechnet und ist kein fünftes Momentum-Kriterium. Sie wird direkt als 5-Tage-Performance der Aktie minus 5-Tage-Performance des zugeordneten Sektor-ETF ermittelt; sie ist nicht identisch mit einem Top-Sektor-/Rotations-Gate.

### 4.3 A/B/C-Logik

**BESTÄTIGT – aus dem implementierten Regelwerk:**
- **A:** valides Trendfolge-Setup oder reguläres Aktien-Trendwende-Setup, CRV1 oder CRV2 mindestens 1 und Stochastik höchstens 95.
- **B:** kein bestätigtes Setup, mindestens 3 von 4 Momentum-Kriterien und zusätzlich Nähe zum 3-Monats-Hoch oder Volumen größer als 1,5 × SMA20.
- **C:** kein bestätigtes Setup und mindestens 2 von 4 Momentum-Kriterien.
- Sonst: kein Kandidat.

Wichtige semantische Konsequenz: Ein A-Kandidat muss nicht gleichzeitig eine hohe Momentum-Punktzahl haben. Ein bestätigtes technisches Setup kann A ergeben, auch wenn Momentum nur 0/4 oder 1/4 beträgt. Das ist keine Abweichung vom beschriebenen A-Regelwerk.

Trendwende-Metallregeln erzeugen für Aktien nicht eigenständig A. Short wird getrennt ausgewertet und ändert den A/B/C-Status nicht.

### 4.4 Beobachtungsliste und Historie

**BESTÄTIGT:** Die Beobachtungsliste wird dauerhaft fortgeschrieben. A/B/C-Einträge werden aktualisiert. Auch geprüfte Titel ohne Kandidatenstatus können aufgenommen und weiter beobachtet werden. Bei mehr als 45 Tagen ohne A/B/C kann ein Titel entfernt werden. Technische Ungültigkeit kann ebenfalls zur Entfernung führen; temporäre Kursdatenfehler sollen den bisherigen Eintrag nicht überschreiben.

Die JSONL-Historie enthält Tages-Snapshots. Die Historie ist nicht dasselbe wie eine unveränderliche Herkunftshistorie: sie protokolliert technische Prüfstände, nicht zwingend jede ursprüngliche Quelle eines Symbols.

## 5. Abgrenzung: internes HEBELTRADER-Funnelmodell vs. Einzel-Check A/B/C

**BESTÄTIGT:** In `analyse.py` existiert ein separater interner HEBELTRADER-Funnel mit eigenen Teilkriterien und Finalisierung. Dieser ist fachlich nicht mit der A/B/C-Logik von `einzel_check.py` gleichzusetzen.

Wesentliche Unterschiede:
- Der interne HEBELTRADER-Funnel verlangt ein vollständiges 5/5-Kriterienset einschließlich Sektor-RS und CRV.
- Der Einzel-Check A/B/C kann A über ein bestätigtes Trendfolge-/Trendwende-Setup und CRV vergeben; Momentum ist dafür nicht zwingend hoch.
- Das EMA50-Kriterium unterscheidet sich: Einzel-Check mindestens +5 % ohne die gleiche Obergrenze; interner Funnel +5 % bis +15 %.
- Die 3-Monats-Hoch-Berechnung unterscheidet sich im Umgang mit der letzten Kursbar.
- Sektor-RS wird in beiden Bereichen nicht auf identische Weise in den Entscheidungsfluss eingebunden.

**BESTÄTIGT:** Der HEBELTRADER-Ausgabeskriptpfad wertet die geparsten Einzel-Check-Ergebnisse aus. Er übernimmt nicht einfach den internen `_hebeltrader_finalisieren()`-Status als A/B/C.

**Bewertung:** Diese Modelle dürfen nicht ohne gesonderte fachliche Entscheidung zusammengeführt oder als austauschbare Kennzahlen behandelt werden.

## 6. Laufartefakte vom 08.12.2026

Die folgenden Zahlen beziehen sich ausschließlich auf die in dieser Unterhaltung bereitgestellten Dateien, nicht auf einen unabhängig neu gestarteten Live-Lauf.

### 6.1 Einzel-Check-Historie

**BEOBACHTET:** `einzel_check_historie.jsonl` enthält 233 Datensätze, alle mit Datum `2026-12-08`, und 233 eindeutige Ticker.

| Status | Anzahl |
|---|---:|
| KEIN KANDIDAT | 181 |
| KAUFKANDIDAT A | 15 |
| KAUFKANDIDAT B | 13 |
| KAUFKANDIDAT C | 24 |

Momentum-Verteilung:
- 0/4: 138
- 1/4: 58
- 2/4: 24
- 3/4: 13
- 4/4: 0

Alle 15 A-Kandidaten weisen in diesem Snapshot Trendfolge `VALIDE` aus. Ihre Momentum-Werte liegen bei 0/4 oder 1/4. Das ist mit der oben dokumentierten A-Regel vereinbar und belegt, dass A nicht als Momentum-Score missverstanden werden darf.

Die 15 A-Ticker im Snapshot:
`ABBV, AMT, DHI, EQIX, GILD, GM, J, KNIN.SW, LIN, MET, MLM, MRK, PYPL, SHOP, TTE`.

Alle 15 waren laut Vergleichsspalte bereits zuvor A. In diesem Snapshot ist daher kein neuer B/C→A-Aufstieg enthalten.

### 6.2 Beobachtungsliste

**BEOBACHTET:** `einzel_check_beobachtung.json` enthält 237 Ticker:
- KEIN KANDIDAT: 185
- A: 15
- B: 13
- C: 24

233 Einträge stimmen hinsichtlich Status und letztem Prüftag mit den 233 Historien-Snapshots überein. Vier Einträge besitzen keinen Snapshot vom 08.12.2026:
`AMV.F`, `PPFB.DE`, `QRVO`, `SPCX`.

**OFFEN:** Ob diese vier Abweichungen ausschließlich auf temporäre Datenfehler, Auslassungen oder einen anderen Laufzustand zurückgehen, lässt sich aus den bereitgestellten Dateien allein nicht abschließend feststellen. Sie sind deshalb nicht automatisch als Defekt zu klassifizieren.

### 6.3 HEBELTRADER-Ausgabe 229/26

**BEOBACHTET:** `hebeltrader_einzel_check 2.json` enthält:
- Ausgabe: `HEBELTRADER 229/26`
- 20 Kandidaten, alle Yahoo-validiert
- Rollen: 5 primary, 2 peer, 4 supplier, 4 beneficiary, 5 thematic
- Ergebnis: 19 × KEIN KANDIDAT, 1 × C, 0 × A, 0 × B
- Der einzige C-Kandidat ist CSCO mit Momentum 2/4.

Die 20 strukturierten Kandidatenergebnisse stimmen mit den zugehörigen Textblöcken im gespeicherten Einzel-Check-stdout überein. Der stdout enthält 237 Ticker-Abschnittsüberschriften und 237 eindeutige Ticker; in diesem geprüften Artefakt wurden keine doppelten Tickerblöcke festgestellt.

### 6.4 A-Meldungen

**BEOBACHTET:** Die Datei `Einzel_Check_A_Meldungen(2026-12-08).txt` listet dieselben 15 aktuellen A-Kandidaten. Der Dateiname steht nicht für eine reine Aufstiegsliste.

**BESTÄTIGT:** Der Code unterscheidet `A_MELDUNGEN` (alle aktuell gültigen A) von `A_AUFSTIEGE` (tatsächliche Übergänge von B/C nach A). Die aktuelle A-Meldung darf daher nicht als Zahl neuer Aufstiege interpretiert werden.

## 7. Semantische Risiken und offene Prüfpunkte

### 7.1 HEBELTRADER-Quelle überschreibt die bisherige Quelle

**BESTÄTIGT:** `einzel_check.py` erhält das bestehende Feld `quelle` bei regulären A/B/C-/Kein-Kandidat-Updates. Anschließend schreibt `markiere_hebeltrader_quelle()` in `hebeltrader_einzel_check.py` für jeden gültigen HEBELTRADER-Ticker das aktuelle Issue-Label in genau dieses Feld und ersetzt einen abweichenden bisherigen Wert.

**Wirkung:** `quelle` ist kein unveränderliches Erstaufnahmefeld und keine vollständige Ausgabenliste. Die Details stehen im separaten Bericht `HEBELTRADER_QUELLENHERKUNFT_AUDIT_20261208.md`.

### 7.2 Nicht ausgelesene Kandidaten / Fortschreibung des Issue-Status

**OFFEN – hoher Prüfbedarf:** `einzel_check.py` kann Fehler je Ticker behandeln, während der Subprozess als Prozess technisch mit Returncode 0 enden kann. Der Parser kann für fehlende/mehrdeutige Einzelblöcke `NICHT AUSGELESEN` liefern. Im aktuellen Kontrollfluss ist ein nicht-null Returncode als harter Subprozessfehler erkennbar; es ist jedoch noch nicht durch einen gezielten Test belegt, dass `NICHT AUSGELESEN` den Issue-Fortschritt zuverlässig blockiert.

**Mögliche Auswirkung, falls bestätigt:** Eine HEBELTRADER-Ausgabe könnte als verarbeitet gespeichert werden, obwohl ein Kandidat nicht zuverlässig ausgewertet wurde; eine automatische Wiederholung könnte dann ausbleiben.

**Status:** kein nachgewiesener Produktionsfehler. Vor jeder Änderung ist ein reproduzierbarer Test mit fehlendem/mehrdeutigem Tickerblock und Rückgabecode 0 erforderlich.

### 7.3 Unterschiedliche Datenfeeds innerhalb eines Einzel-Checks

**BESTÄTIGT:** Trendfolge wird im Einzel-Check getrennt von den nachfolgenden Yahoo-Abfragen für Momentum/Sektor-RS/Trendwende/Short ausgeführt. Für bestimmte US-Ticker kann dadurch ein anderes Datenfeed-/Zeitfenster in den Teilbewertungen stecken.

**ABGELEITET:** Ein A/B/C-Ergebnis kann aus Teilbewertungen mit leicht unterschiedlichen Datenständen entstehen. Das ist ein Transparenz-/Konsistenzrisiko, aber ohne konkrete abweichende Kursdaten kein belegter Fehlentscheid.

### 7.4 Mögliche unnötige interne HEBELTRADER-Nebenwirkung

**OFFEN:** `einzel_check.py` importiert `analyze_a_setup()` und ruft es mit Standardargumenten auf. Der Standardpfad kann interne HEBELTRADER-Teilinformationen sammeln, obwohl die eigenständige A/B/C-Auswertung diese interne Kandidatenliste nicht finalisiert. Zu prüfen ist, ob dies nur unnötige Berechnung oder eine relevante globale Nebenwirkung darstellt.

### 7.5 Sektorzuordnung und RS-Abdeckung

**BEOBACHTET:** In 73 von 233 Historieneinträgen war der Sektor nicht zugeordnet. Insgesamt war Sektor-RS in 100 von 233 Einträgen nicht verfügbar: 73 wegen fehlender Sektorzuordnung und 27 trotz Zuordnung wegen fehlender ETF-Daten.

**Bewertung:** Da Sektor-RS im eigenständigen A/B/C-Regelwerk kein zwingendes A-Gate ist, ist dies zunächst ein Verlust an Kontext/Diagnoseinformation und nicht automatisch ein Ausschlussfehler.

### 7.6 Historien-Schreibaufwand

**BESTÄTIGT:** Die Historienpflege liest und schreibt die JSONL-Datei im Verlauf der Tickerverarbeitung wiederholt. Bei 233 Datensätzen ist daraus noch kein Laufzeitdefekt abgeleitet.

**OFFEN:** Laufzeitmessung bei deutlich wachsender Historie fehlt. Eine Optimierung wäre nur nach Profiling und Regressionstest sinnvoll.

## 8. Vollständigkeit und Regressionen

- Es wurde der aktuelle GitHub-Quellstand der drei zentralen Dateien abgerufen.
- Die bereitgestellten JSON-/JSONL-/TXT-Laufartefakte wurden in der vorherigen Prüfung strukturell ausgewertet.
- Für Ausgabe 229/26 wurden strukturierte Kandidatenstatus mit den entsprechenden stdout-Blöcken abgeglichen.
- Die aktuelle Beobachtungsliste wurde gegen die Historie abgeglichen.
- Kein Code wurde verändert; deshalb gibt es keine neuen Code-Regressionen, die hier als bestanden ausgewiesen werden könnten.
- Kein vollständiger Python-Testlauf und kein GitHub-Actions-Lauf wurde in dieser Dokumentationsrunde ausgeführt.
- Es wurden keine Live-Yahoo-/Groq-/Google-Drive-Abfragen durchgeführt.

## 9. Verbindliche nächste Prüfschritte – ohne bereits Code zu ändern

1. Kontrollfluss-Test: Kandidat fehlt im stdout / Parser liefert `NICHT AUSGELESEN` / Subprozess-Returncode 0. Prüfen, ob Issue-Status trotzdem fortgeschrieben wird.
2. Provenienz-Test: wiederholte HEBELTRADER-Aufnahme desselben Tickers über mehrere Issues; Sollverhalten für Erstquelle, letzte Ausgabe und vollständige Ausgabenliste fachlich festlegen.
3. Nebenwirkungs-Test: `analyze_a_setup(..., collect_hebeltrader=False)` als isolierte Vergleichsprobe, ohne Produktionsänderung.
4. Datenfeed-Konsistenz: für ausgewählte Symbole Zeitstempel und Schlusskurse der Trendfolge- und Yahoo-Teilstrecken gegenüberstellen.
5. Sektor-RS-Abdeckung: fehlende Zuordnung und fehlende ETF-Daten getrennt auflisten; keine automatische Kandidatenunterdrückung ohne fachliche Freigabe.
6. Erst nach dokumentierter Entscheidung und ausdrücklicher Freigabe dürfen Codeänderungen vorbereitet werden.

## 10. Unveränderte Produktionsbasis

Dieses Paket ist ausschließlich Dokumentation. Es enthält keine geänderte Python-Datei, keinen Workflow, keine Konfiguration, keine produktive JSON-Datei und keinen Patch zur Anwendung. Es wurde nichts auf GitHub hochgeladen oder committet.
