# HEBELTRADER – Forensik der Quellenherkunft je Ticker

**Erstellt:** 08.12.2026  
**Repository:** `joergneuber/Sektor-Analyse`  
**Branch:** `main`  
**Gelesener GitHub-HEAD:** `c166977c9ac1cc11b52102509c7b31349ec648de`  
**Prüffokus:** Verhalten des Feldes `quelle` in `einzel_check_beobachtung.json` bei erneuter HEBELTRADER-Aufnahme.

## 1. Kurzbefund

**BESTÄTIGT:** Die Beobachtungsliste besitzt derzeit nur ein einzelnes Feld `quelle`. Der normale Aktualisierungspfad in `einzel_check.py` erhält diesen Wert. Der nachgelagerte HEBELTRADER-Pfad in `hebeltrader_einzel_check.py` ersetzt ihn für jeden aktuell gültigen HEBELTRADER-Ticker durch das Label der gerade verarbeiteten Ausgabe.

Damit speichert `quelle` faktisch die zuletzt gesetzte HEBELTRADER-Ausgabe, nicht die ursprüngliche Erstquelle und nicht die vollständige Herkunftshistorie.

**BESTÄTIGT:** Die drei zuvor diskutierten Felder `quelle_erstaufnahme`, `quelle_letzte_hebeltrader_ausgabe` und `hebeltrader_ausgaben` sind im aktuellen Repository-Quellstand nicht vorhanden.

## 2. Byte-/Dateiebene – aktuelle GitHub-Dateien

| Datei | GitHub-Blob-SHA |
|---|---|
| `einzel_check.py` | `2d9ad2233144c32223bf79c1f0e6ff0a2b5d77d8` |
| `hebeltrader_einzel_check.py` | `a9b763cf49d10454e77e7b2a398598409d2716d5` |

## 3. Zeilenweise / konkrete Implementierung

### 3.1 Normalisierung des Eintrags

In `_normalisiere_beobachtungseintrag()` wird das vorhandene Feld `quelle` übernommen. Fehlt es oder ist es leer, wird `"-"` eingesetzt. Der normalisierte Datensatz enthält weiterhin nur dieses eine Quellenfeld.

**Wirkung:** Die Normalisierung bewahrt einen vorhandenen Quellenwert, erzeugt aber keine zusätzliche Erstaufnahme- oder Verlaufsspalte.

### 3.2 Reguläre Aktualisierung durch `einzel_check.py`

In `aktualisiere_beobachtungsliste()` wird bei A und B/C zunächst der bisherige Wert aus dem Eintrag gelesen:

```python
quelle = (liste.get(ticker, {}).get("quelle") or "-").strip()
```

Der neue Datensatz wird danach mit demselben `quelle`-Wert gespeichert.

Beim Status `KEIN KANDIDAT` wird ein vorhandener Eintrag ebenfalls mit seinem bisherigen Quellenwert weitergeführt. Nur bei einer erstmaligen Aufnahme als `KEIN KANDIDAT` wird `quelle` auf `"-"` gesetzt.

**Ergebnis:** Der normale Einzel-Check überschreibt die bisherige Quelle nicht.

### 3.3 Nachgelagerte HEBELTRADER-Markierung

`markiere_hebeltrader_quelle(ticker_liste, issue_label)` liest `einzel_check_beobachtung.json`. Für jeden Ticker, der bereits als Dictionary-Eintrag vorhanden ist, gilt:

```python
if liste[key].get("quelle") != issue_label:
    liste[key]["quelle"] = issue_label
    changed = True
```

Die Funktion wird im `main()`-Ablauf nach dem Einzel-Check und vor `speichere_atomar(result)` aufgerufen:

```python
markiere_hebeltrader_quelle(tickers, issue["issue_label"])
speichere_atomar(result)
```

**Wirkung:** Ein vorhandenes Quellenlabel wird ersetzt, sobald der Ticker erneut in einer anderen HEBELTRADER-Ausgabe als gültiger Kandidat durch diesen Pfad läuft.

### 3.4 Konkrete Zustandsübergänge

| Vorheriges `quelle` | Neue HEBELTRADER-Ausgabe | Ergebnis |
|---|---|---|
| `HEBELTRADER 195/26` | `HEBELTRADER 229/26` | `HEBELTRADER 229/26` |
| `-` | `HEBELTRADER 229/26` | `HEBELTRADER 229/26` |
| `HEBELTRADER 229/26` | `HEBELTRADER 229/26` | unverändert |

Das ist kein hypothetischer Vorschlag, sondern die direkte Folge der bedingungslosen Ersetzung bei abweichendem Wert.

## 4. Strukturelle Prüfung – existieren die drei Verlaufsfelder?

Repositoryweite Suche im aktuellen `main` nach den exakten Feldnamen und naheliegenden Varianten ergab keine Fundstellen:

- `quelle_erstaufnahme`
- `quelle_letzte_hebeltrader_ausgabe`
- `hebeltrader_ausgaben`
- `quelle_erste`

**BESTÄTIGT:** Diese Felder existieren derzeit nicht in der geprüften Repository-Version.

`hebeltrader_einzel_check.json` speichert pro verarbeiteter Ausgabe unter anderem `issue_number`, `issue_label`, Kandidatenlisten und `einzel_check_stdout`. Das ist ein Ausgabe-/Laufdatensatz und kein dauerhaftes, tickerbezogenes Quellenregister innerhalb der Beobachtungsliste.

`trade_story_universum.py` liest ein vorhandenes `quelle`-Feld als Herkunftsinformation. Aus dem Lesen eines einzelnen Feldes entsteht jedoch keine zusätzliche Herkunftshistorie.

