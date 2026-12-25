# Trading-Radar Data Registry – Abdeckungsmatrix

## Zentralisiert und run-scoped

| Datenpfad | Erfassung | Wiederverwendung im selben Lauf |
|---|---|---|
| Yahoo-Markthistorien über `market_cache` | normalisierte OHLCV-/Close-Daten, Stichtag, Quelle, Hash | Registry-Lookup vor Cache/Fetch |
| Alpaca Adjustment.ALL/IEX (SPY + 11 Sektor-ETFs) | kanonische Panel-Daten | pro Symbol aus Registry |
| Gemeinsamer Trading-Radar-Markt-Snapshot | Datenmatrix, Quelle, Stichtage, Snapshot-Hash | gemeinsamer Snapshot aus Registry |
| Relative Strength und SMA50-Marktbreite | deterministische Ableitungen + Input-Snapshot-Hash | unveränderlicher abgeleiteter Datensatz |
| FRED | Originalantwort und normalisierte Serie für `fred_series` | Registry vor FRED-/Cache-Abruf |
| NFP / ADP | direkte FRED-Antwort und normalisierte Serie | einmalige FRED-Registry-Einträge |
| BLS / ECI | API-Rohantworten und normalisierte Serien/Bundles | Registry vor API-Abruf |
| NY Fed GSCPI | XLSX-Rohantwort (Base64) und normalisierte Serie | Registry vor Download |
| LME Official Prices | HTML-Rohantwort, normalisierte Preise und LME-Snapshot | Registry vor Abruf |
| Öffentliche Fed-Futures | HTML-Rohantwort und extrahierte Quotes | Registry vor Abruf |
| Makro-Snapshotfunktionen | vollständige Snapshot-Ausgaben aller Makro-Unterabschnitte | einmal pro Funktionsargumenten je Lauf |
| Makro-Briefing | vollständiger erzeugter Datenblock | unveränderlicher Laufdatensatz |
| DXY-Validator | Abgleich der Report-DXY-Werte mit Yahoo-Datensatz und kanonischem Snapshot | Abweichung blockiert die Validierung |

## Bewusst nicht als zentralisiert ausgegeben

Einige getrennte Strategie-/Nebenprozesse verwenden weiterhin direkte Abrufe außerhalb der oben genannten gemeinsamen Pfade, beispielsweise einzelne Fundamental-/Kalenderabfragen (`Ticker.info`, Earnings/Calendar), separate Scanner-Batchabrufe sowie News-/YouTube-/GDELT-Quellen. Ihre erzeugten Dateien und Logs sind im vollständigen Google-Drive-Laufarchiv enthalten; sie besitzen aber noch nicht durchgängig einen kanonischen Registereintrag und werden nicht als bereits vollständig aus dem Register wiederverwendet ausgewiesen.

Diese Abgrenzung ist wichtig: Die zentralen Markt-/Makro-Eingaben und die fünfteilige Markt-/RS-Ableitung werden aus dem Registry-gestützten Datenpfad versorgt. Die übrigen Strategie- und Kontextfeeds benötigen eine weitere, gezielte Migration ihrer direkten Abrufstellen, bevor man behaupten kann, dass ausnahmslos jeder Netzwerkabruf des gesamten Repositorys zentralisiert ist.

## Fail-closed Regeln

- Ein logischer Schlüssel wird im Lauf nicht überschrieben.
- Identische Wiederholung: `REUSED`.
- Abweichende Wiederholung: `CONFLICT`, zusätzlicher Konfliktdatensatz, Export schlägt fehl.
- Kein Füllen fehlender Werte, keine Schätzung, keine Interpolation.
- Pflichtschlüssel: kanonischer Markt-Snapshot, RS-/Marktbreiten-Ableitung und DFII10-FRED-Reihe.
- Der DXY-Validator muss seine Report-Beobachtungen am kanonischen Yahoo-Registerwert verankern.
- Der Workflow verlangt vor Abschluss die zentralen Snapshot-/RS-/DFII10-Schlüssel,
  die Yahoo-Indexreihen (inklusive explizitem S&P-500-Konfliktdatensatz) und alle
  zwölf Alpaca-Adjustment.ALL-Panel-Datensätze.
