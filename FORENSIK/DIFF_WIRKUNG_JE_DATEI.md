# Forensischer Diff- und Wirkungsbericht – Run #1429 – Final 3

## Prüfgrundlage

- GitHub `main`: `4eab8e35f5238ff05c1592cc3c831eaaba635ba0`, Tree `8ab49a8c9e238a522ad64461bfd8323a25aa22c7`.
- Eingelieferter Vollquellcode-Snapshot: Commit `af107ae5711478a354698726eca4c60af51bfc6b`.
- Vergleich zwischen Snapshot und `main`: genau eine Datei geändert (`struktur_trends_cache.json`); keine der 14 Patchdateien betroffen.
- Alle 10 geänderten Bestandsdateien haben denselben Basis-Git-Blob-SHA wie die aktuelle GitHub-Version. Die 4 neuen Testdateien existierten auf `main` noch nicht (404 geprüft).
- Patch gegen saubere Basis angewendet; Bytevergleich aller 14 resultierenden Dateien erfolgreich.

## Vollständiges Änderungsverzeichnis

| Datei | Status | Zeilenänderung | Basis-Git-Blob | Ergebnis-Git-Blob |
|---|---|---:|---|---|
| `Trading_Radar_Alleinauswertung.py` | modified | +346 / -39 | `775183bcaa0c64bdfec4994f93ab85eef0abd442` | `c165170c26ed376be87e70e1095c701d2c475f50` |
| `chatgpt_fallback_paket.py` | modified | +5 / -11 | `6727a5b84373ae489008f9f71c9f63244d276d6f` | `056b43ec134eaa72a5e67cad592c80c77a37ec0f` |
| `trading_radar_five_part.py` | modified | +280 / -214 | `d5d901da9617963427c51e6da9309ee9621a7d0d` | `b67b46112b21f1552b95731fa461b55667d3f717` |
| `trading_radar_market_first.py` | modified | +153 / -99 | `dcade604649a485277798b05eebbed0546dea012` | `704d0c38064c80b23e16cd613d80a5dff5a4918b` |
| `trading_radar_neuauswertung.py` | modified | +83 / -30 | `aabb53e69df69ca568b5522f2ba4090272b1a16f` | `c53d345f94b1e03bcc1181a7bcd216482a645c44` |
| `trading_radar_report_gate.py` | modified | +45 / -15 | `81c14bd2706ab4aae04a69acf06df9e3bdd15e90` | `4fff202cf343593dee2277bd177f4b5a7645bbcd` |
| `tests/test_trading_radar_market_first.py` | modified | +116 / -0 | `c87246ee89772310a73b91d43b7c82cb78b4b60d` | `f1eb4d01b9bf3bbb671ff82a02eb4f0dc50669cb` |
| `tests/test_trading_radar_report_consistency.py` | modified | +76 / -3 | `8c88c72ab19f37fad3e1e9c0867d7730cddfe346` | `0a44127021bd94eef0c8a13cffb6456dc2403e3b` |
| `tests/test_trading_radar_five_part.py` | modified | +30 / -35 | `3db35619800fc8e153e5397c2a894d5496fd9acf` | `26d960946492db3132a29d101dd0782fde78a3fa` |
| `tests/test_m07_production_parser_boundary.py` | modified | +1 / -0 | `bb5055458f414fac27a5118f1fb9c65a93bcd3fc` | `5ef20e4b58e7fb09d2362fb7dfe94451a13544ff` |
| `tests/test_trading_radar_m06_group_parser.py` | added | +45 / -0 | `—` | `a15f4c607be1f0d20183b79d013c0be6204e2132` |
| `tests/test_trading_radar_ohlcv_five_part_mapping.py` | added | +172 / -0 | `—` | `a45ddd1b22c452939aeaa55762754ceef5af6533` |
| `tests/test_trading_radar_positions_xlsx_export.py` | added | +198 / -0 | `—` | `86e1a1e787d522d8cc5aec5715e67b8e5117c739` |
| `tests/test_trading_radar_public_five_section_contract.py` | added | +303 / -0 | `—` | `c8b00bb656830557dc997c0028446649c8e717df` |

## Semantische Wirkung je Bestandsdatei

### `Trading_Radar_Alleinauswertung.py`
- XLSX-Download nutzt temporäre Namen mit `.xlsx`-Endung; vermeidet Ablehnung durch `openpyxl`.
- Google-Sheet-Exporte werden vor Veröffentlichung auf erforderliche Tabs und Kopfzeilen geprüft und atomar ersetzt.
- Öffentlicher Fünf-Abschnitt-Bericht wird für bestehende Konsistenzprüfer auf die internen Legacy-Schlüssel abgebildet.
- Kandidatenextraktion liest den öffentlichen Abschnitt 4.
- Nach allen Post-Render-Mutationen wird der gespeicherte Bericht erneut gelesen und durch Struktur-, Market-First-, Konsistenz- und Anlagenprüfungen geschickt. Fehler bleiben fail-closed `NICHT_FINAL`.
- Keine Handelsberechnung verändert.

