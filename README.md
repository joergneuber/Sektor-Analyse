# Neuber Macro & Markets

Automatisierte Markt-, Sektor-, Makro-, Setup- und Positionsanalyse auf Basis von Python und GitHub Actions.

Das Projekt ist eine modulare Research- und Monitoring-Plattform. Es verbindet Marktdaten, technische Strategien, Makrodaten, Nachrichten und Wirtschaftstermine, strukturelle Trendanalyse, Positionsüberwachung, historische OHLCV-Daten und eine nachgelagerte Gemini-Auswertung.

> **Wichtig:** Das Projekt liefert Research- und Analyseinformationen. Es ist keine Anlageberatung und keine Garantie für zukünftige Kursentwicklungen.

---

## 1. Systemüberblick

```text
Marktdaten / Makrodaten / Nachrichten / Termine
                    ↓
             Daten + Caches
                    ↓
       Trendfolge / Trendwende / Short
                    ↓
             Struktur / Trend
                    ↓
              Makro-Kontext
                    ↓
          Kandidaten / Positionen
                    ↓
             Gemini-Auswertung
                    ↓
          Reporting / Fallback
```

**Berechnung und Interpretation sind getrennt:** Python erzeugt reproduzierbare Fakten, Kennzahlen und Quellinformationen. Gemini interpretiert diese anschließend. Für technische Ausfälle existiert ein separater Fallback-Mechanismus.

## 2. Analysebereiche

### Hauptscanner – `analyse.py`
Analysiert die Sektorrotation und sucht technische Setups im US- und EU-Universum. Prüfbereiche sind unter anderem Trendfilter und gleitende Durchschnitte, RSI, Ichimoku/Kumo und Kijun, Fibonacci, Trendlinien und Breakouts, Pullbacks/Retests, Volumen, Relative Stärke, CRV sowie technische Ziel- und Stop-Zonen.

### Trendwende – `trendwende_scanner.py`
Eigenständige Strategie für mögliche Trendwechsel. Betrachtet unter anderem längerfristige Tiefs, RSI-Divergenzen, Kumo-/Kijun-Ausbrüche, Mehrwochen-Ausbrüche, Volumen und strukturelle Veränderungen.

### Short – `short_scanner.py`
Eigenständige Gegenlogik für schwache Sektoren und Titel, unter anderem inverse Relative Stärke, EMA- und Trendlinien-Breakdowns, Short-Pullbacks, Kumo-Breakdowns sowie Stop- und Zielberechnung. Gemeinsame Trendlinienfunktionen liegen in `trendline_utils.py`.

### Edelmetalle – `edelmetalle_scanner.py`
Behandelt Gold, Silber, Platin und Palladium als eigenen Asset-Bereich mit Trendfolge, Trendwende und Short.

### Langfrist-Bewertung – `langfrist_scanner.py`
Separate längerfristige Analyseebene mit eigenem wöchentlichem Workflow.

## 3. Makro-Engine – `makro_szenario.py`

Verarbeitet unter anderem FRED, BLS, ADP, Fed/FOMC, ECB, Treasury-/Zinsdaten, ISM, BEA, LME und weitere öffentliche Quellen. Abruf- und Cache-Mechanismen sind je Datenreihe differenziert. ADP besitzt eine eigene Cache-/Abruflogik.

Der Makro-Fokus verbindet Wirtschaftstermine und Ereignisse mit relevanten Makrodaten, Nachrichten, Fed-/EZB-Kontext und Marktreaktion.

## 4. Nachrichten und Kontextquellen

Das Projekt kombiniert je nach Lauf GDELT/GKG, Deutsche-Welle-RSS, ForexFactory-Kontext und Event-Mapping, YouTube-Marktquellen sowie weitere öffentliche Quellen. Harte Makrodaten werden von Nachrichten- und Kontextinformationen getrennt. Für wichtige Quellen existieren eigene Runner- und Hardening-Tests.

## 5. Struktur- und Trendanalyse – `struktur_trends.py`

Liefert einen eigenständigen strukturellen Blick auf Unterstützungen und Widerstände, Pivot-/Strukturinformationen, Fibonacci-Erweiterungen, Trendkanäle, Formationen, Überdehnung, Relative Stärke sowie technische Zustände und Zielzonen. Ein unvollständiges Struktur-Briefing wird bei fehlgeschlagenem Lauf nicht einfach weitergereicht.

## 6. Offene Positionen und Positionsmanagement

