# B4 – Forensischer Abschlussbericht zum Trading-Radar-Vorberichtvergleich

**Status: KORRIGIERT UND ERNEUT GEPRÜFT – GitHub unverändert**

## 1. Prüfgrundlage und exakter GitHub-Abgleich

- Repository: `joergneuber/Sektor-Analyse`
- Branch: `main`
- Aktueller GitHub-Commit bei der erneuten Abfrage: `8196c5121e6dcba630fd251be71c6ecbd83c3e44`
- Commit-Zeit: `2026-12-02T04:47:26Z`
- Die Branch-Abfrage während dieser Prüfung ergab weiterhin denselben Commit.
- Die unveränderte `Trading_Radar_Alleinauswertung.py` aus dem Projekt-ZIP hat den Git-Blob `a7ae6f8c14db15212fe9ad9a6ff8aac6666a59ad`. Dieser stimmt mit dem im GitHub-Patch-Basisindex ausgewiesenen Blob überein.
- Der korrigierte Produktionsstand hat den Git-Blob `6b49706da3f78d87d593c73cbc0430771e7e7fd3`.

Die Produktionsdatei wurde nicht nur mit einem oberflächlichen Diff verglichen: Der neue Produktionspatch wurde gegen den exakten Basisstand angewendet. Danach wurde die erzeugte Datei bytegenau mit der Produktionsdatei im korrigierten Paket verglichen. Dasselbe wurde mit der neuen Testdatei durchgeführt.

## 2. Ergebnis der Prüfung des eingereichten FINAL-ZIPs

Das eingereichte ZIP war formal lesbar und seine damalige SHA-256-Liste stimmte mit den damaligen ZIP-Inhalten überein. Es enthielt aber weitere semantische und technische Fehler, die durch die bisherigen 26 B4-Tests nicht abgedeckt waren.

### 2.1 Fehler: ISM-Hauptwert verdeckte neue Teilindikatoren

**Fundstelle:** `vergleiche_trading_radar_vorberichte()`

Die bisherige Logik stufte eine Aussage als UNVERÄNDERT ein, sobald die erkannte Hauptkennzahl und ihr Wert gleich waren. Sie berücksichtigte nicht ausreichend, ob die Aussage im neuen Bericht zusätzliche Messwerte enthielt.

Konkreter Nachweis aus den beiden gelieferten Originalberichten:

- Vorbericht 30.11.: ISM Manufacturing PMI 55,5; New Orders 55,5; Production 59,0.
- Bericht 01.12.: ISM Manufacturing PMI 55,5; New Orders 55,5; Prices 75,2.
- `Prices 75.2` ist im vollständigen Vorbericht nicht enthalten.

**Korrektur:** Für gepaarte Aussagen wird neben dem Hauptkennzahlanker die vollständige normalisierte Zahlenbasis verglichen. Zusätzliche oder abweichende Zahlen führen nicht mehr allein wegen eines unveränderten Hauptwerts zu UNVERÄNDERT. Bei der Prüfung von Kennzahlen außerhalb der Delta-Liste wird der passende Kennzahlkontext im Vorbericht berücksichtigt, nicht irgendeine zufällige Zahl an anderer Stelle im Dokument.

**Wirkung:** Der ISM-Satz wird als GEÄNDERT eingeordnet. Das bedeutet ausdrücklich nicht, dass der PMI-Wert selbst gestiegen ist: Der PMI bleibt 55,5; geändert ist die zusammengefasste Aussage durch den neu aufgenommenen Prices-Teilindex 75,2.

### 2.2 Fehler: GEÄNDERT-Gate war auf wenige Kennzahlen begrenzt

**Fundstelle:** `_pruefe_trading_radar_vorberichtsausgabe()`

Die vorherige Prüfung konnte GEÄNDERT nur dann akzeptieren, wenn die Aussage zu einem der wenigen hart codierten Kennzahlanker passte. Andere reale Kennzahländerungen, beispielsweise VIX, CPI oder weitere Makro-/Marktwerte, konnten trotz belegtem Vorher-/Nachher-Wert abgelehnt werden.

