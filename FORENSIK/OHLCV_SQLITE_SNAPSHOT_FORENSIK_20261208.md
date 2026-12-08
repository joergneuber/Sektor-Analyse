# Abschließender Forensikbericht – OHLCV SQLite Snapshot

**Datum:** 08.12.2026  
**Repository:** `joergneuber/Sektor-Analyse`  
**Branch:** `main`  
**Untersuchungs-Commit:** `7a10236c961d26edd1e89bff1a328a94696ffab8`  
**Workflow:** `OHLCV SQLite One-Shot Snapshot-Forensik (read-only)`  
**Workflow-Datei:** `.github/workflows/diagnose_ohlcv_snapshot_once.yml`  
**Diagnoseskript:** `scripts/diagnose_ohlcv_snapshot_once.py`  
**Run-ID:** `48006038955`  
**Job-ID:** `147272378093`  
**Abschluss:** `completed / success`  
**Artifact:** `ohlcv-one-shot-snapshot-forensics-48006038955`  
**Artifact-ID:** `16143438355`  
**Artifact-SHA-256:** `8e237cc1dcd774cb465029a6648619ef30191a69d1d502b0a00c914efd7149f1`

## 1. Auftrag und Untersuchungsgrenzen

Ziel war ein einmaliger, read-only ausgeführter Beweislauf zur Eingrenzung der Abweichungen zwischen SQLite-Dateihashes und gespeicherter End-Evidence. Untersucht wurden:

- zwei archivierte historische OHLCV-Release-Bundles einschließlich Bundle-Manifesten;
- SHA-256, Dateigröße, SQLite-Metadaten, WAL-/SHM-Zustand und logische Inhaltsfingerprints vor und nach einem erneuten SQLite-Backup;
- ein kontrollierter WAL-Reproduktionsfall auf einer isolierten temporären Kopie;
- der Vergleich der in den damaligen End-Evidence-Dateien gespeicherten Datenbank-Fingerprints mit den Hashes der archivierten Bundle-Datenbanken.

Der Workflow änderte weder Produktionsdaten noch Handelslogik oder Produktions-Gates. Schreiboperationen des WAL-Reproduktionsfalls fanden ausschließlich auf einer isolierten temporären Kopie statt.

**Beweisgrenze:** Die ursprüngliche Pre-Backup-Workspace-Datenbank sowie deren damalige WAL-/SHM-Dateien aus den historischen Produktionsläufen wurden nicht archiviert. Deshalb kann der Lauf den damaligen exakten physischen Zustand und den historischen Entstehungszeitpunkt der Hashabweichung nicht rückwirkend beweisen. Die End-Evidence-Hashes werden mit den archivierten Bundle-Manifesten verglichen; Backup- und WAL-Mechanismus werden auf archivierten bzw. isolierten Kopien reproduziert.

## 2. Ergebnisübersicht

| Prüfpunkt | Ergebnis | Aussagekraft |
|---|---|---|
| Release-Bundle-Integrität | Beide ZIP-Bundles und deren Datenbank-Manifeste erfolgreich geprüft | Die untersuchten archivierten Dateien stimmen mit den jeweiligen Release-Manifesten überein |
| Quelldatei vor/nach SQLite-Backup | SHA-256 und Größe unverändert, in beiden Bundle-Fällen | Kein physischer Schreibeffekt der Backup-API auf die untersuchte Quelldatei beobachtet |
| Quelle vs. Snapshot (archivierte Bundles) | SHA-256 und logische Fingerprints identisch | Byte- und Inhaltsgleichheit in beiden konkreten Fällen |
| SQLite-Integrität | `integrity_check = ok`, keine Foreign-Key-Verletzungen | Die geprüften Datenbanken/Snapshots bestehen diese Integritätsprüfungen |
| Kontrollierter WAL-Fall | Hauptdatei unverändert; WAL unverändert; SHM-Hash verändert | WAL-/SHM-Zustand kann sich unterscheiden, ohne dass sich der logische Quelldatenbestand ändert |
| WAL-Snapshot | Physischer Hash weicht von der Hauptdatei ab; logische Daten einschließlich bestätigter WAL-Änderung enthalten | Physische Byte-Gleichheit ist kein geeigneter alleiniger Inhaltsgleichheitsnachweis bei WAL |
| Historische End-Evidence | Beide gespeicherten Hashes weichen vom jeweiligen Bundle-Manifest-Hash ab | Ursache und Zeitpunkt bleiben mit den vorhandenen historischen Artefakten unbewiesen |

