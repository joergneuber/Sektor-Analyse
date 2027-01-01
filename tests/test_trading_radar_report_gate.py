"""Focused regression coverage for the M-05..M-10 report contract."""
import importlib.util
import hashlib
import json
import pytest
import re
from pathlib import Path
import unittest

MODULE_PATH = Path(__file__).resolve().parents[1] / "trading_radar_report_gate.py"
spec = importlib.util.spec_from_file_location("radar_report_gate", MODULE_PATH)
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)


def report_fixture(*, quantity_line="", tab2_count=2, ohlcv_warning=True):
    tab2_lines = [
        f"TAB-2-ANZAHL={tab2_count}",
        "TAB-2-QUELLE=Geschlossene Positionen",
        "Quellzeile: 3 | Ticker: AAA | Einstiegsdatum: 01.08.2026 | Status: Gestoppt",
        "Quellzeile: 4 | Ticker: BBB | Einstiegsdatum: 02.08.2026 | Status: Verkauft",
    ]
    tab2_digest = hashlib.sha256("\n".join(tab2_lines).encode("utf-8")).hexdigest()
    before_hash, after_hash = "a" * 64, "b" * 64
    comparison_payload = {
        "previous_sha256": before_hash,
        "current_sha256": after_hash,
        "schema": "trading-radar-thesis-register-comparison-v1",
    }
    comparison_id = hashlib.sha256(
        json.dumps(comparison_payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    sections = [
        "1. Trading-Radar\nSetup-Status: 0 bestätigte Setups (technische Prüfkandidaten sind keine Trades; Details in Abschnitt 5).\n"
        "Basis und Lagebild mit ausführlicher Markteinordnung und nachvollziehbarem Kontext.\n"
        "- Marktregime: Selektives Risk-on mit defensiver Rotation.\n"
        "Marktregime-Datenstichtag: 2026-10-30\n"
        "- Datenstand UTC: 2026-10-30T21:30:00Z\n"
        "Indizes/Marktbreite: S&P 500 +1,0%; Marktbreite 8/11.\n"
        "Zinsen/Renditen: US 10Y Treasury bei 5,00% | Quelle: FRED DGS10 | Abrufzeit: 2026-10-30T04:30:00Z | Datenstichtag: 2026-10-29 | Einheit: % | Verzögerung: 1 Börsentag.\n"
        "Dollar/Liquidität/Volatilität: VIX: 18,00; DXY: 100,00; Liquiditätslage stabil.\n"
        "- Volatilität VIX: 18.00 | Quelle: Yahoo Finance (^VIX); Abrufzeit: 2026-10-30T21:20:00Z; Datenstichtag: 2026-10-30; Einheit: Indexpunkte; Verzögerung: Tages-Schlusskurs.\n"
        "- Dollar-Proxy DXY (DX-Y.NYB): 100.00 | Quelle: Yahoo Finance (DX-Y.NYB); Abrufzeit: 2026-10-30T21:20:00Z; Datenstichtag: 2026-10-30; Einheit: Indexpunkte; Verzögerung: Tages-Schlusskurs.\n"
        "Index S&P 500: 1M +1,0%; 3M +2,0%.\nIndex Nasdaq: 1M +0,5%; 3M +1,5%.\n"
        "MAKROPHASE\n"
        "Status: EINDEUTIG\n"
        "Phase: Aufschwung\nSonderzustand: KEINER\n"
        "Übergang nach: \n"
        "Kurzbegründung: Die vorliegenden Konjunktur- und Marktdaten stützen eine Einordnung in den mittleren Zyklus.\n"
        "Stützende Evidenz: S&P 500 1M +1,0% und 3M +2,0%; Datenstichtag 2026-10-30; Quelle: Testfixture.\n"
        "Gegenbelege: VIX 18,00 und widersprüchliche Renditesignale sind als Gegenbelege zu berücksichtigen.\n"
        "Datenlücken und Revisionen: Keine bekannten Datenlücken in dieser Testfixture.\n"
        "Makro-Gate: FREIGEGEBEN",
        "2. Thesen-Update\nThesen-ID: T-1 | Version: 2 | Status: BESTÄTIGT | gegenüber Vorversion aktualisiert.\n"
        "THESENREGISTER-VERGLEICH: PASS\nVORHER-SHA256: " + before_hash + "\nNACHHER-SHA256: " + after_hash + "\n"
        "THESENREGISTER-VERGLEICH-ID: " + comparison_id + "\n"
        "VORHER_THESEN_COUNT: 1\nVORHER_AKTIVE_THESEN: 1\nNACHHER_THESEN_COUNT: 1\nNACHHER_AKTIVE_THESEN: 1\n"
        "VORHER-THESIS-ID: T-1\nVORHER-REGISTER-VERSION: 1\nVORHER-THESIS-ACTIVE: YES\n"
        "THESEN_NEU: KEINE\nTHESEN_AKTUALISIERT: T-1\nTHESEN_UNVERAENDERT: KEINE\nTHESEN_ARCHIVIERT: KEINE\n"
        "THESIS_ID: T-1\nREGISTER-VERSION: 2\nTHESIS_ACTIVE: YES\n"
        "THESIS_STATUS: BESTÄTIGT\nTHESIS_REPLACED_BY: KEINE\nVERSION: 2",
        "3. Ereignisradar\nUhrzeit: 14:30 | Zeitzone: ET | Kennzahl: CPI | Berichtszeitraum: Q3 2026 | letzter Wert: 2.8 | Konsens: 2.9.",
        "4. Assetklassenvergleich\nRelative-Stärke-Matrix / Kapitalrotationsvergleich\nDatenstichtag: 2026-10-30. Fenster: 1M und 3M.\n"
        "Gewinner: NICHT VERFÜGBAR (Datenlücke: keine vergleichbaren Reihen). Verlierer: NICHT VERFÜGBAR. Divergenzen: keine belastbaren Daten.\n"
        "Indizes: 1M/3M NICHT VERFÜGBAR (Datenlücke: keine vergleichbaren Reihen).\n"
        "Regionen: 1M/3M NICHT VERFÜGBAR (Datenlücke: keine vergleichbaren Reihen).\n"
        "Sektoren: 1M/3M NICHT VERFÜGBAR (Datenlücke: keine vergleichbaren Reihen).\n"
        "Anlageklassen: 1M/3M NICHT VERFÜGBAR (Datenlücke: keine vergleichbaren Reihen).\n"
        "Vergleich von Assetklassen und Marktregimen.",
        "5. Technische Kandidaten\nTicker: AAA | JETZT TECHNISCH PRÜFEN | Quelle: Setups.csv | Datenstichtag: 2026-10-30 | Trigger: Breakout über 100 | Einstieg: 100 | Stop: 95 | TP1: 110 | TP2: 120 | CRV: 2 | Gegenargument: Datenlücke geprüft; Regelstatus: valide.\n"
        "Kandidatenquellen: Scanner-Quellen geprüft (2 Quellen).\n"
        "BESTÄTIGTE SETUPS: Keine bestätigten Setups. Begründung: Im geprüften Datenstand kein vollständig bestätigtes Setup.\n"
        "WATCHLIST: Keine Watchlist-Einträge. Begründung: Keine belastbaren Kurs-/Strukturtrigger aus den verfügbaren Daten ableitbar.\n"
        "VERWORFENE KANDIDATEN: Keine verworfenen Kandidaten. Begründung: Es lagen keine formal geprüften Kandidaten vor.",
        "6. Portfolio & Risiko\nGeschlossene Positionen: Tab 2 | TAB-2-ANZAHL=2 | Stop-/TP-Bestand: dokumentiert | realisierte Ergebnisse: Performance vorhanden | Konzentration und Portfolio-Risiko bewertet. " + quantity_line,
         "7. MSCI-Vergleich\nPortfolio-Gesamtperformance: NICHT VERFÜGBAR; Ø Positionsperformance: NICHT VERFÜGBAR.\n"
        "Performance-Datenlücken: Berechnungswährung fehlt; keine belegte gemeinsame Währung.",
        "8. Daten-/Prüfanhang\n" + ("OHLCV-Abdeckung: 10/10 Symbole abgedeckt; Status=gaps.\nOHLCV-Qualitätsstatus: VALID=8, MISSING=1, STALE=1, INVALID=0; Summe=10/10.\nOHLCV-Symbole-VALID: A,B,C,D,E,F,G,H\nOHLCV-Symbole-MISSING: I\nOHLCV-Symbole-STALE: J\nOHLCV-Symbole-INVALID: KEINE\nKandidaten-Mapping: vollständig.\nWARNUNG-HIST-OHLCV: missing Daten; OHLCV fehlend: Scanner/Kandidaten technisch eingeschränkt." if ohlcv_warning else "OHLCV-Abdeckung: 10/10 Symbole abgedeckt; Status=complete.\nOHLCV-Qualitätsstatus: VALID=10, MISSING=0, STALE=0, INVALID=0; Summe=10/10.\nOHLCV-Symbole-VALID: A,B,C,D,E,F,G,H,I,J\nOHLCV-Symbole-MISSING: KEINE\nOHLCV-Symbole-STALE: KEINE\nOHLCV-Symbole-INVALID: KEINE\nKandidaten-Mapping: vollständig.\nDaten geprüft und dokumentiert, keine besonderen Datenqualitätsprobleme erkannt."),
        "10.5 Geschlossene Positionen (Quelle: Tab 2 / Geschlossene Positionen)\n" + "\n".join(tab2_lines).replace(f"TAB-2-ANZAHL={tab2_count}", f"TAB-2-ANZAHL={tab2_count}") + f"\nTAB-2-EXPORT-SHA256={tab2_digest}",
        "TRADING_RADAR_FACHLICH_FINAL=FINAL",
    ]
    return "\n\n".join(sections) + "\n"


class ReportGateTests(unittest.TestCase):
    def test_m05_accepts_report_without_quantities_or_fees(self):
        self.assertEqual(gate.validate_report(report_fixture()), [])

    def test_tab2_digest_boundary_ignores_portfolio_rows_after_closed_block(self):
        text = report_fixture()
        text = text.replace(
            "TRADING_RADAR_FACHLICH_FINAL=FINAL",
            "11. American Lithium Corp. (5LA1.F) | Portfolio-Position 11\n"
            "Ticker: AMERICAN_LITHIUM | Einstiegsdatum: 01.08.2026 | Quellzeile: 999\n"
            "12. Weitere Portfolio-Position | Portfolio-Position 12\n"
            "11. Methodische Hinweise und Datenqualität\n"
            "Methodik-Inhalt bleibt erhalten.\n"
            "TRADING_RADAR_FACHLICH_FINAL=FINAL",
            1,
        )
        errors = gate.validate_report(text)
        self.assertFalse(any("Tab-2-Zählung widerspricht" in e for e in errors), errors)
        self.assertFalse(any("Tab-2-Export-Fingerprint" in e for e in errors), errors)

    def test_tab2_digest_boundary_ignores_portfolio_rows_starting_at_12(self):
        text = report_fixture()
        text = text.replace(
            "TRADING_RADAR_FACHLICH_FINAL=FINAL",
            "12. American Lithium Corp. (5LA1.F) | Portfolio-Position 12\n"
            "Ticker: AMERICAN_LITHIUM | Einstiegsdatum: 01.08.2026 | Quellzeile: 999\n"
            "13. Weitere Portfolio-Position | Portfolio-Position 13\n"
            "11. Methodische Hinweise und Datenqualität\n"
            "Methodik-Inhalt bleibt erhalten.\n"
            "TRADING_RADAR_FACHLICH_FINAL=FINAL",
            1,
        )
        errors = gate.validate_report(text)
        self.assertFalse(any("Tab-2-Zählung widerspricht" in e for e in errors), errors)
        self.assertFalse(any("Tab-2-Export-Fingerprint" in e for e in errors), errors)


    def test_m05_rejects_tab2_count_mismatch(self):
        errors = gate.validate_report(report_fixture(tab2_count=3))
        self.assertTrue(any("Tab-2-Zählung widerspricht" in e for e in errors), errors)

    def test_m05_rejects_nonempty_but_invalid_tab2_entry_date(self):
        text = report_fixture().replace(
            "Einstiegsdatum: 01.08.2026",
            "Einstiegsdatum: 31.02.2026",
            1,
        )
        errors = gate.validate_report(text)
        self.assertTrue(any("Ticker+Einstiegsdatum nicht verifizierbar" in e for e in errors), errors)

    def test_m06_requires_separate_portfolio_performance_and_position_average(self):
        text = report_fixture().replace("Portfolio-Gesamtperformance: NICHT VERFÜGBAR; Ø Positionsperformance: NICHT VERFÜGBAR.\n"
        "Performance-Datenlücken: Berechnungswährung fehlt; keine belegte gemeinsame Währung.", "Keine Performancewerte vorhanden.")
        errors = gate.validate_report(text)
        self.assertTrue(any("M-01" in e for e in errors), errors)

    def test_m07_requires_versioned_thesis(self):
        text = report_fixture().replace("Thesen-ID: T-1 | Version: 2 | Status: BESTÄTIGT | gegenüber Vorversion aktualisiert.", "Keine Theseninformationen dokumentiert.")
        errors = gate.validate_report(text)
        self.assertTrue(any("M-07" in e for e in errors), errors)

    def test_m07_accepts_explicit_unmodified_register_variant(self):
        text = report_fixture().replace(
            "Thesen-ID: T-1 | Version: 2 | Status: BESTÄTIGT | gegenüber Vorversion aktualisiert.",
            "Das Thesenregister wurde geprüft und ist unverändert; es gab keine Änderung.",
        )
        self.assertFalse(any("M-07" in e for e in gate.validate_report(text)))

    def test_m07_accepts_markdown_bold_thesis_fields(self):
        text = report_fixture().replace(
            "Thesen-ID: T-1 | Version: 2 | Status: BESTÄTIGT | gegenüber Vorversion aktualisiert.",
            "**Thesen-ID:** T-1 | **Version:** 2 | **Status:** BESTÄTIGT | gegenüber Vorversion aktualisiert.",
        )
        self.assertFalse(any("M-07" in e for e in gate.validate_report(text)))

    def test_m07_accepts_explicit_no_thesis_update_without_fabricated_id(self):
        text = report_fixture().replace(
            "Thesen-ID: T-1 | Version: 2 | Status: BESTÄTIGT | gegenüber Vorversion aktualisiert.",
            "Keine neue oder aktualisierte These; Thesenregister geprüft, keine Änderung.",
        )
        self.assertFalse(any("M-07" in e for e in gate.validate_report(text)))

    def test_m07_rejects_noncanonical_change_descriptor_as_lifecycle_status(self):
        text = report_fixture().replace(
            "Status: BESTÄTIGT",
            "Status: Aktualisiert",
        )
        self.assertTrue(any("M-07" in e for e in gate.validate_report(text)))

    def test_m08_requires_event_detail(self):
        text = report_fixture().replace("Uhrzeit: 14:30 | Zeitzone: ET | Kennzahl: CPI | Berichtszeitraum: Q3 2026 | letzter Wert: 2.8 | Konsens: 2.9.", "Ein wichtiges makroökonomisches Ereignis wurde angekündigt und wird beobachtet.")
        errors = gate.validate_report(text)
        self.assertTrue(any("M-08" in e for e in errors), errors)


    def test_m08_validates_each_event_record_independently(self):
        text = report_fixture().replace(
            "Uhrzeit: 14:30 | Zeitzone: ET | Kennzahl: CPI | Berichtszeitraum: Q3 2026 | letzter Wert: 2.8 | Konsens: 2.9.",
            "- CPI Veröffentlichung | Uhrzeit: 14:30 | Zeitzone: ET | Kennzahl: CPI | Berichtszeitraum: Q3 2026 | letzter Wert: 2.8 | Konsens: 2.9.\n"
            "- Arbeitsmarktdaten | Uhrzeit: TBD | Zeitzone: ET | Kennzahl: NFP | Berichtszeitraum: Oktober 2026 | Konsens: 150000.",
        )
        errors = gate.validate_report(text)
        self.assertTrue(any("M-08: Ereignisdatensatz 2" in e for e in errors), errors)

    def test_m08_accepts_markdown_bold_field_labels(self):
        text = report_fixture().replace(
            "Uhrzeit: 14:30 | Zeitzone: ET | Kennzahl: CPI | Berichtszeitraum: Q3 2026 | letzter Wert: 2.8 | Konsens: 2.9.",
            "**Uhrzeit:** 14:30 | **Zeitzone:** ET | **Kennzahl:** CPI | "
            "**Berichtszeitraum:** Q3 2026 | **letzter Wert:** 2.8 | **Konsens:** 2.9.",
        )
        self.assertFalse(any("M-08" in e for e in gate.validate_report(text)))

    def test_m08_scenario_bullets_are_continuations_of_the_fomc_record(self):
        text = report_fixture().replace(
            "Uhrzeit: 14:30 | Zeitzone: ET | Kennzahl: CPI | Berichtszeitraum: Q3 2026 | letzter Wert: 2.8 | Konsens: 2.9.",
            "- Ereignis: FOMC-Zinsentscheid\n"
            "  Datum: 2026-10-28\n"
            "  Quelle: Federal Reserve, offizieller Kalender\n"
            "  Uhrzeit: 14:00 | Zeitzone: America/New_York | Kennzahl: Fed Funds Rate | "
            "Zeitraum: Sitzung 2026-10-28 | letzter Wert: 3,75%-4,00% | Konsens: 3,75%-4,00%.\n"
            "- Szenarien unter Konsens: unerwartete Zinssenkung\n"
            "- Szenarien entsprechend Konsens: Korridor bleibt unverändert\n"
            "- Szenarien über Konsens: unerwartete Zinserhöhung\n"
            "- Reaktionskanäle: Anleihen, Devisen, Aktien\n"
            "- Auswirkung: Volatilität bei Zins-Assets; keine zweite Ereignisidentität.",
        )
        errors = gate.validate_report(text)
        self.assertFalse(any("M-08" in e for e in errors), errors)

    def test_m08_ignores_all_caps_event_section_preamble_before_real_event(self):
        text = report_fixture().replace(
            "Uhrzeit: 14:30 | Zeitzone: ET | Kennzahl: CPI | Berichtszeitraum: Q3 2026 | letzter Wert: 2.8 | Konsens: 2.9.",
            "\nRELEVANTE EREIGNISSE\n\n"
            "- Ereignis: CPI Veröffentlichung\n"
            "  Uhrzeit: 14:30\n"
            "  Zeitzone: ET\n"
            "  Kennzahl: CPI\n"
            "  Berichtszeitraum: Q3 2026\n"
            "  Letzter Wert: 2.8 | Konsens: 2.9.",
        )
        errors = gate.validate_report(text)
        self.assertFalse(any(error.startswith("M-08:") for error in errors), errors)

    def test_m08_ignores_preamble_but_still_rejects_incomplete_real_event(self):
        text = report_fixture().replace(
            "Uhrzeit: 14:30 | Zeitzone: ET | Kennzahl: CPI | Berichtszeitraum: Q3 2026 | letzter Wert: 2.8 | Konsens: 2.9.",
            "RELEVANTE EREIGNISSE\n\n"
            "- Ereignis: CPI Veröffentlichung\n"
            "  Uhrzeit: 14:30\n"
            "  Zeitzone: ET\n"
            "  Kennzahl: CPI\n"
            "  Letzter Wert: 2.8 | Konsens: 2.9.",
        )
        errors = gate.validate_report(text)
        self.assertTrue(any(error.startswith("M-08:") for error in errors), errors)

    def test_m08_accepts_separate_complete_event_records(self):
        text = report_fixture().replace(
            "Uhrzeit: 14:30 | Zeitzone: ET | Kennzahl: CPI | Berichtszeitraum: Q3 2026 | letzter Wert: 2.8 | Konsens: 2.9.",
            "- CPI Veröffentlichung | Uhrzeit: 14:30 | Zeitzone: ET | Kennzahl: CPI | Berichtszeitraum: Q3 2026 | letzter Wert: 2.8 | Konsens: 2.9.\n"
            "- Arbeitsmarktdaten | Uhrzeit: 08:30 | Zeitzone: ET | Kennzahl: NFP | Berichtszeitraum: Oktober 2026 | letzter Wert: 140000 | Konsens: 150000.",
        )
        self.assertFalse(any("M-08" in e for e in gate.validate_report(text)))

    def test_m09_requires_actionable_candidate_fields(self):
        text = report_fixture().replace("JETZT TECHNISCH PRÜFEN | Quelle: Setups.csv | Datenstichtag: 2026-10-30 | Trigger: Breakout über 100 | Einstieg: 100 | Stop: 95 | TP1: 110 | TP2: 120 | CRV: 2 | Gegenargument: Datenlücke geprüft; Regelstatus: valide.", "Ein technischer Kandidat ist vorhanden, aber ohne konkrete Handlungsfelder.")
        errors = gate.validate_report(text)
        self.assertTrue(any("M-09" in e for e in errors), errors)

    def test_m10_requires_ohlcv_warning_and_candidate_impact(self):
        errors = gate.validate_report(report_fixture(ohlcv_warning=False))
        self.assertTrue(any("M-10" in e for e in errors), errors)


    def test_m06_rejects_placeholder_performance_values(self):
        text = report_fixture().replace(
            "Portfolio-Gesamtperformance: NICHT VERFÜGBAR; Ø Positionsperformance: NICHT VERFÜGBAR.\n"
        "Performance-Datenlücken: Berechnungswährung fehlt; keine belegte gemeinsame Währung.",
            "Portfolio-Gesamtperformance: TBD; Ø Positionsperformance: Platzhalter.",
        )
        errors = gate.validate_report(text)
        self.assertTrue(any("M-01" in e for e in errors), errors)

    def test_m07_rejects_empty_identity_and_invalid_status(self):
        text = report_fixture().replace(
            "Thesen-ID: T-1 | Version: 2 | Status: BESTÄTIGT | gegenüber Vorversion aktualisiert.",
            "Thesen-ID: | Version: 0 | Status: vielleicht.",
        )
        errors = gate.validate_report(text)
        self.assertTrue(any("M-07" in e for e in errors), errors)

    def test_m08_rejects_placeholder_event_values(self):
        text = report_fixture().replace(
            "Uhrzeit: 14:30 | Zeitzone: ET | Kennzahl: CPI | Berichtszeitraum: Q3 2026 | letzter Wert: 2.8 | Konsens: 2.9.",
            "Uhrzeit: TBD | Zeitzone: ET | Kennzahl: | Berichtszeitraum: N/A | letzter Wert: TBD.",
        )
        errors = gate.validate_report(text)
        self.assertTrue(any("M-08" in e for e in errors), errors)

    def test_m09_rejects_non_numeric_levels_and_crv(self):
        text = report_fixture().replace(
            "Einstieg: 100 | Stop: 95 | TP1: 110 | TP2: 120 | CRV: 2",
            "Einstieg: bald | Stop: tief | TP1: später | TP2: offen | CRV: gut",
        )
        errors = gate.validate_report(text)
        self.assertTrue(any("M-09" in e for e in errors), errors)


    def test_m09_rejects_number_embedded_in_prose(self):
        text = report_fixture().replace(
            "Einstieg: 100 | Stop: 95 | TP1: 110 | TP2: 120 | CRV: 2",
            "Einstieg: bald 100 | Stop: 95 | TP1: 110 | TP2: 120 | CRV: 2",
        )
        errors = gate.validate_report(text)
        self.assertTrue(any("M-09" in e for e in errors), errors)

    def test_m09_accepts_complete_numeric_values_with_units(self):
        text = report_fixture().replace(
            "Einstieg: 100 | Stop: 95 | TP1: 110 | TP2: 120 | CRV: 2",
            "Einstieg: 100,50 EUR | Stop: 95,00 EUR | TP1: 110,00 EUR | TP2: 120,00 EUR | CRV: 2,0x",
        )
        self.assertEqual(gate.validate_report(text), [])

    def test_m08_accepts_labeled_event_values_on_following_lines(self):
        text = report_fixture().replace(
            "Uhrzeit: 14:30 | Zeitzone: ET | Kennzahl: CPI | Berichtszeitraum: Q3 2026 | letzter Wert: 2.8 | Konsens: 2.9.",
            "Uhrzeit:\n14:30\nZeitzone:\nAmerica/New_York\nKennzahl:\nCPI\nBerichtszeitraum:\nQ3 2026\nletzter Wert:\n2.8",
        )
        self.assertEqual(gate.validate_report(text), [])

    def test_m08_accepts_explicit_no_relevant_events(self):
        text = report_fixture().replace(
            "Uhrzeit: 14:30 | Zeitzone: ET | Kennzahl: CPI | Berichtszeitraum: Q3 2026 | letzter Wert: 2.8 | Konsens: 2.9.",
            "Keine relevanten Ereignisse im Berichtszeitraum.",
        )
        self.assertEqual(gate.validate_report(text), [])

    def test_m09_accepts_explicit_no_actionable_candidates(self):
        text = report_fixture().replace(
            "Ticker: AAA | JETZT TECHNISCH PRÜFEN | Quelle: Setups.csv | Datenstichtag: 2026-10-30 | Trigger: Breakout über 100 | Einstieg: 100 | Stop: 95 | TP1: 110 | TP2: 120 | CRV: 2 | Gegenargument: Datenlücke geprüft; Regelstatus: valide.",
            "Keine belastbaren technischen Kandidaten; fehlende Voraussetzungen werden nicht als Setup ausgegeben.",
        )
        self.assertEqual(gate.validate_report(text), [])

    def test_m10_rejects_no_gap_claim_when_status_counts_include_non_valid_symbols(self):
        text = report_fixture().replace(
            "WARNUNG-HIST-OHLCV: missing Daten; OHLCV fehlend: Scanner/Kandidaten technisch eingeschränkt.",
            "OHLCV vollständig und keine Datenlücken; Kandidaten nicht eingeschränkt und unverändert valide.",
        )
        errors = gate.validate_report(text)
        self.assertTrue(any("Freitext behauptet Datenlückenfreiheit" in error for error in errors), errors)

    def test_m10_accepts_existing_complete_coverage_wording_without_analysis_restriction(self):
        text = report_fixture().replace(
            "WARNUNG-HIST-OHLCV: missing Daten; OHLCV fehlend: Scanner/Kandidaten technisch eingeschränkt.",
            "OHLCV vollständig für die definierten Scanner- und Benchmark-Universen; "
            "keine technischen Datenlücken, welche die Sektor-Analyse einschränken.",
        )
        self.assertFalse(any("M-10" in error for error in gate.validate_report(text)), gate.validate_report(text))

    def test_non_final_report_blocked(self):
        errors = gate.validate_report(report_fixture().replace("TRADING_RADAR_FACHLICH_FINAL=FINAL", "TRADING_RADAR_FACHLICH_FINAL=NICHT_FINAL"))
        self.assertTrue(any("NICHT_FINAL" in e for e in errors), errors)


    def _recompute_tab2_digest(self, text):
        start = text.index("10.5 Geschlossene Positionen")
        status_start = text.index("TRADING_RADAR_FACHLICH_FINAL=")
        block_lines = text[start:status_start].splitlines()[1:]
        digest = hashlib.sha256("\n".join(
            line.rstrip() for line in block_lines
            if not line.startswith("TAB-2-EXPORT-SHA256=")
        ).strip().encode("utf-8")).hexdigest()
        return re.sub(
            r"(?m)^TAB-2-EXPORT-SHA256=[0-9a-f]{64}$",
            f"TAB-2-EXPORT-SHA256={digest}",
            text,
        )

    def test_m05_allows_same_ticker_with_distinct_entry_dates(self):
        text = report_fixture(tab2_count=2).replace(
            "Quellzeile: 4 | Ticker: BBB | Einstiegsdatum: 02.08.2026 | Status: Verkauft",
            "Quellzeile: 5 | Ticker: AAA | Einstiegsdatum: 02.08.2026 | Status: Gestoppt",
        )
        text = self._recompute_tab2_digest(text)
        errors = gate.validate_report(text)
        self.assertFalse(any("Positionsschluessel" in e for e in errors), errors)
        self.assertFalse(any("Fingerabdruck" in e for e in errors), errors)

    def test_m05_rejects_same_ticker_and_same_entry_date(self):
        text = report_fixture(tab2_count=2).replace(
            "Quellzeile: 4 | Ticker: BBB | Einstiegsdatum: 02.08.2026 | Status: Verkauft",
                        "Quellzeile: 5 | Ticker: AAA | Einstiegsdatum: 2026-08-01 | Status: Gestoppt",
        )
        text = self._recompute_tab2_digest(text)
        errors = gate.validate_report(text)
        self.assertTrue(any("Positionsschluessel Ticker+Einstiegsdatum doppelt" in e for e in errors), errors)

    def test_m05_rejects_nonempty_but_invalid_entry_dates(self):
        for invalid_date in ("32.13.2026", "2026-02-30", "Datum unbekannt", "TBD"):
            with self.subTest(invalid_date=invalid_date):
                text = report_fixture().replace(
                    "Einstiegsdatum: 02.08.2026", f"Einstiegsdatum: {invalid_date}"
                )
                text = self._recompute_tab2_digest(text)
                errors = gate.validate_report(text)
                self.assertTrue(
                    any("Positionsidentitaet fehlt" in e for e in errors), errors
                )

    def test_m05_accepts_all_contract_entry_date_formats(self):
        for valid_date in ("02.08.2026", "2026-08-02", "02/08/2026"):
            with self.subTest(valid_date=valid_date):
                text = report_fixture().replace(
                    "Einstiegsdatum: 02.08.2026", f"Einstiegsdatum: {valid_date}"
                )
                text = self._recompute_tab2_digest(text)
                errors = gate.validate_report(text)
                self.assertFalse(any("Positionsidentitaet fehlt" in e for e in errors), errors)

    def test_m05_rejects_missing_entry_date(self):
        text = report_fixture(tab2_count=2).replace(
            "Einstiegsdatum: 02.08.2026 | ", ""
        )
        text = self._recompute_tab2_digest(text)
        errors = gate.validate_report(text)
        self.assertTrue(any("Positionsidentitaet fehlt" in e for e in errors), errors)

    def test_m05_rejects_duplicate_source_row_identity_even_with_distinct_trade_key(self):
        text = report_fixture(tab2_count=2).replace(
            "Quellzeile: 4 | Ticker: BBB | Einstiegsdatum: 02.08.2026 | Status: Verkauft",
            "Quellzeile: 3 | Ticker: BBB | Einstiegsdatum: 02.08.2026 | Status: Verkauft",
        )
        text = self._recompute_tab2_digest(text)
        errors = gate.validate_report(text)
        self.assertTrue(any("Quellzeilennummer ist doppelt" in e for e in errors), errors)

    def test_m12_rejects_tab2_export_fingerprint_mismatch(self):
        text = report_fixture().replace("Ticker: BBB | Einstiegsdatum: 02.08.2026 | Status: Verkauft", "Ticker: BBB | Einstiegsdatum: 02.08.2026 | Status: Geaendert")
        errors = gate.validate_report(text)
        self.assertTrue(any("Fingerabdruck stimmt nicht" in e for e in errors), errors)

    def test_m05_fingerprint_excludes_following_chapter_11(self):
        text = report_fixture().replace(
            "10.5 Geschlossene Positionen (Quelle: Tab 2 / Geschlossene Positionen)",
            "10.5 Geschlossene Positionen (Quelle: Tab 2 / Geschlossene Positionen)\n",
        ).replace(
            "TRADING_RADAR_FACHLICH_FINAL=FINAL",
            "11. Methodische Hinweise und Datenqualität\nMethodik ist dokumentiert und gehört nicht zum Tab-2-Export.\n\nTRADING_RADAR_FACHLICH_FINAL=FINAL",
        )
        errors = gate.validate_report(text)
        self.assertFalse(any("Fingerabdruck" in e for e in errors), errors)

    def test_m06_rejects_placeholder_even_if_unavailable_prose_also_exists(self):
        text = report_fixture().replace(
            "Portfolio-Gesamtperformance: NICHT VERFÜGBAR; Ø Positionsperformance: NICHT VERFÜGBAR.\n"
        "Performance-Datenlücken: Berechnungswährung fehlt; keine belegte gemeinsame Währung.",
            "Portfolio-Gesamtperformance: TBD; Ø Positionsperformance: Platzhalter.\n"
            "Portfolio-Gesamtperformance nicht verfügbar; Ø Positionsperformance nicht verfügbar.",
        )
        errors = gate.validate_report(text)
        self.assertTrue(any("M-01" in e for e in errors), errors)

    def test_m08_accepts_explicit_unavailable_status_for_each_event_field(self):
        text = report_fixture().replace(
            "Uhrzeit: 14:30 | Zeitzone: ET | Kennzahl: CPI | Berichtszeitraum: Q3 2026 | letzter Wert: 2.8 | Konsens: 2.9.",
            "Uhrzeit: NICHT VERFÜGBAR | Zeitzone: NICHT VERFÜGBAR | "
            "Kennzahl: NICHT VERFÜGBAR | Berichtszeitraum: NICHT VERFÜGBAR | "
            "Letzter Wert: NICHT VERFÜGBAR | Konsens: NICHT VERFÜGBAR",
        )
        self.assertFalse(any("M-08" in e for e in gate.validate_report(text)))


    def test_m09_rejects_implausible_long_stop_above_entry(self):
        text = report_fixture().replace(
            "Ticker: AAA | JETZT TECHNISCH PRÜFEN | Quelle: Setups.csv | Datenstichtag: 2026-10-30 | Trigger: Breakout über 100 | Einstieg: 100 | Stop: 95 | TP1: 110 | TP2: 120 | CRV: 2",
            "Ticker: AAA | Richtung: LONG | JETZT TECHNISCH PRÜFEN | Quelle: Setups.csv | Datenstichtag: 2026-10-30 | Trigger: Breakout über 100 | Einstieg: 100 | Stop: 105 | TP1: 110 | TP2: 120 | CRV: 2",
        )
        errors = gate.validate_report(text)
        self.assertTrue(any("unplausible Stop-/TP1-Lage" in error for error in errors), errors)

    def test_m09_accepts_explicit_short_direction_and_short_crv_geometry(self):
        text = report_fixture().replace(
            "Ticker: AAA | JETZT TECHNISCH PRÜFEN | Quelle: Setups.csv | Datenstichtag: 2026-10-30 | Trigger: Breakout über 100 | Einstieg: 100 | Stop: 95 | TP1: 110 | TP2: 120 | CRV: 2",
            "Ticker: AAA | Richtung: SHORT | JETZT TECHNISCH PRÜFEN | Quelle: Setups.csv | Datenstichtag: 2026-10-30 | Trigger: Breakdown unter 100 | Einstieg: 100 | Stop: 105 | TP1: 90 | TP2: 80 | CRV: 2",
        )
        errors = gate.validate_report(text)
        self.assertFalse(any("M-09" in error for error in errors), errors)

    def test_m09_accepts_explicit_long_direction_and_long_crv_geometry(self):
        text = report_fixture().replace(
            "Ticker: AAA | JETZT TECHNISCH PRÜFEN | Quelle: Setups.csv | Datenstichtag: 2026-10-30 | Trigger: Breakout über 100 | Einstieg: 100 | Stop: 95 | TP1: 110 | TP2: 120 | CRV: 2",
            "Ticker: AAA | Richtung: LONG | JETZT TECHNISCH PRÜFEN | Quelle: Setups.csv | Datenstichtag: 2026-10-30 | Trigger: Breakout über 100 | Einstieg: 100 | Stop: 95 | TP1: 110 | TP2: 120 | CRV: 2",
        )
        errors = gate.validate_report(text)
        self.assertFalse(any("M-09" in error for error in errors), errors)

    def test_m09_rejects_trigger_comparator_that_conflicts_with_long_direction(self):
        text = report_fixture().replace("Trigger: Breakout über 100", "Trigger: Breakdown unter 100")
        errors = gate.validate_report(text)
        self.assertTrue(any("objektiven Trigger" in error and "Richtung" in error for error in errors), errors)

    def test_m09_infers_short_direction_when_direction_is_missing(self):
        # Regression for the former bug: the valid SHORT geometry used the
        # LONG risk formula and produced a negative risk.
        text = report_fixture().replace("Trigger: Breakout über 100", "Trigger: Breakdown unter 100").replace(
            "Einstieg: 100 | Stop: 95 | TP1: 110 | TP2: 120 | CRV: 2",
            "Einstieg: 100 | Stop: 105 | TP1: 90 | TP2: 80 | CRV: 2",
        )
        errors = gate.validate_report(text)
        self.assertFalse(any("M-09" in error for error in errors), errors)

    def test_m09_infers_long_direction_when_direction_is_missing(self):
        errors = gate.validate_report(report_fixture())
        self.assertFalse(any("M-09" in error for error in errors), errors)

    def test_m09_rejects_missing_direction_with_ambiguous_geometry(self):
        baseline = "Einstieg: 100 | Stop: 95 | TP1: 110 | TP2: 120 | CRV: 2"
        invalid_geometries = (
            "Einstieg: 100 | Stop: 105 | TP1: 110 | TP2: 120 | CRV: 2",
            "Einstieg: 100 | Stop: 95 | TP1: 90 | TP2: 80 | CRV: 2",
        )
        for geometry in invalid_geometries:
            with self.subTest(geometry=geometry):
                text = report_fixture().replace(baseline, geometry)
                errors = gate.validate_report(text)
                self.assertTrue(
                    any("unplausible Stop-/TP1-Lage" in error for error in errors),
                    errors,
                )

    def test_m09_rejects_unknown_explicit_direction_instead_of_inferring(self):
        text = report_fixture().replace(
            "Ticker: AAA | JETZT TECHNISCH PRÜFEN | Quelle: Setups.csv | Datenstichtag: 2026-10-30 | Trigger: Breakout über 100 | Einstieg: 100 | Stop: 95 | TP1: 110 | TP2: 120 | CRV: 2",
            "Ticker: AAA | Richtung: NEUTRAL | JETZT TECHNISCH PRÜFEN | Quelle: Setups.csv | Datenstichtag: 2026-10-30 | Trigger: Breakdown unter 100 | Einstieg: 100 | Stop: 105 | TP1: 90 | TP2: 80 | CRV: 2",
        )
        errors = gate.validate_report(text)
        self.assertTrue(any("unplausible Stop-/TP1-Lage" in error for error in errors), errors)

    def test_m09_rejects_explicit_direction_contradicting_tp1_geometry(self):
        text = report_fixture().replace(
            "Ticker: AAA | JETZT TECHNISCH PRÜFEN | Quelle: Setups.csv | Datenstichtag: 2026-10-30 | Trigger: Breakout über 100 | Einstieg: 100 | Stop: 95 | TP1: 110 | TP2: 120 | CRV: 2",
            "Ticker: AAA | Richtung: SHORT | JETZT TECHNISCH PRÜFEN | Quelle: Setups.csv | Datenstichtag: 2026-10-30 | Trigger: Breakdown unter 100 | Einstieg: 100 | Stop: 105 | TP1: 110 | TP2: 120 | CRV: 2",
        )
        errors = gate.validate_report(text)
        self.assertTrue(any("unplausible Stop-/TP1-Lage" in error for error in errors), errors)

    def test_m09_rejects_missing_direction_when_stop_or_tp1_equals_entry(self):
        baseline = "Einstieg: 100 | Stop: 95 | TP1: 110 | TP2: 120 | CRV: 2"
        invalid_geometries = (
            "Einstieg: 100 | Stop: 100 | TP1: 110 | TP2: 120 | CRV: 2",
            "Einstieg: 100 | Stop: 95 | TP1: 100 | TP2: 120 | CRV: 2",
        )
        for geometry in invalid_geometries:
            with self.subTest(geometry=geometry):
                text = report_fixture().replace(baseline, geometry)
                errors = gate.validate_report(text)
                self.assertTrue(
                    any("unplausible Stop-/TP1-Lage" in error for error in errors),
                    errors,
                )

    def test_m09_candidate_fields_are_not_borrowed_from_another_record(self):
        candidate_block = (
            "5. Technische Kandidaten\n"
            "- Ticker: AAA | JETZT TECHNISCH PRÜFEN | Quelle: Setups.csv | Datenstichtag: 2026-10-30 | Trigger: Breakout über 100 | Einstieg: 100 | Stop: 95 | TP1: 110 | TP2: 120 | CRV: 2 | Gegenargument: Risiko vorhanden | Regelstatus: valide\n"
            "- Ticker: BBB | AUF TRIGGER WARTEN | Trigger: fehlt"
        )
        text = report_fixture().replace(
            "5. Technische Kandidaten\nTicker: AAA | JETZT TECHNISCH PRÜFEN | Quelle: Setups.csv | Datenstichtag: 2026-10-30 | Trigger: Breakout über 100 | Einstieg: 100 | Stop: 95 | TP1: 110 | TP2: 120 | CRV: 2 | Gegenargument: Datenlücke geprüft; Regelstatus: valide.",
            candidate_block,
        )
        errors = gate.validate_report(text)
        self.assertTrue(any("Kandidat 2" in error and "M-09" in error for error in errors), errors)


    def test_phase4_rejects_legacy_scenario_fields_even_in_non_final_reports(self):
        report = report_fixture().replace(
            "MAKROPHASE\n",
            "Basisszenario: veralteter Block\nMAKROPHASE\n",
            1,
        )
        errors = gate.validate_report(report)
        self.assertTrue(
            any("veraltetes Makro-Szenariofeld 'Basisszenario'" in error for error in errors),
            errors,
        )
        non_final = report.replace("TRADING_RADAR_FACHLICH_FINAL=FINAL", "TRADING_RADAR_FACHLICH_FINAL=NICHT_FINAL")
        errors_non_final = gate.validate_report(non_final)
        self.assertTrue(
            any("veraltetes Makro-Szenariofeld 'Basisszenario'" in error for error in errors_non_final),
            errors_non_final,
        )

    def test_m06_accepts_explicit_zero_confirmed_setups(self):
        report = report_fixture().replace(
            "BESTÄTIGTE SETUPS: Keine bestätigten Setups. Begründung: Im geprüften Datenstand kein vollständig bestätigtes Setup.",
            "BESTÄTIGTE SETUPS: 0 bestätigte Setups – Begründung: kein bestätigter Trigger.",
        )
        errors = gate.validate_report(report)
        self.assertFalse(any("M-06:" in error for error in errors), errors)

    def test_m06_rejects_zero_confirmed_setups_with_setup_record(self):
        report = report_fixture().replace(
            "BESTÄTIGTE SETUPS: Keine bestätigten Setups. Begründung: Im geprüften Datenstand kein vollständig bestätigtes Setup.",
            "BESTÄTIGTE SETUPS: 0 bestätigte Setups – Begründung: kein bestätigter Trigger.\n"
            "- Name: Alpha AG (ABC) | Setup-ID: S-1 | Quelle: Setups.csv | Status: valide | "
            "Begründung: Alles ok | Trigger: Breakout über 100",
        )
        errors = gate.validate_report(report)
        self.assertTrue(
            any("meldet null Setups, enthält aber zugleich Setup-Datensätze" in error for error in errors),
            errors,
        )

    def test_m06_rejects_source_validity_as_substitute_for_confirmed_setup_evidence(self):
        report = report_fixture().replace(
            "BESTÄTIGTE SETUPS: Keine bestätigten Setups. Begründung: Im geprüften Datenstand kein vollständig bestätigtes Setup.",
            "BESTÄTIGTE SETUPS:\n- Name: Alpha AG (ABC) | Setup-ID: S-1 | Quelle: Setups.csv | Status: valide | Begründung: Alles ok | Trigger: Breakout über 100",
        )
        errors = gate.validate_report(report)
        self.assertTrue(any("Bestätigtes Setup 1 ist nicht technisch nachgewiesen" in error for error in errors), errors)

    def test_m06_accepts_complete_multiline_confirmed_setup_summary(self):
        complete = (
            "BESTÄTIGTE SETUPS:\n"
            "- Name: Alpha AG (ABC) | Setup-ID: S-1 | Quelle: Setups.csv\n"
            "  Richtung: LONG | Verknüpfte These: TH-1\n"
            "  Technische Bestätigung: BESTÄTIGT | Datenstichtag: 2026-10-30\n"
            "  Einstieg: 100 | Stop: 95 | CRV: 2.0\n"
            "  Gegenargument: keines | Datenlücken: keine | Regel-/Datenstatus: PASS | Trigger: Breakout über 100"
        )
        report = report_fixture().replace(
            "BESTÄTIGTE SETUPS: Keine bestätigten Setups. Begründung: Im geprüften Datenstand kein vollständig bestätigtes Setup.",
            complete,
        )
        errors = gate.validate_report(report)
        self.assertFalse(any("Bestätigtes Setup 1" in error for error in errors), errors)

    def test_m06_rejects_confirmed_setup_below_crv1_minimum(self):
        complete = (
            "BESTÄTIGTE SETUPS:\n"
            "- Name: Alpha AG (ABC) | Setup-ID: S-1 | Quelle: Setups.csv | Richtung: LONG | "
            "Verknüpfte These: TH-1 | Technische Bestätigung: BESTÄTIGT | Datenstichtag: 2026-10-30 | "
            "Einstieg: 100 | Stop: 95 | CRV: 0.9 | Gegenargument: keines | Datenlücken: keine | "
            "Regel-/Datenstatus: PASS | Trigger: Breakout über 100"
        )
        report = report_fixture().replace(
            "BESTÄTIGTE SETUPS: Keine bestätigten Setups. Begründung: Im geprüften Datenstand kein vollständig bestätigtes Setup.",
            complete,
        )
        errors = gate.validate_report(report)
        self.assertTrue(any("unterschreitet CRV1 >= 1" in error for error in errors), errors)

    def test_m03_rejects_unverifiable_candidate_mapping_claimed_unrestricted(self):
        report = report_fixture().replace(
            "Kandidaten-Mapping: vollständig.",
            "Kandidaten-Mapping: NICHT VERIFIZIERBAR.\nKandidaten nicht eingeschränkt.",
        )
        errors = gate.validate_report(report)
        self.assertTrue(any("Kandidaten-Mapping ist NICHT VERIFIZIERBAR" in error for error in errors), errors)

    def test_m01_rejects_portfolio_underperformance_claim_when_portfolio_metric_unavailable(self):
        report = report_fixture().replace(
            "Basis und Lagebild mit ausführlicher Markteinordnung und nachvollziehbarem Kontext.",
            "Basis und Lagebild mit ausführlicher Markteinordnung und nachvollziehbarem Kontext.\n"
            "Underperformance des Portfolios (-9,62% vs. MSCI World Benchmark seit 07.08.2026).",
        )
        errors = gate.validate_report(report)
        self.assertTrue(any("Numerische System-/Benchmark-Performance außerhalb" in error for error in errors), errors)


if __name__ == "__main__":
    unittest.main()


def test_nontradable_candidate_with_explicit_unavailable_levels_is_not_a_m09_trade_failure():
    from trading_radar_report_gate import validate_report
    report = """# 1. Trading-Radar
**Hauptthese**: Beispielthese mit Marktbelegen.
Indizes/Marktbreite: Index stabil.
Zinsen/Renditen: Rendite bleibt restriktiv.
Dollar/Liquidität/Volatilität: VIX stabil, Dollar hoch.
Marktregime: Selektiv.
Basisszenario: Defensive Rotation.

# 2. Thesen-Update
**Thesen-ID**: TH-1
**Version**: 1
**Status**: WARTET AUF EREIGNIS
**Gegenbelege**: Marktbreite schwach.
**Alternative**: Rotation setzt sich nicht fort.
**Bestätigungstrigger**: Qualitätsindex bricht über Hoch.
**Invalidierungstrigger**: Rendite steigt über Schwelle.

# 3. Ereignisradar
Keine relevanten Ereignisse im geprüften Zeitraum.

# 4. Assetklassenvergleich
Aktien relativ stärker.

# 5. Technische Kandidaten
NICHT HANDELBAR:
- **Asset/Ticker**: American Electric Power Company, Inc. (AEP)
  - **Statusgruppe**: NICHT HANDELBAR
  - **Trigger**: A-Status gemeldet; unabhängiges technisches Setup nicht bestätigt.
  - **Einstieg**: NICHT VERFÜGBAR
  - **Stop**: NICHT VERFÜGBAR
  - **TP1**: NICHT VERFÜGBAR
  - **TP2**: NICHT VERFÜGBAR
  - **CRV**: NICHT VERFÜGBAR
  - **Gegenargument**: Handelslevels fehlen.
  - **Regel-/Datenstatus**: NICHT HANDELBAR – Statusmeldung ist kein Kauf.

# 6. Portfolio & Risiko
Keine offenen Positionen.

# 7. MSCI-Vergleich
Kennzahlen nicht verfügbar.

# 8. Daten-/Prüfanhang
OHLCV-Abdeckung: 862/862 Symbole abgedeckt; Status=gaps.
Lückenstatus und Kandidatenauswirkung: Kandidaten-Mapping vollständig; keine direkte Überschneidung mit geprüften Kandidaten.

TRADING_RADAR_FACHLICH_FINAL=NICHT_FINAL
"""
    findings = validate_report(report)
    assert not any("M-09:" in finding for finding in findings), findings


def test_m01_reconstructs_equal_weighted_portfolio_from_auditable_trade_rows(tmp_path):
    from trading_radar_portfolio_performance import calculate_portfolio_performance, format_performance_block
    source = tmp_path / "positions.csv"
    source.write_text(
        "Ticker;Richtung;Einstiegsdatum;Einstieg;Aktueller_Kurs;Status;Ausstiegskurs\n"
        "AAA;Long;01.01.2026;100;110;Offen;\n"
        "BBB;Short;02.01.2026;100;105;Gestoppt;105\n",
        encoding="utf-8",
    )
    result = calculate_portfolio_performance([source])
    block = format_performance_block(result)
    text = report_fixture()
    text = text.replace(
        "Portfolio-Gesamtperformance: NICHT VERFÜGBAR; Ø Positionsperformance: NICHT VERFÜGBAR.\n"
        "Performance-Datenlücken: Berechnungswährung fehlt; keine belegte gemeinsame Währung.",
        block,
    )
    assert gate.validate_report(text) == []


def test_m01_rejects_tampered_trade_detail_hash(tmp_path):
    from trading_radar_portfolio_performance import calculate_portfolio_performance, format_performance_block
    source = tmp_path / "positions.csv"
    source.write_text(
        "Ticker;Richtung;Einstiegsdatum;Einstieg;Aktueller_Kurs;Status;Ausstiegskurs\n"
        "AAA;Long;01.01.2026;100;110;Offen;\n",
        encoding="utf-8",
    )
    block = format_performance_block(calculate_portfolio_performance([source]))
    digest_match = re.search(r"(?m)^Performance-Einzelrenditen-SHA256: ([0-9a-f]{64})$", block)
    assert digest_match
    digest = digest_match.group(1)
    tampered_digest = ("0" if digest[0] != "0" else "1") + digest[1:]
    tampered_block = block.replace(digest, tampered_digest)
    text = report_fixture().replace(
        "Portfolio-Gesamtperformance: NICHT VERFÜGBAR; Ø Positionsperformance: NICHT VERFÜGBAR.\n"
        "Performance-Datenlücken: Berechnungswährung fehlt; keine belegte gemeinsame Währung.",
        tampered_block,
    )
    errors = gate.validate_report(text)
    assert any("SHA256 der Einzelrenditen stimmt nicht" in error for error in errors)


def test_m01_rejects_outperformance_not_derived_from_portfolio_and_benchmark(tmp_path):
    from trading_radar_portfolio_performance import calculate_portfolio_performance, format_performance_block
    source = tmp_path / "positions.csv"
    source.write_text(
        "Ticker;Richtung;Einstiegsdatum;Einstieg;Aktueller_Kurs;Status;Ausstiegskurs\n"
        "AAA;Long;01.01.2026;100;110;Offen;\n",
        encoding="utf-8",
    )
    block = format_performance_block(calculate_portfolio_performance([source]))
    replacement = (
        "Benchmark-Performance: +2,00 %\n"
        "Out-/Underperformance: +5,00 Prozentpunkte\n\n" + block
    )
    text = report_fixture().replace(
        "Portfolio-Gesamtperformance: NICHT VERFÜGBAR; Ø Positionsperformance: NICHT VERFÜGBAR.\n"
        "Performance-Datenlücken: Berechnungswährung fehlt; keine belegte gemeinsame Währung.",
        replacement,
    )
    errors = gate.validate_report(text)
    assert any("Out-/Underperformance stimmt nicht" in error for error in errors)


def test_numeric_portfolio_result_requires_explicit_benchmark_exclusion():
    import hashlib

    payload = (
        "AAA|2026-01-01|aaaaaaaaaaaaaaaa|OPEN|LONG|100.0000000000|110.0000000000|10.0000000000;"
        "BBB|2026-01-02|bbbbbbbbbbbbbbbb|CLOSED|LONG|100.0000000000|90.0000000000|-10.0000000000"
    )
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    block = (
        "Portfolio-Gesamtperformance: +0,00 %\n"
        "Ø Positionsperformance: +10,00 %\n"
        "Performance-Datenbasis: 2 eindeutige Trades; abgeschlossen=1; offen=1\n"
        "Berechnungsmethode: gleichgewichteten arithmetischen Mittelwert der individuellen prozentualen Renditen aller eindeutigen offenen und abgeschlossenen Trades; jeder Trade zählt genau einmal; genau 1 Stück je Trade; abgeschlossene Trades zum Ausstiegskurs; offene Trades zum aktuellen Kurs; Kosten=0; keine Kapitalgewichtung und keine Währungsumrechnung.\n"
        "Formel je Trade: Long=(Kurs-Einstieg)/Einstieg*100; Short=(Einstieg-Kurs)/Einstieg*100. Portfolio-Gesamtperformance=Summe der Einzelrenditen geteilt durch Anzahl eindeutiger Trades.\n"
        f"Performance-Einzelrenditen: {payload}\n"
        f"Performance-Einzelrenditen-SHA256: {digest}\n"
    )
    text = report_fixture().replace(
        "Portfolio-Gesamtperformance: NICHT VERFÜGBAR; Ø Positionsperformance: NICHT VERFÜGBAR.\n"
        "Performance-Datenlücken: Berechnungswährung fehlt; keine belegte gemeinsame Währung.",
        block,
    )
    errors_without = gate.validate_report(text)
    assert any("Benchmark-Abgrenzung" in error for error in errors_without), errors_without

    text = text.replace(
        "Performance-Einzelrenditen-SHA256: " + digest,
        "Performance-Einzelrenditen-SHA256: " + digest + "\nBenchmarkpositionen ausgeschlossen: EUNL.DE (Anzahl=1); externe Vergleichspositionen zählen nicht als System-Trades.",
    )
    errors_with = gate.validate_report(text)
    assert not any("Benchmark-Abgrenzung" in error for error in errors_with), errors_with


def test_numeric_portfolio_audit_rows_cannot_contain_eunl_benchmark():
    import hashlib

    payload = (
        "EUNL.DE|2026-01-01|aaaaaaaaaaaaaaaa|OPEN|LONG|100.0000000000|110.0000000000|10.0000000000;"
        "BBB|2026-01-02|bbbbbbbbbbbbbbbb|CLOSED|LONG|100.0000000000|90.0000000000|-10.0000000000"
    )
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    block = (
        "Portfolio-Gesamtperformance: +0,00 %\n"
        "Ø Positionsperformance: +10,00 %\n"
        "Performance-Datenbasis: 2 eindeutige Trades; abgeschlossen=1; offen=1\n"
        "Berechnungsmethode: gleichgewichteten arithmetischen Mittelwert der individuellen prozentualen Renditen aller eindeutigen offenen und abgeschlossenen Trades; jeder Trade zählt genau einmal; genau 1 Stück je Trade; abgeschlossene Trades zum Ausstiegskurs; offene Trades zum aktuellen Kurs; Kosten=0; keine Kapitalgewichtung und keine Währungsumrechnung.\n"
        "Formel je Trade: Long=(Kurs-Einstieg)/Einstieg*100; Short=(Einstieg-Kurs)/Einstieg*100. Portfolio-Gesamtperformance=Summe der Einzelrenditen geteilt durch Anzahl eindeutiger Trades.\n"
        f"Performance-Einzelrenditen: {payload}\n"
        f"Performance-Einzelrenditen-SHA256: {digest}\n"
        "Benchmarkpositionen ausgeschlossen: EUNL.DE (Anzahl=1); externe Vergleichspositionen zählen nicht als System-Trades.\n"
    )
    text = report_fixture().replace(
        "Portfolio-Gesamtperformance: NICHT VERFÜGBAR; Ø Positionsperformance: NICHT VERFÜGBAR.\n"
        "Performance-Datenlücken: Berechnungswährung fehlt; keine belegte gemeinsame Währung.",
        block,
    )
    errors = gate.validate_report(text)
    assert any("EUNL.DE darf nicht als System-Trade" in error for error in errors), errors


def test_m06_allows_distinct_setup_ids_for_same_ticker_in_same_group():
    base = report_fixture()
    old = (
        "BESTÄTIGTE SETUPS: Keine bestätigten Setups. Begründung: Im geprüften Datenstand kein vollständig bestätigtes Setup."
    )
    new = (
        "BESTÄTIGTE SETUPS:\n"
        "- Name: Alpha AG (ABC) | Setup-ID: trendfolge|pullback|hammer | Quelle: Setups.csv | Richtung: LONG | Verknüpfte These: TH-1 | Technische Bestätigung: BESTÄTIGT | Datenstichtag: 2026-10-30 | Einstieg: 100 | Stop: 95 | CRV: 2.0 | Gegenargument: keines | Datenlücken: keine | Regel-/Datenstatus: PASS | Trigger: Breakout über 100\n"
        "- Name: Alpha AG (ABC) | Setup-ID: trendwende|bodenbildung|doppelboden | Quelle: Trendwende_Setups.csv | Richtung: LONG | Verknüpfte These: TH-2 | Technische Bestätigung: BESTÄTIGT | Datenstichtag: 2026-10-30 | Einstieg: 100 | Stop: 95 | CRV: 2.0 | Gegenargument: keines | Datenlücken: keine | Regel-/Datenstatus: PASS | Trigger: Breakout über 95"
    )
    assert old in base
    report = base.replace(old, new)
    errors = gate.validate_report(report)
    assert not any("Doppelte Kandidatenidentität" in error for error in errors), errors


def test_m06_rejects_duplicate_same_setup_identity_for_same_ticker():
    base = report_fixture()
    old = (
        "BESTÄTIGTE SETUPS: Keine bestätigten Setups. Begründung: Im geprüften Datenstand kein vollständig bestätigtes Setup."
    )
    duplicate = (
        "BESTÄTIGTE SETUPS:\n"
        "- Name: Alpha AG (ABC) | Setup-ID: trendfolge|pullback|hammer | Quelle: Setups.csv | Richtung: LONG | Verknüpfte These: TH-1 | Technische Bestätigung: BESTÄTIGT | Datenstichtag: 2026-10-30 | Einstieg: 100 | Stop: 95 | CRV: 2.0 | Gegenargument: keines | Datenlücken: keine | Regel-/Datenstatus: PASS | Trigger: Breakout über 100\n"
        "- Name: Alpha AG (ABC) | Setup-ID: trendfolge|pullback|hammer | Quelle: Setups_backup.csv | Richtung: LONG | Verknüpfte These: TH-1 | Technische Bestätigung: BESTÄTIGT | Datenstichtag: 2026-10-30 | Einstieg: 100 | Stop: 95 | CRV: 2.0 | Gegenargument: keines | Datenlücken: keine | Regel-/Datenstatus: PASS | Trigger: Breakout über 100"
    )
    assert old in base
    errors = gate.validate_report(base.replace(old, duplicate))
    assert any("Doppelte Kandidatenidentität" in error for error in errors), errors


def test_m01_malformed_numeric_block_without_trade_counts_fails_closed_without_crashing():
    import hashlib
    from trading_radar_report_gate import _validate_m05_m10
    detail = "AAA|2026-01-01|0123456789abcdef|OPEN|LONG|100.0000000000|110.0000000000|10.0000000000"
    digest = hashlib.sha256(detail.encode("utf-8")).hexdigest()
    report = """### 7. MSCI-Vergleich
Portfolio-Gesamtperformance: +10.00 %
Ø Positionsperformance: +10.00 %
Berechnungsmethode: gleichgewichteten arithmetischen Mittelwert der individuellen prozentualen Renditen; jeder Trade zählt genau einmal; genau 1 Stück je Trade; abgeschlossene Trades zum Ausstiegskurs; offene Trades zum aktuellen Kurs; Kosten=0; keine Kapitalgewichtung und keine Währungsumrechnung.
Benchmarkpositionen ausgeschlossen: KEINE (Anzahl=0)
Formel je Trade: Long=(Kurs-Einstieg)/Einstieg*100; Short=(Einstieg-Kurs)/Einstieg*100. Portfolio-Gesamtperformance=Summe der Einzelrenditen geteilt durch Anzahl eindeutiger Trades.
Performance-Einzelrenditen: AAA|2026-01-01|0123456789abcdef|OPEN|LONG|100.0000000000|110.0000000000|10.0000000000
Performance-Einzelrenditen-SHA256: DIGEST
""".replace("DIGEST", digest)
    errors = []
    _validate_m05_m10(report, errors)
    assert any("Performance-Datenbasis mit Trade-/Statusanzahl fehlt" in item for item in errors)



def test_m07_rejects_second_formal_us10y_observation_outside_canonical_rates_line():
    report = report_fixture()
    report = report.replace(
        "Vergleich von Assetklassen und Marktregimen.",
        "Vergleich von Assetklassen und Marktregimen. "
        "US-10J-Rendite (^TNX): 4,95% (Quelle: Yahoo Finance (^TNX); "
        "Abrufzeit: 2026-10-30T20:00:00Z; Datenstichtag: 2026-10-30; "
        "Einheit: %; Verzögerung: Tages-Schlusskurs).",
    )
    errors = gate.validate_report(report)
    assert any(
        "genau eine formale US-10Y-Beobachtung zulässig" in error
        for error in errors
    ), errors


def test_m07_rejects_two_formal_values_in_the_canonical_rates_line():
    report = report_fixture()
    old = (
        "Zinsen/Renditen: US 10Y Treasury bei 5,00% | Quelle: FRED DGS10 | "
        "Abrufzeit: 2026-10-30T04:30:00Z | Datenstichtag: 2026-10-29 | "
        "Einheit: % | Verzögerung: 1 Börsentag."
    )
    new = (
        "Zinsen/Renditen: US 10Y Treasury bei 5,00% | Quelle: FRED DGS10 | "
        "Abrufzeit: 2026-10-30T04:30:00Z | Datenstichtag: 2026-10-29 | "
        "Einheit: % | Verzögerung: 1 Börsentag; "
        "US-10J-Rendite (^TNX): 4,95% | Quelle: Yahoo Finance (^TNX) | "
        "Abrufzeit: 2026-10-30T20:00:00Z | Datenstichtag: 2026-10-30 | "
        "Einheit: % | Verzögerung: Tages-Schlusskurs."
    )
    assert old in report
    errors = gate.validate_report(report.replace(old, new, 1))
    assert any(
        "Zinsen/Renditen-Zeile muss genau einen US-10Y-Wert enthalten" in error
        for error in errors
    ), errors


def test_m07_rejects_separate_numeric_macro_live_conflict_rows():
    report = report_fixture()
    report += (
        "\n- ZEITLICH UNTERSCHIEDLICHE BEOBACHTUNGEN | Instrument: US-10Y Treasury | "
        "Makro-Wert: 5.0100% (Makro-Provenienz: Quelle=FRED DGS10; "
        "Abrufzeit=2026-10-30T04:30:00Z; Datenstichtag=2026-10-29; "
        "Einheit=%; Verzögerung=1 Börsentag) | "
        "Live-Wert: 4.9500% (Quelle: Yahoo Finance (^TNX); "
        "Abrufzeit: 2026-10-30T20:00:00Z; Datenstichtag: 2026-10-30; "
        "Einheit: %; Verzögerung: Tages-Schlusskurs)."
    )
    errors = gate.validate_report(report)
    assert any("Separate numerische Makro-/Live-Konfliktzeilen sind nicht zulässig" in error for error in errors), errors


def test_m05_rejects_tampered_register_comparison_digest():
    text = report_fixture().replace(
        "THESENREGISTER-VERGLEICH-ID: 03ad73fb6916f8c1d10706e17fd4e1a260ead1c02fb21797d8316756cc4f0c96",
        "THESENREGISTER-VERGLEICH-ID: " + "0" * 64,
    )
    errors = gate.validate_report(text)
    assert any("M-05" in error for error in errors), errors


def test_m05_requires_complete_previous_register_ids_and_versions():
    text = report_fixture().replace(
        "VORHER-REGISTER-VERSION: 1\n",
        "",
    )
    errors = gate.validate_report(text)
    assert any("M-05" in error for error in errors), errors


def test_m05_rejects_change_lists_that_disagree_with_register_versions():
    text = report_fixture().replace(
        "THESEN_AKTUALISIERT: T-1", "THESEN_AKTUALISIERT: KEINE"
    ).replace(
        "THESEN_UNVERAENDERT: KEINE", "THESEN_UNVERAENDERT: T-1"
    )
    errors = gate.validate_report(text)
    assert any("Semantischer Thesenregistervergleich" in error for error in errors), errors


def test_m05_rejects_version_jump_not_matching_single_update():
    text = report_fixture().replace(
        "REGISTER-VERSION: 2", "REGISTER-VERSION: 3"
    )
    errors = gate.validate_report(text)
    assert any("Semantischer Thesenregistervergleich" in error for error in errors), errors


def test_m05_rejects_removed_previous_thesis_without_archive_row():
    text = report_fixture().replace(
        "THESIS_ID: T-1\nREGISTER-VERSION: 2\nTHESIS_ACTIVE: YES",
        "THESIS_ID: T-2\nREGISTER-VERSION: 1\nTHESIS_ACTIVE: YES",
    )
    errors = gate.validate_report(text)
    assert any("Semantischer Thesenregistervergleich" in error for error in errors), errors


def test_m05_producer_writes_machine_checkable_before_after_comparison():
    import json
    import tempfile
    from trading_radar_thesen import update_register
    import Trading_Radar_Alleinauswertung as production

    thesis_payload = {
        "data_cutoff": "2026-10-30T00:00:00+00:00",
        "theses": [{
            "thesis_id": "T-1",
            "thesis": "Defensive Rotation",
            "horizon": "4 Wochen",
            "alternative": "Wachstum gewinnt relative Stärke zurück.",
            "evidence": ["Sektorrelative Stärke"],
            "counter_evidence": ["Renditeanstieg"],
            "confidence": "mittel",
            "confirm_triggers": ["Defensive Stärke hält."],
            "invalidate_triggers": ["Wachstum outperformt."],
            "event_dependencies": [],
            "asset_classes": ["Aktien"],
            "candidates": [],
            "status": "NEU",
            "replaced_by": None,
            "metric_snapshot": {"DXY": {"value": None, "unit": "Indexpunkte", "source": "FRED:DXY", "data_cutoff": "2026-10-30T00:00:00+00:00"}},
        }],
    }
    def thesis_report(data):
        return "```TRADING_RADAR_THESEN_JSON\n" + json.dumps(data) + "\n```"

    with tempfile.TemporaryDirectory() as tmp:
        register_path = str(Path(tmp) / "register.json")
        first = update_register(thesis_report(thesis_payload), register_path)
        assert first["comparison_status"] == "BASELINE_MISSING"
        thesis_payload["theses"][0]["status"] = "BESTAETIGT"
        second = update_register(thesis_report(thesis_payload), register_path)
        assert second["comparison_status"] == "PASS"
        evidence = production._trading_radar_thesenregister_evidence_lines(second)
        report = production._trading_radar_thesenregister_nachweis_text(report_fixture(), evidence)
        errors = gate.validate_report(report)
        assert not any("M-05" in error for error in errors), errors
        assert "VORHER-THESIS-ID: T-1" in report
        assert "VORHER-REGISTER-VERSION: 1" in report
        assert "THESIS_ID: T-1" in report
        assert "REGISTER-VERSION: 2" in report
        assert "THESENREGISTER-VERGLEICH-ID:" in report
        assert "NACHHER_INAKTIVE_THESEN: 0" in report


def test_m05_bootstrap_snapshot_is_never_misreported_as_comparison_pass():
    import json
    import tempfile
    from trading_radar_thesen import update_register
    import Trading_Radar_Alleinauswertung as production

    data = {
        "data_cutoff": "2026-10-30T00:00:00+00:00",
        "theses": [{
            "thesis_id": "T-BOOTSTRAP", "thesis": "These", "horizon": "4 Wochen",
            "alternative": "Alternative", "evidence": ["Beleg"], "counter_evidence": ["Gegenbeleg"],
            "confidence": "mittel", "confirm_triggers": ["Trigger"], "invalidate_triggers": ["Invalidierung"],
            "event_dependencies": [], "asset_classes": ["Aktien"], "candidates": [], "status": "NEU",
            "replaced_by": None,
            "metric_snapshot": {"DXY": {"value": None, "unit": "Indexpunkte", "source": "FRED:DXY", "data_cutoff": "2026-10-30T00:00:00+00:00"}},
        }],
    }
    with tempfile.TemporaryDirectory() as tmp:
        result = update_register(
            "```TRADING_RADAR_THESEN_JSON\n" + json.dumps(data) + "\n```",
            str(Path(tmp) / "register.json"),
        )
        evidence = production._trading_radar_thesenregister_evidence_lines(result)
        report = production._trading_radar_thesenregister_nachweis_text(report_fixture(), evidence)
        errors = gate.validate_report(report)
        assert any("M-05" in error for error in errors), errors

def test_m05_accepts_unicode_thesis_ids_in_register_rows_and_change_lists():
    unicode_id = "makro-zinsen-liquidität-2026-11"
    report = report_fixture()
    report = report.replace("T-1", unicode_id)
    errors = gate.validate_report(report)
    assert not any("M-05" in error for error in errors), errors


def test_m07_accepts_unicode_thesis_id_in_compact_identity_row():
    unicode_id = "makro-zinsen-liquidität-2026-11"
    report = report_fixture()
    report = report.replace(
        "Thesen-ID: T-1 | Version: 2 | Status: BESTÄTIGT | gegenüber Vorversion aktualisiert.",
        f"- {unicode_id} | Version 1 | Status BESTÄTIGT",
    )
    errors = gate.validate_report(report)
    assert not any("M-07" in error for error in errors), errors



def test_m08_treats_combined_time_zone_label_as_one_field_in_one_event():
    from trading_radar_market_first import normalize_event_section
    report = report_fixture().replace(
        "Uhrzeit: 14:30 | Zeitzone: ET | Kennzahl: CPI | Berichtszeitraum: Q3 2026 | letzter Wert: 2.8 | Konsens: 2.9.",
        "- Ereignis: ADP Weekly Employment Change\n"
        "  - Datum: 2026-11-17\n"
        "  - Quelle: ADP official calendar\n"
        "  - Uhrzeit/Zeitzone: NICHT VERFÜGBAR\n"
        "  - Kennzahl: ADP Beschäftigungsänderung\n"
        "  - Berichtszeitraum: November 2026\n"
        "  - Letzter Wert: NICHT VERFÜGBAR\n"
        "  - Konsens: NICHT VERFÜGBAR.",
    )
    normalized, findings = normalize_event_section(report)
    assert findings == []
    errors = gate.validate_report(normalized)
    m08 = [error for error in errors if "M-08:" in error]
    assert len(m08) == 0, errors


def test_m03_generator_and_gate_reject_contradictory_ohlcv_claims():
    import Trading_Radar_Alleinauswertung as production
    audit = {
        "status": "gaps",
        "checked_at": "2026-11-16T12:00:00Z",
        "universe_count": 10,
        "covered_count": 10,
        "missing_tickers": ["AAA"],
        "stale_tickers": [],
        "recent_gap_tickers": [],
        "historical_only_gap_tickers": [],
        "calendar_unverified_tickers": [],
        "calendar_coverage_incomplete_tickers": [],
        "affected_candidates": ["AAA"],
        "quality_status_counts": {"VALID": 9, "MISSING": 1, "STALE": 0, "INVALID": 0, "TOTAL": 10},
        "quality_status_by_ticker": {
            **{f"T{i}": "VALID" for i in range(9)},
            "AAA": "MISSING",
        },
        "candidate_mapping_complete": True,
        "candidate_impact": "affected_candidates_documented",
    }
    previous = getattr(production, "_TRADING_RADAR_OHLCV_AUDIT", None)
    production._TRADING_RADAR_OHLCV_AUDIT = audit
    try:
        source_report = report_fixture(ohlcv_warning=True).replace(
            "MAKROPHASE\n",
            "OHLCV vollständig, keine Datenlücken; Kandidaten nicht eingeschränkt.\n"
            "MAKROPHASE\n",
            1,
        )
        assert any(
            "Freitext behauptet Datenlückenfreiheit" in error
            for error in gate.validate_report(source_report)
        )
        generated = production._trading_radar_ohlcv_abschnitt8_aktualisieren(source_report)
    finally:
        if previous is None:
            delattr(production, "_TRADING_RADAR_OHLCV_AUDIT")
        else:
            production._TRADING_RADAR_OHLCV_AUDIT = previous
    assert "OHLCV vollständig, keine Datenlücken" not in generated
    assert "OHLCV-Abdeckung: vollständig" not in generated
    errors = gate.validate_report(generated)
    assert not any("Freitext behauptet Datenlückenfreiheit" in error for error in errors), errors
    contradictory = generated.replace(
        "Kandidaten-Mapping: VOLLSTÄNDIG",
        "OHLCV vollständig, keine Datenlücken; Kandidaten nicht eingeschränkt.\nKandidaten-Mapping: VOLLSTÄNDIG",
        1,
    )
    errors = gate.validate_report(contradictory)
    assert any("Freitext behauptet Datenlückenfreiheit" in error for error in errors), errors


def test_m08_splits_date_led_legacy_events_and_keeps_combined_time_zone_as_field():
    from trading_radar_market_first import normalize_event_section
    event_body = (
        "- Datum: 2026-11-17\n"
        "- Uhrzeit/Zeitzone: NICHT VERFÜGBAR\n"
        "- Kennzahl: ADP Weekly Employment Change\n"
        "- Zeitraum: Wöchentlich\n"
        "- Letzter Wert: NICHT VERFÜGBAR\n"
        "- Konsens: NICHT VERFÜGBAR\n"
        "- Quelle: ADP official calendar\n"
        "- Datum: 2026-11-19\n"
        "- Uhrzeit/Zeitzone: NICHT VERFÜGBAR\n"
        "- Kennzahl: Unemployment Claims\n"
        "- Zeitraum: Wöchentlich\n"
        "- Letzter Wert: 200000\n"
        "- Konsens: NICHT VERFÜGBAR\n"
        "- Quelle: ForexFactory (CACHE)\n"
    )
    report = report_fixture().replace(
        "Uhrzeit: 14:30 | Zeitzone: ET | Kennzahl: CPI | Berichtszeitraum: Q3 2026 | letzter Wert: 2.8 | Konsens: 2.9.",
        event_body,
    )
    normalized, findings = normalize_event_section(report)
    assert len([x for x in findings if "Ereignis ohne verifizierte Quelle" in x]) == 1
    assert normalized.count("Datum: 2026-11-17") == 1
    assert normalized.count("Datum: 2026-11-19") == 1
    errors = gate.validate_report(normalized)
    assert not any("M-08:" in error for error in errors), errors


def test_m08_keeps_event_clock_records_and_consensus_scenarios_inside_each_event():
    event_section = (
        "3. Ereignisradar\n"
        "- Ereignis-Uhrzeit: ADP Weekly Employment Change (2026-11-17)\n"
        "  - Uhrzeit: 08:15\n"
        "  - Zeitzone: UTC-05:00\n"
        "  - Kennzahl: ADP Weekly Employment Change\n"
        "  - Zeitraum: Wöchentlich\n"
        "  - Datum: 2026-11-17\n"
        "  - Letzter Wert: NICHT VERFÜGBAR\n"
        "  - Konsens: NICHT VERFÜGBAR\n"
        "  - Quelle: ForexFactory LIVE adapter (https://nfs.faireconomy.media/ff_calendar_thisweek.json)\n"
        "  - Unter Konsens: Nachlassen des Lohndrucks\n"
        "  - Datum: NICHT VERFÜGBAR (Szenariofeld, kein eigener Termin)\n"
        "- Ereignis-Uhrzeit: Unemployment Claims (2026-11-19)\n"
        "  - Uhrzeit: 08:30\n"
        "  - Zeitzone: UTC-05:00\n"
        "  - Kennzahl: Unemployment Claims (Initial Jobless Claims)\n"
        "  - Zeitraum: Wöchentlich\n"
        "  - Datum: 2026-11-19\n"
        "  - Letzter Wert: 200000\n"
        "  - Konsens: 198K\n"
        "  - Quelle: ForexFactory LIVE adapter (https://nfs.faireconomy.media/ff_calendar_thisweek.json)\n"
        "  - Entsprechend Konsens: Keine Überraschung\n"
        "  - Datum: NICHT VERFÜGBAR (Szenariofeld, kein eigener Termin)\n"
    )
    report = report_fixture().replace(
        "3. Ereignisradar\nUhrzeit: 14:30 | Zeitzone: ET | Kennzahl: CPI | Berichtszeitraum: Q3 2026 | letzter Wert: 2.8 | Konsens: 2.9.",
        event_section.rstrip(),
        1,
    )

    errors = gate.validate_report(report)

    assert not any(error.startswith("M-08:") for error in errors), errors


def test_m03_does_not_misclassify_unrelated_macro_gap_statement_as_ohlcv_claim():
    text = report_fixture(ohlcv_warning=True).replace(
        "Basisszenario: Seitwärts bis aufwärts.",
        "Für die Makrozeitreihe liegen keine Datenlücken vor.\n"
        "Basisszenario: Seitwärts bis aufwärts.",
        1,
    )
    errors = gate.validate_report(text)
    assert not any("Freitext behauptet Datenlückenfreiheit" in error for error in errors), errors


def test_m02_rejects_old_observation_with_recent_retrieval_timestamp():
    text = report_fixture().replace("Datenstichtag: 2026-10-30; Einheit: Indexpunkte", "Datenstichtag: 2026-10-20; Einheit: Indexpunkte", 1)
    text = text.replace("Marktregime-Datenstichtag: 2026-10-30", "Marktregime-Datenstichtag: 2026-10-20", 1)
    errors = gate.validate_report(text)
    assert any("M-02: VIX-Beobachtung ist nicht frisch" in item for item in errors), errors


def test_m02_rejects_retrieval_before_observation_date():
    text = report_fixture().replace("Quelle: Yahoo Finance (^VIX); Abrufzeit: 2026-10-30T21:20:00Z", "Quelle: Yahoo Finance (^VIX); Abrufzeit: 2026-10-30T20:00:00Z", 1)
    errors = gate.validate_report(text)
    assert any("M-02: VIX-Beobachtung ist nicht frisch" in item for item in errors), errors


def test_m02_rejects_missing_timezone_on_retrieval_timestamp():
    text = report_fixture().replace("Quelle: Yahoo Finance (^VIX); Abrufzeit: 2026-10-30T21:20:00Z", "Quelle: Yahoo Finance (^VIX); Abrufzeit: 2026-10-30T04:30:00", 1)
    errors = gate.validate_report(text)
    assert any("M-02: VIX-Beobachtung ist nicht frisch" in item for item in errors), errors


def test_m02_rejects_observation_date_in_future_of_report_run():
    text = report_fixture().replace("Marktregime-Datenstichtag: 2026-10-30", "Marktregime-Datenstichtag: 2026-10-31", 1)
    text = text.replace("Datenstichtag: 2026-10-30; Einheit: Indexpunkte", "Datenstichtag: 2026-10-31; Einheit: Indexpunkte")
    text = text.replace("Abrufzeit: 2026-10-30T21:20:00Z", "Abrufzeit: 2026-10-31T04:30:00Z")
    errors = gate.validate_report(text)
    assert any("M-02: VIX-Beobachtung ist nicht frisch" in item for item in errors), errors


def test_m02_rejects_duplicate_vix_live_provenance_lines():
    text = report_fixture()
    line = next(line for line in text.splitlines() if "Volatilität VIX:" in line)
    text = text.replace(line + "\n", line + "\n" + line + "\n", 1)
    errors = gate.validate_report(text)
    assert any("genau eine Live-Provenienzzeile für VIX" in item for item in errors), errors


def test_m02_rejects_duplicate_numeric_values_in_canonical_risk_field():
    text = report_fixture().replace(
        "Dollar/Liquidität/Volatilität: VIX: 18,00; DXY: 100,00; Liquiditätslage stabil.",
        "Dollar/Liquidität/Volatilität: VIX: 18,00; VIX: 18,10; DXY: 100,00; Liquiditätslage stabil.", 1,
    )
    errors = gate.validate_report(text)
    assert any("genau eine numerische VIX-Beobachtung" in item for item in errors), errors


def test_m02_rejects_same_day_utc_rollover_before_market_close():
    text = report_fixture().replace(
        "Datenstand UTC: 2026-10-30T21:30:00Z",
        "Datenstand UTC: 2026-10-30T04:30:00Z",
    ).replace(
        "Abrufzeit: 2026-10-30T21:20:00Z",
        "Abrufzeit: 2026-10-30T04:20:00Z",
    )
    errors = gate.validate_report(text)
    assert any("M-02: VIX-Beobachtung ist nicht frisch" in item for item in errors), errors


def test_m02_accepts_last_completed_friday_close_on_sunday_after_utc_midnight():
    text = report_fixture()
    text = text.replace("2026-10-30", "2026-11-20")
    text = text.replace("2026-11-20T21:30:00Z", "2026-11-22T09:02:00Z")
    text = text.replace("2026-11-20T21:20:00Z", "2026-11-22T09:01:00Z")
    assert not any("M-02: VIX-Beobachtung ist nicht frisch" in item for item in gate.validate_report(text))


def test_m02_requires_both_source_closes_and_handles_dst_and_ice_holidays():
    from datetime import datetime, date
    assert gate._m02_expected_common_session_date(datetime.fromisoformat("2026-10-30T20:30:00+00:00")) == date(2026, 10, 29)
    assert gate._m02_expected_common_session_date(datetime.fromisoformat("2026-10-30T21:01:00+00:00")) == date(2026, 10, 30)
    # After the US DST switch, ICE's 17:00 ET close is 22:00 UTC.
    assert gate._m02_expected_common_session_date(datetime.fromisoformat("2026-11-02T21:30:00+00:00")) == date(2026, 10, 30)
    assert gate._m02_expected_common_session_date(datetime.fromisoformat("2026-11-02T22:01:00+00:00")) == date(2026, 11, 2)
    # Thanksgiving: VIX is closed while ICE currency/index contracts are a session.
    assert gate._m02_expected_common_session_date(datetime.fromisoformat("2026-11-26T22:30:00+00:00")) == date(2026, 11, 25)
    # Cboe's published early close on Nov 27 is 13:00 ET; ICE is not
    # considered complete until its regular 17:00 ET close.
    assert gate._m02_expected_common_session_date(datetime.fromisoformat("2026-11-27T18:01:00+00:00")) == date(2026, 11, 26)
    # The failed production run retrieved the report at 19:58:28 UTC; the
    # common VIX/DXY close was still Nov 26 even though XNYS had closed early.
    assert gate._m02_expected_common_session_date(datetime.fromisoformat("2026-11-27T19:58:28+00:00")) == date(2026, 11, 26)
    assert gate._m02_expected_common_session_date(datetime.fromisoformat("2026-11-27T22:01:00+00:00")) == date(2026, 11, 27)


def test_m02_fails_closed_outside_verified_calendar_window():
    from datetime import datetime
    assert gate._m02_expected_common_session_date(datetime.fromisoformat("2028-01-04T22:30:00+00:00")) is None



def test_m02_accepts_explicit_uup_dollar_etf_proxy_when_spot_dxy_is_unavailable():
    text = report_fixture().replace(
        "Dollar/Liquidität/Volatilität: VIX: 18,00; DXY: 100,00; Liquiditätslage stabil.",
        "Dollar/Liquidität/Volatilität: VIX: 18,00; Dollarproxy: 28,50; Liquiditätslage stabil.",
        1,
    ).replace(
        "- Dollar-Proxy DXY (DX-Y.NYB): 100.00 | Quelle: Yahoo Finance (DX-Y.NYB); Abrufzeit: 2026-10-30T21:20:00Z; Datenstichtag: 2026-10-30; Einheit: Indexpunkte; Verzögerung: Tages-Schlusskurs.",
        "- Dollar-Proxy UUP (US-Dollar-ETF): 28.50 | Quelle: Yahoo Finance (UUP); Abrufzeit: 2026-10-30T21:20:00Z; Datenstichtag: 2026-10-30; Einheit: USD je Anteil; Verzögerung: Tages-Schlusskurs.",
        1,
    )
    errors = gate.validate_report(text)
    assert not any(item.startswith("M-02:") for item in errors), errors



def test_m02_accepts_dx_f_as_explicit_dollar_index_futures_proxy():
    text = report_fixture().replace(
        "Dollar/Liquidität/Volatilität: VIX: 18,00; DXY: 100,00; Liquiditätslage stabil.",
        "Dollar/Liquidität/Volatilität: VIX: 18,00; Dollarproxy: 105,50; Liquiditätslage stabil.",
        1,
    ).replace(
        "- Dollar-Proxy DXY (DX-Y.NYB): 100.00 | Quelle: Yahoo Finance (DX-Y.NYB); Abrufzeit: 2026-10-30T21:20:00Z; Datenstichtag: 2026-10-30; Einheit: Indexpunkte; Verzögerung: Tages-Schlusskurs.",
        "- Dollar-Proxy DX-Future (DX=F): 105.50 | Quelle: Yahoo Finance (DX=F); Abrufzeit: 2026-10-30T21:20:00Z; Datenstichtag: 2026-10-30; Einheit: Indexpunkte; Verzögerung: Tages-Schlusskurs.",
        1,
    )
    errors = gate.validate_report(text)
    assert not any(item.startswith("M-02:") for item in errors), errors

def test_m04_accepts_explicit_exact_cutoff_data_gap_in_each_matrix_group():
    text = report_fixture()
    for group in ("Indizes", "Regionen", "Sektoren", "Anlageklassen"):
        text = re.sub(
            rf"(?m)^{group}: 1M/3M NICHT VERFÜGBAR \(Datenlücke: keine vergleichbaren Reihen\)\.$",
            f"{group}: NICHT VERFÜGBAR (Datenlücke: kein Kurs exakt am gemeinsamen Stichtag).",
            text,
            count=1,
        )
    errors = gate.validate_report(text)
    assert not any(item.startswith("M-04:") for item in errors), errors


def test_m08_pipe_delimited_event_header_and_auswirkung_remain_one_record():
    text = report_fixture()
    start = text.index("3. Ereignisradar")
    end = text.index("4. Assetklassenvergleich", start)
    event_section = (
        "3. Ereignisradar\n"
        "* ADP Weekly Employment Change | 2026-11-24 | 14:15 MEZ | "
        "Erwartung: NICHT VERFÜGBAR | Quelle: ForexFactory\n"
        "- Datum: 2026-11-24\n"
        "- Quellenprüfung: LIVE_VERIFIZIERT (ForexFactory; Datum und Ereignisidentität abgeglichen)\n"
        "Uhrzeit: 14:15\n"
        "Zeitzone: Europe/Berlin\n"
        "Kennzahl: NICHT VERFÜGBAR\n"
        "Berichtszeitraum: NICHT VERFÜGBAR\n"
        "Letzter Wert: NICHT VERFÜGBAR\n"
        "Konsens: NICHT VERFÜGBAR\n"
        "* Auswirkung: Volatilität bei Zins-Assets; keine zweite Ereignisidentität.\n\n"
    )
    text = text[:start] + event_section + text[end:]
    errors = gate.validate_report(text)
    assert not any(item.startswith("M-08:") for item in errors), errors

def test_m05_thesis_identity_uses_shared_placeholder_rules_without_changing_m07_parser():
    text = report_fixture().replace("Thesen-ID: T-1", "Thesen-ID: NICHT ANGEGEBEN", 1)
    errors = gate.validate_report(text)
    assert any(item.startswith("M-05") for item in errors), errors
    assert not any(item.startswith("M-07") for item in errors), errors
    # The old M-07 parser still treats this annotated phrase exactly as before;
    # only the separate M-05 parser applies the shared extended placeholder set.
    assert gate._label_value(
        "Thesen-ID: NICHT VERFÜGBAR (keine ID)", (r"Thesen-ID",)
    ) == "NICHT VERFÜGBAR (keine ID)"
    assert gate._m05_label_value(
        "Thesen-ID: NICHT VERFÜGBAR (keine ID)", (r"Thesen-ID",)
    ) is None


def test_m02_rejects_duplicate_canonical_risk_fields():
    text = report_fixture().replace(
        "Dollar/Liquidität/Volatilität: VIX: 18,00; DXY: 100,00; Liquiditätslage stabil.",
        "Dollar/Liquidität/Volatilität: VIX: 18,00; DXY: 100,00; Liquiditätslage stabil.\n"
        "Dollar/Liquidität/Volatilität: VIX: 18,00; DXY: 100,00.", 1,
    )
    errors = gate.validate_report(text)
    assert any("kanonisches Dollar/Liquidität/Volatilität-Feld muss genau einmal" in item for item in errors), errors


def test_m02_rejects_observation_date_different_from_market_regime_cutoff():
    text = report_fixture().replace("Datenstichtag: 2026-10-30; Einheit: Indexpunkte", "Datenstichtag: 2026-10-29; Einheit: Indexpunkte", 1)
    errors = gate.validate_report(text)
    assert any("M-02: VIX-Beobachtung ist nicht frisch" in item for item in errors), errors


def test_m02_rejects_missing_retrieval_timestamp():
    text = report_fixture().replace("Abrufzeit: 2026-10-30T21:20:00Z; ", "", 1)
    errors = gate.validate_report(text)
    assert any("M-02: VIX-Beobachtung ist nicht frisch" in item for item in errors), errors


def test_m02_rejects_missing_utc_run_timestamp():
    text = report_fixture().replace("- Datenstand UTC: 2026-10-30T21:30:00Z\n", "", 1)
    errors = gate.validate_report(text)
    assert any("timezone-behafteter UTC-Report-/Run-Zeitstempel fehlt" in item for item in errors), errors


def test_m02_rejects_live_snapshot_value_that_disagrees_with_canonical_risk_field():
    text = report_fixture().replace("Volatilität VIX: 18.00", "Volatilität VIX: 18.25", 1)
    errors = gate.validate_report(text)
    assert any("M-02: VIX-Beobachtung ist nicht frisch" in item for item in errors), errors


def test_m05_gate_applies_shared_placeholder_rules_to_structured_identity_without_changing_m07():
    import json
    text = report_fixture().replace("T-1", "NICHT ANGEGEBEN")
    payload = {
        "schema_version": 1,
        "theses": [{
            "thesis_id": "NICHT ANGEGEBEN",
            "version": 2,
            "status": "BESTÄTIGT",
            "alternative": "Eine plausible Gegenhypothese",
        }],
    }
    text = text.replace(
        "VERSION: 2",
        "VERSION: 2\n```TRADING_RADAR_THESEN_JSON\n"
        + json.dumps(payload, ensure_ascii=False)
        + "\n```",
        1,
    )
    errors = gate.validate_report(text)
    assert any(item.startswith("M-05") for item in errors), errors
    # M-07 continues to use its original parser and predicate.
    assert not any(item.startswith("M-07") for item in errors), errors


def test_m05_and_m07_accept_multiword_canonical_compact_statuses():
    text = report_fixture().replace(
        "Thesen-ID: T-1 | Version: 2 | Status: BESTÄTIGT | gegenüber Vorversion aktualisiert.",
        "Thesen-ID: T-1\nStatus: BESTÄTIGT\n"
        "Thesenregister – kompakte Übersicht:\n"
        "- T-1 | Version 2 | Status BESTÄTIGT | Konfidenz mittel\n"
        "- T-2 | Version 1 | Status WARTET AUF EREIGNIS | Konfidenz mittel",
        1,
    )
    text = text.replace("VORHER-REGISTER-VERSION: 1", "VORHER-REGISTER-VERSION: NICHT VERFÜGBAR")
    text = text.replace("REGISTER-VERSION: 2", "REGISTER-VERSION: NICHT VERFÜGBAR")
    text = text.replace("VERSION: 2", "VERSION: NICHT VERFÜGBAR")
    errors = gate.validate_report(text)
    assert not any("Thesen-Update benötigt" in item for item in errors), errors
    # Both validators now use the same canonical multiword lifecycle status.
    assert not any(item.startswith("M-07") for item in errors), errors


def test_m05_compact_register_rejects_placeholder_identity_values():
    for placeholder in (
        "NICHT ANGEGEBEN", "NICHT ERMITTELT", "NICHT VERFÜGBAR (keine ID)",
        "UNBEKANNT", "TBD", "N/A",
    ):
        text = report_fixture().replace(
            "Thesen-ID: T-1 | Version: 2 | Status: BESTÄTIGT | gegenüber Vorversion aktualisiert.",
            "Thesen-ID: " + placeholder + "\nStatus: BESTÄTIGT\n"
            "Thesenregister – kompakte Übersicht:\n"
            "- " + placeholder + " | Version 2 | Status BESTÄTIGT | Konfidenz mittel",
            1,
        )
        errors = gate.validate_report(text)
        assert any("Thesen-Update benötigt" in item for item in errors), (placeholder, errors)


def test_m05_accepts_fully_proven_archive_only_register_without_active_thesis():
    text = (
        "2. Thesen-Update\n"
        "Thesen-ID: T-1 | Version: 1 | Status: INVALIDIERT. Alle Thesen sind archiviert; keine aktive These verbleibt.\n"
        "THESENREGISTER-VERGLEICH: PASS\n"
        "VORHER-SHA256: " + "a" * 64 + "\n"
        "NACHHER-SHA256: " + "b" * 64 + "\n"
        "THESENREGISTER-VERGLEICH-ID: 03ad73fb6916f8c1d10706e17fd4e1a260ead1c02fb21797d8316756cc4f0c96\n"
        "VORHER_THESEN_COUNT: 1\nVORHER_AKTIVE_THESEN: 1\nNACHHER_THESEN_COUNT: 1\nNACHHER_AKTIVE_THESEN: 0\n"
        "VORHER-THESIS-ID: T-1\nVORHER-REGISTER-VERSION: 1\nVORHER-THESIS-ACTIVE: YES\n"
        "THESEN_NEU: KEINE\n"
        "THESEN_AKTUALISIERT: KEINE\n"
        "THESEN_UNVERAENDERT: KEINE\n"
        "THESEN_ARCHIVIERT: T-1\n"
        "THESIS_ID: T-1\nREGISTER-VERSION: 1\nTHESIS_ACTIVE: NO\n"
        "THESIS_STATUS: INVALIDIERT\nTHESIS_REPLACED_BY: KEINE\n"
        "7. MSCI-Vergleich\n"
        "Portfolio-Gesamtperformance: NICHT VERFÜGBAR\n"
        "Ø Positionsperformance: NICHT VERFÜGBAR\n"
    )
    errors = []
    gate._validate_m05_m10(text, errors)
    assert not any(error.startswith("M-05:") for error in errors), errors


def test_m05_does_not_accept_archive_only_register_with_inconsistent_change_list():
    text = (
        "2. Thesen-Update\n"
        "Thesen-ID: T-1 | Version: 1 | Status: INVALIDIERT. Alle Thesen sind archiviert; keine aktive These verbleibt.\n"
        "THESENREGISTER-VERGLEICH: PASS\n"
        "VORHER-SHA256: " + "a" * 64 + "\n"
        "NACHHER-SHA256: " + "b" * 64 + "\n"
        "THESENREGISTER-VERGLEICH-ID: 03ad73fb6916f8c1d10706e17fd4e1a260ead1c02fb21797d8316756cc4f0c96\n"
        "VORHER_THESEN_COUNT: 1\nVORHER_AKTIVE_THESEN: 1\nNACHHER_THESEN_COUNT: 1\nNACHHER_AKTIVE_THESEN: 0\n"
        "VORHER-THESIS-ID: T-1\nVORHER-REGISTER-VERSION: 1\nVORHER-THESIS-ACTIVE: YES\n"
        "THESEN_NEU: KEINE\n"
        "THESEN_AKTUALISIERT: KEINE\n"
        "THESEN_UNVERAENDERT: KEINE\n"
        "THESEN_ARCHIVIERT: KEINE\n"
        "THESIS_ID: T-1\nREGISTER-VERSION: 1\nTHESIS_ACTIVE: NO\n"
        "7. MSCI-Vergleich\n"
        "Portfolio-Gesamtperformance: NICHT VERFÜGBAR\n"
        "Ø Positionsperformance: NICHT VERFÜGBAR\n"
    )
    errors = []
    gate._validate_m05_m10(text, errors)
    assert any(error.startswith("M-05:") for error in errors), errors


def test_m05_rejects_archiving_active_thesis_without_terminal_status():
    text = (
        "2. Thesen-Update\nThesen-ID: T-1 | Version: 2 | Status: BESTÄTIGT.\n"
        "THESENREGISTER-VERGLEICH: PASS\n"
        "VORHER-SHA256: " + "a" * 64 + "\nNACHHER-SHA256: " + "b" * 64 + "\n"
        "THESENREGISTER-VERGLEICH-ID: " + hashlib.sha256(json.dumps({
            "previous_sha256": "a" * 64, "current_sha256": "b" * 64,
            "schema": "trading-radar-thesis-register-comparison-v1"
        }, sort_keys=True, separators=(",", ":")).encode()).hexdigest() + "\n"
        "VORHER_THESEN_COUNT: 1\nVORHER_AKTIVE_THESEN: 1\nNACHHER_THESEN_COUNT: 1\nNACHHER_AKTIVE_THESEN: 0\n"
        "VORHER-THESIS-ID: T-1\nVORHER-REGISTER-VERSION: 1\nVORHER-THESIS-ACTIVE: YES\n"
        "THESEN_NEU: KEINE\nTHESEN_AKTUALISIERT: KEINE\nTHESEN_UNVERAENDERT: KEINE\nTHESEN_ARCHIVIERT: T-1\n"
        "THESIS_ID: T-1\nREGISTER-VERSION: 2\nTHESIS_ACTIVE: NO\n"
        "THESIS_STATUS: BESTÄTIGT\nTHESIS_REPLACED_BY: KEINE\n"
    )
    errors = []
    gate._validate_m05_m10(text, errors)
    assert any("ohne expliziten Status INVALIDIERT/ERSETZT" in item for item in errors), errors


def test_m05_rejects_new_id_marked_as_already_confirmed():
    text = report_fixture().replace(
        "THESIS_ID: T-1\nREGISTER-VERSION: 2\nTHESIS_ACTIVE: YES\n"
        "THESIS_STATUS: BESTÄTIGT\nTHESIS_REPLACED_BY: KEINE",
        "THESIS_ID: T-2\nREGISTER-VERSION: 1\nTHESIS_ACTIVE: YES\n"
        "THESIS_STATUS: BESTÄTIGT\nTHESIS_REPLACED_BY: KEINE",
    ).replace(
        "THESEN_AKTUALISIERT: T-1", "THESEN_NEU: T-2"
    ).replace(
        "THESEN_NEU: KEINE\nTHESEN_AKTUALISIERT: T-1", "THESEN_NEU: T-2\nTHESEN_AKTUALISIERT: KEINE"
    )
    errors = gate.validate_report(text)
    assert any("Neue These T-2 muss mit explizitem Status NEU" in item for item in errors), errors


# BEGIN LEGACY-ONLY M-09 TESTS
# These cases exercise the retained, inactive three-scenario parser/validator
# for archived examples. They are not the current production report contract.
# The active Five-Phase contract is covered by the Phase-9 tests below.

def test_scenario_gate_requires_a_valid_common_cutoff_when_explicitly_declared():
    report = report_fixture()
    start = report.index("MAKROPHASE\n")
    end = report.index("\n\n2. Thesen-Update", start)
    scenarios = (
        "Basisszenario: Zyklische Rotation. Eintrittsbedingung: Marktbreite mindestens 3/11 "
        "und Gesundheit-ETF (XLV) sowie Energie-ETF (XLE) weisen positive 3M-Relative-Stärke auf. "
        "Status: ERFÜLLT. Bestätigungstrigger: beide Sektoren positiv. Invalidierungstrigger: einer negativ. "
        "Zeithorizont: 1 bis 3 Monate. Indikatoren: Marktbreite 3/11; Gesundheit-ETF (XLV) 3M +1.84%; "
        "Energie-ETF (XLE) 3M -3.55%; Gemeinsamer Datenstichtag: NICHT VERFÜGBAR. "
        "Datenlücke: gemeinsamer Datenstichtag fehlt. Konsequenz: beobachten.\n"
        "Positives Alternativszenario: Stärke. Eintrittsbedingung: Marktbreite mindestens 3/11 "
        "und Gesundheit-ETF (XLV) sowie Energie-ETF (XLE) weisen positive 3M-Relative-Stärke auf. "
        "Status: ERFÜLLT. Bestätigungstrigger: beide positiv. Invalidierungstrigger: einer negativ. "
        "Zeithorizont: 1 bis 3 Monate. Indikatoren: Marktbreite 3/11; Gesundheit-ETF (XLV) 3M +1.84%; "
        "Energie-ETF (XLE) 3M -3.55%; Gemeinsamer Datenstichtag: NICHT VERFÜGBAR. "
        "Datenlücke: gemeinsamer Datenstichtag fehlt. Konsequenz: warten.\n"
        "Negatives Alternativszenario: Schwäche. Eintrittsbedingung: Gesundheit-ETF (XLV) bzw. "
        "Energie-ETF (XLE) weist eine nicht-positive 3M-Relative-Stärke auf. "
        "Status: TRIGGER AUSGELÖST. Bestätigungstrigger: Wert bleibt negativ. Invalidierungstrigger: Wert positiv. "
        "Zeithorizont: 1 bis 3 Monate. Indikatoren: Gesundheit-ETF (XLV) 3M +1.84%; "
        "Energie-ETF (XLE) 3M -3.55%; Gemeinsamer Datenstichtag: NICHT VERFÜGBAR. "
        "Datenlücke: gemeinsamer Datenstichtag fehlt. Konsequenz: defensiv."
    )
    report = report[:start] + scenarios + report[end:]
    errors = gate.validate_scenario_condition_consistency(report)
    assert len([item for item in errors if "Datenbasis unvollständig" in item]) == 3, errors

def test_m05_rejects_existing_thesis_marked_neu():
    report = report_fixture().replace(
        "THESIS_STATUS: BESTÄTIGT",
        "THESIS_STATUS: NEU",
    )
    errors = gate.validate_report(report)
    assert any("Bestehende These T-1 darf nicht erneut Status NEU tragen" in item for item in errors), errors


def test_m05_requires_status_and_successor_evidence_for_every_current_thesis():
    report = report_fixture().replace(
        "THESIS_STATUS: BESTÄTIGT\nTHESIS_REPLACED_BY: KEINE\n",
        "",
    )
    errors = gate.validate_report(report)
    assert any("THESIS_STATUS-Nachweis" in item for item in errors), errors
    assert any("THESIS_REPLACED_BY-Nachweis" in item for item in errors), errors


def test_scenario_parser_uses_and_precedence_over_or():
    indicators = "Marktbreite 3/11; XLV 3M +1.84%; XLE 3M -3.55%"
    # A OR B AND C must be A OR (B AND C), not (A OR B) AND C.
    result = gate._evaluate_scenario_entry(
        "Marktbreite mindestens 3/11 oder XLV positive 3M-Relative-Stärke "
        "und XLE positive 3M-Relative-Stärke",
        indicators,
    )
    assert result.value is True

    grouped = gate._evaluate_scenario_entry(
        "(Marktbreite mindestens 3/11 oder XLV positive 3M-Relative-Stärke) "
        "und XLE positive 3M-Relative-Stärke",
        indicators,
    )
    assert grouped.value is False


def test_scenario_parser_respects_explicit_parentheses_and_nested_logic():
    indicators = "Marktbreite 2/11; XLV 3M +1.84%; XLE 3M -3.55%"
    result = gate._evaluate_scenario_entry(
        "Marktbreite mindestens 3/11 oder "
        "(XLV positive 3M-Relative-Stärke und XLE nicht-positive 3M-Relative-Stärke)",
        indicators,
    )
    assert result.value is True


def test_scenario_parser_supports_liegt_oberhalb_von_as_strict_comparison():
    result = gate._evaluate_scenario_entry(
        "Marktbreite liegt oberhalb von 3/11",
        "Marktbreite 4/11",
    )
    assert result.value is True


def test_scenario_parser_recognizes_paired_sector_predicates_and_bzw_or():
    indicators = "Marktbreite 2/11; Gesundheit-ETF (XLV) 3M +1.84%; Energie-ETF (XLE) 3M -3.55%"
    both_positive = gate._evaluate_scenario_entry(
        "Marktbreite mindestens 3/11 oder Gesundheit-ETF (XLV) sowie "
        "Energie-ETF (XLE) weisen positive 3M-Relative-Stärke auf",
        indicators,
    )
    assert both_positive.value is False
    either_nonpositive = gate._evaluate_scenario_entry(
        "Gesundheit-ETF (XLV) bzw. Energie-ETF (XLE) weist eine "
        "nicht-positive 3M-Relative-Stärke auf",
        indicators,
    )
    assert either_nonpositive.value is True


def test_scenario_parser_returns_missing_metric_only_for_recognized_condition():
    result = gate._evaluate_scenario_entry(
        "Marktbreite mindestens 3/11 und XLV positive 3M-Relative-Stärke",
        "Marktbreite 3/11",
    )
    assert result.value is None
    assert result.missing_metrics == ("XLV",)


def test_scenario_parser_fails_closed_on_unknown_indicator_and_unknown_quantifier():
    for expression in (
        "Marktbreite mindestens 3/11 und XLF positive 3M-Relative-Stärke",
        "Marktbreite nimmt deutlich gegenüber dem Vormonat zu",
        "Marktbreite mindestens 3/11 ODER",
        "Marktbreite mindestens 3/11 und (XLV positive 3M-Relative-Stärke",
    ):
        try:
            gate._evaluate_scenario_entry(expression, "Marktbreite 3/11; XLV 3M +1.84%")
        except gate._ScenarioConditionError:
            pass
        else:
            raise AssertionError(f"Unbekannte/ungültige Bedingung wurde nicht fail-closed abgelehnt: {expression}")


def test_scenario_gate_rejects_unknown_condition_even_when_status_claims_not_ableitbar():
    report = report_fixture()
    start = report.index("MAKROPHASE\n")
    end = report.index("\n\n2. Thesen-Update", start)
    scenario = (
        "Basisszenario: Marktregime. Eintrittsbedingung: Marktbreite zeigt ein "
        "ungewöhnliches Momentum. Bestätigungstrigger: Bestätigung. Status: NICHT ABLEITBAR. "
        "Invalidierungstrigger: Invalidierung. Zeithorizont: 4 Wochen. "
        "Indikatoren: Marktbreite 8/11. Datenlücke: unbekannte Momentumdefinition. "
        "Konsequenz: beobachten."
    )
    report = report[:start] + scenario + report[end:]
    errors = gate.validate_scenario_condition_consistency(report)
    assert any("Fail-Closed" in item for item in errors), errors


def test_m05_rejects_reactivation_of_previously_archived_thesis_id():
    report = report_fixture().replace(
        "VORHER_AKTIVE_THESEN: 1", "VORHER_AKTIVE_THESEN: 0"
    ).replace(
        "VORHER-THESIS-ACTIVE: YES", "VORHER-THESIS-ACTIVE: NO"
    )
    errors = gate.validate_report(report)
    assert any("darf nicht reaktiviert werden" in item for item in errors), errors


def test_legacy_scenario_expression_reports_named_missing_metric():
    result = gate._evaluate_scenario_entry(
        "Marktbreite mindestens 3/11 und XLV positive 3M-Relative-Stärke",
        "Marktbreite 8/11",
    )
    assert result.value is None
    assert result.missing_metrics == ("XLV",)

def test_scenario_parser_supports_single_sector_verb_and_article_form():
    result = gate._evaluate_scenario_entry(
        "Energie-ETF (XLE) weist eine nicht-positive 3M-Relative-Stärke auf",
        "Energie-ETF (XLE) 3M -0.25%",
    )
    assert result.value is True


def test_scenario_gate_rejects_duplicate_condition_indicator_or_status_fields():
    report = report_fixture()
    start = report.index("MAKROPHASE\n")
    end = report.index("\n\n2. Thesen-Update", start)
    scenario = (
        "Basisszenario: Marktregime. Eintrittsbedingung: Marktbreite mindestens 3/11. "
        "Eintrittsbedingung: Marktbreite unter 3/11. Bestätigungstrigger: Bestätigung. "
        "Status: ERFÜLLT. Status: NICHT ERFÜLLT. Invalidierungstrigger: Invalidierung. "
        "Zeithorizont: 4 Wochen. Indikatoren: Marktbreite 8/11. Konsequenz: beobachten."
    )
    report = report[:start] + scenario + report[end:]
    errors = gate.validate_scenario_condition_consistency(report)
    assert any("genau eine explizite Eintrittsbedingung" in item for item in errors)


def test_scenario_parser_uses_three_valued_logic_when_a_metric_is_missing():
    assert gate._evaluate_scenario_entry(
        "Marktbreite mindestens 3/11 oder XLV positive 3M-Relative-Stärke",
        "Marktbreite 4/11",
    ).value is True
    assert gate._evaluate_scenario_entry(
        "Marktbreite unter 3/11 und XLV positive 3M-Relative-Stärke",
        "Marktbreite 2/11",
    ).value is None
    assert gate._evaluate_scenario_entry(
        "Marktbreite unter 3/11 und XLV positive 3M-Relative-Stärke",
        "Marktbreite 4/11",
    ).value is False


def test_m07_validator_uses_canonical_lifecycle_status_contract():
    report = report_fixture().replace("Status: BESTÄTIGT", "Status: WIDERLEGT", 1)
    errors = gate.validate_report(report)
    assert any(item.startswith("M-07:") for item in errors), errors
    assert any(item.startswith("M-05:") for item in errors), errors


def test_m07_validator_normalizes_documented_ascii_status_alias():
    report = report_fixture().replace("Status: BESTÄTIGT", "Status: BESTAETIGT", 1)
    errors = gate.validate_report(report)
    assert not any(item.startswith("M-07:") for item in errors), errors


def test_m05_json_validator_requires_replaced_by_for_ersetzt_and_active_target():
    def add_json(report, records):
        start = report.index("3. Ereignisradar")
        block = "```TRADING_RADAR_THESEN_JSON\n" + json.dumps({
            "data_cutoff": "2026-11-02T08:11:03+00:00",
            "theses": records,
        }) + "\n```\n"
        return report[:start] + block + report[start:]

    base = {
        "version": 2,
        "thesis": "Alte These",
        "horizon": "4 Wochen",
        "alternative": "Nachfolgerthese",
        "evidence": ["Beleg"],
        "counter_evidence": ["Gegenbeleg"],
        "confidence": "mittel",
        "confirm_triggers": ["Trigger"],
        "invalidate_triggers": ["Invalidierung"],
        "event_dependencies": [],
        "asset_classes": ["Aktien"],
        "candidates": [],
    }
    old_missing_link = dict(base, thesis_id="T-OLD", status="ERSETZT")
    errors = gate.validate_report(add_json(report_fixture(), [old_missing_link]))
    assert any(item.startswith("M-05:") for item in errors), errors

    old = dict(base, thesis_id="T-OLD", status="ERSETZT", replaced_by="T-NEW")
    successor = dict(base, thesis_id="T-NEW", status="NEU", replaced_by=None)
    errors = gate.validate_report(add_json(report_fixture(), [old, successor]))
    assert not any(item.startswith("M-05:") for item in errors), errors

    inactive_successor = dict(base, thesis_id="T-NEW", status="INVALIDIERT", replaced_by=None)
    errors = gate.validate_report(add_json(report_fixture(), [old, inactive_successor]))
    assert any(item.startswith("M-05:") for item in errors), errors


def test_scenario_parser_rejects_impossible_breadth_fractions():
    for expression, indicators in (
        ("Marktbreite mindestens 12/11", "Marktbreite 8/11"),
        ("Marktbreite mindestens 3/11", "Marktbreite 12/11"),
    ):
        try:
            gate._evaluate_scenario_entry(expression, indicators)
        except gate._ScenarioConditionError:
            pass
        else:
            raise AssertionError("Unmögliche Marktbreitenquote wurde akzeptiert")


@pytest.mark.parametrize(
    "invalid_status",
    [
        "ERFÜLLTBOGUS",
        "NICHT ABLEITBARXYZ",
        "TRIGGER AUSGELÖST_UNBEKANNT",
        "ERFÜLLT unbekannt",
        "ERFÜLLT. BOGUS",
        "ERFÜLLT; BOGUS",
        "ERFÜLLT, BOGUS",
    ],
)
def test_scenario_gate_rejects_status_with_unknown_suffix(invalid_status):
    report = report_fixture()
    start = report.index("MAKROPHASE\n")
    end = report.index("\n\n2. Thesen-Update", start)
    scenario = (
        "Basisszenario: Wachstum bleibt robust. Eintrittsbedingung: Marktbreite mindestens 3/11. "
        f"Status: {invalid_status}. Bestätigungstrigger: Marktbreite bleibt mindestens 3/11. "
        "Invalidierungstrigger: Marktbreite fällt unter 3/11. Zeithorizont: 1 bis 3 Monate. "
        "Indikatoren: Marktbreite 3/11. Konsequenz: beobachten."
    )
    report = report[:start] + scenario + report[end:]
    errors = gate.validate_scenario_condition_consistency(report)
    assert any("benötigt einen expliziten Status genau einmal" in item for item in errors), errors


@pytest.mark.parametrize(
    "status_line",
    [
        "Status: ERFÜLLT",
        "Status: ERFÜLLT — Eintrittsbedingung anhand der genannten Messwerte erfüllt",
        "Status: ERFÜLLT (Messwerte stimmen mit der Bedingung überein)",
    ],
)
def test_scenario_gate_accepts_canonical_status_with_explicit_explanation(status_line):
    report = report_fixture()
    start = report.index("MAKROPHASE\n")
    end = report.index("\n\n2. Thesen-Update", start)
    scenario = (
        "Basisszenario: Wachstum bleibt robust. Eintrittsbedingung: Marktbreite mindestens 3/11. "
        f"{status_line}. Bestätigungstrigger: Marktbreite bleibt mindestens 3/11. "
        "Invalidierungstrigger: Marktbreite fällt unter 3/11. Zeithorizont: 1 bis 3 Monate. "
        "Indikatoren: Marktbreite 3/11. Konsequenz: beobachten."
    )
    report = report[:start] + scenario + report[end:]
    errors = gate.validate_scenario_condition_consistency(report)
    assert not any("benötigt einen expliziten Status genau einmal" in item for item in errors), errors



@pytest.mark.parametrize(
    ("breadth", "xlv", "and_expected", "or_expected"),
    [
        ("4/11", "+1.0%", True, True),
        ("4/11", "-1.0%", False, True),
        ("2/11", "+1.0%", False, True),
        ("2/11", "-1.0%", False, False),
    ],
)
def test_scenario_parser_truth_table_for_and_and_or(breadth, xlv, and_expected, or_expected):
    indicators = f"Marktbreite {breadth}; XLV 3M {xlv}"
    atom_a = "Marktbreite mindestens 3/11"
    atom_b = "XLV positive 3M-Relative-Stärke"
    assert gate._evaluate_scenario_entry(f"{atom_a} UND {atom_b}", indicators).value is and_expected
    assert gate._evaluate_scenario_entry(f"{atom_a} ODER {atom_b}", indicators).value is or_expected


def test_scenario_parser_truth_table_confirms_and_has_precedence_over_or():
    # A is true, B and C are false. A OR (B AND C) must be true;
    # a left-to-right fold (A OR B) AND C would incorrectly be false.
    result = gate._evaluate_scenario_entry(
        "Marktbreite mindestens 3/11 ODER XLV positive 3M-Relative-Stärke "
        "UND XLE positive 3M-Relative-Stärke",
        "Marktbreite 4/11; XLV 3M -1.0%; XLE 3M -2.0%",
    )
    assert result.value is True


def test_legacy_scenario_helper_detects_missing_positive_block():
    report = (
        "1. Trading-Radar\n"
        "Basisszenario: Marktregime. Eintrittsbedingung: Marktbreite mindestens 3/11. "
        "Status: ERFÜLLT. Bestätigungstrigger: Bestätigung. Invalidierungstrigger: Invalidierung. "
        "Zeithorizont: 4 Wochen. Indikatoren: Marktbreite 8/11. Konsequenz: beobachten.\n"
        "Negatives Alternativszenario: Korrektur. Eintrittsbedingung: Marktbreite unter 3/11. "
        "Status: NICHT ERFÜLLT. Bestätigungstrigger: Bestätigung. Invalidierungstrigger: Invalidierung. "
        "Zeithorizont: 4 Wochen. Indikatoren: Marktbreite 8/11. Konsequenz: beobachten.\n"
        "2. Thesen-Update\nKeine These."
    )
    errors = gate.validate_scenario_condition_consistency(report)
    assert any("Positives Alternativszenario fehlt" in item for item in errors), errors




# END LEGACY-ONLY M-09 TESTS


def test_phase4_gate_accepts_valid_canonical_macro_phase_block():
    assert gate.validate_report(report_fixture()) == []


def test_phase4_gate_requires_canonical_macro_phase_block():
    report = report_fixture()
    start = report.index("MAKROPHASE\n")
    end = report.index("2. Thesen-Update", start)
    report = report[:start] + report[end:]
    errors = gate.validate_report(report)
    assert any("MAKROPHASE: kanonischer Block fehlt" in item for item in errors), errors


def test_phase4_gate_rejects_unknown_phase_and_status_values():
    for old, new in (
        ("Phase: Aufschwung", "Phase: Expansion"),
        ("Status: EINDEUTIG", "Status: SCHWEBE"),
    ):
        errors = gate.validate_report(report_fixture().replace(old, new, 1))
        assert any("MAKROPHASE:" in item for item in errors), errors


def test_phase4_gate_rejects_noncanonical_macro_field_order():
    report = report_fixture()
    report = report.replace(
        "Status: EINDEUTIG\nPhase: Aufschwung\nSonderzustand: KEINER",
        "Phase: Aufschwung\nSonderzustand: KEINER\nStatus: EINDEUTIG",
        1,
    )
    errors = gate.validate_report(report)
    assert any("Felder stehen nicht in der kanonischen Reihenfolge" in item for item in errors), errors


def test_phase4_gate_enforces_transition_field_consistency():
    report = report_fixture().replace("Status: EINDEUTIG", "Status: ÜBERGANG", 1)
    errors = gate.validate_report(report)
    assert any("ÜBERGANG erfordert eine davon verschiedene zulässige Zielphase" in item for item in errors), errors


def test_phase4_gate_rejects_legacy_scenario_blocks():
    report = report_fixture().replace(
        "MAKROPHASE\n",
        "Basisszenario: veralteter Drei-Szenarien-Block\nMAKROPHASE\n",
        1,
    )
    errors = gate.validate_report(report)
    assert any("veraltetes Makro-Szenariofeld 'Basisszenario'" in item for item in errors), errors


@pytest.mark.parametrize(
    "legacy_field",
    ("Basisszenario", "Positives Alternativszenario", "Negatives Alternativszenario"),
)
def test_phase9_final_gate_rejects_each_legacy_scenario_field(legacy_field):
    report = report_fixture().replace(
        "MAKROPHASE\n",
        f"{legacy_field}: Legacy-Ausblick\nMAKROPHASE\n",
        1,
    )
    errors = gate.validate_report(report)
    assert any(f"veraltetes Makro-Szenariofeld '{legacy_field}'" in item for item in errors), errors


def test_phase9_final_gate_rejects_szenarien_definition_even_with_valid_macro_phase():
    report = report_fixture().replace(
        "2. Thesen-Update\n",
        "Szenarien-Definition:\n"
        "  - Eintrittsbedingung: Marktbreite >= 7/11.\n"
        "  - Status: NICHT ERFÜLLT.\n"
        "2. Thesen-Update\n",
        1,
    )
    errors = gate.validate_report(report)
    assert any("Legacy-Block 'Szenarien-Definition'" in item for item in errors), errors


def test_phase9_final_gate_rejects_missing_macro_phase_without_legacy_fallback():
    report = re.sub(
        r"(?ms)^MAKROPHASE\n.*?^Makro-Gate: FREIGEGEBEN\n?",
        "",
        report_fixture(),
        count=1,
    )
    report = report.replace("2. Thesen-Update\n", "Basisszenario: Legacy-Altbestand.\n2. Thesen-Update\n", 1)
    errors = gate.validate_report(report)
    assert any("MAKROPHASE: kanonischer Block fehlt" in item for item in errors), errors
    assert any("veraltetes Makro-Szenariofeld 'Basisszenario'" in item for item in errors), errors


def test_phase4_gate_does_not_apply_market_breadth_or_xlv_xle_thresholds():
    report = report_fixture().replace("Marktbreite 8/11", "Marktbreite 2/11")
    report = report.replace(
        "Relative-Stärke-Matrix / Kapitalrotationsvergleich\n",
        "Relative-Stärke-Matrix / Kapitalrotationsvergleich\n"
        "Sektoren: XLE (XLE) 1M -1,0%; 3M -3,0% | XLV (XLV) 1M -2,0%; 3M -4,0%.\n",
        1,
    )
    errors = gate.validate_report(report)
    assert not any("M-09-SZENARIO" in item or "7/11" in item or "M-11-SEKTOR-RS" in item for item in errors), errors


def test_phase4_unknown_market_breadth_is_not_an_operational_gate_by_itself():
    report = report_fixture().replace(
        "Marktbreite 8/11", "Marktbreite NICHT VERFÜGBAR (Datenlücke)", 1
    )
    errors = gate.validate_report(report)
    assert not any("M-11-MARKTBREITE" in item or "7/11" in item for item in errors), errors


def test_m05_accepts_explicit_legacy_archiviert_record_without_claiming_invalidation():
    import hashlib
    import json

    previous_hash = "a" * 64
    current_hash = "b" * 64
    comparison_payload = {
        "previous_sha256": previous_hash,
        "current_sha256": current_hash,
        "schema": "trading-radar-thesis-register-comparison-v1",
    }
    comparison_id = hashlib.sha256(
        json.dumps(comparison_payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    report = "\n".join((
        "2. Thesen-Update",
        "THESENREGISTER-VERGLEICH: PASS",
        f"VORHER-SHA256: {previous_hash}",
        f"NACHHER-SHA256: {current_hash}",
        f"THESENREGISTER-VERGLEICH-ID: {comparison_id}",
        "VORHER_THESEN_COUNT: 1",
        "VORHER_AKTIVE_THESEN: 0",
        "NACHHER_THESEN_COUNT: 1",
        "NACHHER_AKTIVE_THESEN: 0",
        "THESEN_NEU: KEINE",
        "THESEN_AKTUALISIERT: KEINE",
        "THESEN_UNVERAENDERT: KEINE",
        "THESEN_ARCHIVIERT: KEINE",
        "VORHER-THESIS-ID: LEGACY-001",
        "VORHER-REGISTER-VERSION: 1",
        "VORHER-THESIS-ACTIVE: NO",
        "THESIS_ID: LEGACY-001",
        "REGISTER-VERSION: 1",
        "THESIS_ACTIVE: NO",
        "THESIS_STATUS: ARCHIVIERT",
        "THESIS_REPLACED_BY: KEINE",
        "3. Ereignisradar",
    ))
    errors = []
    gate._validate_m05_m10(report, errors)
    assert not any("Semantischer Thesenregistervergleich widersprüchlich" in item for item in errors), errors


def test_m08_scenario_bullets_are_continuations_not_independent_event_records():
    from trading_radar_report_gate import validate_report

    report = """1. Trading-Radar
2. Thesen-Update
3. Ereignisradar
- US Prelim GDP q/q
  Datum: 2026-11-25
  Uhrzeit: 13:30
  Zeitzone: America/New_York
  Kennzahl: US Bruttoinlandsprodukt
  Berichtszeitraum: Q3 2026
  Letzter Wert: 3.4%
  Konsens: 3.5%
  Quelle: ForexFactory LIVE adapter
  Quellenprüfung: LIVE_VERIFIZIERT (test fixture; no live claim)
  Betroffene These / Assetklasse / konkrete offene Positionen: Makro-These; Aktien.
  Bestätigung / Widerlegung: Ein Wert über 50 bestätigt die These.
  Szenarien:
- Über Konsens/Erwartung (>2.0%): positive surprise
- Unter Konsens (<1.0%): negative surprise
- Unter Konsens / Wert unter 50.0: negative surprise.
- Entsprechend Konsens / Moderat über 50.0: baseline.
- Über Konsens / Starker Anstieg: positive surprise.
- Unveränderter Zins / Hold: no change.
- Zinsschritt / 25bp Hike: policy tightening.
- Zinsschritt / 25bp Cut: policy easing.
- Zinsschritt +25bp: policy tightening
- Pause (Hold): no change
4. Assetklassenvergleich
"""
    errors = validate_report(report)
    assert not any(error.startswith("M-08") for error in errors)


def test_m07_counts_us10y_treasury_rendite_descriptor_as_observation():
    report = report_fixture()
    original_rates = (
        "Zinsen/Renditen: US 10Y Treasury bei 5,00% | Quelle: FRED DGS10 | "
        "Abrufzeit: 2026-10-30T04:30:00Z | Datenstichtag: 2026-10-29 | "
        "Einheit: % | Verzögerung: 1 Börsentag."
    )
    incomplete_observation = (
        "Zinsen/Renditen: US 10Y Treasury bei 5,00% | Quelle: FRED DGS10 | "
        "Abrufzeit: 2026-10-30T04:30:00Z | Datenstichtag: 2026-10-29 | "
        "Einheit: % | Verzögerung: 1 Börsentag.\n"
        "US 10Y Treasury Rendite bei 5.00% (Quelle: FRED DGS10; "
        "Datenstichtag: 2026-10-29)."
    )
    assert original_rates in report
    report = report.replace(original_rates, incomplete_observation, 1)
    errors = gate.validate_report(report)
    assert any(item.startswith("M-07:") for item in errors), errors


def test_m07_counts_plural_us10y_treasury_renditen_as_observation():
    report = report_fixture()
    incomplete_observation = (
        "stabile US 10Y Treasury Renditen von 4.91%."
    )
    report = report.replace(
        "3. Ereignisradar",
        incomplete_observation + "\n3. Ereignisradar",
        1,
    )
    errors = gate.validate_report(report)
    assert any(error.startswith("M-07:") for error in errors), errors



def test_m07_allows_placeholder_provenance_only_for_explicit_thesis_and_example_references():
    report = report_fixture()
    sourced_observation = (
        "Zinsen/Renditen: US 10Y Treasury bei 5,00% | Quelle: FRED DGS10 | "
        "Abrufzeit: 2026-10-30T04:30:00Z | Datenstichtag: 2026-10-29 | "
        "Einheit: % | Verzögerung: 1 Börsentag."
    )
    narrative = (
        "- Hauptthese / Hauptszenario: Zinsen bleiben hoch; US 10Y Treasury bei 5,00% "
        "(Quelle: NICHT VERFÜGBAR; Abrufzeit: NICHT VERFÜGBAR; "
        "Datenstichtag: NICHT VERFÜGBAR; Einheit: NICHT VERFÜGBAR; "
        "Verzögerung: NICHT VERFÜGBAR).\n"
        "- Konkrete Auswirkungen: Die Analyse stützt sich z. B. auf US 10Y Treasury bei 5,00% "
        "(Quelle: NICHT VERFÜGBAR; Abrufzeit: NICHT VERFÜGBAR; "
        "Datenstichtag: NICHT VERFÜGBAR; Einheit: NICHT VERFÜGBAR; "
        "Verzögerung: NICHT VERFÜGBAR)."
    )
    assert sourced_observation in report
    report = report.replace(sourced_observation, sourced_observation + "\n" + narrative, 1)

    errors = gate.validate_report(report)
    assert not any(item.startswith("M-07:") for item in errors), errors


def test_m08_treats_separate_data_source_line_as_event_continuation():
    report = report_fixture().replace(
        "letzter Wert: 2.8 | Konsens: 2.9.",
        "letzter Wert: 2.8 | Konsens: 2.9.\n- Datenquelle: FRED / ForexFactory (nur Werte; Termin separat verifiziert)",
        1,
    )
    errors = gate.validate_report(report)
    assert not any(error.startswith("M-08:") for error in errors), errors


def test_tab2_summary_word_ticker_is_not_counted_as_position_record():
    text = report_fixture()
    marker = "TAB-2-EXPORT-SHA256="
    digest_pos = text.index(marker)
    section_start = text.rfind("10.5 Geschlossene Positionen", 0, digest_pos)
    payload = text[section_start:digest_pos]
    payload = payload.rstrip() + "\nNeu registrierte Ticker: 0\n"
    export_lines = [line.rstrip() for line in payload.splitlines()]
    while export_lines and not export_lines[0].strip():
        export_lines.pop(0)
    while export_lines and not export_lines[-1].strip():
        export_lines.pop()
    digest = hashlib.sha256("\n".join(export_lines).encode("utf-8")).hexdigest()
    text = text[:section_start] + payload + marker + digest + text[digest_pos + len(marker) + 64:]

    errors = gate.validate_report(text)
    assert not any("Tab-2-Zählung widerspricht" in e for e in errors), errors
    assert not any("Tab-2-Quellzeilennummer fehlt" in e for e in errors), errors
    assert not any("Tab-2-Positionsidentitaet fehlt" in e for e in errors), errors


def test_tab2_position_without_source_row_is_still_counted_and_rejected():
    text = report_fixture()
    marker = "TAB-2-EXPORT-SHA256="
    digest_pos = text.index(marker)
    section_start = text.rfind("10.5 Geschlossene Positionen", 0, digest_pos)
    payload = text[section_start:digest_pos]
    payload = payload.rstrip() + "\nPosition | Ticker: CCC | Einstiegsdatum: 03.08.2026 | Status: Verkauft\n"
    export_lines = [line.rstrip() for line in payload.splitlines()]
    while export_lines and not export_lines[0].strip():
        export_lines.pop(0)
    while export_lines and not export_lines[-1].strip():
        export_lines.pop()
    digest = hashlib.sha256("\n".join(export_lines).encode("utf-8")).hexdigest()
    text = text[:section_start] + payload + marker + digest + text[digest_pos + len(marker) + 64:]

    errors = gate.validate_report(text)
    assert any("Tab-2-Zählung widerspricht" in e for e in errors), errors
    assert any("Tab-2-Quellzeilennummer fehlt" in e for e in errors), errors

def test_tab2_indented_and_bullet_ticker_records_remain_detected():
    text = report_fixture()
    marker = "TAB-2-EXPORT-SHA256="
    digest_pos = text.index(marker)
    section_start = text.rfind("10.5 Geschlossene Positionen", 0, digest_pos)
    payload = text[section_start:digest_pos]
    payload = payload.rstrip() + (
        "\n    Ticker: CCC | Einstiegsdatum: 03.08.2026 | Status: Verkauft"
        "\n- Ticker: DDD | Einstiegsdatum: 04.08.2026 | Status: Gestoppt\n"
    )
    export_lines = [line.rstrip() for line in payload.splitlines()]
    while export_lines and not export_lines[0].strip():
        export_lines.pop(0)
    while export_lines and not export_lines[-1].strip():
        export_lines.pop()
    digest = hashlib.sha256("\n".join(export_lines).encode("utf-8")).hexdigest()
    text = text[:section_start] + payload + marker + digest + text[digest_pos + len(marker) + 64:]

    errors = gate.validate_report(text)
    assert any("Tab-2-Zählung widerspricht" in e for e in errors), errors
    assert any("Tab-2-Quellzeilennummer fehlt" in e for e in errors), errors



def test_sector_rs_parser_recognizes_matrix_short_form_3m_rs():
    text = """1. Trading-Radar
Wichtigste Gegenbelege: Energie-ETF (XLE) 3M-Relative-Stärke bei -2.50 %.
2. Thesen-Update
Gegenbelege: Energie-ETF (XLE) 3M-Relative-Stärke bei -2.50 %.
3. Ereignisradar
Keine.
4. Assetklassenvergleich
Sektoren (SPY-relative Verhältnis-RS):
- Energie-ETF (XLE) 1M-RS -4.56%; 3M-RS -2.50%
- Gesundheit-ETF (XLV) 1M-RS -0.24%; 3M-RS +14.59%
5. Technische Kandidaten
Keine.
6. Portfolio & Risiko
Keine.
7. MSCI-Vergleich
Keine.
8. Daten-/Prüfanhang
Keine.
"""
    assert gate.validate_executive_market_metric_consistency(text) == []
    tampered = text.replace("3M-RS -2.50%", "3M-RS -9.99%")
    findings = gate.validate_executive_market_metric_consistency(tampered)
    assert any("M-11-SEKTOR-RS" in item for item in findings), findings


def test_sector_rs_different_dates_are_not_compared_as_same_observation():
    text = """1. Trading-Radar
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->
- gemeinsamer abgeschlossener Datenstichtag 2026-12-16
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->
2. Thesen-Update
Gegenbelege: Energie-ETF (XLE) 3M-Relative-Stärke bei -3.67 % (Quelle: Yahoo Finance, Datenstichtag: 2026-12-14).
3. Ereignisradar
Keine.
4. Assetklassenvergleich
Sektoren (SPY-relative Verhältnis-RS):
- Energie-ETF (XLE) 1M-RS -4.56%; 3M-RS -2.50%
5. Technische Kandidaten
Keine.
6. Portfolio & Risiko
Keine.
7. MSCI-Vergleich
Keine.
8. Daten-/Prüfanhang
Keine.
"""
    assert gate.validate_executive_market_metric_consistency(text) == []
    same_date_conflict = text.replace("Datenstichtag: 2026-12-14", "Datenstichtag: 2026-12-16")
    findings = gate.validate_executive_market_metric_consistency(same_date_conflict)
    assert any("M-11-SEKTOR-RS" in item for item in findings), findings


def test_dated_dxy_vix_duplicates_must_agree_but_distinct_dates_may_differ():
    text = (
        "DXY: 105.92 (Quelle: Yahoo Finance, Datenstichtag: 2026-12-14); "
        "DXY: 105.92 (Quelle: Yahoo Finance, Datenstichtag: 2026-12-14); "
        "DXY: 106.62 (Quelle: Yahoo Finance, Datenstichtag: 2026-12-16); "
        "VIX: 24.61 (Quelle: Yahoo Finance, Datenstichtag: 2026-12-14); "
        "VIX: 24.61 (Quelle: Yahoo Finance, Datenstichtag: 2026-12-14); "
        "VIX: 23.77 (Quelle: Yahoo Finance, Datenstichtag: 2026-12-16)"
    )
    assert gate._dated_risk_metric_conflicts(text) == []
    tampered = text.replace("DXY: 105.92", "DXY: 999.99", 1)
    findings = gate._dated_risk_metric_conflicts(tampered)
    assert any("M-11-DXY" in item for item in findings), findings
    tampered_vix = text.replace("VIX: 24.61", "VIX: 999.99", 1)
    findings = gate._dated_risk_metric_conflicts(tampered_vix)
    assert any("M-11-VIX" in item for item in findings), findings


def test_m06_rejects_generic_watchlist_trigger_without_numeric_reference():
    report = report_fixture().replace(
        "WATCHLIST: Keine Watchlist-Einträge. Begründung: Keine belastbaren Kurs-/Strukturtrigger aus den verfügbaren Daten ableitbar.",
        "WATCHLIST: Name: Example AG (EXA) | Setup-ID: S-1 | Quelle: Setups.csv | Datenstichtag: 2026-10-30 | "
        "Status: achtung | Begründung: Setup wird beobachtet | Trigger: Pullback-Zone",
    )
    findings = gate.validate_report(report)
    assert any("M-06: Einträge in 'Watchlist'" in item for item in findings), findings


def test_m06_accepts_source_bound_dated_numeric_watchlist_trigger():
    report = report_fixture().replace(
        "WATCHLIST: Keine Watchlist-Einträge. Begründung: Keine belastbaren Kurs-/Strukturtrigger aus den verfügbaren Daten ableitbar.",
        "WATCHLIST: Name: Example AG (EXA) | Setup-ID: S-1 | Quelle: Setups.csv | Datenstichtag: 2026-10-30 | "
        "Status: achtung | Richtung: LONG | Begründung: Trigger wird abgewartet | Trigger: Breakout über 101.25 USD",
    )
    findings = gate.validate_report(report)
    assert not any("M-06: Einträge in 'Watchlist'" in item for item in findings), findings


def test_m06_rejects_watchlist_trigger_with_conflicting_direction():
    report = report_fixture().replace(
        "WATCHLIST: Keine Watchlist-Einträge. Begründung: Keine belastbaren Kurs-/Strukturtrigger aus den verfügbaren Daten ableitbar.",
        "WATCHLIST: Name: Example AG (EXA) | Setup-ID: S-1 | Quelle: Setups.csv | Datenstichtag: 2026-10-30 | "
        "Status: achtung | Richtung: SHORT | Begründung: Trigger wird abgewartet | Trigger: Breakout über 101.25 USD",
    )
    findings = gate.validate_report(report)
    assert any("M-06: Einträge in 'Watchlist'" in item for item in findings), findings


def test_objective_trigger_requires_numeric_condition_source_and_date():
    assert gate._is_objectively_verifiable_trigger("Breakout über 123.45 USD", "2026-12-16", "Setups.csv")
    assert not gate._is_objectively_verifiable_trigger("Breakout", "2026-12-16", "Setups.csv")
    assert not gate._is_objectively_verifiable_trigger("Breakout über 123.45", None, "Setups.csv")
    assert not gate._is_objectively_verifiable_trigger("Breakout über 123.45", "2026-12-16", "")
    assert gate._objective_trigger_direction_matches("Breakout über 123.45", "LONG")
    assert gate._objective_trigger_direction_matches("Breakdown unter 123.45", "SHORT")
    assert not gate._objective_trigger_direction_matches("Breakout über 123.45", "SHORT")
    assert not gate._objective_trigger_direction_matches("Breakout über 200-Tage-Hoch", "LONG")


def test_first_page_setup_count_must_match_confirmed_summary():
    report = report_fixture().replace("Setup-Status: 0 bestätigte Setups", "Setup-Status: 7 bestätigte Setups")
    findings = gate.validate_report(report)
    assert any("Setup-Status auf der ersten Reportseite widerspricht Abschnitt 5" in item for item in findings), findings


def test_market_metric_consistency_gate_rejects_breadth_and_sector_rs_conflicts():
    text = """1. Trading-Radar
Indizes/Marktbreite: Quantitative Marktbreite (SMA50): 7/11 Sektor-ETFs.
Wichtigste Gegenbelege: Energie-ETF (XLE) 3M-Relative-Stärke bei -1.03 %.
Basisszenario: Narrative. Eintrittsbedingung: Marktbreite mindestens 9/11.
Status: NICHT ERFÜLLT. Indikatoren: Marktbreite 7/11; Energie-ETF (XLE) 3M -1.03 %.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->
- Marktbreite Sektor-ETFs: SMA50: 9/11 von 11 ETFs
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->
2. Thesen-Update
Gegenbelege: Energie-ETF (XLE) 3M-Relative-Stärke bei -1.03 %.

3. Ereignisradar
Keine.

4. Assetklassenvergleich
Relative-Stärke-Matrix:
- Energie-ETF (XLE) 1M -5.77%; 3M -2.19%
- Gesundheit-ETF (XLV) 1M -0.82%; 3M +5.75%

5. Technische Kandidaten
Keine.

6. Portfolio & Risiko
Keine.

7. MSCI-Vergleich
Keine.

8. Daten-/Prüfanhang
Keine.
"""
    findings = gate.validate_executive_market_metric_consistency(text)
    assert any("M-11-MARKTBREITE" in item for item in findings)
    assert any("M-11-SEKTOR-RS" in item for item in findings)
    assert any("Thesenabschnitt/Kompaktregister" in item for item in findings)


def test_market_metric_consistency_gate_accepts_reconciled_snapshot_and_matrix():
    text = """1. Trading-Radar
Indizes/Marktbreite: Quantitative Marktbreite (SMA50): 9/11 Sektor-ETFs.
Wichtigste Gegenbelege: Energie-ETF (XLE) 3M-Relative-Stärke bei -2.19 %.
Basisszenario: Narrative. Eintrittsbedingung: Marktbreite mindestens 9/11.
Status: NICHT ERFÜLLT. Indikatoren: Marktbreite 9/11; Energie-ETF (XLE) 3M -2.19 %.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->
- Marktbreite Sektor-ETFs: SMA50: 9/11 von 11 ETFs
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->
2. Thesen-Update
Gegenbelege: Energie-ETF (XLE) 3M-Relative-Stärke bei -2.19 %.

3. Ereignisradar
Keine.

4. Assetklassenvergleich
Relative-Stärke-Matrix:
- Energie-ETF (XLE) 1M -5.77%; 3M -2.19%
- Gesundheit-ETF (XLV) 1M -0.82%; 3M +5.75%

5. Technische Kandidaten
Keine.

6. Portfolio & Risiko
Keine.

7. MSCI-Vergleich
Keine.

8. Daten-/Prüfanhang
Keine.
"""
    assert gate.validate_executive_market_metric_consistency(text) == []


def test_market_metric_consistency_gate_rejects_conflicting_breadth_without_snapshot():
    text = """1. Trading-Radar
Indizes/Marktbreite: Quantitative Marktbreite: 7/11 Sektor-ETFs.
Zusatz: Quantitative Marktbreite (SMA50): 9/11 Sektor-ETFs.
2. Thesen-Update
These.

3. Ereignisradar
Keine.

4. Assetklassenvergleich
Relative-Stärke-Matrix:
- Energie-ETF (XLE) 1M -5.77%; 3M -2.19%
- Gesundheit-ETF (XLV) 1M -0.82%; 3M +5.75%

5. Technische Kandidaten
Keine.

6. Portfolio & Risiko
Keine.

7. MSCI-Vergleich
Keine.

8. Daten-/Prüfanhang
Keine.
"""
    findings = gate.validate_executive_market_metric_consistency(text)
    assert any("M-11-MARKTBREITE" in item for item in findings)


def test_thesis_version_gate_rejects_primary_compact_and_json_mismatch():
    payload = {
        "theses": [{
            "thesis_id": "makro_zins_infrastruktur_2026",
            "version": 12,
        }]
    }
    text = (
        "1. Trading-Radar\nMarktregime: neutral.\n"
        "2. Thesen-Update\n"
        "```TRADING_RADAR_THESEN_JSON\n"
        + json.dumps(payload)
        + "\n```\n"
        "- Thesis ID: makro_zins_infrastruktur_2026 (Version 11) | Status: BESTÄTIGT\n"
        "Thesenregister – kompakte Übersicht:\n"
        "- Thesen-ID: makro_zins_infrastruktur_2026 | Version 12 | Status BESTÄTIGT\n"
        "3. Ereignisradar\nKeine relevanten Ereignisse.\n"
    )
    findings = gate.validate_thesis_version_consistency(text)
    assert len(findings) == 1
    assert "M-12-THESIS-VERSION" in findings[0]
    assert "Haupttext=11" in findings[0]
    assert "Kompaktregister=12" in findings[0]


def test_thesis_version_gate_accepts_synchronized_primary_compact_and_json():
    payload = {
        "theses": [{
            "thesis_id": "makro_zins_infrastruktur_2026",
            "version": 12,
        }]
    }
    text = (
        "1. Trading-Radar\nMarktregime: neutral.\n"
        "2. Thesen-Update\n"
        "```TRADING_RADAR_THESEN_JSON\n"
        + json.dumps(payload)
        + "\n```\n"
        "- Thesis ID: makro_zins_infrastruktur_2026 (Version 12) | Status: BESTÄTIGT\n"
        "Thesenregister – kompakte Übersicht:\n"
        "- Thesen-ID: makro_zins_infrastruktur_2026 | Version 12 | Status BESTÄTIGT\n"
        "3. Ereignisradar\nKeine relevanten Ereignisse.\n"
    )
    assert gate.validate_thesis_version_consistency(text) == []



def test_m11_ignores_removed_predecessor_delta_but_still_checks_current_summary():
    text = """1. Trading-Radar
Wichtigste Veränderungen seit dem letzten Bericht:
Vorberichtvergleich: VERIFIZIERT
1. [GEÄNDERT] Beispiel.
ENTFALLEN AUS DER DELTA-LISTE:
- Quantitative Marktbreite (SMA50) 7/11
Stärkste Belege: Nucor Corporation (NUE).
Indizes/Marktbreite: Quantitative Marktbreite (SMA50): 9/11 Sektor-ETFs.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->
SMA50: 9/11 von 11 ETFs
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->
2. Thesen-Update
These.
3. Ereignisradar
Keine relevanten Ereignisse.
4. Assetklassenvergleich
Relative-Stärke-Matrix:
- Energie-ETF (XLE) 1M -5.77%; 3M -2.19%
- Gesundheit-ETF (XLV) 1M -0.82%; 3M +5.75%
5. Technische Kandidaten
Keine.
"""
    assert gate.validate_executive_market_metric_consistency(text) == []


def test_m11_does_not_ignore_stale_current_scenario_indicators():
    text = """1. Trading-Radar
Indizes/Marktbreite: Quantitative Marktbreite (SMA50): 9/11 Sektor-ETFs.
Basisszenario: Narrative. Eintrittsbedingung: Marktbreite mindestens 7/11.
Status: NICHT ERFÜLLT. Indikatoren: Marktbreite 7/11.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->
SMA50: 9/11 von 11 ETFs
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->
2. Thesen-Update
These.
3. Ereignisradar
Keine relevanten Ereignisse.
4. Assetklassenvergleich
Relative-Stärke-Matrix:
- Energie-ETF (XLE) 1M -5.77%; 3M -2.19%
- Gesundheit-ETF (XLV) 1M -0.82%; 3M +5.75%
5. Technische Kandidaten
Keine.
"""
    findings = gate.validate_executive_market_metric_consistency(text)
    assert any("Szenario-Indikatoren" in item for item in findings), findings


def test_m04_accepts_production_matrix_headings_with_descriptive_parentheticals():
    text = report_fixture()
    replacements = (
        ("Indizes:", "Indizes (absolute Adj-Close-Performance):"),
        ("Regionen:", "Regionen (absolute Adj-Close-Performance):"),
        ("Sektoren:", "Sektoren (SPY-relative Verhältnis-RS):"),
        ("Anlageklassen:", "Anlageklassen (absolute Adj-Close-Performance):"),
    )
    for old, new in replacements:
        text = text.replace(old, new, 1)

    errors = gate.validate_report(text)

    assert not any(item.startswith("M-04:") for item in errors), errors


def test_extreme_spy_rs_and_breadth_divergence_do_not_change_operational_gate_result():
    baseline = report_fixture()
    divergent = baseline.replace("Marktbreite 8/11", "Marktbreite 0/11", 1).replace(
        "Relative-Stärke-Matrix / Kapitalrotationsvergleich\n",
        "Relative-Stärke-Matrix / Kapitalrotationsvergleich\n"
        "Sektoren: XLE (XLE) 1M-RS +80,0%; 3M-RS +150,0% | "
        "XLV (XLV) 1M-RS -80,0%; 3M-RS -150,0%.\n",
        1,
    )
    assert gate.validate_report(divergent) == gate.validate_report(baseline)


def test_m05_rejects_tampered_inactive_thesis_count_when_present():
    text = report_fixture().replace(
        "NACHHER_AKTIVE_THESEN: 1\n",
        "NACHHER_AKTIVE_THESEN: 1\nNACHHER_INAKTIVE_THESEN: 1\n",
        1,
    )
    errors = gate.validate_report(text)
    assert any("NACHHER_INAKTIVE_THESEN widerspricht" in error for error in errors), errors


def test_m04_accepts_canonical_sector_rotation_spitzenreiter_nachzuegler_labels():
    text = report_fixture().replace(
        "Gewinner: NICHT VERFÜGBAR",
        "Sektor-RS-Spitzenreiter: NICHT VERFÜGBAR",
        1,
    ).replace(
        "Verlierer: NICHT VERFÜGBAR",
        "Sektor-RS-Nachzügler: NICHT VERFÜGBAR",
        1,
    )

    errors = gate.validate_report(text)

    assert not any(item.startswith("M-04:") for item in errors), errors


def test_m04_counts_multiple_index_observations_on_one_executive_line():
    text = report_fixture()
    text = text.replace(
        "Index S&P 500: 1M +1,0%; 3M +2,0%.\nIndex Nasdaq: 1M +0,5%; 3M +1,5%.\n",
        "Indizes: S&P 500 Index (^GSPC) 1M +1,0%, 3M +2,0%; "
        "Nasdaq Composite Index (^IXIC) 1M +0,5%, 3M +1,5%.\n",
        1,
    )
    errors = gate.validate_report(text)
    assert not any("mindestens zwei Indexreihen" in item for item in errors), errors


def test_m04_accepts_market_first_sector_gap_wording():
    text = report_fixture().replace(
        "Sektoren: 1M/3M NICHT VERFÜGBAR (Datenlücke: keine vergleichbaren Reihen).",
        "Sektoren: XLB 1M-RS NICHT VERFÜGBAR; 3M-RS NICHT VERFÜGBAR "
        "(kein aktueller gemeinsamer Adj-Close-Stichtag).",
        1,
    )
    errors = gate.validate_report(text)
    assert not any(item.startswith("M-04: Sektoren benötigen") for item in errors), errors


def test_m02_accepts_full_cboe_vix_label_in_canonical_risk_field():
    text = report_fixture().replace(
        "Dollar/Liquidität/Volatilität: VIX: 18,00; DXY: 100,00; Liquiditätslage stabil.",
        "Dollar/Liquidität/Volatilität: Cboe Volatility Index (^VIX): 18,00; "
        "DXY: 100,00; Liquiditätslage stabil.",
        1,
    )
    errors = gate.validate_report(text)
    assert not any("numerische VIX-Beobachtung" in item for item in errors), errors


def test_m11_uses_explicit_iso_date_in_source_citation_when_datenstichtag_label_is_omitted():
    text = """1. Trading-Radar
Wichtigste Gegenbelege: Energie-ETF (XLE) 3M-Relative-Stärke bei -2.50 % (Quelle: Yahoo Finance, 2026-12-14).
2. Thesen-Update
Gegenbelege: Energie-ETF (XLE) 3M-Relative-Stärke bei -2.50 % (Quelle: Yahoo Finance, 2026-12-14).
3. Ereignisradar
Keine.
4. Assetklassenvergleich
Relative-Stärke-Matrix:
Gemeinsamer Datenstichtag: 2026-12-17
- Energie-ETF (XLE) 1M-RS -5.66%; 3M-RS -2.76%
- Gesundheit-ETF (XLV) 1M-RS -2.24%; 3M-RS +12.26%
5. Technische Kandidaten
Keine.
6. Portfolio & Risiko
Keine.
7. MSCI-Vergleich
Keine.
8. Daten-/Prüfanhang
Keine.
"""
    assert gate.validate_executive_market_metric_consistency(text) == []


def _five_part_snapshot_report(portfolio_line: str, breadth_line: str) -> str:
    return f"""1. Gesamtmarkt und Marktregime
Indizes/Marktbreite: {breadth_line}
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->
- Dollar-Proxy DXY (DX-Y.NYB): 106.29 | Datenstichtag: 2026-12-16
- Marktbreite Sektor-ETFs: SMA50: 3/11 von 11 ETFs | gemeinsamer abgeschlossener Datenstichtag 2026-12-16
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->
2. Relative Stärke und Kapitalrotation
Gemeinsamer Datenstichtag: 2026-12-16
3. Thesen, Szenarien und Vorschau
Keine.
4. Technische Kandidaten und Trading
Keine.
5. Portfolio-Auswirkung
{portfolio_line}
"""


def test_five_part_gate_rejects_stale_undated_portfolio_dxy_and_wrong_breadth_percentage():
    report = _five_part_snapshot_report(
        "Erhöhte Realzinsen (10Y TIPS bei 2.81 %, Quelle: FRED DFII10, Datenstand: 2026-12-16) "
        "und ein starker US-Dollar (DXY bei 106.62) belasten die Positionen.",
        "Marktbreite 3/11 gültige ETFs (18.2%).",
    )
    findings = gate._validate_five_part_additional_snapshot_metrics(report)
    assert any("Dollar-Proxy in portfolio_auswirkung" in item and "106.62" in item for item in findings), findings
    assert any("Marktbreitenquote" in item and "27.3" in item for item in findings), findings


def test_five_part_gate_accepts_snapshot_consistent_portfolio_dxy_and_breadth_percentage():
    report = _five_part_snapshot_report(
        "Starker US-Dollar (DXY bei 106.29) belastet die Positionen.",
        "Marktbreite 3/11 gültige ETFs (27.3%).",
    )
    findings = gate._validate_five_part_additional_snapshot_metrics(report)
    assert findings == [], findings


def test_five_part_gate_does_not_bind_an_unrelated_percentage_to_market_breadth():
    report = _five_part_snapshot_report(
        "DXY bei 106.29.",
        "Marktbreite 3/11 gültige ETFs; Relative Stärke (18.2%).",
    )
    findings = gate._validate_five_part_additional_snapshot_metrics(report)
    assert findings == [], findings


def test_five_part_gate_uses_half_up_rounding_for_market_breadth_percentage():
    report = _five_part_snapshot_report(
        "DXY bei 106.29.",
        "Marktbreite 1/16 gültige ETFs (6.3%).",
    ).replace(
        "SMA50: 3/11 von 11 ETFs",
        "SMA50: 1/16 von 16 ETFs",
        1,
    )
    findings = gate._validate_five_part_additional_snapshot_metrics(report)
    assert findings == [], findings


def test_five_part_gate_rejects_zero_denominator_market_breadth_without_crashing():
    report = _five_part_snapshot_report(
        "DXY bei 106.29.",
        "Marktbreite 3/0 gültige ETFs (27.3%).",
    )
    findings = gate._validate_five_part_additional_snapshot_metrics(report)
    assert any("SMA50-Marktbreite" in item for item in findings), findings
    assert any("nicht berechenbar (Nenner ist 0)" in item for item in findings), findings


def test_five_part_gate_rejects_dated_but_not_historically_labelled_stale_portfolio_dxy():
    report = _five_part_snapshot_report(
        "Starker US-Dollar (DXY bei 106.62, Quelle: Yahoo Finance, Datenstichtag: 2026-12-10) belastet die Positionen.",
        "Marktbreite 3/11 gültige ETFs (27.3%).",
    )
    findings = gate._validate_five_part_additional_snapshot_metrics(report)
    assert any("DXY-Datenstichtag" in item and "2026-12-10" in item for item in findings), findings


def test_five_part_gate_preserves_explicitly_dated_historical_portfolio_dxy():
    report = _five_part_snapshot_report(
        "Historischer Vergleich: DXY bei 106.62 (Quelle: Yahoo Finance, Datenstichtag: 2026-12-10).",
        "Marktbreite 3/11 gültige ETFs (27.3%).",
    )
    findings = gate._validate_five_part_additional_snapshot_metrics(report)
    assert findings == [], findings


def test_m08_treats_spaced_betroffene_these_field_as_event_continuation():
    report = report_fixture().replace(
        "Uhrzeit: 14:30 | Zeitzone: ET | Kennzahl: CPI | Berichtszeitraum: Q3 2026 | letzter Wert: 2.8 | Konsens: 2.9.",
        "- Ereignis: FOMC-Zinsentscheid\n"
        "Event-ID: FOMC_DECISION\n"
        "- Uhrzeit: NICHT VERFÜGBAR (im vorläufigen Jahreskalender nicht ausgewiesen)\n"
        "- Zeitzone: America/New_York\n"
        "- Kennzahl: FOMC-Zinsentscheid / Zielkorridor Fed Funds Rate\n"
        "- Zeitraum: NICHT VERFÜGBAR (Sitzungstermin; kein statistischer Berichtszeitraum)\n"
        "- Letzter Wert: NICHT VERFÜGBAR\n"
        "- Konsens: NICHT VERFÜGBAR\n"
        "- Quelle: Federal Reserve preliminary annual meeting calendar\n"
        "- Datum: 2027-01-27\n"
        "- Betroffene These / Assetklasse / offene Positionen: makro_zins_infrastruktur_2026 | Zinsen/Dollar\n"
        "- Szenarien: Unter Konsens: defensiv; Über Konsens: restriktiv.\n"
        "Datum: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)\n"
        "- Datum: NICHT VERFÜGBAR (keine verifizierte Ereignisquelle)\n"
        "- Quellenprüfung: NICHT VERIFIZIERT (Datum nicht belegt; Quelle fehlt).",
        1,
    )
    errors = gate.validate_report(report)
    assert not any(error.startswith("M-08:") for error in errors), errors


def _five_part_sector_rs_report(*, matrix_xle="-2.50", thesis_line="", technical_line="", portfolio_line=""):
    rows = [
        "- Rohstoff-ETF (XLB) 1M-RS +0.10%; 3M-RS +0.20%",
        "- Kommunikations-ETF (XLC) 1M-RS +0.10%; 3M-RS +0.20%",
        f"- Energie-ETF (XLE) 1M-RS +1.00%; 3M-RS {matrix_xle}%",
        "- Finanz-ETF (XLF) 1M-RS +0.10%; 3M-RS +0.20%",
        "- Industrie-ETF (XLI) 1M-RS +0.10%; 3M-RS +0.20%",
        "- Technologie-ETF (XLK) 1M-RS +0.10%; 3M-RS +0.20%",
        "- Basiskonsum-ETF (XLP) 1M-RS +0.10%; 3M-RS +0.20%",
        "- Immobilien-ETF (XLRE) 1M-RS +0.10%; 3M-RS +0.20%",
        "- Versorger-ETF (XLU) 1M-RS +0.10%; 3M-RS +0.20%",
        "- Gesundheit-ETF (XLV) 1M-RS +0.10%; 3M-RS +0.20%",
        "- Zyklischer-Konsum-ETF (XLY) 1M-RS +0.10%; 3M-RS +0.20%",
    ]
    return (
        "1. Gesamtmarkt und Marktregime\nMarktregime: neutral.\n"
        "2. Relative Stärke und Kapitalrotation\n"
        "Relative-Stärke-Matrix (Adj Close)\nGemeinsamer Datenstichtag: 2026-12-18\n"
        "Sektoren (SPY-relative Verhältnis-RS):\n" + "\n".join(rows) + "\n"
        "3. Thesen, Szenarien und Vorschau\n" + thesis_line + "\n"
        "4. Technische Kandidaten und Trading\n" + technical_line + "\n"
        "5. Portfolio-Auswirkung\n" + portfolio_line + "\n"
    )


def test_five_part_gate_rejects_xle_3m_conflict_in_thesis_against_matrix():
    report = _five_part_sector_rs_report(
        matrix_xle="-2.50",
        thesis_line="Gegenbeleg: Energie-ETF (XLE) (-2.50% 3M-RS); Datenstichtag: 2026-12-18.",
    ).replace("(-2.50% 3M-RS)", "(+1.90% 3M-RS)", 1)
    findings = gate._validate_five_part_sector_rs_consistency(report)
    assert any("XLE" in item and "Thesenabschnitt" in item for item in findings), findings
    integrated_findings = gate.validate_five_part_report(report)
    assert any("XLE" in item and "Thesenabschnitt" in item for item in integrated_findings), integrated_findings


def test_five_part_gate_checks_sector_rs_in_technical_and_portfolio_sections():
    report = _five_part_sector_rs_report(
        matrix_xle="-2.50",
        technical_line="Energie-ETF (XLE) 3M-RS +1.90%; Datenstichtag: 2026-12-18.",
        portfolio_line="XLE (Energie-ETF) 3M-RS +1.90%; Datenstichtag: 2026-12-18.",
    )
    findings = gate._validate_five_part_sector_rs_consistency(report)
    assert any("Technische-Kandidaten-Abschnitt" in item for item in findings), findings
    assert any("Portfolio-Abschnitt" in item for item in findings), findings


def test_five_part_gate_checks_all_eleven_sector_etfs_and_does_not_confuse_1m_with_3m():
    report = _five_part_sector_rs_report(matrix_xle="-2.50")
    # XLE's 1M value intentionally differs; this is not a 3M conflict.
    assert gate._validate_five_part_sector_rs_consistency(report) == []
    tampered = report.replace("XLRE) 1M-RS +0.10%; 3M-RS +0.20%", "XLRE) 1M-RS +0.10%; 3M-RS +9.20%")
    # Add a current same-date XLRE counter-observation in another public section.
    tampered = tampered.replace("3. Thesen, Szenarien und Vorschau", "3. Thesen, Szenarien und Vorschau\nImmobilien-ETF (XLRE) 3M-RS +8.20%; Datenstichtag: 2026-12-18")
    findings = gate._validate_five_part_sector_rs_consistency(tampered)
    assert any("XLRE" in item for item in findings), findings


def test_legacy_fallback_sector_rs_consistency_covers_all_eleven_etfs():
    report = """1. Trading-Radar
EXECUTIVE ENTSCHEIDUNG
Wichtigste Veränderungen seit dem letzten Bericht:
Vorberichtvergleich: NICHT VERIFIZIERBAR
Stärkste Belege: keine.

2. Thesen-Update
Immobilien-ETF (XLRE) 3M-RS +9.00%; Datenstichtag: 2026-12-18.

3. Ereignisradar
Keine.

4. Assetklassenvergleich
Relative-Stärke-Matrix
Gemeinsamer Datenstichtag: 2026-12-18
Sektoren (SPY-relative Verhältnis-RS):
- Rohstoff-ETF (XLB) 1M-RS +0.10%; 3M-RS +0.20%
- Kommunikations-ETF (XLC) 1M-RS +0.10%; 3M-RS +0.20%
- Energie-ETF (XLE) 1M-RS +0.10%; 3M-RS +0.20%
- Finanz-ETF (XLF) 1M-RS +0.10%; 3M-RS +0.20%
- Industrie-ETF (XLI) 1M-RS +0.10%; 3M-RS +0.20%
- Technologie-ETF (XLK) 1M-RS +0.10%; 3M-RS +0.20%
- Basiskonsum-ETF (XLP) 1M-RS +0.10%; 3M-RS +0.20%
- Immobilien-ETF (XLRE) 1M-RS +0.10%; 3M-RS +0.20%
- Versorger-ETF (XLU) 1M-RS +0.10%; 3M-RS +0.20%
- Gesundheit-ETF (XLV) 1M-RS +0.10%; 3M-RS +0.20%
- Zyklischer-Konsum-ETF (XLY) 1M-RS +0.10%; 3M-RS +0.20%

5. Technische Kandidaten
Keine.

6. Portfolio & Risiko
Keine.

7. MSCI-Vergleich
Keine.

8. Daten-/Prüfanhang
Keine.
"""
    findings = gate.validate_executive_market_metric_consistency(report)
    assert any("XLRE" in item and "Thesenabschnitt" in item for item in findings), findings


def test_five_part_gate_recognizes_reverse_order_sector_rs_claims():
    report = _five_part_sector_rs_report(
        matrix_xle="-2.50",
        thesis_line="Gegenbeleg: 3M-Relative-Stärke im Energie-ETF (XLE) bei +1.90%.",
    )
    findings = gate._validate_five_part_sector_rs_consistency(report)
    assert any("XLE" in item and "Thesenabschnitt" in item for item in findings), findings


def test_five_part_gate_separates_candidate_date_from_sector_rs_date():
    report = _five_part_sector_rs_report(
        matrix_xle="-2.50",
        technical_line=(
            "Kandidat XLE: 3M-RS -2.50%; Kandidaten-Datenstichtag: 2026-12-17."
        ),
    )
    assert gate._validate_five_part_sector_rs_consistency(report) == []

    wrong_rs_date = report.replace(
        "Kandidaten-Datenstichtag: 2026-12-17.",
        "Kandidaten-Datenstichtag: 2026-12-17; Sektor-RS-Datenstichtag: 2026-12-17.",
    )
    findings = gate._validate_five_part_sector_rs_consistency(wrong_rs_date)
    assert any("Sektor-RS-Datenstichtag 2026-12-17" in item for item in findings), findings


def test_five_part_gate_checks_all_eleven_tickers_across_all_five_sections():
    tickers = ("XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY")
    claims = "\n".join(
        f"Sektor-ETF ({ticker}) 3M-RS +9.99%."
        for ticker in tickers
    )
    report = _five_part_sector_rs_report(
        thesis_line=claims,
        technical_line=claims,
        portfolio_line=claims,
    )
    report = report.replace(
        "Marktregime: neutral.",
        "Marktregime: neutral.\n" + claims,
        1,
    )
    report = report.replace(
        "2. Relative Stärke und Kapitalrotation\n",
        "2. Relative Stärke und Kapitalrotation\n" + claims + "\n",
        1,
    )
    findings = gate._validate_five_part_sector_rs_consistency(report)
    for section_name in (
        "Executive-Abschnitt",
        "Matrix-/Relative-Stärke-Abschnitt",
        "Thesenabschnitt",
        "Technische-Kandidaten-Abschnitt",
        "Portfolio-Abschnitt",
    ):
        for ticker in tickers:
            assert any(ticker in item and section_name in item for item in findings), (
                section_name, ticker, findings
            )



def test_five_part_gate_excludes_historical_delta_but_checks_current_claims():
    report = _five_part_sector_rs_report(matrix_xle="-2.50").replace(
        "Marktregime: neutral.",
        "Marktregime: neutral.\n"
        "Wichtigste Veränderungen seit dem letzten Bericht:\n"
        "- Historischer Vergleich: XLE 3M-RS +1.90%.\n"
        "Stärkste Belege:\n"
        "- Aktuelle Marktbeobachtung: XLE 3M-RS -2.50%.",
        1,
    )
    assert gate._validate_five_part_sector_rs_consistency(report) == []


def test_public_renderer_synchronizes_current_rs_but_preserves_candidate_date_and_historical_delta():
    from trading_radar_five_part import synchronize_public_sector_rs_claims

    report = _five_part_sector_rs_report(
        matrix_xle="-2.50",
        thesis_line="Gegenbeleg: 3M-Relative-Stärke im Energie-ETF (XLE) bei +1.90%.",
        technical_line=(
            "Kandidat XLE: +1.90% 3M-RS; Kandidaten-Datenstichtag: 2026-12-17."
        ),
    ).replace(
        "Marktregime: neutral.",
        "Marktregime: neutral.\n"
        "Wichtigste Veränderungen seit dem letzten Bericht:\n"
        "- Historischer Vergleich: XLE 3M-RS +1.90%.\n"
        "Stärkste Belege:\n"
        "- Aktuelle Beobachtung: XLE 3M-RS +1.90%.",
        1,
    )
    report = report.replace(
        "Relative-Stärke-Matrix (Adj Close)",
        "Rotationsthese: 3M-Relative-Stärke im Energie-ETF (XLE) bei +1.90%.\n"
        "Relative-Stärke-Matrix (Adj Close)",
        1,
    )
    synchronized = synchronize_public_sector_rs_claims(report)
    assert "Rotationsthese: 3M-Relative-Stärke im Energie-ETF (XLE) bei -2.50%" in synchronized
    assert "3M-Relative-Stärke im Energie-ETF (XLE) bei -2.50%" in synchronized
    assert "Kandidat XLE: -2.50% 3M-RS; Kandidaten-Datenstichtag: 2026-12-17." in synchronized
    assert "Sektor-RS-Datenstichtag: 2026-12-18" in synchronized
    assert "- Historischer Vergleich: XLE 3M-RS +1.90%." in synchronized
    assert "- Aktuelle Beobachtung: XLE 3M-RS -2.50%." in synchronized
    assert gate._validate_five_part_sector_rs_consistency(synchronized) == []


def test_public_renderer_binds_all_eleven_etfs_in_each_public_section_to_matrix():
    from trading_radar_five_part import synchronize_public_sector_rs_claims

    tickers = ("XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY")
    claims = []
    for index, ticker in enumerate(tickers):
        label = "Energie-ETF" if ticker == "XLE" else "Sektor-ETF"
        if index % 2:
            claims.append(f"3M-Relative-Stärke im {label} ({ticker}) bei +9.99%.")
        else:
            claims.append(f"{label} ({ticker}) 3M-RS +9.99%.")
    body = "\n".join(claims)
    report = _five_part_sector_rs_report(
        thesis_line=body,
        technical_line=body + "\nKandidaten-Datenstichtag: 2026-12-17.",
        portfolio_line=body,
    )
    report = report.replace(
        "Marktregime: neutral.",
        "Marktregime: neutral.\n" + body,
        1,
    )
    report = report.replace(
        "Relative-Stärke-Matrix (Adj Close)",
        body + "\nRelative-Stärke-Matrix (Adj Close)",
        1,
    )
    synchronized = synchronize_public_sector_rs_claims(report)
    for ticker, expected in {
        "XLB": "+0.20", "XLC": "+0.20", "XLE": "-2.50", "XLF": "+0.20",
        "XLI": "+0.20", "XLK": "+0.20", "XLP": "+0.20", "XLRE": "+0.20",
        "XLU": "+0.20", "XLV": "+0.20", "XLY": "+0.20",
    }.items():
        assert f"({ticker}) 3M-RS {expected}%" in synchronized or (
            f"({ticker}) bei {expected}%" in synchronized
        ), (ticker, expected)
    assert "Kandidaten-Datenstichtag: 2026-12-17." in synchronized
    assert synchronized.count("Sektor-RS-Datenstichtag: 2026-12-18") >= 33
    assert gate._validate_five_part_sector_rs_consistency(synchronized) == []


def test_public_renderer_preserves_entfallen_delta_block_verbatim():
    from trading_radar_five_part import synchronize_public_sector_rs_claims

    report = _five_part_sector_rs_report(
        matrix_xle="-2.50",
    ).replace(
        "Marktregime: neutral.",
        "Marktregime: neutral.\n"
        "ENTFALLEN AUS DER DELTA-LISTE:\n"
        "- Historischer Vergleich: XLE 3M-RS +1.90%.\n"
        "Stärkste Belege:\n"
        "- Aktuelle Beobachtung: XLE 3M-RS +1.90%.",
        1,
    )
    synchronized = synchronize_public_sector_rs_claims(report)
    assert "- Historischer Vergleich: XLE 3M-RS +1.90%." in synchronized
    assert "- Historischer Vergleich: XLE 3M-RS +1.90%; Sektor-RS-Datenstichtag:" not in synchronized
    assert "- Aktuelle Beobachtung: XLE 3M-RS -2.50%." in synchronized
    assert gate._validate_five_part_sector_rs_consistency(synchronized) == []



def test_five_part_gate_recognizes_production_sector_matrix_heading_and_timestamp_cutoff():
    report = _five_part_sector_rs_report(matrix_xle="-2.50").replace(
        "Gemeinsamer Datenstichtag: 2026-12-18",
        "Gemeinsamer Datenstichtag: 2026-12-18T00:00:00+00:00 "
        "(gemeinsamer abgeschlossener Datenstichtag 2026-12-18 (XNYS))",
        1,
    ).replace(
        "Sektoren (SPY-relative Verhältnis-RS):",
        "Sektoren (USA (SPY)-relative Verhältnis-RS):",
        1,
    )
    assert gate._validate_five_part_sector_rs_consistency(report) == []


def test_public_renderer_synchronizes_using_production_matrix_heading_and_timestamp_cutoff():
    from trading_radar_five_part import synchronize_public_sector_rs_claims

    report = _five_part_sector_rs_report(
        matrix_xle="+1.90",
        thesis_line="Gegenbeleg: 3M-Relative-Stärke im Energie-ETF (XLE) bei -2.50%.",
    ).replace(
        "Gemeinsamer Datenstichtag: 2026-12-18",
        "Gemeinsamer Datenstichtag: 2026-12-18T00:00:00+00:00 "
        "(gemeinsamer abgeschlossener Datenstichtag 2026-12-18 (XNYS))",
        1,
    ).replace(
        "Sektoren (SPY-relative Verhältnis-RS):",
        "Sektoren (USA (SPY)-relative Verhältnis-RS):",
        1,
    )
    synchronized = synchronize_public_sector_rs_claims(report)
    assert "3M-Relative-Stärke im Energie-ETF (XLE) bei +1.90%" in synchronized
    assert "Sektor-RS-Datenstichtag: 2026-12-18" in synchronized
    assert gate._validate_five_part_sector_rs_consistency(synchronized) == []



def test_five_part_gate_pairs_each_3m_value_with_nearest_ticker_on_multi_etf_lines():
    from trading_radar_five_part import synchronize_public_sector_rs_claims

    report = _five_part_sector_rs_report(matrix_xle="-2.50")
    report = report.replace(
        "- Basiskonsum-ETF (XLP) 1M-RS +0.10%; 3M-RS +0.20%",
        "- Basiskonsum-ETF (XLP) 1M-RS +0.10%; 3M-RS +15.34%",
    ).replace(
        "- Versorger-ETF (XLU) 1M-RS +0.10%; 3M-RS +0.20%",
        "- Versorger-ETF (XLU) 1M-RS +0.10%; 3M-RS +12.02%",
    ).replace(
        "- Gesundheit-ETF (XLV) 1M-RS +0.10%; 3M-RS +0.20%",
        "- Gesundheit-ETF (XLV) 1M-RS +0.10%; 3M-RS +11.66%",
    )
    report = report.replace(
        "Marktregime: neutral.",
        "Marktregime: neutral.\\n"
        "Sektor-RS-Spitzenreiter: XLP (+15.34% 3M-RS), "
        "XLU (+12.02% 3M-RS), XLV (+11.66% 3M-RS).",
        1,
    )
    assert gate._validate_five_part_sector_rs_consistency(report) == []

    tampered = report.replace("XLU (+12.02% 3M-RS)", "XLU (+9.99% 3M-RS)", 1)
    findings = gate._validate_five_part_sector_rs_consistency(tampered)
    assert any("XLU" in item and "Executive-Abschnitt" in item for item in findings), findings



def test_public_renderer_synchronizes_multiple_etfs_on_one_line_individually():
    from trading_radar_five_part import synchronize_public_sector_rs_claims

    report = _five_part_sector_rs_report(matrix_xle="-2.50").replace(
        "- Basiskonsum-ETF (XLP) 1M-RS +0.10%; 3M-RS +0.20%",
        "- Basiskonsum-ETF (XLP) 1M-RS +0.10%; 3M-RS +15.34%",
    ).replace(
        "- Versorger-ETF (XLU) 1M-RS +0.10%; 3M-RS +0.20%",
        "- Versorger-ETF (XLU) 1M-RS +0.10%; 3M-RS +12.02%",
    )
    report = report.replace(
        "Marktregime: neutral.",
        "Marktregime: neutral.\n"
        "Sektor-RS-Spitzenreiter: XLP (+9.99% 3M-RS), "
        "XLU (+8.88% 3M-RS). Datenstichtag: 2026-12-16",
        1,
    )
    synchronized = synchronize_public_sector_rs_claims(report)
    assert "XLP (+15.34% 3M-RS), XLU (+12.02% 3M-RS)" in synchronized
    assert "Sektor-RS-Datenstichtag: 2026-12-18" in synchronized
    assert gate._validate_five_part_sector_rs_consistency(synchronized) == []


def _sp500_conflict_gap_report(
    extra_current_claim="",
    matrix_line=(
        "- S&P 500 (^GSPC) 1M NICHT VERFÜGBAR "
        "(Grund=YF_SOURCE_CLOSE_CONFLICT); 3M NICHT VERFÜGBAR "
        "(Grund=YF_SOURCE_CLOSE_CONFLICT)"
    ),
):
    return f"""1. Gesamtmarkt und Marktregime
{extra_current_claim}
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->
- Index S&P 500 (^GSPC): NICHT VERFÜGBAR; 1M NICHT VERFÜGBAR (Grund=YF_SOURCE_CLOSE_CONFLICT); 3M NICHT VERFÜGBAR (Grund=YF_SOURCE_CLOSE_CONFLICT); Datenstichtag: 2026-12-23; Quelle: Yahoo Finance (^GSPC); Status: SOURCE_CONFLICT; Grund: SOURCE_CONFLICT.
- Dollar-Proxy DXY (DX-Y.NYB): 106.25 | Quelle: Yahoo Finance (DX-Y.NYB); Datenstichtag: 2026-12-23.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->
2. Relative Stärke und Kapitalrotation
{matrix_line}
Keine aktuellen S&P-500-Kursclaims.
3. Thesen, Szenarien und Vorschau
Keine.
4. Technische Kandidaten und Trading
Keine.
5. Portfolio-Auswirkung
Keine.
"""


def test_live_market_gate_accepts_only_explicit_fail_closed_sp500_conflict_gap():
    report = _sp500_conflict_gap_report()
    assert gate._validate_five_part_live_market_delta_consistency(report) == []



def test_live_market_gate_rejects_missing_sp500_row_in_rs_matrix_when_snapshot_conflicts():
    report = _sp500_conflict_gap_report(matrix_line="")
    findings = gate._validate_five_part_live_market_delta_consistency(report)
    assert any(
        "kanonische RS-Matrix genau eine S&P-500-Zeile" in item
        and "gefunden: 0" in item
        for item in findings
    ), findings


def test_live_market_gate_rejects_sp500_conflict_relabelled_as_missing_session_in_rs_matrix():
    report = _sp500_conflict_gap_report(
        matrix_line=(
            "- S&P 500 (^GSPC) 1M NICHT VERFÜGBAR "
            "(Grund=NO_EXACT_SESSION_OR_NO_DATA); 3M NICHT VERFÜGBAR "
            "(Grund=NO_EXACT_SESSION_OR_NO_DATA)"
        )
    )
    findings = gate._validate_five_part_live_market_delta_consistency(report)
    assert any(
        "Snapshot und in der RS-Matrix" in item
        and "YF_SOURCE_CLOSE_CONFLICT" in item
        for item in findings
    ), findings


def test_live_market_gate_accepts_same_sp500_conflict_reason_in_rs_matrix():
    report = _sp500_conflict_gap_report(
        matrix_line=(
            "- S&P 500 (^GSPC) 1M NICHT VERFÜGBAR "
            "(Grund=YF_SOURCE_CLOSE_CONFLICT); 3M NICHT VERFÜGBAR "
            "(Grund=YF_SOURCE_CLOSE_CONFLICT)"
        )
    )
    assert gate._validate_five_part_live_market_delta_consistency(report) == []

def test_live_market_gate_rejects_numeric_sp500_fallback_when_conflict_gap_is_active():
    report = _sp500_conflict_gap_report(
        "Executive: S&P 500 notiert bei 6974.08 Punkten trotz Datenlücke."
    )
    findings = gate._validate_five_part_live_market_delta_consistency(report)
    assert any("numerischer Ersatzwert ist unzulässig" in item for item in findings), findings


def test_live_market_gate_rejects_incomplete_sp500_conflict_gap_contract():
    report = _sp500_conflict_gap_report().replace(
        "YF_SOURCE_CLOSE_CONFLICT", "SOURCE_CONFLICT"
    )
    findings = gate._validate_five_part_live_market_delta_consistency(report)
    assert any("S&P-500-Schlussstand muss genau einmal" in item for item in findings), findings


def test_live_market_gate_rejects_numeric_sp500_delta_after_conflict_gap():
    report = _sp500_conflict_gap_report().replace(
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->",
        "Wichtigste Veränderungen seit dem letzten Bericht:\n"
        "[GEÄNDERT] S&P 500 Index (^GSPC) Schlusskurs Vorher: 6974.08 Punkte → Nachher: 7010.00 Punkte.\n"
        "Stärkste Belege:\n"
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->",
    )
    findings = gate._validate_five_part_live_market_delta_consistency(report)
    assert any("numerischer aktueller Delta-/Nachher-Wert ist unzulässig" in item for item in findings), findings


def test_live_market_gate_rejects_sp500_performance_fallback_when_conflict_gap_is_active():
    report = _sp500_conflict_gap_report(
        "Executive: S&P 500 1M-Performance +1.25%; 3M-Performance +3.50%."
    )
    findings = gate._validate_five_part_live_market_delta_consistency(report)
    assert any("numerischer Ersatzwert ist unzulässig" in item for item in findings), findings


def test_live_market_gate_rejects_sp500_numeric_fallback_in_portfolio_section():
    report = _sp500_conflict_gap_report().replace(
        "5. Portfolio-Auswirkung\nKeine.",
        "5. Portfolio-Auswirkung\nPortfolio-Risiko: S&P 500 notiert bei 6974.08 Punkten.",
    )
    findings = gate._validate_five_part_live_market_delta_consistency(report)
    assert any("numerischer Ersatzwert in portfolio_auswirkung ist unzulässig" in item for item in findings), findings


def test_m07_marked_live_snapshot_tnx_is_evidence_duplicate_not_second_public_observation():
    report = report_fixture()
    snapshot = (
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->\n"
        "- US-10J-Rendite (^TNX): 5.00% | Quelle: Yahoo Finance (^TNX); "
        "Abrufzeit: 2026-10-30T21:20:00Z; Datenstichtag: 2026-10-30; "
        "Einheit: %; Verzögerung: Tages-Schlusskurs.\n"
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->\n"
    )
    report = report.replace("MAKROPHASE\n", snapshot + "MAKROPHASE\n", 1)
    errors = gate.validate_report(report)
    assert not any("genau eine formale US-10Y-Beobachtung zulässig" in error for error in errors), errors
    assert not any("einzige formale US-10Y-Beobachtung muss" in error for error in errors), errors
    assert not any("Der einzige formale US-10Y-Wert muss in der kanonischen" in error for error in errors), errors


def test_m07_still_rejects_second_us10y_observation_outside_marked_snapshot():
    report = report_fixture()
    snapshot = (
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->\n"
        "- US-10J-Rendite (^TNX): 5.00% | Quelle: Yahoo Finance (^TNX); "
        "Abrufzeit: 2026-10-30T21:20:00Z; Datenstichtag: 2026-10-30; "
        "Einheit: %; Verzögerung: Tages-Schlusskurs.\n"
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->\n"
    )
    report = report.replace("MAKROPHASE\n", snapshot + "MAKROPHASE\n", 1)
    report += "\nWeitere US-10J-Rendite: 5.10%.\n"
    errors = gate.validate_report(report)
    assert any("genau eine formale US-10Y-Beobachtung zulässig" in error for error in errors), errors


def test_m02_accepts_explicitly_labelled_dollar_proxy_with_hyphen():
    line = "Dollar/Liquidität/Volatilität: VIX: 18.00; Dollar-Proxy UUP (US-Dollar-ETF): 27.50."
    values = re.findall(
        r"(?i)(?<![A-Z0-9])(?:DXY(?:\s*\((?:DX-Y\.NYB|DX=F)\))?|Dollar[- ]?proxy(?:\s+UUP(?:\s*\(US-Dollar-ETF\))?)?)\s*[:=]?\s*([+-]?\d+(?:[,.]\d+)?)",
        line,
    )
    assert values == ["27.50"]


def _five_part_delta_snapshot_report(delta_line):
    return f"""1. Gesamtmarkt und Marktregime
Marktregime: Konstruktiv.
Wichtigste Veränderungen seit dem letzten Bericht:
{delta_line}
Stärkste Belege:
Marktbelege.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->
- Datenstand UTC: 2026-12-25T10:00:00+00:00
- Gemeinsamer abgeschlossener Datenstichtag 2026-12-24.
- Index S&P 500 (^GSPC): letzter Schluss 6974.08; 1M +0.27%; 3M +0.82%; Datenstichtag: 2026-12-24; Quelle: Yahoo Finance (^GSPC).
- Index Nasdaq Composite (^IXIC): letzter Schluss 131.00; 1M +6.23%; 3M +21.35%; Datenstichtag: 2026-12-24; Quelle: Yahoo Finance (^IXIC).
- Index Russell 2000 (^RUT): letzter Schluss 132.00; 1M +6.18%; 3M +21.16%; Datenstichtag: 2026-12-24; Quelle: Yahoo Finance (^RUT).
- Volatilität VIX: 17.00 | Quelle: Yahoo Finance (^VIX); Datenstichtag: 2026-12-24.
- Dollar-Proxy DXY (DX-Y.NYB): 106.25 | Quelle: Yahoo Finance (DX-Y.NYB); Datenstichtag: 2026-12-24.
- US-10J-Rendite (^TNX): 4.20% | Quelle: Yahoo Finance (^TNX); Datenstichtag: 2026-12-24.
- Anleihe-ETF TLT 1M: +1.00%; Datenstichtag: 2026-12-24.
- Marktbreite Sektor-ETFs SMA50: 8/11; XNYS-Stichtag=2026-12-24; Universum=11; Coverage=11/11; Quelle=Alpaca Adjustment.ALL; Status=COMPLETE.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->

2. Relative Stärke und Kapitalrotation
Relative Stärke und Rotation.

3. Thesen, Szenarien und Vorschau
Thesen und Szenarien.

4. Technische Kandidaten und Trading
Technische Kandidaten und Trigger.

5. Portfolio-Auswirkung
Portfolioauswirkung.
"""


def test_five_part_delta_geaendert_still_requires_snapshot_consistent_dxy_value():
    errors = gate._validate_five_part_live_market_delta_consistency(
        _five_part_delta_snapshot_report(
            "1. [GEÄNDERT] DXY aktuell 106.62 (Vorher: 106.10; Nachher: 106.62)."
        )
    )
    assert any("Delta-Liste" in error for error in errors), errors


def test_five_part_uup_fallback_is_not_mistaken_for_dxy_or_1m_3m_price():
    report = _five_part_delta_snapshot_report(
        "1. [NEU] Dollarproxy UUP (US-Dollar-ETF) 154.00."
    )
    report = report.replace(
        "Dollar-Proxy DXY (DX-Y.NYB): 106.25 | Quelle: Yahoo Finance (DX-Y.NYB); Datenstichtag: 2026-12-24.",
        "Dollar-Proxy UUP (US-Dollar-ETF): 154.00 | Quelle: Yahoo Finance (UUP); Datenstichtag: 2026-12-24.",
    )
    report = report.replace(
        "2. Relative Stärke und Kapitalrotation\nRelative Stärke und Rotation.",
        "2. Relative Stärke und Kapitalrotation\n"
        "Dollarproxy (UUP) 154.00 (Quelle: Yahoo Finance (UUP), Datenstichtag: 2026-12-24).\n"
        "US-Dollar (UUP) 1M +5.25%; 3M +17.60%; Datenstichtag: 2026-12-24.\n"
        "DXY bei NICHT VERFÜGBAR.\nRelative Stärke und Rotation.",
    )
    errors = gate._validate_five_part_live_market_delta_consistency(report)
    assert errors == [], errors


def test_sp500_gap_does_not_misclassify_nasdaq_or_russell_returns_on_same_summary_line():
    report = _sp500_conflict_gap_report(
        "Indizes/Marktbreite: S&P 500 (^GSPC): NICHT VERFÜGBAR; "
        "1M NICHT VERFÜGBAR; 3M NICHT VERFÜGBAR; "
        "Index Nasdaq Composite (^IXIC): letzter Schluss 25187.15; 1M +6.12%; 3M -6.95%; "
        "Index Russell 2000 (^RUT): letzter Schluss 2701.40; 1M +0.61%; 3M -4.80%."
    )
    assert gate._validate_five_part_live_market_delta_consistency(report) == []



def test_live_market_gate_keeps_dated_predecessor_sp500_delta_separate_from_conflict_snapshot():
    report = """1. Gesamtmarkt und Marktregime
<!-- TRADING_RADAR_HISTORICAL_DELTA_START -->
Wichtigste Veränderungen seit dem letzten Bericht:
Vorberichtvergleich: VERIFIZIERT
1. [GEÄNDERT] S&P 500 Index (^GSPC) Schlusskurs 6974.08 Punkte (Vorher: 6984.58 (Datenstichtag: 2026-12-14) → Nachher: 6974.08 (Datenstichtag: 2026-12-16); Quelle: Yahoo Finance (^GSPC)).
2. [GEÄNDERT] S&P 500 Index (^GSPC) 1M-Performance -5.97% (Vorher: -8.01% (Datenstichtag: 2026-12-14) → Nachher: -5.97% (Datenstichtag: 2026-12-16); Quelle: Yahoo Finance (^GSPC)).
<!-- TRADING_RADAR_HISTORICAL_DELTA_END -->
Marktregime: Datenlage gemischt.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->
- Index S&P 500 (^GSPC): NICHT VERFÜGBAR; 1M NICHT VERFÜGBAR (Grund=YF_SOURCE_CLOSE_CONFLICT); 3M NICHT VERFÜGBAR (Grund=YF_SOURCE_CLOSE_CONFLICT); Datenstichtag: 2026-12-24; Quelle: Yahoo Finance (^GSPC); Status: SOURCE_CONFLICT; Grund: SOURCE_CONFLICT.
- Dollar-Proxy DXY (DX-Y.NYB): 106.06 | Quelle: Yahoo Finance (DX-Y.NYB); Datenstichtag: 2026-12-24.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->
2. Relative Stärke und Kapitalrotation
- S&P 500 (^GSPC) 1M NICHT VERFÜGBAR (Grund=YF_SOURCE_CLOSE_CONFLICT); 3M NICHT VERFÜGBAR (Grund=YF_SOURCE_CLOSE_CONFLICT)
3. Thesen, Szenarien und Vorschau
Thesen.
4. Technische Kandidaten und Trading
Keine.
5. Portfolio-Auswirkung
Portfolio.
"""
    assert gate._validate_five_part_live_market_delta_consistency(report) == []


def test_live_market_gate_does_not_bind_source_only_us10y_reference_to_following_tips_value():
    report = """1. Gesamtmarkt und Marktregime
Haupthese: Restriktives Zinsumfeld mit Nominalzinsen (10J-Treasury-Rendite (Quelle: Yahoo Finance (US 10Y Treasury Yield (^TNX)), Datenstichtag: 2026-12-16) und stabilen Realzinsen (10Y TIPS, Serie: FRED: DFII10, bei 2.86 %, Quelle: FRED DFII10, Datenstand: 2026-12-22).
Zinsen/Renditen: US-10J-Rendite (US 10Y Treasury Yield (^TNX)): 5.03% (Quelle: Yahoo Finance (US 10Y Treasury Yield (^TNX)), Datenstichtag: 2026-12-24)
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->
- Index S&P 500 (^GSPC): letzter Schluss 7000.00; 1M +1.00%; 3M +2.00%; Datenstichtag: 2026-12-24.
- Dollar-Proxy DXY (DX-Y.NYB): 106.06 | Quelle: Yahoo Finance (DX-Y.NYB); Datenstichtag: 2026-12-24.
- US-10J-Rendite (^TNX): 5.03% | Quelle: Yahoo Finance (^TNX); Datenstichtag: 2026-12-24.
<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->
2. Relative Stärke und Kapitalrotation
Keine.
3. Thesen, Szenarien und Vorschau
Keine.
4. Technische Kandidaten und Trading
Keine.
5. Portfolio-Auswirkung
Keine.
"""
    findings = gate._validate_five_part_live_market_delta_consistency(report)
    assert findings == [], findings


def test_live_market_gate_ignores_numeric_rows_in_entfallen_delta_subsection():
    report = _sp500_conflict_gap_report().replace(
        "1. Gesamtmarkt und Marktregime\n",
        "1. Gesamtmarkt und Marktregime\n"
        "<!-- TRADING_RADAR_HISTORICAL_DELTA_START -->\n"
        "Wichtigste Veränderungen seit dem letzten Bericht:\n"
        "Vorberichtvergleich: VERIFIZIERT\n"
        "ENTFALLEN AUS DER DELTA-LISTE:\n"
        "- S&P 500 Index (^GSPC) Schlusskurs 6974.08 Punkte.\n"
        "- S&P 500 Index (^GSPC) 1M-Performance -5.97%.\n"
        "<!-- TRADING_RADAR_HISTORICAL_DELTA_END -->\n"
        "Indizes/Marktbreite: S&P 500 (^GSPC) NICHT VERFÜGBAR.\n",
        1,
    )
    findings = gate._validate_five_part_live_market_delta_consistency(report)
    assert findings == [], findings


def test_additional_snapshot_gate_accepts_dxy_adjective_variant_when_value_matches():
    report = _five_part_snapshot_report(
        "Starker US-Dollar (DXY stark bei 106.29) belastet die Positionen.",
        "Marktbreite 3/11 gültige ETFs (27.3%).",
    )
    findings = gate._validate_five_part_additional_snapshot_metrics(report)
    assert findings == [], findings


def test_additional_snapshot_gate_does_not_read_dxy_period_returns_as_spot_level():
    report = _five_part_snapshot_report(
        "DXY 1M +5.25%; 3M +17.60%.",
        "Marktbreite 3/11 gültige ETFs (27.3%).",
    )
    findings = gate._validate_five_part_additional_snapshot_metrics(report)
    assert findings == [], findings
