# Run 49907762690 – forensische Korrektur V4

## GitHub-Basis
- Repository: `joergneuber/Sektor-Analyse`
- Branch: `main`
- Commit: `4c2001fcfe4deb80ee96c7932e694f2dde91856f`
- Datei: `Trading_Radar_Alleinauswertung.py`
- Git-Blob-SHA der unveränderten Basis: `a356e4111141f972eb04f1990bca454a811832a7`
- Der Blob-Hash der Basisdatei wurde lokal reproduziert.

## Fehlerursache
Der Regressionstest `test_name_normalizer_preserves_etc_delta_header_and_fund_share_class` enthielt den realen Kontext `Aktualität: FRED, BLS, ISM November.`. `BLS` ist ein dual verwendbares Symbol (Unternehmen bzw. Bureau of Labor Statistics). Die bisherige Kontextregel erkannte direkte Folgewörter wie `BLS Report`, aber keine kommaseparierte Makroquellen-Aufzählung. Deshalb wurde `BLS` fälschlich als ungelöstes Wertpapier markiert.

Der zweite fehlgeschlagene Test `test_unicode_word_boundary_does_not_split_german_verfuegbar_suffix` erwartete den expliziten kanonischen Makro-Akronymblock im Quelltext. Die bisherige Wiederherstellungsregex enthielt die Werte, aber keinen gemeinsamen expliziten Makro-Akronym-Tupelvertrag.

## Änderungen
1. `contextual_non_ticker`: BLS wird zusätzlich nur dann als Makro-Begriff behandelt, wenn es in einer kommaseparierten Liste direkt neben einem bekannten Makro-/Quellenakronym steht (z. B. `FRED, BLS` oder `BLS, ISM`). Ein globaler Ausschluss von `BLS` wurde ausdrücklich nicht eingeführt.
2. Expliziter kanonischer Makro-Akronym-Tupelvertrag `("BIP", "GDP", "NFP", "CPI", "PCE", "PMI", "ISM", "ADP")`; die Legacy-Wiederherstellung nutzt diesen Satz plus `VPI`.

## Forensischer Umfang
- Genau eine Produktionsdatei geändert.
- Keine Imports, Funktionen, Klassen, globalen Tickerlisten oder Kontrollflussbereiche außerhalb der genannten Kontextregel/Legacy-Wiederherstellung geändert.
- Keine Testdateien verändert; die beiden bereits vorhandenen Regressionstests decken beide Fehler direkt ab.
- Keine Änderungen an Qualitäts-Gates oder fachlichen Schwellenwerten.
- Kein GitHub-Schreibzugriff und kein Main-Workflow-Neustart durch den Assistenten.

## Tests / Integrität
- `py_compile`: PASS.
- `tests/test_trading_radar_finality_corrections.py` + `tests/test_trading_radar_data_contract.py`: **112 passed, 19 subtests passed**.
- Gezielt alle Namensnormalisierungs-/Unicode-Grenztests im Tests-Verzeichnis: **19 passed, 2756 deselected**.
- `git apply --check` auf sauberer Kopie der GitHub-Basis: PASS.
- Patch angewendet und resultierende Datei byte-identisch mit der ausgelieferten Produktionsdatei: PASS.
- AST-Parse und SHA-256-Manifest werden separat dokumentiert.

Hinweis: Der vollständige Regressionstest-Workflow wurde nicht erneut ausgeführt. Die Freigabe basiert auf den betroffenen Modulen und dem breiteren Namensnormalisierungs-Subset.
