# Forensisches Prüfprotokoll – Metric-Snapshot / Struktur-Retry

## Ergebnis

**Freigabe der vier geänderten Dateien: bestanden.**  
Die ZIP wurde gegen den exakten Ausgangsstand von GitHub `main` geprüft. Es wurden vier Dateien geändert; keine Änderung an Produktionsvalidatoren, Datenmodellen, Workflows oder Handelslogik.

Die Prüfung wurde iterativ ergänzt: Im Retry-Prompt wurde zusätzlich klargestellt, dass bestehende Thesen-IDs ihren Snapshot nicht neu ausgeben oder aktualisieren dürfen. Der dazugehörige Prompt-Vertragstest prüft diese Regel.

## GitHub-Basis und Versionsabgleich

- Repository: `joergneuber/Sektor-Analyse`
- geprüfter GitHub-Stand: `main`, Commit `11770ac5fafebb3ed1b4f5b423d1dc6c50cecbaa` (`Add files via upload`, 14.12.2026)
- Basis-ZIP: vom Nutzer bereitgestelltes `Sektor-Analyse-main.zip`
- Die fünf relevanten Ausgangsdateien wurden anhand Git-Blob-SHA-1 mit GitHub `main` abgeglichen; alle fünf waren bytegenau identisch:
  - `Trading_Radar_Alleinauswertung.py`
  - `trading_radar_thesen.py`
  - `tests/test_trading_radar_20261102_regressions.py`
  - `tests/test_trading_radar_m01_m09_fixes.py`
  - `tests/test_trading_radar_run430071_regressions.py`
- Das Korrekturpaket enthält nur die vier geänderten Dateien plus Forensikunterlagen. `trading_radar_thesen.py` bleibt unverändert und ist nicht im Paket enthalten.
- GitHub wurde ausschließlich lesend verwendet. Es wurden keine Dateien, Branches oder Workflows auf GitHub verändert.

Die exakten Git-Blob-SHAs vor/nach Änderung stehen in `GIT_BLOB_SHAS.txt`. Der vollständige Unified Diff steht in `DIFF_GITHUB_MAIN_TO_PATCH.diff`.

## Vollständiger Änderungsumfang und Wirkungen

### 1. `Trading_Radar_Alleinauswertung.py`

**Änderung:** Nur der begrenzte Prompt `Trading-Radar-Thesenregister-Struktur-Retry` wurde erweitert.

- Das JSON-Schema enthält jetzt `metric_snapshot` mit Kennzahl, `value`, `unit`, `source` und `data_cutoff`.
- Jede neue `thesis_id` muss mindestens eine quellengebundene Kennzahl liefern.
- `value=null` ist nur zulässig, wenn der Wert in den bereitgestellten Fakten ausdrücklich nicht verfügbar ist.
- Einheit, Quelle und ISO-Datenstichtag bleiben Pflichtfelder; es dürfen keine Kennzahl, Quelle, Einheit oder Zeitangabe erfunden werden.
- Für eine bereits im Register vorhandene `thesis_id` darf der Retry `metric_snapshot` **nicht neu ausgeben oder aktualisieren**. Der persistierte Snapshot wird unverändert übernommen.

**Wirkung:** Der Retry erfüllt denselben Snapshot-Vertrag wie der Hauptprompt und kann neue Thesen nicht mehr ohne Snapshot an den Lifecycle-Validator übergeben. Gleichzeitig wird verhindert, dass eine Retry-Antwort bestehende Snapshot-Daten versehentlich überschreibt.

**Nicht verändert:** Hauptprompt, Retry-Aufrufbegrenzung, Retry-Modellwahl, Lifecycle-Validator, Persistenz, Status-/Archivregeln, Berichtserzeugung und Trading-Logik.

### 2. `tests/test_trading_radar_20261102_regressions.py`

**Änderung:** Im historischen Run-1270-Regressionstest erhalten beide synthetisch aufgebauten Thesen einen expliziten Snapshot-Eintrag mit `value=null`.

**Wirkung:** Der Test dokumentiert, dass die historische Fixture keine separat rekonstruierbare Kennzahl enthält. Er erfindet keinen Zahlenwert und erfüllt dennoch den technischen Snapshot-Vertrag für neue Test-IDs.

**Originalfixture:** unverändert.

### 3. `tests/test_trading_radar_m01_m09_fixes.py`

**Änderungen:**
- Der Baseline-Missing-Test erhält einen expliziten `null`-Snapshot mit synthetischer Test-Provenienz.
- Der Prompt-Vertragstest prüft jetzt zusätzlich die Snapshot-Pflicht und das Verbot, Snapshots bestehender IDs neu auszugeben oder zu aktualisieren.
- Der Retry-Test enthält für seine synthetische neue These die beiden im Testbericht genannten Beobachtungen XLE 3M `+19,81 %` und XLP 3M `+6,07 %`, jeweils mit Einheit, Fixture-Quelle und Datenstichtag.

