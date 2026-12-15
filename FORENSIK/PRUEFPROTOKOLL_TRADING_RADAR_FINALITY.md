# Forensisches Prüfprotokoll – Trading-Radar DXY M-02 und Jobfinalität

## 1. Auftrag und Prüfgrundlage

Geprüft wurde das vom Nutzer hochgeladene Korrekturpaket `Trading_Radar_Korrekturpaket_DXY_Finalitaet_2026-12-15(1).zip`.
Die fünf darin enthaltenen Ausgangsdateien wurden zusätzlich mit der aktuellen Default-Branch-Version `main` des Repositories `joergneuber/Sektor-Analyse` abgeglichen. Der GitHub-Abgleich erfolgte read-only über die jeweiligen Git-Blob-SHAs.

Die sechs Ausgangsdateien dieses Revisionspakets stimmen bytegenau mit GitHub `main` überein. Das gilt auch für `trading_radar_report_gate.py`, die als sechste Datei zur Absicherung des neu entdeckten Umgehungsfalls ergänzt wurde. Einzelwerte und SHA-256 sind im Manifest dokumentiert.

## 2. Ergebnis der Prüfung des zuerst hochgeladenen ZIP

Das erste ZIP enthielt fünf Projektdateien und drei Forensikdateien. Die enthaltenen fünf Ausgangsversionen stimmten mit GitHub `main` überein. Der Code war syntaktisch und strukturell konsistent; die relevanten Tests liefen.

Bei der semantischen Prüfung wurde jedoch ein weiterer Fehler entdeckt:

- Die neue DXY-Normalisierung behandelte `UUP` wie einen zulässigen DXY-Ticker.
- `UUP` ist laut bestehendem M-02-Vertrag ein ETF-Proxy und darf nicht als DXY bezeichnet werden.
- Ein Report konnte daher `DXY (UUP): ...` und daneben einen korrekten Live-DXY-Wert enthalten, ohne dass der Gate-Regex die unzulässige Zuordnung zwingend erkannte.

Das erste ZIP wurde deshalb nicht freigegeben. Die Korrektur wurde erweitert und erneut geprüft.

## 3. Fehlerursache und Korrektur der Revision 2

### 3.1 `trading_radar_market_first.py`

- Die Bereinigungsregex entfernt DXY-Beobachtungen mit Klammer-Ticker nur noch für `DX-Y.NYB` und `DX=F`.
- `UUP` wird nicht mehr stillschweigend entfernt.
- Eine falsche UUP-Zuordnung bleibt sichtbar, damit das Report-Gate sie als fachlichen Fehler erkennen kann.

### 3.2 `trading_radar_report_gate.py` – neu im Paket

- M-02 prüft jetzt zusätzlich alle expliziten `DXY (TICKER)`-Labels im kanonischen Risikofeld.
- Zulässig sind ausschließlich `DX-Y.NYB` und `DX=F`.
- Unzulässige Ticker/Proxies, insbesondere `UUP`, erzeugen einen M-02-Fehler – auch dann, wenn zusätzlich ein gültiger DXY-Wert vorhanden ist.
- Die bisherige Prüfung auf genau eine numerische DXY-/Dollarproxy-Beobachtung und die Live-Provenienzprüfung bleiben unverändert streng.

### 3.3 `.github/workflows/main.yml`

- Der Report-Check bleibt `continue-on-error: true`, damit Diagnose und Sicherung weiterlaufen.
- Der abschließende Schritt läuft mit `if: ${{ always() }}` nach den Diagnose- und Evidence-Artefakten.
- Er verlangt erfolgreiches Report-Check-Outcome, den exakten Status `FINAL`, einen erfolgreichen Trading-Radar-Schritt und eine erfolgreiche finale Evidence-Prüfung.
- Bei `NICHT_FINAL`, fehlendem Status oder fehlgeschlagenen Pflichtnachweisen liefert der letzte Schritt Exit-Code 1 und der GitHub-Job wird rot.
- Der neue Schritt ist der letzte Workflow-Step; danach folgen keine weiteren Steps.

## 4. Regressionstests und Testausführung

Die Tests wurden gegen den vollständigen lokalen Projektstand ausgeführt, nicht nur gegen isolierte Codefragmente.