**Korrektur:**
- Vorher- und Nachher-Belege werden gegen die jeweils zugehörige Originalaussage geprüft.
- Zahlen müssen in der jeweiligen Originalaussage vorkommen.
- Bei bekannten Hauptkennzahlen wird zusätzlich der Kennzahltyp und der Hauptwert geprüft.
- Für andere Kennzahlen werden ebenfalls belegte Zahlen oder belegte Textbestandteile akzeptiert; sie sind nicht mehr pauschal ausgeschlossen.
- Unterschiedliche erkannte Hauptkennzahltypen werden nicht aufgrund allgemeiner Textähnlichkeit miteinander gepaart.

**Wirkung:** Der Gate-Mechanismus bleibt fail-closed, ist aber nicht mehr unnötig auf vier Kennzahlen beschränkt. Ein erfundener Vorher-/Nachher-Wert wird weiterhin abgelehnt.

### 2.3 Fehler: Ohne Vorbericht konnten unklassifizierte Delta-Aussagen durchgehen

**Fundstelle:** `_pruefe_trading_radar_vorberichtsausgabe()`

Die bisherige Prüfung verbot ohne gültigen Vorgänger zwar `[NEU]`, `[GEÄNDERT]`, `[UNVERÄNDERT]` und `ENTFALLEN`, ließ aber eine nummerierte, unklassifizierte Veränderungsaussage zu.

**Korrektur:** Ohne gültigen Vorgänger muss die Delta-Liste leer sein. Jede nummerierte Aussage in diesem Block führt zu einem Gate-Fehler. Der Status muss genau einmal `Vorberichtvergleich: NICHT VERIFIZIERBAR` lauten.

**Wirkung:** Ein Bericht kann ohne Vergleichsbasis keine scheinbar belegten Veränderungen ausgeben und dennoch FINAL werden.

### 2.4 Fehler: Formatprüfung akzeptierte doppelte oder falsch angeordnete Abschnitte

**Fundstelle:** `_trading_radar_vorbericht_text_gueltig()`

Die vorherige Prüfung suchte lediglich nach dem Vorhandensein der erforderlichen Abschnittsüberschriften. Doppelte oder falsch angeordnete Abschnitte konnten deshalb als gültiger Vorgänger gelten.

**Korrektur:** Alle acht Trading-Radar-Abschnitte müssen jeweils genau einmal und in der richtigen Reihenfolge vorhanden sein.

**Wirkung:** Ein Dateiinhalt mit passendem Dateinamen, aber unvollständiger, doppelter oder falsch sortierter Struktur wird nicht als Vergleichsbasis akzeptiert.

### 2.5 Verpackungsfehler: Testdatei in zwei Patches enthalten

Im eingereichten ZIP fügte der große Produktionspatch bereits die neue Testdatei hinzu; zusätzlich enthielt der separate Testpatch dieselbe neue Datei. Bei Anwendung beider Patches wäre die zweite Anwendung nicht mehr sauber möglich gewesen.

**Korrektur:** Die Patches sind jetzt strikt getrennt:
1. Produktionspatch ändert nur `Trading_Radar_Alleinauswertung.py`.
2. Testpatch fügt nur `tests/test_trading_radar_predecessor.py` hinzu.

Die README beschreibt die korrekte Reihenfolge.

## 3. Vollständiges Diff-Inventar und Wirkung

Der vollständige zeilenweise Git-Diff ist im Paket enthalten. Er umfasst 13 Produktions-Hunks. Die folgende Liste beschreibt jeden Hunk und seine Wirkung.

