# OHLCV-Audit-Kontinuität – verbindlicher Nachschlage- und Wiederholungsvermerk

**Stand:** 02.12.2026  
**Repository:** `joergneuber/Sektor-Analyse` · Branch `main`  
**Geprüfter HEAD:** `f2403ce709d711d30b1a2962bd32bad404f2d551`  
**Tree:** `cc390e46bafa45d04edcac6cd72691ecccce35f2`  
**Zweck:** Wiederholte OHLCV-Grundsatzprüfungen vermeiden und bereits belegte Entscheidungen, Grenzen und offene Punkte dauerhaft auffindbar machen.

## 1. Verbindliche Arbeitsregel

Vor jeder neuen OHLCV-Diagnose, Gap-Auswertung, Symbolvalidierung, Qualitätsprüfung oder Datenbankbereinigung ist dieses Dokument zusammen mit den unten referenzierten Fach- und Forensiknachweisen zu lesen.

Ein bereits untersuchter Sachverhalt wird **nicht erneut als offene Grundsatzfrage behandelt**, nur weil er in einem neuen Report wieder auftaucht. Er wird nur wieder geöffnet, wenn mindestens einer dieser Auslöser vorliegt:

1. neue konkrete Daten oder ein neuer Datenbank-Release widersprechen dem dokumentierten Befund;
2. Code, Kalenderzuordnung, Quality-Gate-Regel oder Datenprovider-Verhalten wurde geändert;
3. ein reproduzierbarer Regressionstest oder Produktionslauf zeigt ein anderes Verhalten;
4. neue Primärquellen widerlegen oder erweitern die bisherige fachliche Evidenz;
5. eine bisher ausdrücklich offene Frage soll gezielt abgeschlossen werden.

Ohne einen solchen Auslöser: **Befund referenzieren, nicht neu diskutieren.** Eine neue Datenbank kann neue Zahlen liefern; sie hebt aber nicht automatisch bereits geklärte Regeln auf.

## 2. Zentrale fachliche Festlegungen

### 2.1 Symbolstatus und Handelstagsabdeckung sind getrennte Dimensionen

- Symbolvalidität (z. B. `VALID`, `MISSING`, `STALE`, `INVALID`) beantwortet, ob das Instrument bzw. seine Daten im jeweiligen Auditstatus vorhanden und plausibel sind.
- Handelstagsabdeckung/Gaps beantwortet separat, ob für erwartete Handelssitzungen Balken fehlen.
- Ein gültiges Symbol kann historische oder aktuelle Session-Lücken haben.
- Eine Lücke beweist nicht, dass das Symbol ungültig ist.
- Ein Provider-Fehler oder eine leere aktuelle Provider-Antwort ist für sich allein kein abschließender Symbol-Ungültigkeitsnachweis.
- Unbekannte bzw. nicht ausreichend verifizierte Kalender werden als nicht verifiziert/unvollständig ausgewiesen; sie dürfen nicht still durch einen geratenen Kalender ersetzt werden.

**Folge:** Gap-Zahlen, Symbolstatus und Provider-Verfügbarkeit sind getrennt zu berichten. Keine gegenseitige Ableitung und keine pauschale Delistung.

### 2.2 Kalender-Sessions sind nicht immer gleich erwartete Tagesbalken

Die Implementierung unterscheidet fachlich:

1. vollständige Marktschließung (`NON_TRADING_SESSIONS_BY_CALENDAR`);
2. Session/Globex-Handel ohne veröffentlichten täglichen Settlement-Balken (`NON_PUBLISHED_DAILY_BAR_SESSIONS`);
3. verkürzte Session, an der ein Tagesbalken weiterhin erwartet wird;
4. unbekannte oder nicht vollständig verifizierte Kalenderabdeckung.

Nur tatsächlich erwartete Tagesbalken dürfen als reparierbare OHLCV-Gaps klassifiziert werden. Verkürzte Sessions dürfen nicht pauschal als Feiertag ausgeschlossen werden.

