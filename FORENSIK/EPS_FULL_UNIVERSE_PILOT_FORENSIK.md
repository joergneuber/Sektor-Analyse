# Forensischer Prüfbericht – EPS Full-Universe Pilot

## 1. Ausgangsbasis / GitHub-Abgleich

Repository: `joergneuber/Sektor-Analyse`  
Branch: `main`  
Referenz-Commit aus dem erfolgreichen Actions-Lauf: `5114fd97bb0898a4ff29f7e41ed451ee3f567bf2`

Die vom Nutzer bereitgestellte `Sektor-Analyse-main.zip` wurde mit den GitHub-Blob-SHAs des Referenz-Commits verglichen. Alle fünf für die EPS-Universumsableitung und den bisherigen Pilot relevanten Dateien stimmen bytegenau überein:

| Datei | Git-Blob-SHA |
|---|---|
| `analyse.py` | `11caaf72d7dd237cc2ba36ebd2815c23ec75b453` |
| `langfrist_scanner.py` | `942db280877d6cc73e4cfae25480793c3f9b2363` |
| `historical_ohlcv.py` | `f67cd40c962fa49b6237dfa7cd97969d83196376` |
| `eps_yahoo_pilot.py` | `b52d5069d15b657dd4e46472c5422176dd70e676` |
| `.github/workflows/eps_yahoo_pilot.yml` | `58e03be6698d37f7a6336e42bc8d516d8efdec87` |

Git-Blob-SHAs wurden lokal aus den ZIP-Bytes nach dem Git-Blob-Verfahren berechnet und stimmten jeweils exakt mit den von GitHub gelieferten Blob-SHAs überein.

## 2. Byte-/Dateiebene

Es werden ausschließlich neue Dateien hinzugefügt. Keine bestehende Projektdatei wird ersetzt oder verändert.

Neue Dateien:
- `eps_yahoo_full_universe_pilot.py`
- `.github/workflows/eps_yahoo_full_universe_pilot.yml`
- `docs/eps_pilot/README_EPS_YAHOO_FULL_UNIVERSE_PILOT.md`
- `tests/test_eps_yahoo_full_universe_pilot.py`
- Prüfbericht, Testbericht sowie SHA-256-/CRC32-Manifeste unter `FORENSIK/`

## 3. Zeilenweise / strukturell

- Eigenständiges Diagnose-Skript; keine Änderung am bestehenden `eps_yahoo_pilot.py`.
- Separater manueller Actions-Workflow; bestehende `eps_yahoo_pilot.yml` und `main.yml` bleiben unverändert.
- Universen werden ausschließlich über AST + `ast.literal_eval` aus den statischen Definitionen gelesen. `analyse.py`, `langfrist_scanner.py` und `historical_ohlcv.py` werden nicht importiert oder ausgeführt.
- CIK-Lookup über SEC `company_tickers.json`; CIKs werden zehnstellig normalisiert.
- GAAP und Normalized werden getrennt abgefragt und bewertet.
- Share-Class-Dubletten derselben CIK werden nicht addiert. Konsens wird einmal gezählt; widersprüchliche Signale werden als `CONFLICT` ausgewiesen.
- Nicht zugeordnete US-Ticker bleiben ausdrücklich vorläufige Ticker-Proxies.
- Europa wird ohne belastbare CIK-Zuordnung nur tickerbasiert ausgewertet; es wird keine Identität aus Namen oder Suffixen geraten.
- Roche-Korrektur ist ausschließlich EPS-pilotintern: Quellticker `ROG.SW` wird als `RO.SW` abgefragt. Projekt-Scannerdateien bleiben unverändert.
- Die 23 im Quellprojekt markierten historischen Ausschluss-Ticker (9 US, 14 EU) werden nur markiert, nicht ausgeschlossen.

## 4. Universumsberechnung

Aus den tatsächlichen Literaldefinitionen des geprüften Projektstands:

- USA: 596 eindeutige Sektor-/ETF-Ticker + 69 Langfrist-Titel − 66 Überschneidungen = 599 Ticker.
- Europa: 159 eindeutige Sektor-Ticker + 10 Langfrist-Titel − 3 Überschneidungen = 166 Ticker.
- Gesamt: 765 Ticker vor CIK-Deduplizierung.
- 23 Ticker mit Treffer in `historical_ohlcv.py::EXCLUDED_TICKERS` werden im Pilot sichtbar markiert, nicht entfernt.

Diese Zahlen sind Tickerzahlen, keine Behauptung über 765 eindeutige Unternehmen.

## 5. Semantik / Coverage

Für jede Methodik separat:
- Datenabdeckung: Identitätseinheiten mit mindestens einer gültigen +1y-Abfrage / alle Identitätseinheiten.
- Nutzbare Signalabdeckung: Identitätseinheiten mit eindeutigem Signal / alle Identitätseinheiten.
- Fehlende Werte bleiben `MISSING`, niemals Null oder neutral.
- CIK-Gruppen mit widersprüchlichen Share-Class-Signalen bleiben als Konflikt sichtbar.
- Revisionen mehrerer Ticker derselben CIK werden niemals addiert.
- Der Nenner enthält auch Identitätseinheiten ohne Yahoo-Daten.
- Nicht gemappte US-Ticker bleiben je Ticker ein vorläufiger Proxy; dadurch kann die US-Identitätszahl eine Obergrenze sein.
- EU-Ticker werden nicht als deduplizierte Unternehmen ausgegeben. Cross-Listings über USA/EU hinweg werden nicht zusammengeführt.

## 6. Vollständigkeit / Regressionen

- Keine Änderungen an `makro_szenario.py`, `main.yml`, `upload_to_drive.py`, bestehenden Scanner-/Trading-/Portfolio-/Risiko- oder Positionslogiken.
- Keine Änderung an bestehenden Ausschlusslisten oder Universen.
- Keine Google-Drive-Aktion.
- Keine GitHub-Schreiboperationen durch ChatGPT.
- Der neue Workflow hat `contents: read`, wird nur manuell gestartet und besitzt einen separaten Concurrency-Namen.
- `SEC_USER_AGENT` ist ein Repository-Secret; es wird weder im Code hinterlegt noch ausgegeben.

## 7. Offene Live-Prüfung

Der lokale Testlauf kann die tatsächliche Yahoo-Abdeckung von 765 Ticker und den SEC-Liveabruf nicht simulieren. Dafür muss der Nutzer die neuen Dateien hochladen, das Secret `SEC_USER_AGENT` setzen und den separaten Workflow manuell starten. Der Lauf hat ein Zeitlimit von 120 Minuten und legt ein 90 Tage verfügbares Artefakt ab.

Der SEC-Datensatz ist eine offizielle SEC-Quelle; die SEC weist selbst darauf hin, dass Genauigkeit und Umfang der Ticker-/CIK-Zuordnungen nicht garantiert sind. Fehlende Zuordnungen werden deshalb nicht als Beweis fehlender SEC-Identität behandelt.
