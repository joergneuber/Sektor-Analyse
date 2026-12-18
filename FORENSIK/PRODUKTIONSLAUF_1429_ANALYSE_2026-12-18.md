# Produktionslauf #1429 – Fehlerursachen und Korrekturgrenzen

Run `50223904781`, Job `154897728334`, Laufcommit `af107ae5711478a354698726eca4c60af51bfc6b`. Der Lauf war `NICHT_FINAL`.

Behobene Codefehler: M-06-Gruppenparser-False-Positive, öffentliche Fünf-Abschnitt-Zuordnung für Market-First/OHLCV, gespeicherter Bericht Read-back, Portfolio-XLSX-Export und zentrale Fünf-Abschnitt-Prüfung.

Nicht durch diesen Patch behoben: echter Yahoo-OHLCV-Qualitätsfehler bei `LSUG.MI`; dieser darf nicht durch Lockerung, Imputation oder erfundene Werte kaschiert werden. Der Google-Drive-XLSX-Export ist erst durch einen späteren regulären Lauf live bestätigt.

Die historische feste 168er-Prüfung ist abgeschlossen und nicht mehr Teil der offenen Anforderungen.