- `positionen_tracker.py`: aktualisiert Positionen, Kurse und Statusinformationen und unterstützt die Synchronisierung.
- `offene_positionen_check.py`: analysiert Kursentwicklung, technische Situation, Stop-/Take-Profit-Zonen, Unterstützungen, Widerstände und Swing-Strukturen.
- `stop_check.yml`: regelmäßige Positionsprüfungen an Börsentagen und Alerts bei relevanten Ereignissen.

## 7. Einzel-Checks und Beobachtungsliste

`einzel_check.py` untersucht einzelne Ticker außerhalb des normalen Universums. Interessante Titel können in einer Beobachtungsliste weitergeführt und regelmäßig erneut analysiert werden.

## 8. Historische Daten und Backtesting

### Historische OHLCV-Daten – `historical_ohlcv.py`
Das Projekt besitzt eine persistente historische OHLCV-Datenbasis. Der Hauptworkflow kann sie aktualisieren und ihre Coverage prüfen. Die Datenbank wird über Release-Bundles gesichert.

`ohlcv_release_bundle.py` verwendet die SQLite Backup API. Bundle-Manifest, Payload und wiederhergestellte Datenbank werden auf Hashes bzw. Integrität geprüft. Die End Evidence dokumentiert den Hash der Arbeitsdatenbank zu ihrem Erfassungszeitpunkt. Diese Werte beziehen sich auf unterschiedliche Messobjekte und Zeitpunkte; eine Abweichung ist zunächst ein Diagnosebefund und nicht automatisch ein beschädigtes Bundle.

**SQLite-Snapshot-Forensik – Stand 08.12.2026: erledigt.** Die read-only One-Shot-Diagnose für die historischen Läufe `47881041536` und `47985786448` war erfolgreich. Beide archivierten Bundles ließen sich erneut sichern; logische Re-Backup-Vergleiche und Integritätsprüfungen waren erfolgreich. Ein kontrollierter WAL-Reproduktionsfall bestätigte, dass committed Daten im Snapshot enthalten sind. Die damalige WAL-/SHM-Situation der Original-Runner-Dateien lässt sich rückwirkend nicht vollständig rekonstruieren; daraus wird kein offener Produktionsfehler abgeleitet.

### Trendwende-Backtest – `trendwende_backtest.py`
Untersucht historische Signale, bestätigte Pivot-Punkte, Varianten der Trendwende-Regeln, Forward-Horizonte und die nachfolgende Kursentwicklung. Für belastbare quantitative Strategievalidierung sind zusätzlich unter anderem Transaktionskosten, Slippage, Survivorship Bias, Delistings und realistische Ausführungsannahmen zu berücksichtigen.

## 9. Gemini-Auswertung und Fallback

`gemini_auswertung.py` bildet die Interpretationsschicht. Python liefert strukturierte Eingaben wie Setup-Ergebnisse, offene Positionen, Langfrist- und Short-Daten, Beobachtungsliste, Makro-Briefing und Struktur-/Trend-Briefing. Prüfungen umfassen unter anderem Abschnittsvalidierung, Normalisierung technischer Werte, Konsistenz zwischen Quelle und Ausgabe sowie Setup-/Trade-Story-Zuordnungen.

`chatgpt_fallback_paket.py` unterstützt den separaten Fallback bei technischen Gemini-Problemen. Ein unvollständiger oder veralteter Gemini-Output soll nicht als aktueller erfolgreicher Output ausgegeben werden.

## 10. Caching und Datenhaltung

Wichtige Komponenten sind `market_cache.py`, der Makro-Cache in `makro_szenario.py`, die historische OHLCV-Datenbank, `struktur_trends_cache.json`, GitHub Actions Cache und persistierte Historienbestände. Ziele sind weniger externe Abrufe, Abfederung von Rate Limits und temporären Ausfällen sowie Wiederverwendung bereits bekannter Daten.

## 11. GitHub Actions

Wichtige tägliche bzw. werktägliche Workflows:
- `main.yml` – tägliche Hauptanalyse
- `short_check.yml` – Short-Analyse
- `stop_check.yml` – Positions-/Alert-Prüfung
- `benchmarks_check.yml` – Benchmark-Zwischenstände
- `hebeltrader_einzel_check.yml` – HEBELTRADER-bezogene Checks

Wöchentliche Prozesse umfassen `langfrist_check.yml`. Manuelle Research- und Testprozesse umfassen unter anderem `einzel_check.yml`, `trendwende_backtest.yml` und Datenquellen-, Normalisierungs-, Qualitäts- und Regressionstests.