## 5. Beobachtete Datenlage am 08.12.2026

Die bereitgestellte `einzel_check_beobachtung.json` enthält 237 Ticker-Einträge. `quelle` ist bei den untersuchten Einträgen vorhanden.

Beispiele aus dem gelieferten Datenstand:
- `NVDA`: `HEBELTRADER 229/26`
- `CSCO`: `HEBELTRADER 229/26`
- `ABBV`: `HEBELTRADER 195/26`
- `IAG`, `PANW`, `TTE`, `GM`: `-`

**Wichtige Einschränkung:** `"-"` beweist nicht, dass ein Ticker manuell aufgenommen wurde. Es bedeutet nur, dass in diesem Feld keine konkrete HEBELTRADER-Ausgabe dokumentiert ist.

Die Werte `HEBELTRADER 195/26` bei ABBV und `HEBELTRADER 229/26` bei NVDA/CSCO zeigen, dass die Liste im gelieferten Snapshot nicht ausschließlich auf eine einzige Ausgabe vereinheitlicht wurde. Sie belegen für sich allein aber nicht die vollständige Vorgeschichte eines Tickers.

## 6. Vollständigkeit / Rekonstruktionsgrenzen

**BESTÄTIGT:** Aus dem aktuellen Feld `quelle` lässt sich die ursprüngliche Quelle nach einer späteren Überschreibung nicht zuverlässig zurückgewinnen.

**OFFEN:** Frühere HEBELTRADER-Ausgaben könnten teilweise aus historischen `hebeltrader_einzel_check.json`-Snapshots, Git-Historie, Backups oder externen Ablagen rekonstruiert werden. Dafür müssten die tatsächlich verfügbaren historischen Dateien und ihre Vollständigkeit gesondert geprüft werden. Eine vollständige Rekonstruktion wird hier nicht behauptet.

## 7. Semantische Bewertung

Der gegenwärtige Datenvertrag vermischt zwei unterschiedliche Bedeutungen:
1. Herkunft / Erstaufnahme eines Tickers;
2. zuletzt beobachtete HEBELTRADER-Ausgabe, die den Ticker erneut eingebracht hat.

Durch das Überschreiben kann die erste Bedeutung verloren gehen. Gleichzeitig kann die zweite Bedeutung nur als Einzelwert und nicht als vollständige Ausgabenliste abgebildet werden.

Das ist ein bestätigter Informationsverlust im Datenmodell. Ob das bisherige Verhalten fachlich beabsichtigt war, ist **OFFEN**. Der Codekommentar beschreibt das Feld als HEBELTRADER-Herkunft, definiert aber keine unveränderliche Erstquelle.

## 8. Zielmodell zur Entscheidung – ausdrücklich noch nicht umgesetzt

Falls die fachliche Absicht lautet, Erstquelle und wiederkehrende HEBELTRADER-Bezüge dauerhaft zu erhalten, wäre ein getrenntes Datenmodell möglich:

| Feld | Zweck | Schreibregel |
|---|---|---|
| `quelle_erstaufnahme` | erste bekannte Aufnahmequelle | nur setzen, wenn noch nicht vorhanden |
| `quelle_letzte_hebeltrader_ausgabe` | jüngste HEBELTRADER-Ausgabe, die den Ticker erneut eingebracht hat | bei neuer Ausgabe aktualisieren |
| `hebeltrader_ausgaben` | Liste aller bekannten HEBELTRADER-Ausgaben für den Ticker | neue Labels dedupliziert ergänzen |

Zusätzliche Regeln, die vor Implementierung festgelegt werden müssen:
- Umgang mit bestehenden `quelle`-Werten `"-"` und `HEBELTRADER n/yy`;
- Migration alter Einträge ohne Verlust des bisherigen Wertes;
- Deduplizierung und chronologische Sortierung der Ausgabenliste;
- Verhalten bei erneuter Verarbeitung derselben Ausgabe;
- Erhalt der Rückwärtskompatibilität für Verbraucher, die heute `quelle` lesen;
- Umgang mit manueller Erstaufnahme und späterer HEBELTRADER-Zuordnung.

**Keine dieser Änderungen wurde vorgenommen.** Das Zielmodell ist ein Entscheidungsentwurf, kein freigegebener Patch.

## 9. Regressionen / Tests

- Quellcodepfad anhand des aktuellen GitHub-Standes geprüft.
- Beobachtete Datenbeispiele aus der bereitgestellten JSON-Datei abgeglichen.
- Repositoryweite Suche nach den drei vorgeschlagenen Feldnamen und Varianten durchgeführt.
- Kein Produktionscode geändert.
- Keine JSON-Daten geändert.
- Kein automatisierter Testlauf für eine neue Implementierung möglich oder behauptet, da keine Implementierung erstellt wurde.
- Kein GitHub-Upload, Commit, Push, PR oder Workflow-Start.

## 10. Schlussfolgerung

**BESTÄTIGT:** Der aktuelle Einzelwert `quelle` ist überschreibbar. Der reguläre Einzel-Check erhält ihn, der HEBELTRADER-Nachlauf ersetzt ihn bei erneuter Zuordnung durch das aktuelle Issue-Label. Eine separate Erstquelle und eine vollständige tickerbezogene HEBELTRADER-Ausgabenhistorie sind im aktuellen Datenmodell nicht vorhanden.

**Nächste Entscheidung erforderlich:** Soll `quelle` künftig als kompatibles Alt-/Anzeige-Feld bestehen bleiben und durch die drei getrennten Herkunftsfelder ergänzt werden? Erst nach dieser fachlichen Entscheidung und ausdrücklicher Freigabe wäre eine Codeänderung vorzubereiten.