### 2.3 Bereits belegte Kalenderkorrekturen

Die Forensik vom 06.11.2026 dokumentiert die konkrete Kalenderkorrektur:

- In einer Diagnose mit 55 vermeintlich fehlenden Sessions wurden 40 als Fehlalarme identifiziert: 36 CME-/NYMEX-Nichtpublikationstage (6 Tage × 6 Kontrakte), 2 vollständige KRX-Schließtage und 2 FX-Feiertage.
- Nach dieser Korrektur blieben 15 erwartete Handelstage mit fehlenden Bars sichtbar: `BZ=F` (7), `^STOXX` (3), `^STOXX50E` (3), `DSV.CO` (1), `PPFB.DE` (1).
- Diese 15 wurden bewusst nicht ausgeblendet, da die zugrunde liegenden Handelskalender reguläre bzw. verkürzte Handelssitzungen belegten.
- Die aufgeführten CME-Daten und Sondertage sind konkrete, quellenbelegte Ausnahmen. Die Liste darf nicht ohne neue Primärquellen pauschal erweitert werden.

Diese Zahlen beschreiben den damaligen Auditdatensatz vom 06.11.2026. Sie sind **keine Behauptung über den aktuellen Release vom 02.12.2026**.

### 2.4 ICE Brent / `BZ=F`

- `BZ=F` ist dem Kalender `IFEU` (ICE Futures Europe) zugeordnet; der `ICEUS`-Proxy wurde dafür ersetzt.
- IFEU wird anhand des dokumentierten ICE-Handelsplans behandelt, nicht durch einen unpassenden London-/US-Kalenderproxy.
- Der in der Forensik dokumentierte verifizierte Zeitraum reicht vom 01.01.2025 bis 31.12.2027.
- Außerhalb dieser Grenzen darf keine vollständige Kalenderabdeckung behauptet werden. Es ist `calendar_coverage_incomplete` bzw. der entsprechende offene Status auszugeben; kein stiller generischer BDay-Fallback.
- Verkürzte Sessions bleiben Sessions. US-Feiertage und UK-Bankfeiertage sind nicht pauschal vollständige Brent-Schließtage.
- Die IFEU-Forensik bestätigte die Regelimplementierung und gezielte Regressionen; die damalige reale Release-Datenbankwirkung (Anzahl der danach verbleibenden BZ=F-Lücken) war dort ausdrücklich noch nicht bestätigt.

### 2.5 Historische INVALID-Kerzen sind nicht automatisch ein aktueller Trading-Fehler

Die dokumentierte `HISTORICAL-INVALID-POLICY-1` legt fest:

- Historische INVALID-Kerzen bleiben in SQLite und Diagnoseexporten erhalten.
- Der historische Bestand wird separat nach Ticker und Kerzenzahl ausgewiesen.
- Ausschließlich historische INVALID-Befunde außerhalb des jüngsten 90-Kalendertage-Fensters setzen nicht pauschal den aktuellen Symbolstatus auf `INVALID` und sperren das Instrument nicht dauerhaft.
- INVALID-Kerzen im jüngsten 90-Tage-Fenster bleiben aktuelle Qualitätsfehler.
- Das jeweilige aktuelle Berechnungsfenster wird unabhängig davon durch das bestehende `ohlcv_quality_gate.py` geprüft.
- Fehlende, stale, nicht zuordenbare oder unzureichend verifizierte Daten bleiben eigenständige Sperrgründe. Fail-closed-Regeln werden nicht aufgehoben.
- Keine automatische Löschung, Überschreibung oder pauschale Reparatur des historischen Bestands.

Die im Policy-Dokument genannte Ausgangszahl von 112 Tickern / 5.953 Kerzen ist ein historischer Befund des dort genannten Runs, kein aktueller Bestandswert.

### 2.6 Sonderfälle im Quality Gate sind eng begrenzt

