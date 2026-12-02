# Forensik – OHLCV-Audit-Kontinuität

**Erstellt:** 02.12.2026  
**Repository:** `joergneuber/Sektor-Analyse`  
**Baseline:** `main` / `f2403ce709d711d30b1a2962bd32bad404f2d551`  
**Zweck:** Dokumentationsänderung; keine Produktionslogikänderung.

## 1. Byte-/Dateiebene

Dieses Paket enthält eine neue Markdown-Datei. Es enthält keine geänderte Python-Datei, Workflow-Datei, SQLite-Datenbank, Konfiguration oder Abhängigkeit.

- Neu: `FORENSIK/OHLCV_AUDIT_KONTINUITAET.md`
- UTF-8, LF-Zeilenenden.
- Exakte Dateigröße, Zeilenzahl und SHA-256 stehen in `MANIFEST_SHA256.json`.
- GitHub-Blob-SHA der neuen Datei existiert naturgemäß noch nicht, da keine GitHub-Schreiboperation vorgenommen wurde.

## 2. Zeilenweise / inhaltliche Änderungen

Da ausschließlich eine neue Datei hinzugefügt wird, gibt es keine entfernten oder veränderten Bestandszeilen. Die neue Datei fasst bereits vorhandene Regeln und Nachweise zusammen und ergänzt eine verbindliche Wiederholungsregel, einen festen Auditablauf, einen Abschnitt zum Prüfstand 02.12.2026 und eine Liste ausdrücklich offener Punkte.

## 3. Strukturelle Prüfung

Die neue Dokumentation enthält:

1. Verbindliche Arbeitsregel und Reopen-Kriterien.
2. Fachliche Festlegungen zu Symbolstatus vs. Gaps, Kalender-Sessions, CME/KRX/FX, IFEU, historischen INVALIDs, Sonderfällen und Quality-Gate-Scope.
3. Tabelle bereits erledigter Untersuchungen mit Repository-Pfaden.
4. Wiederholbare zehnstufige Auditsequenz.
5. Workflow-/Datenbankzugriffsgrenzen.
6. Aktuellen Stand inkl. Regressionstestlauf und Abgrenzung zum echten Release-DB-Audit.
7. Explizite offene Punkte.
8. Mindestinhalt zukünftiger Auditprotokolle und Kurzform für Folgechats.

## 4. Semantische / logische Prüfung

- Historische Zahlen aus November werden ausdrücklich als historische Befunde gekennzeichnet und nicht als aktuelle Release-Zahlen ausgegeben.
- `VALID`/`MISSING`/`STALE`/`INVALID` werden nicht mit Gap-/Kalenderstatus vermischt.
- Kalender-Nichtpublikationstage werden von vollständigen Marktschließungen und verkürzten Sessions unterschieden.
- IFEU-Verifizierungsgrenzen werden als Grenze der Evidenz dargestellt; kein stiller Fallback.
- Providerproben werden nicht rückwirkend als Beweis interpretiert.
- Allgemeiner Regressionstestlauf `46868563417` wird nicht mit einer aktuellen SQLite-Release-Diagnose gleichgesetzt.
- Der Diagnoseworkflow wird als vorhandener manueller Workflow beschrieben; es wird kein Start behauptet.
- Die Workflow-Artefakte werden nicht fälschlich als vollständiger SQLite-Download bezeichnet.

## 5. Vollständigkeit

Die neue Datei referenziert die vorhandenen relevanten Forensik- und Policy-Dokumente. Die Quelleninhalte wurden im aktuellen GitHub-Stand lesend abgerufen. Der Bericht hält die gelesenen Blob-SHAs fest.

Nicht Bestandteil:
- Änderungen an `historical_ohlcv.py`, `diagnose_historical_ohlcv_release.py` oder Workflows;
- neue Datenbankdiagnose oder neue Providerabfragen;
- Änderung der Quality-Gate-Regeln;
- Bereinigung oder Änderung der SQLite-Datenbank.

## 6. Regressionen / Tests

- Markdown-Struktur-/Pfad-/Konsistenzprüfung: durchgeführt.
- JSON-Manifest parsebar und SHA-256 gegen die neue Datei geprüft.
- ZIP-Integrität mit `zipfile.testzip()` geprüft.
- Keine Python-/Workflow-Regressionstests erforderlich, da keine ausführbare Datei geändert wurde.
- Kein GitHub-Upload, Commit, Push, PR oder Workflow-Start.

## 7. GitHub-Abgleich

Gelesener `main`-HEAD: `f2403ce709d711d30b1a2962bd32bad404f2d551`.

Gelesene Quellen und Blob-SHAs:

| Pfad | GitHub Blob SHA |
|---|---|
| `FORENSIK/OHLCV_Kalenderkorrektur_Forensik_20261106.md` | `51e3ac5d28dcbdee0ab028858e3c9caede6989a9` |
| `FORENSIK/IFEU_Kalenderkorrektur_Forensik_20261106.md` | `2a94be1d00c6d215e2af8a2a1603ff729e85e59d` |
| `FORENSIK/OHLCV_Selbstheilung_Forensik_20261106.md` | `c076041c7274178faa7a7088b06d6bf98a7b8b76` |
| `FORENSIK/OHLCV_Qualitaetsdetail_Forensik_20261106.md` | `194f2fdf691c89568d18b7eb7a498f3ac796031d` |
| `OHLCV_HISTORICAL_INVALID_POLICY.md` | `2cf1f3e70ec9564d2c563255e0bff82c895ae8cf` |
| `OHLCV_QUALITY_GATE_SCOPE.md` | `52c6453954a458617bfb18cf6cad3f0ac66ed1fc` |
| `OHLCV_QUALITY_GATE_SPECIAL_CASE_RULES.md` | `e9bd736e7aa90909acc50b7daf2eb8218cb85cc9` |
| `BASELINE_AUSGANGSLAGE_2026-11-07.md` | `36c36302cd9b798a7057be5facff69f71a608826` |

Die GitHub-Prüfung war ausschließlich lesend. Der Benutzer lädt die Datei selbst hoch.

## 8. Ergebnis / Freigabegrenze

Die neue Kontinuitätsdokumentation ist als eigenständige Dokumentationsänderung vorbereitet. Sie ist nicht auf GitHub integriert. Nach manuellem Upload sollte sie im Repository unter `FORENSIK/OHLCV_AUDIT_KONTINUITAET.md` liegen. Für spätere Codeänderungen oder Regeländerungen bleibt die vollständige forensische Prüfung gemäß Projektarbeitsregel erforderlich.