| Nr. | Datei / Bereich | Änderung | Wirkung |
|---:|---|---|---|
| 1 | `Trading_Radar_Alleinauswertung.py`, Importbereich | `difflib` ergänzt | Ähnlichkeitsvergleich für Aussagen; keine zusätzliche externe Abhängigkeit. |
| 2 | `DATEIMUSTER` | Neuer Schlüssel `Letzter_Trading_Radar(...).txt` für `Trading_Radar(*).txt`; Legacy-Schlüssel `Letzte_Auswertung(...).txt` bleibt bestehen | Der eigenständige Radar-Lauf bekommt den tatsächlich versendeten Berichtstyp als Vorgänger; Legacy-Dateien bleiben getrennt. |
| 3 | Neuer Vorbericht-Selektor und Parser, ca. Zeilen 1687–2142 | Datumsextraktion, Inhaltsvalidierung, lokale Kandidaten, Drive-Paginierung, Delta-Extraktion, Kennzahl- und Zahlenvergleich | Nur exakte `Trading_Radar(YYYY-MM-DD).txt`-Dateien vor dem heutigen Datum sind Kandidaten. Drive wird vollständig paginiert; Sortierung erfolgt nach Berichtsdatum statt `modifiedTime`. Ungültige Inhalte werden verworfen. |
| 4 | Neuer Ausgabe-Status und Vorbericht-Gate, ca. Zeilen 2143–2415 | Statusinjektion, Statusprüfung, Klassifikationsprüfung, Vorher-/Nachher-Prüfung, ENTFALLEN-Abgleich | Ohne Vorgänger keine Delta-Behauptungen; mit Vorgänger werden Kategorien und Belege deterministisch geprüft. Gate-Fehler blockieren FINAL. |
| 5 | `sammle_eingabedateien()`, ca. Zeilen 2499–2571 | Radar-only-Modus lädt `Trading_Radar`; Legacy-Modus lädt weiterhin `Auswertung` | Keine Verwechslung der beiden Berichtstypen. Im Radar-Modus wird `Auswertung(...)` nicht als Ersatz verwendet. |
| 6 | Ausschlussmenge für Analyse-Uploads, ca. Zeile 5494 | `Letzter_Trading_Radar(...).txt` ergänzt | Der Vorgänger wird nicht als beliebige Rohquelle doppelt an die Synthese übergeben. |
| 7 | Ausschlussmenge für Final-Handoff, ca. Zeile 5526 | `Letzter_Trading_Radar(...).txt` ergänzt | Verhindert zirkuläre Einspeisung des Vorberichts als aktuelle Quelle. |
| 8 | `_gemini_trading_radar_eigenstaendig()`, ca. Zeilen 6415–6417 | Beide Vorbericht-Schlüssel werden aus der normalen Quellschleife ausgeschlossen | Der Trading-Radar-Vorbericht wird ausschließlich über den dedizierten `ALTBERICHT`-Block übergeben. |
| 9 | Prompt Abschnitt 1, ca. Zeile 6453 | Trading-Radar-spezifischer Vorberichtvergleich; Kategorien NEU/GEÄNDERT/UNVERÄNDERT; Vorher-/Nachher-Format; ENTFALLEN-Liste; NICHT VERIFIZIERBAR | Das Modell erhält klare Vergleichsregeln. Unveränderte Kennzahlen dürfen nicht als Veränderung dargestellt werden. |
| 10 | `ALTBERICHT`-Label, ca. Zeile 6520 | Beschränkt den Altbericht ausdrücklich auf den letzten gültigen Trading-Radar-Bericht | Keine Vermischung mit `Auswertung`, Thesenregister oder Langzeithistorie. |
| 11 | `gemini_auswertung_starten()`, ca. Zeilen 7092–7109 | Verifizierter Vorbericht wird mit Dateiname und Status in den dedizierten Altbericht-Kontext gesetzt; sonst NICHT VERIFIZIERBAR | Gemini erhält genau die zuvor ausgewählte Vergleichsdatei oder eine explizite Nichtverifizierbarkeit. |
| 12 | `speichere_ergebnis()`, ca. Zeilen 22388–22400 | Vorbericht-Gate wird in die Validierungsfehler aufgenommen, bevor FINAL/NICHT_FINAL bestimmt wird | Unbelegte oder fehlerhaft klassifizierte Deltas verhindern die fachliche Freigabe. |
| 13 | `speichere_ergebnis()`, ca. Zeilen 22446–22463 | Deterministischer Vergleich wird im Laufprotokoll mit Kategorienanzahl protokolliert | Nachvollziehbarer Audit-Ausgang; ändert den Berichtinhalt nicht und ersetzt nicht den separaten Thesenregistervergleich. |

