# Vollständiger Diff- und Wirkungsbericht

## Vergleichsbasis und Prüfumfang
- Repository: `joergneuber/Sektor-Analyse`
- Branch: `main`
- Vergleichs-HEAD aus dem Paket: `0148d79d4f972ebdac9070c8a0b42c44c174ca15`
- Alle 15 Baseline-Blob-SHAs wurden erneut direkt gegen `main` gelesen und stimmten mit dem Manifest überein.
- Die Baseline-Dateien wurden zusätzlich aus dem ursprünglichen vollständigen Patch rückwärts rekonstruiert. SHA-256 und Git-Blob-SHA-1 aller 15 rekonstruierten Dateien stimmen exakt mit dem Manifest überein.
- Kein GitHub-Schreibzugriff.

## Produktionsdateien – jede Änderung und ihre Wirkung

### `Trading_Radar_Alleinauswertung.py`
1. Neue Funktion `_trading_radar_tips_real_yield_provenienz_synchronisieren`:
   - Liest ausschließlich die vorhandene `Realzins 10Y TIPS`-Zeile aus dem Makro-Datenpaket.
   - Akzeptiert nur `STATUS=REAL`, einen numerischen endlichen Wert, ISO-Datenstand und die FRED-Observations-Quelle.
   - Synchronisiert aktuelle numerische TIPS-Aussagen auf den Makro-Wert und versieht sie mit `FRED DFII10` plus Datenstand.
   - Der historische Vorberichts-/Delta-Abschnitt bleibt unangetastet.
   - Wirkung: Verhindert widersprüchliche oder falsch datierte aktuelle TIPS-Aussagen; historische Vergleichswerte bleiben historische Werte.
2. Neue Funktion `_trading_radar_validate_tips_real_yield_against_macro_source`:
   - Prüft aktuelle numerische TIPS-Aussagen im gesamten Bericht, nicht nur innerhalb des MAKROPHASE-Blocks.
   - Verlangt die aktuelle `REAL`-DFII10-Quelle, übereinstimmenden Wert und identischen Datenstand.
   - Bei fehlender/veralteter Quelle oder Abweichung entstehen Validierungsfehler.
   - Wirkung: Nicht belegte TIPS-Aussagen können nicht außerhalb des Makroblocks an der Validierung vorbeilaufen.
3. Einbindung der Synchronisierung in die drei bestehenden Producer-/Finalisierungspfade und Einbindung der Prüfung vor dem finalen Report-Gate.
   - Wirkung: Alle betroffenen Berichtsausgaben durchlaufen dieselbe Provenienzlogik vor der Freigabe.
4. Indexüberschrift `Indizes und Marktbreite:` wird neben `Indizes/Marktbreite:` unterstützt.
   - Wirkung: Gültige alternative Überschrift wird synchronisiert und geprüft, statt stillschweigend übergangen zu werden.
5. Relative Sektor-Ranglisten verwenden `Sektor-RS-Spitzenreiter` und `Sektor-RS-Nachzügler`.
   - Wirkung: Die Rangfolge beschreibt relative Stärke gegenüber SPY und behauptet nicht fälschlich absolute Gewinner/Verlierer.
6. Marktrotations-/Kandidatenverknüpfung akzeptiert `1M-RS` und `3M-RS`.
   - Wirkung: Kanonische Matrixfelder werden für die beschreibende Kandidatenverknüpfung erkannt; Status, Entry, Stop, TP und CRV werden dadurch nicht verändert.
7. Thesenregister-Evidenz ergänzt `NACHHER_INAKTIVE_THESEN`.
   - Wirkung: Inaktive Registerdatensätze werden transparent ausgewiesen, ohne sie als aktive unveränderte Thesen zu klassifizieren.

### `chatgpt_fallback_paket.py`
- Fallback-Prompt auf die fünf Kernphasen `Aufschwung`, `Hochkonjunktur`, `Abschwung`, `Tiefpunkt`, `Erholung` umgestellt.
- `Stagflation` wird separat als überlappender Sonderzustand `STAGFLATION|KEINER` ausgewiesen.
- DFII10 und Datenstand werden für quantitative TIPS-Realrenditen verlangt.
- Wirkung: Der Fallback erzeugt denselben Phasenvertrag wie der Hauptprompt; Stagflation wird keine sechste Phase.

### `trading_radar_neuauswertung.py`
- Kanonischer Phasenvertrag, Normalisierung und Audit um das Feld `Sonderzustand` erweitert.
- Nur fünf Kernphasen sind zulässig; Stagflation ist separater Overlay-Zustand.
- `Indizes und Marktbreite` wird als Alias erkannt.
- Numerische TIPS-Aussagen benötigen unmittelbar DFII10 und Datenstand.
- Wirkung: Neu-Auswertung und Audit akzeptieren dieselbe Feldstruktur wie der Producer und weisen Legacy-Phasen bzw. fehlende Provenienz zurück.

### `trading_radar_report_gate.py`
- M-05 liest optional `NACHHER_INAKTIVE_THESEN`, vergleicht es mit den inaktiven Registerzeilen und prüft `Gesamt = aktiv + inaktiv`.
- M-02 akzeptiert die alternative Indexüberschrift.
- Wirkung: Registerzähler können nicht widersprüchlich gemeldet werden; die Überschriftenvariante wird nicht als fehlender Marktblock fehlinterpretiert.

