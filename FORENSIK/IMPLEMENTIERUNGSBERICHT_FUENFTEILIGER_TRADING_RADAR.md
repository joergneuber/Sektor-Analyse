# Forensischer Prüf- und Korrekturbericht – Fünfteiliger Trading Radar

Stand: 17.12.2026  
Repository: `joergneuber/Sektor-Analyse`  
Branch: `main`  
Verglichener GitHub-HEAD: `0c103961c22fa8a6215b6934baf3f218bcb196eb`

## 1. Ergebnis zur 168er-Statusgruppe

Die bisherige Sperrannahme war fachlich falsch. Die 168 Einträge sind **Nicht-A-Kandidaten aus dem Hebeltrader-Bereich** und keine fehlenden A-Kandidaten. Sie stehen im aktuellen Tagesbericht einzeln unter `NICHT HANDELBAR`.

Forensische Prüfung des Tagesberichts `Trading_Radar(2026-12-17)(1).txt`:

- 168 Datensatzblöcke gefunden.
- 168/168 mit `Statusgruppe: NICHT HANDELBAR`.
- 168/168 mit `Asset/Ticker`, `Setup-ID`, `Quelle` und `Quellzeile`.
- 168 unterschiedliche Setup-IDs; keine doppelte Setup-ID.
- Die Quelle ist pro Datensatz als `Hebeltrader_Analyse_Daten(2026-12-17).json` bezeichnet.

**Korrektur:** Wenn kein separater Hebeltrader-Rohexport als Eingabedatei vorliegt, übernimmt der neue Code den exakten Statusgruppen-Block aus Abschnitt 5 des aktuellen Tagesberichts in die technische Anlage. Er erfindet keine Felder und rekonstruiert nichts aus älteren Berichten. Die 168 Einträge werden nicht zu A-Kandidaten hochgestuft und lösen allein aufgrund ihres Status keine Sperre aus. Bei weniger als 168 Datensätzen, fehlender Provenienz oder doppelter Setup-ID bleibt das Gate weiterhin gesperrt.

Realquellen-Prüfung mit dem Tagesbericht und den bereitgestellten Positions-/Trade-Story-Dateien:

| Prüffeld | Ergebnis |
|---|---:|
| Technische Anlage | `COMPLETE` |
| Offene Positionen (Master) | 19 |
| Offene Positionen (CSV-Abgleich) | 19 |
| Sekundäre offene Positionen | 19 |
| Geschlossene Positionen, vollständige Historie | 53 |
| Geschlossene Positionen, letzte 10 tatsächliche Handelstage | 0 |
| Trade-Story-JSON | 717 Kandidaten |
| Rohuniversum-CSV | 18 Datensätze |
| Hebeltrader `NICHT HANDELBAR` | 168/168 |
| Fehlende Quellen / Manifestfehler | 0 |
| `validate_technical_annex` | PASS, keine Befunde |

Der Nullwert bei den geschlossenen Positionen im Zehn-Handelstage-Fenster ist das Ergebnis der verwendeten Datums-/Handelstagsauswahl; die vollständigen 53 Datensätze bleiben in der Anlage erhalten.

## 2. Korrigierte Fehler aus der forensischen Prüfung