Der Hauptworkflow orchestriert – abhängig von Konfiguration und Lauf – historische Datenaktualisierung, Tests, Positions-Tracker, offene Positionen, Scanner, Makro, Struktur/Trend, Marktkontext, Gemini, Fallback sowie Reporting und Artefakte.

## 12. Tests, Qualitätssicherung und fachliche Ergebnisregeln

Die Testsuite deckt unter anderem historische OHLCV-Daten, Makro-Architektur, Marktumgebung, Nachrichtenquellen, Daten-Normalisierung, Positions-/Lifecycle-Logik, HEBELTRADER, Trendwende, Bitcoin-/Pi-Cycle-Komponenten, Workflow-Architektur und Regressionen ab.

**Gemini Regressionstests – Lauf 810 (`48044504511`), 08.12.2026, Commit `d063f1a907d5`:**
- Syntaxprüfung aller Python-Dateien: SUCCESS
- separater Bitcoin-/Edelmetall-Test: SUCCESS
- übrige Tests mit `-W error`: **2.496 passed, 278 subtests passed**
- Gesamtworkflow: SUCCESS

Technischer Workflow-Erfolg und fachliche Freigabe sind unterschiedliche Sachverhalte. Für das Trading Radar gilt:
- Nur ein fachlich `FINAL` ausgewiesenes Ergebnis ist SUCCESS.
- GitHub Actions `success` allein ist kein fachlicher Erfolgsnachweis.
- `NICHT_FINAL` oder ein Report-Gate-Fehler bedeutet fachliches FAIL.
- Bei fachlichem FAIL gibt es keine Handelsfreigabe und keinen regulären Trading-Radar-Drive-Upload.

## 13. Wichtige Dateien

| Datei / Bereich | Aufgabe |
|---|---|
| `analyse.py` | zentraler Long-/Sektor-Scanner |
| `trendwende_scanner.py` | Trendwende-Scanner |
| `short_scanner.py` | Short-Scanner |
| `edelmetalle_scanner.py` | Gold, Silber, Platin, Palladium |
| `langfrist_scanner.py` | langfristige Bewertung |
| `makro_szenario.py` | Makrodaten, Szenario und Cache |
| `struktur_trends.py` | strukturelle Markt-/Trenddaten |
| `offene_positionen_check.py` | laufende Positionsanalyse |
| `positionen_tracker.py` | Positionsverwaltung und Synchronisierung |
| `einzel_check.py` | Einzel-Ticker und Beobachtungsliste |
| `historical_ohlcv.py` | historische Kursdatenbank |
| `ohlcv_release_bundle.py` | Erstellung und Prüfung historischer Datenbank-Bundles |
| `trendwende_backtest.py` | historische Trendwende-Analyse |
| `gemini_auswertung.py` | LLM-Auswertung und Output-Prüfungen |
| `chatgpt_fallback_paket.py` | technischer Gemini-Fallback |
| `market_cache.py` | Markt-/Benchmark-Cache |
| `market_data.py` | zentrale Marktdaten-Hilfsfunktionen |
| `.github/workflows/` | Automatisierung, Zeitpläne und Tests |
| `tests/` | Regression-, Architektur- und Datenquellentests |

## 14. Dokumentierte Entwicklungsfelder und fachliche Abgrenzungen

Die folgenden Punkte sind Architektur- und Weiterentwicklungsthemen, **keine automatisch offenen oder freigegebenen Arbeitspakete**. Priorisierung und Umsetzung benötigen eine separate fachliche Entscheidung.

### Datenherkunft / Data Provenance
Für wichtige Werte ist die nachvollziehbare Zuordnung von Wert, Quelle, Beobachtungsdatum, Abrufzeitpunkt, Revisions-/Veröffentlichungsstatus und Cache-Status hilfreich.

### Einheitliches Data Dictionary
Ein verbindliches Schema für Setup-, Positions-, Makro- und Marktobjekte kann Schnittstellen zwischen CSV, TXT, JSON und Python-Strukturen weiter vereinheitlichen.

### Quantitatives Backtesting
Zu berücksichtigen sind unter anderem Slippage, Transaktionskosten, Spread, Liquiditätsannahmen, Survivorship Bias, Delistings, Corporate Actions, Out-of-Sample- und Walk-Forward-Tests sowie realistische Ausführungsregeln.