`SPECIAL_CASE` ist keine pauschale Freigabe. Freigabe setzt die exakt passende versionierte Regel, Instrument-/Datums-/Feld-/Wertgrenzen, Evidenz und erlaubte Reason-Codes voraus. Insbesondere sind die dokumentierten CME-Settlement- und historischen negativen WTI-Regeln nicht auf andere Instrumente, Daten oder Werte übertragbar.

### 2.7 Diagnose- und Close-only-Pfade sind keine automatische Gate-Freigabe

Die Abgrenzung vom 08.11.2026 hält fest, dass einzelne Close-only-Snapshots (u. a. Market-First-RS) keinen vollständigen zentralen OHLCV-Session-Gap-Nachweis liefern. Eine Diagnose oder Providerprobe ersetzt ebenfalls keine Quality-Gate-Freigabe. Falls solche Pfade künftig in Signal-, Struktur- oder Stop-Berechnungen einfließen, benötigen sie einen eigenen dokumentierten Qualitätsvertrag oder eine explizite Gate-Anbindung.

## 3. Bereits erledigte Prüfungen – nicht wieder von vorne beginnen

| Thema | Bereits belegtes Ergebnis | Nachweis |
|---|---|---|
| Kalenderkorrektur CME/KRX/FX | 40 von 55 damaligen Gap-Meldungen waren kalenderbedingte Fehlalarme; 15 blieben sichtbar | `FORENSIK/OHLCV_Kalenderkorrektur_Forensik_20261106.md` |
| IFEU für Brent | Eigenständige IFEU-Sessionlogik, begrenzter Verifizierungszeitraum, kein generischer Fallback | `FORENSIK/IFEU_Kalenderkorrektur_Forensik_20261106.md` |
| OHLCV-Selbstheilung | Reparatur ergänzt nur fehlende `(ticker,date)`-Datensätze; bestehende Bars werden nicht überschrieben; Kalender-/Gap-Erkennung dokumentiert | `FORENSIK/OHLCV_Selbstheilung_Forensik_20261106.md` |
| Qualitätsdetaildiagnose | Einzelkerzen, Fehlergründe, 90-Tage-Trennung, fehlende Instrumente und Providerprobe werden getrennt ausgewiesen; Quelle bleibt unverändert | `FORENSIK/OHLCV_Qualitaetsdetail_Forensik_20261106.md` |
| Historische INVALID-Politik | Historische-only INVALIDs getrennt von aktuellen Qualitätsfehlern; keine automatische Löschung/Reparatur | `OHLCV_HISTORICAL_INVALID_POLICY.md` |
| Quality-Gate-Scope | Close-only-/Diagnosepfade sind nicht gleichbedeutend mit zentralem OHLCV-Gate; Signalpfad-Grenzen dokumentiert | `OHLCV_QUALITY_GATE_SCOPE.md` |
| Quality-Gate-Sonderfälle | Versionierte, eng begrenzte Regeln; keine pauschale Sonderfallfreigabe | `OHLCV_QUALITY_GATE_SPECIAL_CASE_RULES.md` |

Die oben genannten Nachweise enthalten ihre eigenen Baseline-Commits, Diffs und Testprotokolle. Ihre Ergebnisse werden hier referenziert, nicht neu behauptet oder nachträglich erweitert.

## 4. Wiederkehrende Diagnose – feste Reihenfolge

Bei einem neuen Release sind die Fragen in dieser Reihenfolge abzuarbeiten:

1. **Datenbankidentität:** Release-Asset, Erstellungs-/Uploadzeit, Dateigröße, SHA-256, Bundle-Manifest und SQLite `PRAGMA integrity_check` dokumentieren.
2. **Schema/Universum:** Tabellen, Pflichtspalten, Instrumentanzahl, Baranzahl, eindeutige Ticker, Datumsbereich und Universe-Abgleich prüfen.
3. **Symbolstatus:** `VALID`/`MISSING`/`STALE`/`INVALID` getrennt ausweisen.
4. **Kalenderabdeckung:** pro Ticker Kalenderzuordnung, Verifizierungsgrenzen, erwartete Sessions und fehlende Bars getrennt ausweisen.
5. **Sonderkalender:** vorhandene CME/KRX/FX-/IFEU-Regeln anwenden; bereits belegte Ausnahmen nicht erneut als offene Fragen behandeln.
6. **INVALID-Bestand:** aktuelle 90-Tage-Befunde von historischen-only Befunden trennen; Fehlerkerzen und Reason-Codes zählen.
7. **Providerprobe:** ausschließlich als aktuelle Verfügbarkeitsprobe interpretieren, nicht als rückwirkenden Beweis für einen früheren Lauf.
8. **Qualitäts-/Signalpfade:** bestehende Quality Gates und deren dokumentierte Scope-Grenzen prüfen; keine Gate-Freigabe aus Diagnoseartefakten ableiten.
9. **Vergleich zur Vorprüfung:** neue Zahlen mit dem letzten konkreten Release-Audit vergleichen und jede Differenz klassifizieren: Datenbestand, Kalenderregel, Providerantwort, Codeänderung oder Laufzeit-/Zeitfenster.
10. **Ergebnis:** nur neue Abweichungen und echte offene Punkte diskutieren. Bekannte Festlegungen kurz referenzieren.

## 5. Workflow- und Datenbankzugriff

Der bestehende Workflow `.github/workflows/diagnose_historical_ohlcv_release.yml` heißt **„OHLCV Release-Datenbank Diagnose“** und ist manuell (`workflow_dispatch`) auslösbar. Er stellt das verifizierte Release-Bundle wieder her und führt das Diagnoseprogramm read-only gegen die SQLite-Quelle bzw. eine Diagnosekopie aus. Die Workflow-Definition lädt Diagnoseberichte als Artefakte hoch; sie lädt nach dem derzeit geprüften Workflowinhalt **nicht die vollständige SQLite-Datenbankdatei selbst** als Artefakt hoch.

Wichtige Trennung:

- Der Diagnosecode kann die echte Release-Datenbank analysieren, ohne sie zu verändern.
- Ein Workflow-Start ist trotzdem eine GitHub-Aktion und muss vor Ausführung ausdrücklich freigegeben sein.
- Ein bereits vorhandener erfolgreicher allgemeiner Regressionstestlauf ist kein Ersatz für den OHLCV-Release-Datenbankaudit.
- Aktuelle Yahoo-/andere Providerproben sind zeitpunktbezogen und kein historischer Mitschnitt.

## 6. Aktueller Prüfstand 02.12.2026 – Status und Grenzen

### 6.1 GitHub-Baseline

Der zum Dokumentationsstand gelesene `main`-HEAD ist `f2403ce709d711d30b1a2962bd32bad404f2d551` (Tree `cc390e46bafa45d04edcac6cd72691ecccce35f2`). Die in Abschnitt 3 aufgeführten Dokumente wurden im aktuellen `main` lesend gefunden; ihre jeweiligen Blob-SHAs sind im beigefügten Forensikbericht festgehalten.

### 6.2 Regressionstestlauf

Run `46868563417`, Job `143416343538`, wurde erfolgreich abgeschlossen. Ergebnis: **2.294 Tests bestanden, 278 Subtests bestanden**. Der Run prüfte den Commit `f2403ce709d711d30b1a2962bd32bad404f2d551`. Dieser allgemeine Regressionstestlauf ist kein Nachweis einer aktuellen SQLite-Release-Diagnose.

### 6.3 Echter Release-Datenbankaudit

Der Workflow `OHLCV Release-Datenbank Diagnose` und sein read-only Diagnosepfad sind im Repository vorhanden. Für diesen Dokumentationsstand wurde **kein neuer Workflow gestartet**. Deshalb werden hier keine neuen aktuellen Werte zu Instrumenten, Bars, Gaps oder INVALID-Kerzen behauptet.