1. **168er-Gate:** Der Code verlangte fälschlich eine separate `NICHT_HANDELBAR_168`-Datei und ignorierte die 168 Einzelbelege im aktuellen Bericht. Korrigiert: aktueller Berichtsnachweis wird als eigene Evidenzdatei in der Anlage gespeichert und mit Setup-ID, Quelle, Quellzeile, Status und Anzahl validiert.
2. **Identitätsprüfung:** Die frühere Rohquellenprüfung verglich vollständige Zeilen, nicht zwingend eine stabile fachliche Identität. Korrigiert: Setup-ID bzw. explizite stabile Identitätsfelder werden geprüft; doppelte Identitäten bestehen das Gate nicht.
3. **Irreführende Bezeichnung:** Der Bericht nannte die 168 Datensätze `Originaldatensätze`, obwohl der verwendete Nachweis aus dem aktuellen Bericht stammt. Korrigiert zu `aktueller Berichtsnachweis`.
4. **Legacy-Upload:** Die erste ZIP-Fassung hätte ältere gültige Radarberichte ohne Fünfteilstruktur/Anlage rückwirkend vom Upload ausgeschlossen. Korrigiert: Legacy-Berichte behalten den bisherigen Freigabepfad; ein als Fünfteilbericht erkennbarer neuer Bericht muss weiterhin die vollständige Fünfteilprüfung und den Anlagen-Hash-/Manifest-Gate bestehen. Der Produktionscode setzt bei nicht erfolgreicher Fünfteilumstellung bereits `NICHT_FINAL`.
5. **Fallback-Spezifikation:** Die alten inhaltlichen Pflichtbausteine wurden durch die neue Struktur zu stark verdrängt. Korrigiert: alle bisherigen Master-Bausteine bleiben als Inhalte erhalten und werden den fünf Hauptabschnitten zugeordnet; sie werden nicht als zusätzliche nummerierte Hauptüberschriften ausgegeben. Die Makrophase ist im neuen öffentlichen Bericht in Abschnitt 1 verankert.
6. **Regressionstests:** Neue Positiv-/Negativtests belegen 168 gültige Berichtsnachweise, 167 unvollständige Einträge und doppelte Setup-IDs. Die bestehende Failure-Chain-Prüfung wurde auf die neue Makrophasenposition in Abschnitt 1 aktualisiert.
7. **Fallback-Priorität:** Ein Widerspruch zwischen der alten Master-Kapitelstruktur und der neuen Fünfteilstruktur hätte den Fallback zurück in die alte Gliederung lenken können. Korrigiert: Master bleibt für fachliche Regeln, Daten und Handelslogik maßgeblich; die neue Fünfteilstruktur hat ausdrücklich Vorrang für die öffentliche Gliederung. Die gemeinsame Masterdatei bleibt unverändert. Ein Regressionstest sichert diese Priorität.

## 3. Vollständiger Dateidiff gegen GitHub

Alle bestehenden Dateien wurden byteweise gegen den Stand `0c103961c22fa8a6215b6934baf3f218bcb196eb` verglichen. Die vollständigen Zeilenänderungen liegen in `FORENSIK_DIFF_GITHUB_MAIN.patch`.

| Datei | Zeilen vorher → nachher | Hinzugefügt | Entfernt | Wirkung |
|---|---:|---:|---:|---|
| `Trading_Radar_Alleinauswertung.py` | 27.621 → 27.819 | 214 | 16 | Drive-Master-XLSX mit beiden Tabs, sekundärer Positionsabgleich, Zehn-Handelstage-Auswahl, JSON-Erhalt und abschließender Fünfteil-Renderer samt FINAL-Gate. Keine Änderung der Scanner-/Trading-Regeln. |
| `trading_radar_neuauswertung.py` | 2.867 → 2.876 | 10 | 1 | Öffentlichen Fünfteil-Vertrag ergänzt; Szenarioanweisung erlaubt ein wahrscheinlichstes Szenario und belastbare Alternativen statt eines erzwungenen Base/Bull/Bear-Schemas; DFII10-Provenienz präzisiert. |
| `trading_radar_report_gate.py` | 4.450 → 4.460 | 10 | 0 | Eigenständige Validierung des finalen Fünfteil-Berichts ergänzt; Legacy-Validator bleibt bestehen. |
| `trading_radar_market_first.py` | 4.972 → 5.003 | 31 | 0 | Event-Normalizer verarbeitet bei gesetzten Markern ausschließlich den Ereignis-Subblock in Abschnitt 1. |
| `chatgpt_fallback_paket.py` | 709 → 697 | 128 | 140 | Fallback auf fünf Hauptabschnitte ausgerichtet; Master bleibt fachlich maßgeblich, die Fünfteilstruktur hat ausdrücklich Gliederungsvorrang; 168 Nicht-A-Hebeltrader-Zeilen bleiben aktuelle Berichtsevidenz. |
| `scripts/create_trading_radar_diagnostics.py` | 140 → 172 | 32 | 0 | Diagnosemanifest enthält CRC-/Hash-/Schema-/Status-/Count-Angaben zur technischen Anlage. |
| `upload_to_drive.py` | 286 → 348 | 65 | 3 | Neuer Fünfteilbericht nur mit gültiger Anlage und passendem SHA-256; Legacy-Upload bleibt rückwärtskompatibel. Anlage wird vor dem Bericht hochgeladen. |
| `tests/test_trading_radar_diagnostics.py` | 145 → 168 | 23 | 0 | Testet Anlage-Status, Counts und SHA-256 im Diagnosemanifest. |
| `tests/test_trading_radar_failure_chain_integration.py` | 776 → 777 | 4 | 3 | Makrophasenposition und Vorrang der neuen Fünfteilstruktur gegenüber alten Kapitelnummern abgesichert. |
| `trading_radar_five_part.py` | neu: 1.267 | 1.267 | 0 | Neue technische Anlage, Manifest, Hash-/Vollständigkeitsprüfung, Positionsabgleich, Handelstagsauswahl, Fünfteil-Renderer und Berichtsnachweis für die 168er-Gruppe. |
| `tests/test_trading_radar_five_part.py` | neu: 355 | 355 | 0 | Neue Tests für Anlage, 168er-Nachweis, Duplikate, 167er-Negativfall, Positionen, Event-Marker, Fünfteilstruktur und Upload-Gates. |

