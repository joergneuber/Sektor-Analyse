# Trading-Radar: vollständiges Laufarchiv

## Zweck

Jeder Hauptlauf erstellt unabhängig vom fachlichen Status (`FINAL` oder `NICHT_FINAL`) ein vollständiges, laufbezogenes Diagnosearchiv. Das vollständige ZIP wird dauerhaft in Google Drive abgelegt. Das GitHub Actions Artifact enthält wegen des öffentlichen Repositorys nur einen pfadfreien Prüfsummen-/Run-Index und den nicht personenbezogenen Datenregister-Export, niemals das vollständige Workspace-ZIP oder das interne Dateipfad-Manifest.

## Inhalt

Das ZIP enthält den ausgecheckten Projektstand und alle zum Archivierungszeitpunkt im Runner-Workspace vorhandenen Dateien: Datenbestände und Caches, OHLCV-Datenbank und Universum, Berichte und Anlagen, Setup-/Performance-Dateien, Laufnachweise, Diagnosepakete und vorhandene Fehler-/Protokolldateien. Die interne `TRADING_RADAR_RUN_MANIFEST.json` führt jede enthaltene Datei mit Pfad, Größe und SHA-256 auf.

Ausgeschlossen werden ausschließlich Zugangsdaten-/Schlüsseldateien und Laufzeit-/Abhängigkeitsverzeichnisse (u. a. `.git`, virtuelle Python-Umgebungen, `__pycache__`, `.pytest_cache`, `node_modules`). Das Archiv wird nicht als Quelle für Secrets verwendet; Umgebungsvariablen und GitHub Secrets werden nicht exportiert.

## Ablage

- GitHub Actions Artifact: `trading-radar-run-archive-index-<run_id>-<run_attempt>`, Aufbewahrung 90 Tage; enthält einen pfadfreien Archivindex und den Datenregister-Export, aber keine Workspace-Dateien oder Dateinamen aus dem vollständigen Manifest.
- Google Drive: vollständiges ZIP und Sidecar-Manifest unter dem bestehenden Projektordner im Unterordner `Trading-Radar-Laufarchive/`.
- Je Laufversuch entsteht ein eigener Unterordner `Run-<run_id>-Attempt-<run_attempt>-<commit-prefix>/`.
- ZIP und Sidecar-Manifest werden append-only gespeichert. Vorhandene Dateien werden nicht überschrieben oder gelöscht.

## Integritätsprüfung

Vor dem Drive-Upload wird der SHA-256-Wert des ZIP gegen das Sidecar-Manifest geprüft. Nach dem Upload werden Größe, MD5-Prüfsumme und Elternordner über die Drive-Metadaten erneut gelesen und verglichen. Eine Abweichung führt zum Fehler. Das Manifest enthält zusätzlich SHA-256-Prüfsummen für alle ZIP-Mitglieder.

## Diagnose / Wiederherstellung

1. Das ZIP und die gleichnamige `.manifest.json` aus dem jeweiligen Google-Drive-Laufordner herunterladen.
2. ZIP-SHA-256 mit `archive_sha256` im Sidecar-Manifest vergleichen.
3. ZIP öffnen und `TRADING_RADAR_RUN_MANIFEST.json` prüfen.
4. Jede enthaltene Datei anhand des dort hinterlegten SHA-256-Werts verifizieren.
5. Den Projektstand anhand von `commit_sha`, `run_id` und `run_attempt` zuordnen.

Es gibt keine automatische Bereinigung der Google-Drive-Laufarchive. Die langfristige Aufbewahrung und Zugriffsrechte richten sich nach dem bestehenden Google-Drive-Projektordner.

## Release-Verhalten

Der bestehende fachliche Report-Gate-Vertrag wird nicht gelockert. Zusätzlich müssen Archivaufbau, GitHub-Artifact-Upload und verifizierter Google-Drive-Upload erfolgreich sein, damit der Hauptworkflow grün werden kann. Ein fehlgeschlagener Archiv-Upload wird somit sichtbar und kann keinen grünen Lauf vortäuschen.


## Zentrales Datenregister

Der Lauf setzt `TRADING_RADAR_DATA_REGISTRY_PATH=trading_radar_data_registry.sqlite`.
Die run-scoped SQLite-Datenbank ist append-only: ein logischer Schlüssel wird genau
einmal geschrieben. Identische Wiederholungen werden wiederverwendet; abweichende
Wiederholungen werden als Konflikt protokolliert und blockieren den Registry-Export.

Aktuell instrumentierte kanonische Datenpfade:
- Yahoo-Markthistorien, die über `market_cache.get_or_fetch_dataframe/series` laufen.
- Alpaca Adjustment.ALL/IEX: SPY und die elf Sektor-ETFs.
- Die zentrale Trading-Radar-Markt-Snapshotmatrix einschließlich Stichtagen,
  Quellenstatus und SHA-256-Fingerprint.
- Abgeleitete 1M-/3M-Relative-Strength-Matrix und SMA50-Marktbreite.
- FRED-Serien über `fred_series`, einschließlich des unveränderten FRED-Rohantwort-Payloads.
- Direkte FRED-Abrufe für NFP und ADP, BLS-Serien und der BLS-ECI-Sechsserien-Bundle.
- NY Fed GSCPI, LME Official Prices und öffentliche Fed-Futures.

Das Register ist run-scoped und kein Ersatz für die langfristige Rohdatenhaltung:
SQLite, JSON-Export und sämtliche erzeugten Quelldateien werden zusammen im
Google-Drive-Laufarchiv aufbewahrt. Neue direkte Datenabrufpfade müssen vor ihrer
Nutzung im Trading-Radar an das Register angebunden werden; nicht instrumentierte
Nebenpfade werden nicht fälschlich als zentralisiert ausgewiesen.