Die nächste echte DB-Prüfung soll die Artefakte des bestehenden Diagnoseworkflows verwenden. Sie soll die in Abschnitt 4 beschriebene feste Reihenfolge einhalten und nur neue bzw. abweichende Befunde kommentieren.

## 7. Offene Punkte – ausdrücklich nicht als erledigt ausgeben

1. **Aktuelle Release-Zahlen 02.12.2026:** erst nach einem tatsächlichen Diagnoseartefakt aus dem passenden Release-Bundle bekannt.
2. **IFEU-Datenbankwirkung:** die historische Forensik bestätigt die Code-/Kalenderlogik, aber nicht automatisch die Zahl der Lücken im aktuellen Datenbankrelease.
3. **Provider-Verfügbarkeit:** aktuelle Proben können keine früheren Providerantworten rekonstruieren.
4. **Nicht verifizierte Kalenderzeiträume:** außerhalb belegter Kalendergrenzen bleibt Abdeckung unvollständig, bis neue Primärquellen und Tests die Grenzen erweitern.
5. **Close-only-/Sonderpfade:** dokumentierte Quality-Gate-Scope-Lücken bleiben bestehen, bis ein eigener Vertrag oder eine explizite Gate-Anbindung forensisch umgesetzt und getestet wurde.

## 8. Mindestinhalt jedes künftigen Audit-Protokolls

- Run-ID, Job-ID, Commit-SHA, Release-Tag/Asset und UTC-Zeitpunkt;
- Datenbank- und Bundle-SHA-256 sowie SQLite-Integritätsstatus;
- Instrument-/Baranzahl und Datumsbereich;
- getrennte Zähler für Symbolstatus, Gap-Ticker, Gap-Sessions, nicht verifizierte Kalender, aktuelle INVALIDs und historische-only INVALIDs;
- Liste der neuen Abweichungen gegenüber dem vorherigen Audit;
- für jede Abweichung: konkrete Evidenz, Ursache, Auswirkung und Entscheidung;
- explizite Aussage, ob SQLite unverändert blieb;
- keine pauschale Freigabe, Bereinigung oder Codeänderung ohne separaten Auftrag und Forensik.

## 9. Verbindliche Kurzform für künftige Chats

> Vor einer neuen OHLCV-Grundsatzdiskussion zuerst `FORENSIK/OHLCV_AUDIT_KONTINUITAET.md` lesen. Bereits geklärte Kalender-/Symbol-/INVALID-Regeln nicht erneut aufrollen. Nur neue Release-Daten, Code-/Regeländerungen, reproduzierbare Regressionen oder neue Primärevidenz untersuchen. Symbolvalidität und Handelstagsabdeckung getrennt halten. IFEU-Verifizierungsgrenzen und alle Fail-closed-/Quality-Gate-Regeln respektieren. Ein allgemeiner Pytest-Run ersetzt keinen echten Release-DB-Audit.

---

## Quellenverzeichnis im Repository

- `FORENSIK/OHLCV_Kalenderkorrektur_Forensik_20261106.md`
- `FORENSIK/IFEU_Kalenderkorrektur_Forensik_20261106.md`
- `FORENSIK/OHLCV_Selbstheilung_Forensik_20261106.md`
- `FORENSIK/OHLCV_Qualitaetsdetail_Forensik_20261106.md`
- `OHLCV_HISTORICAL_INVALID_POLICY.md`
- `OHLCV_QUALITY_GATE_SCOPE.md`
- `OHLCV_QUALITY_GATE_SPECIAL_CASE_RULES.md`
- `BASELINE_AUSGANGSLAGE_2026-11-07.md`
- `.github/workflows/diagnose_historical_ohlcv_release.yml`
- `diagnose_historical_ohlcv_release.py`