### Umfang der Änderungen

- Produktionsdatei: 785 hinzugefügte und 29 entfernte Zeilen.
- Neue Testdatei: 544 hinzugefügte Zeilen.
- Geänderte Projektdateien: genau zwei.
- `trading_radar_thesen.py`, `send_mail.py`, `upload_to_drive.py`, `.github/workflows/main.yml` und andere Projektdateien bleiben unverändert.

## 4. Ergebnis mit den beiden Originalberichten

Geprüft wurden:
- `Trading_Radar(2026-11-30).txt`
- `Trading_Radar(2026-12-01)(1).txt` (der Upload-Suffix `(1)` ist nur der lokale Uploadname; der Berichtinhalt ist maßgeblich).

Der Vergleich ergab:

| Kategorie | Anzahl | Inhalt |
|---|---:|---|
| NEU | 1 | CME-FedWatch-Wahrscheinlichkeit 98,40 % für das FOMC-Meeting 09.12.2026 |
| GEÄNDERT | 2 | ISM-Aussage mit neuem Prices-Teilindex 75,2; nominale 10Y-Rendite 4,85 → 4,94 % mit Realzinskontext |
| UNVERÄNDERT | 1 | Fed Funds Effective Rate 3,88 % |
| ENTFALLEN | 2 | CPI-/Core-CPI-Delta-Aussage; VIX-/Marktbreiten-Delta-Aussage |

Die ENTFALLEN-Klassifikation bedeutet ausschließlich, dass die Aussage nicht mehr in der aktuellen Executive-Delta-Liste steht. Sie behauptet nicht, dass die betreffenden Daten aus dem gesamten Bericht verschwunden sind.

Der separat gespeicherte Thesenregistervergleich wurde nicht verändert.

## 5. Byte-, Patch- und Vollständigkeitsprüfung

- Die SHA-256-Prüfsummen sämtlicher Paketdateien stehen in `SHA256SUMS.txt`.
- Der Produktionspatch enthält nur die Produktionsdatei.
- Der Testpatch enthält nur die Testdatei.
- `git apply --check` für beide Patches erfolgreich.
- Beide Patches wurden nacheinander auf einer frischen Kopie des exakten Basisstands angewendet.
- Danach waren Produktionsdatei und Testdatei bytegenau identisch mit den Paketdateien.
- `git diff --check` erfolgreich.
- Beide Python-Dateien erfolgreich kompiliert (`compile()` und `compileall`).
- Keine unbeabsichtigten Änderungen an weiteren Projektdateien im Änderungspaket.

## 6. Tests

Alle folgenden gezielten Tests liefen erfolgreich:

| Testmodul | Ergebnis |
|---|---:|
| `tests/test_trading_radar_predecessor.py` | 28 passed |
| `tests/test_trading_radar_thesen.py` | 44 passed |
| `tests/test_trading_radar_report_gate.py` | 157 passed, 11 subtests |
| `tests/test_trading_radar_market_first.py` | 145 passed |
| `tests/test_trading_radar_failure_contract.py` | 33 passed, 11 subtests |
| `tests/test_trading_radar_data_contract.py` | 45 passed, 19 subtests |
| `tests/test_trading_radar_failure_chain_integration.py` | 16 passed, 10 subtests |
| `tests/test_trading_radar_report_gate_regressions.py` | 4 passed |
| **Summe** | **472 passed, 51 subtests passed** |

Die 28 B4-Tests decken unter anderem fehlenden Vorbericht, identische Berichte, Formatvarianten, geänderte Kennzahlen, zusätzliche Teilindikatoren, beschädigte Dateien, Drive-Paginierung, mehrere Kandidaten, Drive-Ausfälle, lokale/Drive-Priorisierung, Legacy-Trennung, fehlende Vorher-/Nachher-Belege, doppelte Statusmarker, fehlende Entfallen-Aussagen, unzulässige NEU-Klassifikation, doppelte Aussagen sowie doppelte/falsch angeordnete Abschnittsüberschriften ab.