### Derivatebene
Bei Optionsscheinen und Knock-outs reicht die Entwicklung des Underlyings allein nicht aus. Eine quantitative Modellierung müsste insbesondere Laufzeit, Delta, implizite Volatilität, Theta, Spread und Knock-out-Abstand berücksichtigen. Fehlende Produktdaten dürfen nicht geschätzt werden.

### OHLCV-Datenpfade außerhalb des zentralen Vertrags
`OHLCV_QUALITY_GATE_SCOPE.md` grenzt Close-only-Kontextpfade und Diagnosepfade ab, die nicht als vollständige zentrale OHLCV-Gate-Prüfung ausgewiesen werden dürfen. Wenn solche Pfade künftig in Signal-, Struktur- oder Stop-Berechnungen einfließen, benötigen sie einen passenden Qualitätsvertrag oder eine explizite Gate-Anbindung.

### Komplexitätskontrolle
Mit zunehmender Zahl von Datenquellen und Workflows bleibt eine klare Dokumentation der Abhängigkeiten wichtig: Quelle → Abruf → Cache → Python-Modul → Output → Gemini/Reporting.

## 15. Grundsätze für Änderungen

1. Keine unnötige Vereinfachung bestehender Logik.
2. Keine ungeplante Änderung anderer Module.
3. Bestehende Fallbacks und Caches erhalten.
4. Regressionstests vor produktiver Verwendung.
5. Datenquelle und Datenherkunft nachvollziehbar halten.
6. Bei neuen Strategien gemeinsame Komponenten wiederverwenden.
7. Output-Schnittstellen nicht stillschweigend verändern.
8. Fachliche Gates und Sicherheitsgrenzen nicht zugunsten eines technischen SUCCESS abschwächen.

## 16. Sicherheit und Konfiguration

API-Schlüssel, Google-Credentials und andere Secrets gehören ausschließlich in die dafür vorgesehenen GitHub-Secrets bzw. sichere Laufzeitkonfigurationen. Keine Zugangsdaten, Tokens oder privaten Schlüssel in Python-, CSV-, JSON-Dateien oder die README eintragen.

## 17. Bestätigte technische Läufe – Stand 08.12.2026

| Bereich | GitHub Actions Lauf | Ergebnis / Aussage |
|---|---:|---|
| Gemini Regressionstests | `48044504511` (Run 810) | SUCCESS; 2.496 Tests und 278 Subtests bestanden |
| OHLCV SQLite One-Shot Snapshot-Forensik | `48006038955` | SUCCESS; historische Bundle-Re-Backups und kontrollierter WAL-Test erfolgreich |
| OHLCV SQLite Snapshot-Inhaltsdiagnose | `48002932891` | SUCCESS; Integritäts- und Inhaltsdiagnose abgeschlossen |
| OHLCV Snapshot-Hashvergleich | `48000434591` | SUCCESS; Manifest- und Restore-Hashes je Bundle identisch |
| HEBELTRADER Kandidaten + Einzel-Check | `48024177260` | SUCCESS; 20 Kandidaten Yahoo-validiert |
| Positions-Alert Check | `48004925421` | SUCCESS |
| Benchmarks-Zwischenstand | `47997048660` | SUCCESS |

Die Tabelle dokumentiert technische Läufe. Sie ersetzt nicht die Prüfung des jeweiligen fachlichen Reports. Für den Trading-Radar-Hauptlauf bleibt das fachliche Ergebnis maßgeblich: Nur `FINAL` ist fachlich SUCCESS; `NICHT_FINAL` oder ein Report-Gate-Fehler bedeutet FAIL.

## 18. Repository-Regeln

Generierte Tagesdateien, lokale Laufzeitdateien und Cache-Dateien sollen nicht als normale Quelldateien in das Produktiv-Repository aufgenommen werden. Alte lokale Kopien wie `analyse(7).py`, `analyse(8).py` oder ähnliche Versionskopien gehören nicht in das Produktiv-Repository.

## 19. GitHub

Repository: [joergneuber/Sektor-Analyse](https://github.com/joergneuber/Sektor-Analyse)

Ein Repository-Namewechsel auf `Neuber-Macro-Markets` ist eine mögliche spätere organisatorische Maßnahme. Vor einer Umbenennung müssen externe Verweise, Actions, Releases und Integrationen geprüft werden; relative Pfade allein garantieren nicht, dass sämtliche externen Abhängigkeiten unverändert funktionieren.