### `trading_radar_thesen.py`
- `update_register` liefert zusätzlich `inactive_count`.
- Wirkung: Der Producer erhält die genaue Zahl inaktiver Datensätze aus dem persistierten Nachzustand.

## Testdateien – Änderungen und Wirkung
- `tests/test_trading_radar_finality_503_and_red_marker.py`: Report-Fixture an neue Phasen-/Sonderzustandsstruktur angepasst; bestehende Finalitäts-/Marker-Prüfung bleibt erhalten.
- `tests/test_trading_radar_market_first.py`: Markt- und Phasen-Fixtures an kanonische Überschrift und neue Phasenstruktur angepasst.
- `tests/test_trading_radar_market_first_markdown_normalization_regression.py`: Normalisierungs-Fixture um `Sonderzustand` ergänzt.
- `tests/test_trading_radar_market_first_prompt.py`: Vertrag für fünf Kernphasen, Stagflation-Overlay und DFII10 abgesichert; Tests für gültige/ungültige Makrophasen und TIPS-Provenienz ergänzt.
- `tests/test_trading_radar_market_summary_sync.py`: Indexalias, relative RS-Bezeichnungen, RS-Matrixfelder und TIPS-Provenienz getestet; in der letzten Korrekturschleife zwei zusätzliche Regressionstests für fail-closed bei ungültiger Quelle außerhalb MAKROPHASE und Schutz des historischen Deltas ohne Folgeüberschrift ergänzt.
- `tests/test_trading_radar_phase9_legacy_cleanup.py`: Fixture um Sonderzustand ergänzt.
- `tests/test_trading_radar_presentation_enhancements.py`: Kanonische 1M-/3M-RS-Verknüpfung zur Kandidatenbeschreibung getestet.
- `tests/test_trading_radar_repair_contracts.py`: Reparatur-Fixture an den neuen Makrophasenvertrag angepasst.
- `tests/test_trading_radar_report_gate.py`: neue Prüfung der inaktiven These-Anzahl und Anpassung der Phasen-Fixtures.
- `tests/test_trading_radar_thesen.py`: inaktive Datensatzanzahl nach Archivierung geprüft.

## Forensisch gefundene Fehler und Korrekturen

### Fehler 1 – TIPS-Validierung war auf MAKROPHASE-Felder begrenzt
- Befund: Eine numerische TIPS-Aussage in `Stärkste Belege` oder einem anderen aktuellen Berichtsteil konnte bei `REAL_CACHED`/fehlender aktueller DFII10-Quelle bestehen bleiben, weil die Zusatzvalidierung nur die vier Felder des MAKROPHASE-Blocks betrachtete.
- Korrektur: Validierung auf alle aktuellen numerischen TIPS-Aussagen im Bericht erweitert; der historische Vorberichts-/Delta-Abschnitt wird ausdrücklich ausgenommen.
- Regression: ungültige/cached Quelle plus TIPS-Aussage außerhalb MAKROPHASE muss jetzt einen Fehler liefern.
- Ergebnis: PASS.

### Fehler 2 – Historischer Delta-Schutz hing von einer Folgeüberschrift ab
- Befund: Der Synchronisierer schützte den historischen Vorberichtsabschnitt nur, wenn danach `Stärkste Belege:` vorkam. Ohne diese Überschrift wurde ein historischer Wert auf den aktuellen DFII10-Wert überschrieben.
- Korrektur: Historischer Abschnitt wird bis zur nächsten erkannten aktuellen Evidenzüberschrift bzw. Abschnitt 2 geschützt; fehlt jede Grenze, wird bis Dateiende geschützt.
- Regression: fehlende Folgeüberschrift darf den historischen Wert nicht verändern.
- Ergebnis: PASS.

## Byte-, Struktur- und Vollständigkeitsprüfung
- 15 Dateien geändert; keine Datei hinzugefügt oder entfernt.
- Gesamtdiff: +509 / -46 Zeilen.
- Vollständiger Baseline-zu-Final-Diff in `CHANGES.patch`.
- SHA-256- und Git-Blob-SHA-1-Manifeste für alle 15 Dateien.
- Keine Änderung an `makro_szenario.py`, `.github/workflows/main.yml`, `analyse.py`, `trade_story_universum.py`, `trendwende_scanner.py` oder `positionen_tracker.py`.
- Keine Scanner-, Ranking-, CRV-, Entry-, Stop-/TP-, Positions-, Portfolio- oder Workflowlogik verändert.
- Keine fehlenden oder überschriebenen Dateien im Paket festgestellt.

## Regressionstest und Freigabe
- 15 gezielte Regressionstestmodule: **713 bestanden, 24 Subtests bestanden, 0 fehlgeschlagen**.
- Die 10 im Paket enthaltenen Testmodule separat: **506 bestanden, 11 Subtests bestanden, 0 fehlgeschlagen**.
- Vollständige Testsammlung: **2.736 Tests erfolgreich gesammelt**.
- Vollständige Projekttests wurden nicht als Hauptlauf verwendet. Ein vorheriger Vollsuite-Lauf war nach 600 Sekunden bei ca. 12 % durch Timeout beendet worden, ohne gemeldeten Testfehler. Der gezielte Regressionstest ist die Freigabeschranke.
- Alle fünf geänderten Produktionsmodule erfolgreich mit Python `compile()` syntaktisch kompiliert.
- GitHub unverändert; Nutzer lädt die Dateien selbst hoch.