**Einschränkungen:** Die vollständige projektweite Testsuite wurde nicht ausgeführt. Es gab keinen produktiven Google-Drive-Download und keinen Gemini-API-Aufruf; Drive-Verhalten wurde über Tests/Mocks geprüft. Bei den Python-Testläufen erschien zusätzlich eine nicht blockierende Spreadsheet-Runtime-Warmup-Warnung aus der Testumgebung; die jeweiligen pytest-Prozesse endeten mit Exitcode 0.

## 7. GitHub-Schreibschutz

Es wurden keinerlei GitHub-Schreibaktionen vorgenommen: kein Commit, Push, PR, Branch, Workflow-Dispatch oder Datei-Upload. Der geprüfte GitHub-Commit blieb `8196c5121e6dcba630fd251be71c6ecbd83c3e44`.

## 8. Freigabeempfehlung

Das ursprünglich eingereichte ZIP ist durch dieses korrigierte Paket ersetzt. Für die Übernahme ausschließlich die zwei Projektdateien aus diesem Paket verwenden oder die beiden getrennten Patches in der README-Reihenfolge anwenden.

Die Korrekturen und die beschriebenen gezielten Regressionstests sind bestanden. Die produktive Google-Drive-/Gemini-Laufzeit bleibt bis zu deinem eigenen Upload und einem nachfolgenden realen Workflow-Lauf ungetestet.


## 9. Zusätzliche Prüfung der erneut eingereichten ZIP-Anlage (02.12.2026, 10:28 MEZ)

Die in diesem Prüfschritt erneut hochgeladene Datei `B4_Trading_Radar_Vorbericht_FINAL_KORRIGIERT_2026-12-02(1).zip` war technisch unvollständig. Sie begann mit einer gültigen ZIP-Lokaldatei-Signatur (`PK\\x03\\x04`), enthielt jedoch kein ZIP-End-of-Central-Directory. Die Datei endete innerhalb des komprimierten Datenstroms von `Trading_Radar_Alleinauswertung.py`; die Produktionsdatei war damit unvollständig, und Testdatei sowie ZIP-Verzeichnis fehlten. Die Anlage ließ sich daher nicht regulär öffnen.

Die fünf vollständig vorhandenen Einträge (Forensikbericht, Produktionspatch, Testpatch, README und Prüfsummenliste) wurden einzeln aus den ZIP-Lokaleinträgen rekonstruiert. Ihre CRC32-Prüfungen waren erfolgreich; ihre SHA-256-Werte stimmten mit den im Archiv enthaltenen Prüfsummen überein. Insbesondere stimmten die Patch- und Manifest-Hashes mit dem zuvor dokumentierten korrigierten Stand überein.

Die vollständige Produktionsdatei und Testdatei wurden anschließend reproduzierbar aus dem exakten GitHub-Basisstand `8196c5121e6dcba630fd251be71c6ecbd83c3e44` erzeugt, indem zuerst der Produktionspatch und danach der separate Testpatch angewendet wurden. Die resultierenden SHA-256-Werte stimmen mit dem Manifest überein:
- `Trading_Radar_Alleinauswertung.py`: `69e487e42104b1bd9e9a38cd25c17bc8e00534fded65cb35028101eb8a8667de`
- `tests/test_trading_radar_predecessor.py`: `6fc6e19b066686d649010d6a6c029588332d360ee8f556fedb93a52c61a499d8`

Das korrigierte ZIP wurde neu gepackt und anschließend mit `ZipFile.testzip()` geprüft; das Ergebnis war `None` (keine beschädigten ZIP-Einträge). Alle sechs Nutzdateien wurden erneut gegen `SHA256SUMS.txt` geprüft und stimmten überein. Diese zusätzliche Korrektur betrifft ausschließlich die Verpackung/Übermittlung. Der geprüfte Produktionscode und die Testdatei entsprechen bytegenau dem durch die Patches reproduzierten Stand; es wurde keine weitere Codeänderung vorgenommen.