### `chatgpt_fallback_paket.py`
- Entfernt die abgeschlossene historische 168er-Dateianforderung und den festen historischen Vollständigkeitsnachweis aus dem Fallback-Prompt.
- Nicht handelbare/verworfenene Kandidaten bleiben getrennt von aktiven Setups.

### `trading_radar_five_part.py`
- Zentraler Vertrag für exakt fünf öffentliche Hauptabschnitte, Reihenfolge, Duplikate, zusätzliche nummerierte Kapitel, Legacy-Reste, Thesen-JSON und Ereignis-Subblock.
- Abschnitt 5 prüft Portfolioaussage, beide Positionsblöcke, Datensatzzahlen, fortlaufende Identitäten und laufgebundene technische Anlage.
- Sekundäre XLSX-Positionsquelle verlangt nun ausdrücklich den Tab `Offene_Positionen`; kein Fallback auf einen beliebigen ersten Tab.
- CRLF-Zeilen werden korrekt normalisiert, damit zusätzliche nummerierte Kapitel auch mit Windows-Zeilenenden erkannt werden.
- Markdown-Codefences schließen nur bei gültiger Abschlusszeile ohne Info-String; längere innere Codebeispiele beenden keinen äußeren Fence.
- Anlagenreferenz, SHA-256 und Positionspayload werden gegen die ZIP-Anlage geprüft.

### `trading_radar_market_first.py`
- Kandidatenabschnitt wird aus öffentlichem Abschnitt 4 oder unterstütztem Legacy-Abschnitt 5 ermittelt.
- Statusgruppen und Leer-/Nicht-Handelbar-Semantik werden explizit geprüft.
- OHLCV-Downgrade und Kandidaten-Mapping greifen auf den richtigen Abschnitt zu und sollen nur echte Kandidatenzeilen verändern.

### `trading_radar_neuauswertung.py`
- Market-First-Audit unterstützt die öffentliche Fünf-Abschnitt-Struktur und mappt Markt, Rotation, Thesen, Kandidaten und Portfolio auf die richtigen Inhalte.
- Nicht handelbare/verworfenene Kandidaten dürfen einen ausdrücklich als nicht verfügbar markierten Trigger tragen; aktive Kandidaten benötigen weiterhin einen konkreten Trigger.

### `trading_radar_report_gate.py`
- M-06 erkennt explizite Gruppenüberschriften statt bloßer Prosa-Erwähnungen.
- Codebeispiele werden ignoriert; doppelte Gruppenüberschriften werden beanstandet.
- Finales öffentliches Gate delegiert an den zentralen Fünf-Abschnitt-Vertrag einschließlich Abschnitt 5 und Anlagenprüfung.

## Semantische Wirkung je Testdatei

- `tests/test_trading_radar_market_first.py`: fünfteilige Zuordnung, Trigger-Semantik und Codebeispiel-Abgrenzung.
- `tests/test_trading_radar_report_consistency.py`: öffentliches Mapping und Konsistenz von Markt-/Breitenwerten.
- `tests/test_trading_radar_five_part.py`: Vertrags- und Anlagenabgleich; überholte 168er-Pflichttests entfernt.
- `tests/test_m07_production_parser_boundary.py`: zusätzlicher Grenzfall.
- `tests/test_trading_radar_m06_group_parser.py`: M-06-Prosaabgrenzung und Gruppenparser.
- `tests/test_trading_radar_ohlcv_five_part_mapping.py`: Abschnitt-4-Kandidatenmapping und OHLCV-Downgrade.
- `tests/test_trading_radar_positions_xlsx_export.py`: Export, Pflicht-Tabs, exakter sekundärer Tab und fehlender-Tab-Fail-closed.
- `tests/test_trading_radar_public_five_section_contract.py`: Zusatzkapitel, CRLF, Codefences, Abschnitt 5 und Anlagenreferenz.

## Letzte Fehler dieser Prüfrunde

1. `rstrip("\\r\\n")` entfernte nicht die CR/LF-Zeichen, sondern Literalzeichen; dadurch wurden zusätzliche Kapitel mit CRLF übersehen. Korrigiert zu `rstrip("\r\n")`; CRLF-Regression ergänzt.
2. `_xlsx_position_rows_from_bytes` aktivierte `fallback_first_sheet=True`; ein beliebiger erster Tab konnte trotz falschem Namen als sekundäre Positionsquelle akzeptiert werden. Fallback entfernt; Negativtest ergänzt.
3. Markdown-Fence-Erkennung schloss einen Codeblock auch bei längeren Fence-Zeilen mit Info-String. Abschlussprüfung korrigiert; Regression mit verschachteltem längeren Fence ergänzt.

## Technische und semantische Grenzen

- Keine Änderungen an Ranking, Setup-Qualifikation, CRV, Stop, TP oder Handelsstrategie.
- Keine Datenimputation, kein Forward-Fill, keine Schätzung.
- `LSUG.MI`-OHLCV-Datenqualitätsblocker bleibt unberührt.
- XLSX-Live-Export benötigt weiterhin Produktionsbestätigung.
- Die vollständige Repository-Test-Suite wurde nicht ausgeführt.