## 3. Prüfung der archivierten Release-Bundles

### 3.1 Produktionslauf 47881041536

**Bundle:** `historical_ohlcv_bundle_47881041536_1.zip`

| Messwert | Wert |
|---|---|
| Bundle-Manifest SHA-256 | `43434e8355245ab08a10ac4e3a325efd84a3e54efe1f5c1529fe8c696c56cf33` |
| Bundle-Manifest Dateigröße | `1,029,128,192` Bytes |
| End-Evidence SHA-256 | `57a953492b652f7210816443578ae19b03b9ae11986c4b3ecc2da7817491e9de` |
| End-Evidence Dateigröße | `1,029,128,192` Bytes |
| End-Evidence-Zeitstempel | `2026-12-07T18:21:36.383695+00:00` |
| End-Evidence-Hash = Manifest-Hash | **Nein** |
| Quelldatei SHA-256 vor Backup | `43434e8355245ab08a10ac4e3a325efd84a3e54efe1f5c1529fe8c696c56cf33` |
| Quelldatei SHA-256 nach Backup | `43434e8355245ab08a10ac4e3a325efd84a3e54efe1f5c1529fe8c696c56cf33` |
| Snapshot SHA-256 | `43434e8355245ab08a10ac4e3a325efd84a3e54efe1f5c1529fe8c696c56cf33` |
| Quelle/Snapshot bytegleich | **Ja** |
| Quelle/Snapshot logisch gleich | **Ja** |
| SQLite Integrity Check | `ok` |
| Foreign-Key-Verletzungen | `0` |
| Journal-Modus | `wal` |
| WAL | vorhanden, `0` Bytes |
| SHM | vorhanden, `32,768` Bytes |
| Tabellen | `bars`: 6,604,060; `instruments`: 887; `metadata`: 2; `historical_ohlcv_pending_queue_receipts`: 1 |

### 3.2 Produktionslauf 47985786448

**Bundle:** `historical_ohlcv_bundle_47985786448_1.zip`

| Messwert | Wert |
|---|---|
| Bundle-Manifest SHA-256 | `465e7eb55566f38cc4a0e6c655877ef6e906e4e35174291471e6efb36b202bc9` |
| Bundle-Manifest Dateigröße | `1,029,287,936` Bytes |
| End-Evidence SHA-256 | `897e25495c1a253a3d3844e966ffe4936e9375ce3e01b1fbb5bda6ad0b109cd2` |
| End-Evidence Dateigröße | `1,029,287,936` Bytes |
| End-Evidence-Zeitstempel | `2026-12-08T05:05:39.022775+00:00` |
| End-Evidence-Hash = Manifest-Hash | **Nein** |
| Quelldatei SHA-256 vor Backup | `465e7eb55566f38cc4a0e6c655877ef6e906e4e35174291471e6efb36b202bc9` |
| Quelldatei SHA-256 nach Backup | `465e7eb55566f38cc4a0e6c655877ef6e906e4e35174291471e6efb36b202bc9` |
| Snapshot SHA-256 | `465e7eb55566f38cc4a0e6c655877ef6e906e4e35174291471e6efb36b202bc9` |
| Quelle/Snapshot bytegleich | **Ja** |
| Quelle/Snapshot logisch gleich | **Ja** |
| SQLite Integrity Check | `ok` |
| Foreign-Key-Verletzungen | `0` |
| Journal-Modus | `wal` |
| WAL | vorhanden, `0` Bytes |
| SHM | vorhanden, `32,768` Bytes |
| Tabellen | `bars`: 6,604,937; `instruments`: 887; `metadata`: 2; `historical_ohlcv_pending_queue_receipts`: 1 |

**Interpretation beider Fälle:** In den archivierten Release-Bundles war kein aktiver WAL-Inhalt (WAL-Datei jeweils 0 Bytes) enthalten. Der erneute SQLite-Backup-Vorgang ließ den SHA-256 der Quelldatei unverändert; der erzeugte Snapshot war in beiden Fällen byte- und inhaltsgleich zur Quelle. Diese Beobachtung gilt für die untersuchten Bundle-Dateien und beweist nicht rückwirkend den Zustand der nicht archivierten ursprünglichen Produktions-Workspace-Dateien.

## 4. Kontrollierter WAL-Reproduktionsfall

Der Workflow kopierte die erste archivierte Datenbank in ein temporäres Verzeichnis, aktivierte dort WAL-Modus, deaktivierte den automatischen WAL-Checkpoint für den Test und schrieb/commitete einen isolierten Diagnoseeintrag (`forensic_probe`). Die Originaldatei bzw. das Repository wurden dadurch nicht verändert.

