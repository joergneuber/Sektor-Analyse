# EPS Yahoo Finance Pilot

## Zweck
Kleiner, isolierter Live-Test der Yahoo/yfinance-EPS-Revisionsdaten für 16 US- und EU-Ticker. Es werden GAAP und Normalized getrennt abgefragt. Für beide Kohorten wird ausschließlich die `+1y`-Zeile ausgewertet.

## Ausführung
Voraussetzung: Python 3.10+ und Internetzugang.

```bash
python -m pip install --upgrade yfinance pandas
python eps_yahoo_pilot.py
```

Ergebnisordner: `eps_pilot_results/`

Erzeugt werden:
- JSON mit Rohmetadaten, Ergebnissen und Fehlern
- CSV zur Tabellenanalyse
- Markdown-Zusammenfassung
- SHA-256-Manifest

Für einen zweiten Lauf am nächsten US-Handelstag den Befehl erneut ausführen. Die Dateien werden mit UTC-Zeitstempel versehen und nicht überschrieben.

## Pilotumfang
US: AAPL, MSFT, JPM, NVDA, GOOG, GOOGL  
EU: SAP.DE, ASML.AS, OR.PA, NESN.SW, NOVN.SW, ROG.SW, MC.PA, SIE.DE, ALV.DE, AIR.PA

EPS-Trend-Zusatzabfrage (7/30/60/90 Tage) nur für AAPL, MSFT, SAP.DE und ASML.AS.

## Wichtige Regeln
- Fehlende oder ungültige Werte werden `MISSING`, niemals 0 oder neutral.
- `NEUTRAL` nur bei zwei gültigen, gleichen Zahlen.
- Counts müssen endlich und nichtnegativ sein.
- Methodology muss als GAAP oder Normalized erkennbar sein, damit die Kohorte als gültig zählt.
- Das Skript importiert keine Projektmodule und verändert keine Projektdateien, GitHub-Inhalte oder Google Drive.
- Das Skript führt keinen automatischen Upload durch.

## Bitte zurückgeben
Nach dem Lauf bitte den gesamten Ordner `eps_pilot_results` als ZIP bereitstellen. Für den Vergleich über zwei Tage bitte beide Läufe unverändert behalten.


## GitHub Actions (optional scheduled execution)

The ZIP also contains `eps_yahoo_pilot.yml`. Copy it to
`.github/workflows/eps_yahoo_pilot.yml` in the repository.

- Schedule: Monday-Friday at **23:30 UTC**, after the US regular market close.
- Manual start remains enabled through `workflow_dispatch`.
- Results are retained as a GitHub Actions artifact for 30 days.
- No Google Drive upload, no secrets, and no changes to `main.yml`.
- The workflow is independent of the production Trading Radar workflow.

The schedule uses UTC. The local clock time in the US shifts with daylight
saving time, but the run remains after the regular US market close.
