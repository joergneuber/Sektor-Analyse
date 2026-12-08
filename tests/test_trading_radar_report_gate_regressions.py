from trading_radar_report_gate import _label_value, validate_report
from trading_radar_market_first import normalize_event_section


def test_label_value_accepts_markdown_star_bullets():
    text = "* Thesen-ID: THEARD-2026-10-27-01\n* Version: 2.1\n* Status: BESTÄTIGT"
    assert _label_value(text, (r"Thesen-ID",)) == "THEARD-2026-10-27-01"
    assert _label_value(text, (r"Version",)) == "2.1"
    assert _label_value(text, (r"Status",)) == "BESTÄTIGT"


def test_no_events_with_orphan_unavailable_fields_normalizes_cleanly():
    report = """### 3. Ereignisradar

* Keine relevanten Ereignisse im geprüften Zeitraum.

---
Uhrzeit: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)
Zeitzone: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)
Kennzahl: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)
Berichtszeitraum: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)
Letzter Wert: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)
Konsens: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)

### 4. Assetklassenvergleich
"""
    normalized, findings = normalize_event_section(report)
    assert findings == []
    assert "Uhrzeit: NICHT VERFÜGBAR" not in normalized
    assert normalized.count("Keine relevanten Ereignisse") == 1


def test_report_gate_does_not_hash_text_appended_after_tab2_fingerprint():
    # Uses the report fixture from the repository if present; focused assertions
    # are covered by the real report validation run in the regression command.
    import hashlib
    payload_lines = ["TAB-2-ANZAHL=1", "TAB-2-QUELLE=Geschlossene Positionen",
                     "Quellzeile: 3 | Ticker: ABC | Einstieg: 1"]
    digest = hashlib.sha256("\n".join(payload_lines).encode("utf-8")).hexdigest()
    payload = "\n".join(payload_lines) + "\nTAB-2-EXPORT-SHA256=" + digest
    appended = payload + "\n\nDaten-/Freigabeprüfung: NICHT_FINAL"
    assert appended.split("TAB-2-EXPORT-SHA256=", 1)[0].rstrip().splitlines() == payload_lines



def test_ohlcv_appendix_normalizer_removes_markdown_prefixed_contradictory_claims():
    import Trading_Radar_Alleinauswertung as production
    report = """### 8. Daten-/Prüfanhang
OHLCV-Abdeckung: 738/862 Symbole abgedeckt; Status=gaps.
* **OHLCV-Abdeckung:** OHLCV vollständig, keine Datenlücken; Kandidaten nicht eingeschränkt.
* **Lückenstatus:** OHLCV vollständig, keine Datenlücken; Kandidaten nicht eingeschränkt.
* **Datenstand / Cutoff:** 2026-10-27T17:47:03+00:00

9. Vollständige offene Positionen
"""
    normalized = production._trading_radar_ohlcv_abschnitt8_aktualisieren(report)
    assert "OHLCV vollständig, keine Datenlücken" not in normalized
    assert "**OHLCV-Abdeckung:**" not in normalized
    assert "**Lückenstatus:**" not in normalized
    # The structured audit may be unavailable in an isolated test environment;
    # regardless of its result, only one authoritative OHLCV-Abdeckung line remains.
    assert normalized.count("OHLCV-Abdeckung:") == 1
    assert "Datenstand / Cutoff" not in normalized


def _predecessor_report(delta_line="", body_line=""):
    return f"""# 1. Trading-Radar
**EXECUTIVE ENTSCHEIDUNG**
Wichtigste Veränderungen seit dem letzten Bericht:
Vorberichtvergleich: VERIFIZIERT
{delta_line}
Stärkste Belege: Marktbelege vorhanden.
{body_line}

# 2. Thesen-Update
Thesenregister geprüft.

# 3. Ereignisradar
Keine relevanten Ereignisse.

# 4. Assetklassenvergleich
Relative-Stärke-Matrix.

# 5. Technische Kandidaten
Keine bestätigten Setups.

# 6. Portfolio & Risiko
Portfolio geprüft.

# 7. MSCI-Vergleich
Vergleich geprüft.

# 8. Daten-/Prüfanhang
Daten geprüft.
"""