### 4.1 Vor und nach Backup

| Element | Vor Backup | Nach Backup | Befund |
|---|---|---|---|
| Hauptdatenbank Größe | `1,029,128,192` Bytes | `1,029,128,192` Bytes | unverändert |
| Hauptdatenbank SHA-256 | `43434e8355245ab08a10ac4e3a325efd84a3e54efe1f5c1529fe8c696c56cf33` | identisch | unverändert |
| WAL Größe | `12,392` Bytes | `12,392` Bytes | unverändert |
| WAL SHA-256 | `f74137a7bb6cb3f28bb896fed2f0cfcd64873d09c52bf5aa471c33cbe3413ddc` | identisch | unverändert |
| SHM Größe | `32,768` Bytes | `32,768` Bytes | unverändert |
| SHM SHA-256 | `2277ee32c89a3fe3585826e63d64ae60f978106ddb0068e993da4d218052aacb` | `160d04620915fc6fd38207912b187a3a38195a0f8b28196f7a61e3c47264844a` | verändert |
| Logischer Quellfingerprint | vor/nach identisch | vor/nach identisch | unverändert |

### 4.2 Snapshot

| Messwert | Wert |
|---|---|
| Snapshot Größe | `1,029,132,288` Bytes |
| Snapshot SHA-256 | `43497d86a6442dcc1afaaf449c85f6c2bb5c4efa5b9bb698a77331b43e457929` |
| Hauptdatei SHA-256 | `43434e8355245ab08a10ac4e3a325efd84a3e54efe1f5c1529fe8c696c56cf33` |
| Snapshot bytegleich zur Hauptdatei | **Nein** |
| Snapshot enthält bestätigte WAL-Daten | **Ja** |
| Snapshot logischer Fingerprint = logischer Stand vor Backup | **Ja** |
| SQLite Integrity Check | `ok` |
| Foreign-Key-Verletzungen | `0` |
| Snapshot WAL | vorhanden, `0` Bytes |

Die logischen Tabellenfingerprints vor/nach Backup und im Snapshot stimmen überein. Dazu gehört der im Test commitete Datensatz in `forensic_probe` (1 Datensatz). Der Snapshot enthält somit die bestätigte WAL-Änderung, obwohl sein physischer SHA-256 von dem der Hauptdatenbankdatei abweicht.

**Befund:** Der Test zeigt konkret, dass bei einer WAL-Datenbank der Hash der Hauptdatei allein den sichtbaren logischen Datenbestand nicht vollständig beschreibt. Die SQLite-Backup-API erzeugte hier einen eigenständigen Snapshot mit anderem physischen Bytebild, aber gleichem logischem Datenstand einschließlich des bestätigten WAL-Inhalts. Das SHM-Hash änderte sich während des Vorgangs; daraus folgt keine Änderung des logischen Datenbestands.

## 5. End-Evidence-Abgleich

Für beide historischen Produktionsläufe wurde der Datenbankeintrag aus `trading_radar_run_evidence_end.json` ausgelesen und mit dem SHA-256 des zugehörigen archivierten Release-Bundles verglichen.

| Produktionslauf | End-Evidence SHA-256 | Bundle-Manifest SHA-256 | Größe gleich? | Hash gleich? |
|---|---|---|---|---|
| `47881041536` | `57a953492b652f7210816443578ae19b03b9ae11986c4b3ecc2da7817491e9de` | `43434e8355245ab08a10ac4e3a325efd84a3e54efe1f5c1529fe8c696c56cf33` | Ja | **Nein** |
| `47985786448` | `897e25495c1a253a3d3844e966ffe4936e9375ce3e01b1fbb5bda6ad0b109cd2` | `465e7eb55566f38cc4a0e6c655877ef6e906e4e35174291471e6efb36b202bc9` | Ja | **Nein** |

Die End-Evidence-Dateigrößen stimmen jeweils mit der Größe des archivierten Bundles überein, die Hashes jedoch nicht. Der One-Shot-Bericht berechnet keine unabhängigen SQLite-Inhaltsfingerprints direkt aus den historischen End-Evidence-Dateien. Deshalb lässt sich aus diesem Vergleich allein weder Dateninhalt-Gleichheit noch Dateninhalt-Ungleichheit der damaligen End-Evidence ableiten.

