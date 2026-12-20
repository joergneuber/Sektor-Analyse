# Historisches Trading-Radar-Fehlerbericht-Fixture – Run #1436

`run1436_known_failure_excerpt.txt` ist ein minimierter Auszug aus dem unveränderten Originalbericht von Run #1436. Alle übernommenen Originalzeilen wurden byte-/textgetreu aus dem Bericht kopiert und in ihrer ursprünglichen Reihenfolge belassen. Ausschließlich nicht benötigte Inhalte der Abschnitte 3 bis 5 wurden durch klar gekennzeichnete `[AUSZUG: ... ausgelassen.]`-Hinweise ersetzt; Portfolio- und Positionsdetails werden nicht in das Repository übernommen.

## Herkunft und Integrität

- GitHub Actions Hauptlauf: `50539163687` (Run #1436)
- Artifact: `trading-radar-NICHT_FINAL-50539163687`
- Artifact-ID: `17331549738`
- Artifact-SHA-256: `f9827ff012c03a0817ab86c7caef5b7a1b435899fc3bdf05a7235fc9cb696295`
- Originaldatei: `Trading_Radar(2026-12-19).txt`
- Originalgröße: `347352` Bytes
- SHA-256 der Originaldatei: `e35ee021fd7cbdbadd1e90bd889b3deb4688907a2e6201b9978cd9361937b932`

## Bewahrte historische Befunde

- DXY im Delta `106.62` gegenüber `106.29` im selben Bericht enthaltenen Live-Snapshot.
- S&P-500-Schlusskurs und 1M-Performance einschließlich historischer `Vorher`- und aktueller `Nachher`-Werte.
- Fälschlich zu `Reliance, Inc. (RS)` aufgelöste RS-Metrikbezeichnungen.
- Beschädigte Event-Start-/Endmarker.
- Makrophase `NICHT EINDEUTIG` bei gleichzeitigem Legacy-Feld `Makro-Gate: FREIGEGEBEN`.
- Beschädigte Anlage-/Identitätsmarker.

Das Fixture ist bewusst ein historischer Testdatensatz. Es wird nicht mit aktuellen Live-Daten überschrieben und darf nicht als vollständiger Originalbericht ausgegeben werden.