Keine Datei wurde gelöscht. Die vollständige Patchdatei dokumentiert jede geänderte/neu hinzugefügte Zeile.

## 4. Geschützte Dateien und unveränderte Fachlogik

Die folgenden Dateien sind nicht Bestandteil des ZIP-Deltas und wurden im angewendeten Arbeitsbaum byteidentisch zum geprüften GitHub-Stand belassen:

- `makro_szenario.py` – Git-Blob-SHA `a56036bdae2173e1253ae567b81b4dec719f09c7`.
- `.github/workflows/main.yml` – Git-Blob-SHA `ee262988aa499913924683b774c4742bbbc60c54`.
- `trading_radar_szenarien.py` – nicht geändert.
- `legacy_trading_radar_data_contract_snapshot.py` – nicht geändert.

Nicht verändert wurden Scanner-/Kandidatenuniversum, Ranking, CRV, Einstieg, Setup-Qualifikation, Stop-/TP-Logik, Positionsmanagement, Portfolio-/Risikoregeln, OHLCV-Datenquellen und operative Gates. Es wurde kein Produktions-Hauptlauf gestartet und kein GitHub-Schreibzugriff ausgeführt.

## 5. Regression und technische Prüfungen

Regressionen wurden auf einem vollständigen Checkout des geprüften GitHub-Baselines ausgeführt, anschließend wurden die ZIP-Dateien darübergelegt. Unveränderte Abhängigkeiten wurden aus genau diesem Baseline-Checkout verwendet.

| Regressionstestgruppe | Ergebnis |
|---|---:|
| Fünfteil, Failure-Chain und Diagnostik | 37 passed, 10 subtests |
| Report-Gate | 193 passed, 11 subtests |
| Market-First | 169 passed |
| Drive-Upload-Gate | 1 passed |
| **Summe nach letzter Korrektur** | **400 passed, 21 subtests** |

Zusätzlich: `py_compile` für alle geänderten Python-Dateien; ZIP-Patch-Anwendung auf die verifizierte GitHub-Baseline (`git apply --check` PASS); reale Anlagenvalidierung mit dem Tagesbericht und den bereitgestellten Positions-/Trade-Story-Quellen: 168/168 Berichtsnachweise, 168 eindeutige Setup-IDs, Manifest `COMPLETE`, `validate_technical_annex` ohne Befunde. Die vollständige Repository-Test-Suite wurde nicht ausgeführt.

## 6. Separater Befund am vorhandenen Tagesbericht

Der vorhandene Tagesbericht enthält keinen strukturierten `TRADING_RADAR_THESEN_JSON`-Block. Beim Test des Renderers am vorhandenen Bericht bleibt deshalb genau dieser Befund bestehen: `Abschnitt 3 muss genau einen strukturierten TRADING_RADAR_THESEN_JSON-Block enthalten`.

Das ist **kein 168er-Datenproblem**. Der Code lässt diese Prüfung bewusst bestehen und darf den JSON-Block nicht aus unvollständiger Prosa erfinden. Der nächste echte Lauf muss den strukturierten Thesenblock valide liefern bzw. deterministisch aus vollständig vorhandenen, expliziten Daten bilden; andernfalls bleibt der Bericht `NICHT_FINAL`.

## 7. Freigabestatus

- Gezielte Regression: **PASS**.
- 168er-NICHT-HANDELBAR-Vollständigkeitsnachweis: **PASS**.
- Technische Anlage mit den bereitgestellten realen Positions-/Trade-Story-Quellen: **COMPLETE / PASS**.
- Vollständige Repository-Test-Suite: nicht ausgeführt.
- Produktions-Hauptlauf: nicht ausgeführt.
- GitHub: unverändert; ZIP ist ein lokales Änderungspaket.