**Nicht bewiesen:** Ob die historischen Abweichungen durch WAL-/SHM-Zeitpunkt, einen anderen Snapshot-Zeitpunkt, einen anderen Dateiinhalt oder einen Evidence-Erfassungsfehler entstanden sind. Die vorhandenen historischen Originaldateien reichen nicht aus, um diese Ursache nachträglich festzustellen.

## 6. Fachlich korrekte Hash- und Inhaltsbewertung

Für künftige Evidence-Auswertungen sind zwei unterschiedliche Aussagen getrennt zu behandeln:

1. **Physische Dateiidentität:** SHA-256 plus Dateigröße identifizieren eine konkrete Bytefolge. Ein Hash-Mismatch bedeutet, dass die Dateien nicht byteidentisch sind.
2. **Logische SQLite-Inhaltsgleichheit:** Schemaobjekte, Tabellen, Datensatzanzahlen und deterministische Inhaltsfingerprints werden aus einem konsistenten SQLite-Lesezustand berechnet. Übereinstimmung belegt die Gleichheit der auf diese Weise erfassten logischen Inhalte, nicht die Byteidentität der Dateien.

Bei aktivem WAL dürfen Hauptdatenbankdatei, `-wal` und `-shm` nicht isoliert oder ohne Kenntnis des Snapshot-Zeitpunkts interpretiert werden. Der belastbare Nachweis sollte den SQLite-Backup-Snapshot als konkrete Datei hashen und zusätzlich seine logischen Inhaltsfingerprints speichern. Der Hash muss sich eindeutig auf genau die Datei beziehen, die als Snapshot/Evidence archiviert wird.

Ein logischer Fingerprint ist nur so vollständig wie seine Implementierung und sein Datenumfang. Der hier verwendete Fingerprint umfasst Schemaobjekte und Tabellenzeilen; er ersetzt keine Prüfung aller denkbaren SQLite-Dateimetadaten oder externer Dateien.

## 7. Abschließende technische Entscheidung

Auf Grundlage dieses einmaligen Beweislaufs wird festgehalten:

- **Keine Änderung an der Handelslogik.**
- **Keine Änderung am bestehenden Produktions-Gate.**
- **Keine Änderung an der SQLite-Backup-API.**
- **Keine nachträgliche Behauptung**, dass die historische End-Evidence-Abweichung durch WAL verursacht wurde.
- **Keine weitere Testschleife** zu dieser konkreten Fragestellung auf Basis derselben historischen Artefakte.
- Die historische Abweichung bleibt als ungeklärte Beweislücke dokumentiert.

Als mögliche künftige Verbesserung der Evidence-Nachvollziehbarkeit kann bei einer separat beauftragten Änderung unmittelbar nach Snapshot-Erstellung der Snapshot-SHA-256, die Dateigröße, die SQLite-Inhaltsfingerprints sowie der Erfassungszeitpunkt gemeinsam protokolliert werden. Dies ist eine Empfehlung für bessere Beweisführung, keine aus diesem Test abgeleitete Pflichtänderung und wurde mit diesem Lauf nicht umgesetzt.

## 8. Reproduzierbarkeit und Artefaktverweise

- Workflow-Run: https://github.com/joergneuber/Sektor-Analyse/actions/runs/48006038955
- Job: `147272378093`
- Untersuchungs-Commit: `7a10236c961d26edd1e89bff1a328a94696ffab8`
- Workflow-Datei: `.github/workflows/diagnose_ohlcv_snapshot_once.yml`
- Diagnoseskript: `scripts/diagnose_ohlcv_snapshot_once.py`
- GitHub-Artifact: `ohlcv-one-shot-snapshot-forensics-48006038955`
- Artifact-ID: `16143438355`
- Artifact-SHA-256: `8e237cc1dcd774cb465029a6648619ef30191a69d1d502b0a00c914efd7149f1`
- Rohbericht in diesem Dokumentationspaket: `OHLCV_SQLITE_SNAPSHOT_FORENSIK_20261208.json`

Der JSON-Rohbericht wurde unverändert aus dem vom Benutzer bereitgestellten GitHub-Artifact übernommen. Dieses Paket ist eine Dokumentationslieferung. Es wurde nicht in GitHub hochgeladen; es wurden keine Commits, Pushes, Pull Requests oder neuen Workflows ausgelöst.

---

**Abschlussstatus:** Einmaliger Snapshot-/WAL-Mechanismus-Test erfolgreich; historische End-Evidence-Abweichung eingegrenzt, Ursache mangels historischer Original-Workspace-/WAL-Artefakte nicht abschließend rekonstruierbar. Keine Produktionsänderung beschlossen.