**Wirkung:** Die Testfälle entsprechen dem aktiven Produktionsvalidator. Die Zahlen werden nur als explizite Test-Berichtsfakten verwendet; sie werden nicht als Live-Marktdaten ausgegeben.

### 4. `tests/test_trading_radar_run430071_regressions.py`

**Änderungen:**
- `json` und `re` werden importiert.
- Der Test ergänzt den aus der Fixture gelesenen JSON-Payload im Arbeitsspeicher um ISM PMI `55,5` und US-10Y `4,90 %` mit Fixture-Provenienz.
- Nur der in-memory Report wird für den Test angepasst; die Originalfixture auf der Festplatte bleibt unverändert.

**Wirkung:** Der generische JSON-Fence-Test prüft die Registerpersistenz unter dem neuen Snapshot-Vertrag, ohne Produktionsvalidierung abzuschwächen oder Fixture-Quelldaten zu verändern.

## Byte-/Dateiebene und Zeilen-Diff

- Vier Python-Dateien geändert.
- Netto: 65 hinzugefügte und 1 entfernte Diff-Zeile.
- Keine Datei gelöscht oder umbenannt.
- UTF-8-Dekodierung aller vier Dateien erfolgreich.
- Alle vier Dateien enden mit Newline.
- Keine Zeilen mit nachgestellten Leerzeichen oder Tabs.
- Vollständige Datei-Diffs und Git-Blob-SHAs sind beigefügt.
- ZIP-Integrität: `unzip -t` ohne Fehler.
- SHA-256-Prüfsummen aller Paketdateien wurden geprüft.

## Struktur, Semantik und Regressionen

- Keine Funktion, Klasse, Importstruktur oder Kontrollflusslogik der Produktion geändert.
- Keine Änderungen an `trading_radar_thesen.py`; der bestehende Validator bleibt strikt.
- Keine Lockerung von Snapshot-Pflicht, Quellenbindung, Datums-/Zeitzonenprüfung oder Archivschutz.
- Keine Änderung an Workflows, Datenmodellen, Scannerregeln, CRV, Entry-/Exit-Regeln oder Positionsmanagement.
- Bestehende IDs behalten ihren gespeicherten Snapshot; neue IDs benötigen einen Snapshot.
- Die vier Fehler aus GitHub Actions Run `49350547919` werden durch die angepassten Testdaten bzw. den erweiterten Retry-Vertrag adressiert.

## Testläufe

Auf dem lokalen Vollprojekt, dessen relevante Ausgangsdateien bytegenau mit GitHub `main` übereinstimmten und auf das die ZIP-Dateien angewendet wurden:

- `compileall` der vier geänderten Python-Dateien: **bestanden**
- `tests/test_trading_radar_20261102_regressions.py`: **36 bestanden**
- `tests/test_trading_radar_m01_m09_fixes.py`: **107 bestanden**
- `tests/test_trading_radar_run430071_regressions.py`: **29 bestanden**
- `tests/test_trading_radar_thesen.py`: **62 bestanden**
- `tests/test_bitcoin_edelmetall_sections.py`: **3 bestanden**
- Kombinierter fokussierter Lauf aus den ersten beiden Dateien, dem betroffenen Run-430071-Test und `test_trading_radar_thesen.py`: **206 bestanden**
- Die drei geänderten Testdateien liefen einzeln vollständig mit `-W error` erfolgreich: **172 bestanden**.

Ein vollständiger Gesamtlauf aller Repository-Tests konnte in dieser Ausführungsumgebung nicht bis zum Ende abgeschlossen werden; der Prozess wurde durch das Laufzeitlimit beendet. Daher wird kein vollständig grüner Gesamtlauf behauptet. Die vier zuvor in GitHub Actions fehlgeschlagenen Tests wurden gezielt ausgeführt und bestanden. Die lokale Python-Version war 3.13.5; der GitHub-Workflow verwendet Python 3.12.

## Abschließende Bewertung

**Die vier Dateien sind auf Basis des geprüften GitHub-Stands technisch und semantisch freigegeben.**  
Die Änderungen beheben den unvollständigen Struktur-Retry und aktualisieren die betroffenen historischen Testfälle, ohne die Produktionsvalidierung zu umgehen. Der vollständige Diff, SHA-Informationen und Prüfsummen liegen im Paket bei.

GitHub-Upload und Merge bleiben dem Nutzer vorbehalten.