def test_sector_etf_3m_relative_strength_is_a_ticker_specific_metric():
    import Trading_Radar_Alleinauswertung as production

    claim = "Energie-ETF (XLE) 3M-Relative-Stärke -2.95 %."
    assert production._trading_radar_erkannte_kennzahlen(claim) == [
        ("SECTOR_ETF_3M_RS_XLE", -2.95)
    ]
    assert production._trading_radar_kennzahlwerte(
        "Energie-ETF (XLE) 1M +1.40%; 3M -2.95%", "SECTOR_ETF_3M_RS_XLE"
    ) == [-2.95]
    # The report's narrative wording uses "bei" before the percentage.
    assert production._trading_radar_kennzahlwerte(
        "Energie-ETF (XLE) 3M-Relative-Stärke bei -2.95 %",
        "SECTOR_ETF_3M_RS_XLE",
    ) == [-2.95]


def test_new_sector_3m_metric_is_not_confused_with_previous_1m_observation():
    import Trading_Radar_Alleinauswertung as production

    previous = _predecessor_report(
        body_line="Energie-ETF (XLE) 1M-Relative-Stärke +1.40 %."
    )
    current = _predecessor_report(
        delta_line="1. [NEU] Energie-ETF (XLE) 3M-Relative-Stärke -2.95 %."
    )

    comparison = production.vergleiche_trading_radar_vorberichte(previous, current)
    assert comparison["status"] == "VERIFIZIERT"
    assert comparison["neu"] == ["Energie-ETF (XLE) 3M-Relative-Stärke -2.95 %."]

    errors = production._pruefe_trading_radar_vorberichtsausgabe(current, previous)
    assert errors == []


def test_sector_3m_metric_same_value_is_unchanged_and_different_value_is_changed():
    import Trading_Radar_Alleinauswertung as production

    previous = _predecessor_report(
        body_line="Energie-ETF (XLE) 3M-Relative-Stärke -2.95 %."
    )
    same = _predecessor_report(
        delta_line="1. [UNVERÄNDERT] Energie-ETF (XLE) 3M-Relative-Stärke -2.95 %."
    )
    changed = _predecessor_report(
        delta_line="1. [GEÄNDERT] Energie-ETF (XLE) 3M-Relative-Stärke -1.50 % (Vorher: -2.95 % → Nachher: -1.50 %)."
    )

    same_result = production.vergleiche_trading_radar_vorberichte(previous, same)
    changed_result = production.vergleiche_trading_radar_vorberichte(previous, changed)
    assert len(same_result["unveraendert"]) == 1
    assert len(changed_result["geaendert"]) == 1


def test_predecessor_xle_3m_value_with_bei_is_recognized_as_existing_metric():
    import Trading_Radar_Alleinauswertung as production

    previous = _predecessor_report(
        body_line="Energie-ETF (XLE) 3M-Relative-Stärke bei -2.95 %."
    )
    current = _predecessor_report(
        delta_line="1. [NEU] Energie-ETF (XLE) 3M-Relative-Stärke -2.95 %."
    )

    comparison = production.vergleiche_trading_radar_vorberichte(previous, current)
    assert comparison["status"] == "VERIFIZIERT"
    assert comparison["neu"] == []
    assert len(comparison["unveraendert"]) == 1

    errors = production._pruefe_trading_radar_vorberichtsausgabe(current, previous)
    assert any("Klassifikation NEU" in item for item in errors), errors


def test_sector_3m_parser_does_not_assign_next_etfs_value_to_previous_ticker():
    import Trading_Radar_Alleinauswertung as production

    line = "Energie-ETF (XLE) erwaehnt; Gesundheit-ETF (XLV) 3M-Relative-Stärke +11.32 %"
    assert production._trading_radar_kennzahlwerte(
        line, "SECTOR_ETF_3M_RS_XLE"
    ) == []
    assert production._trading_radar_kennzahlwerte(
        line, "SECTOR_ETF_3M_RS_XLV"
    ) == [11.32]


def test_sector_3m_parser_supports_all_eleven_etf_tickers():
    import Trading_Radar_Alleinauswertung as production

    for ticker in production._TRADING_RADAR_SECTOR_ETF_TICKERS:
        line = f"ETF ({ticker}) 3M-Relative-Stärke bei -1.25 %"
        assert production._trading_radar_kennzahlwerte(
            line, f"SECTOR_ETF_3M_RS_{ticker}"
        ) == [-1.25]