Erfolgreich:
- `tests/test_trading_radar_market_first.py`: 160 passed.
- `tests/test_trading_radar_finality_503_and_red_marker.py`: 12 passed.
- `tests/test_trading_radar_failure_contract.py`: 33 passed, 11 subtests passed.
- `tests/test_trading_radar_report_gate.py`: 179 passed, 11 subtests passed.
- `tests/test_trading_radar_market_first_prompt.py`: 25 passed.
- `tests/test_trading_radar_production_market_first_integration.py`: 14 passed.
- `tests/test_trading_radar_failure_chain_integration.py`: 16 passed, 10 subtests passed.
- `tests/test_trading_radar_release_contract.py`: 4 passed.
- `tests/test_trading_radar_run_evidence.py`: 18 passed.
- `python -m unittest discover -s tests -p test_trading_radar_data_contract.py`: 45 tests, OK.

Gesamt: **506 bestandene Tests plus 32 bestandene Subtests**.

Zusätzlich bestanden:
- Python-Syntaxprüfung aller sechs geänderten Python-Dateien.
- YAML-Parsing des Workflows.
- Prüfung, dass der Finalitäts-Step der letzte Workflow-Step ist und `if: ${{ always() }}` verwendet.
- `bash -n` für das Shell-Skript des Finalitäts-Steps.
- Direkte Regression des Run-1418-Falls mit `DXY (DX-Y.NYB): 105.51` und aktuellem `DXY: 105.92`.
- Neue Gegenprobe: `DXY (UUP): 105.51` bleibt erhalten und wird auch bei zusätzlichem gültigem DXY-Wert von M-02 beanstandet.

Hinweis: Ein kompletter Sammellauf über sämtliche Repository-Tests wurde nicht als bestanden behauptet. Die oben aufgelisteten, fachlich relevanten Produktions-, Gate-, Datenvertrags- und Regressionsteilmengen liefen vollständig durch.

## 5. Byte-/Dateiebene und Änderungsumfang

Sechs Projektdateien wurden gegenüber der GitHub-Ausgangsversion geändert. Keine Datei wurde gelöscht oder umbenannt.

| Datei | Hinzugefügt | Entfernt | Wirkung |
|---|---:|---:|---|
| `.github/workflows/main.yml` | 23 | 0 | finaler roter/grüner Jobstatus nach Diagnose |
| `trading_radar_market_first.py` | 14 | 2 | nur echte DXY-Ticker werden als stale DXY entfernt |
| `trading_radar_report_gate.py` | 11 | 0 | unzulässige DXY-Ticker/ETF-Proxies werden abgewiesen |
| `tests/test_trading_radar_market_first.py` | 77 | 0 | gültiger DXY-Fall und UUP-Gegenprobe |
| `tests/test_trading_radar_finality_503_and_red_marker.py` | 70 | 0 | Jobstatus- und kombinierter UUP/DXY-Regressionsfall |
| `tests/test_trading_radar_failure_contract.py` | 2 | 2 | aktualisierte Anzahl der Output-Referenzen |

Die exakten Bytezahlen, SHA-256-Werte, Git-Blob-SHAs und Zeilenzahlen stehen im `SHA256_MANIFEST.json`. Der vollständige Unified Diff steht in `PATCH_TRADING_RADAR_FINALITY_DXY_RED_STATUS.diff`.

## 6. Semantische und strukturelle Bewertung

- Keine neuen Funktionen oder Klassen wurden eingeführt.
- Die Änderungen liegen in bestehenden Report-Normalisierungs-/Validierungsfunktionen, im Workflow und in Regressionstests.
- Keine Berechnung von Marktpreisen, Indikatoren, CRV, Stops oder Portfolio-Performance wurde verändert.
- Der Report-Gate-Vertrag wird verschärft, nicht gelockert.
- Der Workflow trennt weiterhin Diagnosevollständigkeit von der abschließenden Jobfreigabe.

## 7. Freigaberegel und weitere Reihenfolge

**Der Regressionstest ist die Freigabeschranke – nicht der Hauptlauf.**

1. Nutzer lädt die sechs Projektdateien auf GitHub hoch.
2. Dedizierten Regressionslauf starten.
3. Regressionsergebnis und Logs prüfen; bei Fehlern keine Freigabe.
4. Erst nach vollständig erfolgreichem Regressionslauf den neuen Hauptlauf starten.

Es wurden keine Änderungen an GitHub vorgenommen.
