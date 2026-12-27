from datetime import date, timedelta
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import Trading_Radar_Alleinauswertung as radar


def test_predecessor_internal_contract_uses_only_trading_radar_key():
    import inspect
    import gemini_auswertung as legacy

    canonical_key = "Letzter_Trading_Radar(...).txt"
    obsolete_key = "Letzte_Auswertung(...).txt"

    for module in (radar, legacy):
        assert module.DATEIMUSTER.get(canonical_key) == ["Trading_Radar(*).txt"]
        assert obsolete_key not in module.DATEIMUSTER
        assert obsolete_key not in inspect.getsource(module)


def report(delta_lines, *, markdown=False, delta_heading="Wichtigste Veränderungen seit dem letzten Bericht:"):
    prefix = "### " if markdown else ""
    bullets = "\n".join(delta_lines)
    return f"""{prefix}1. Trading-Radar

{prefix}EXECUTIVE ENTSCHEIDUNG
Haupthese: Beispielhafte Markteinschätzung.
Zeithorizont: Mittel- bis langfristig
Konfidenz: mittel
{delta_heading}
{bullets}
Stärkste Belege: ISM Manufacturing PMI.

{prefix}2. Thesen-Update
These: Beispiel.

{prefix}3. Ereignisradar
Keine relevanten Ereignisse.

{prefix}4. Assetklassenvergleich
Beispiel.

{prefix}5. Technische Kandidaten
Keine Kandidaten.

{prefix}6. Portfolio & Risiko
Beispiel.

{prefix}7. MSCI-Vergleich
Beispiel.

{prefix}8. Daten-/Prüfanhang
Beispiel.
"""


def test_no_predecessor_is_explicitly_not_verifiable():
    current = report(["1. ISM Manufacturing PMI bei 55.5."])
    result = radar.vergleiche_trading_radar_vorberichte(None, current)
    assert result["status"] == "NICHT_VERIFIZIERBAR"
    assert not result["neu"] and not result["geaendert"]


def test_identical_report_classifies_all_statements_unchanged():
    current = report([
        "1. ISM Manufacturing PMI bei 55.5.",
        "2. US 10Y Treasury bei 4.85 %.",
    ])
    result = radar.vergleiche_trading_radar_vorberichte(current, current)
    assert result["status"] == "VERIFIZIERT"
    assert len(result["unveraendert"]) == 2
    assert result["neu"] == []
    assert result["geaendert"] == []
    assert result["entfallen"] == []


def test_format_variation_and_alternate_delta_heading_are_supported():
    old = report(["1. ISM Manufacturing PMI bei 55.5."], markdown=False)
    new = report(
        ["1) ISM Manufacturing PMI bei 55.5."],
        markdown=True,
        delta_heading="2–4 wichtigste Veränderungen seit dem letzten Bericht:",
    )
    assert radar._trading_radar_vorbericht_text_gueltig(old)
    assert radar._trading_radar_vorbericht_text_gueltig(new)
    result = radar.vergleiche_trading_radar_vorberichte(old, new)
    assert result["status"] == "VERIFIZIERT"
    assert len(result["unveraendert"]) == 1


def test_changed_ism_value_is_classified_as_changed_and_new_removed_are_separate():
    old = report([
        "1. ISM Manufacturing PMI bei 55.5.",
        "2. VIX bei 23.81.",
    ])
    new = report([
        "1. ISM Manufacturing PMI bei 56.0.",
        "2. Fed Funds Effective Rate bei 3.88 %.",
    ])
    result = radar.vergleiche_trading_radar_vorberichte(old, new)
    assert result["status"] == "VERIFIZIERT"
    assert len(result["geaendert"]) == 1
    assert "55.5" in result["geaendert"][0]["vorher"]
    assert "56.0" in result["geaendert"][0]["nachher"]
    assert result["neu"] == ["Fed Funds Effective Rate bei 3.88 %."]
    assert result["entfallen"] == ["VIX bei 23.81."]


def test_same_primary_ism_value_with_new_subindicator_is_classified_as_changed():
    old = report(["1. Der ISM Manufacturing PMI verbleibt bei 55.5 im expansiven Bereich."])
    new = report(["1. Der ISM Manufacturing PMI verbleibt bei 55.5; New Orders 55.5 und Prices 75.2."])
    result = radar.vergleiche_trading_radar_vorberichte(old, new)
    assert result["unveraendert"] == []
    assert len(result["geaendert"]) == 1
    assert "Prices 75.2" in result["geaendert"][0]["nachher"]


def test_corrupt_report_with_matching_filename_is_rejected(tmp_path):
    path = tmp_path / f"Trading_Radar({(date.today() - timedelta(days=1)).isoformat()}).txt"
    path.write_text("Dies ist kein Trading-Radar-Bericht.", encoding="utf-8")
    assert radar._lese_validen_trading_radar_vorbericht(path) is None


def test_drive_pagination_finds_newest_report_and_ignores_today(tmp_path, monkeypatch):
    today = date.today()
    older = (today - timedelta(days=3)).isoformat()
    newest = (today - timedelta(days=1)).isoformat()
    current = today.isoformat()
    older_text = report(["1. ISM Manufacturing PMI bei 54.0."])
    newest_text = report(["1. ISM Manufacturing PMI bei 55.5."])
    today_text = report(["1. ISM Manufacturing PMI bei 56.0."])

    monkeypatch.chdir(tmp_path)
    # Ein lokaler Tagesbericht darf nie als Vorgänger dienen.
    (tmp_path / f"Trading_Radar({current}).txt").write_text(today_text, encoding="utf-8")

    class Request:
        def __init__(self, result):
            self.result = result

        def execute(self):
            return self.result

    class Files:
        def __init__(self):
            self.calls = []

        def list(self, **kwargs):
            self.calls.append(kwargs)
            if kwargs.get("pageToken") == "page-2":
                return Request({"files": [{"id": "new", "name": f"Trading_Radar({newest}).txt", "modifiedTime": "2026-12-01T05:00:00Z"}]})
            return Request({
                "files": [{"id": "old", "name": f"Trading_Radar({older}).txt", "modifiedTime": "2026-11-29T05:00:00Z"}],
                "nextPageToken": "page-2",
            })

    files = Files()

    class Service:
        def files(self):
            return files

    def download(_service, item, local_name):
        content = {"old": older_text, "new": newest_text}[item["id"]]
        Path(local_name).write_text(content, encoding="utf-8")
        return local_name

    monkeypatch.setattr(radar, "get_drive_service", lambda: Service())
    monkeypatch.setattr(radar, "_download_drive_text_file", download)
    result = radar.lade_letzten_trading_radar_von_drive()
    assert result == f"Trading_Radar({newest}).txt"
    assert len(files.calls) == 2
    assert files.calls[1]["pageToken"] == "page-2"
    assert radar._TRADING_RADAR_VORBERICHT_STATUS == "VERIFIZIERT"


def test_corrupt_newest_drive_report_falls_back_to_older_valid_report(tmp_path, monkeypatch):
    today = date.today()
    newest = (today - timedelta(days=1)).isoformat()
    older = (today - timedelta(days=2)).isoformat()
    valid_text = report(["1. ISM Manufacturing PMI bei 54.5."])

    class Request:
        def execute(self):
            return {"files": [
                {"id": "bad", "name": f"Trading_Radar({newest}).txt", "modifiedTime": "2026-12-01T06:00:00Z"},
                {"id": "good", "name": f"Trading_Radar({older}).txt", "modifiedTime": "2026-11-30T06:00:00Z"},
            ]}

    class Files:
        def list(self, **kwargs):
            return Request()

    class Service:
        def files(self):
            return Files()

    monkeypatch.chdir(tmp_path)

    def download(_service, item, local_name):
        text = "broken" if item["id"] == "bad" else valid_text
        Path(local_name).write_text(text, encoding="utf-8")
        return local_name

    monkeypatch.setattr(radar, "get_drive_service", lambda: Service())
    monkeypatch.setattr(radar, "_download_drive_text_file", download)
    result = radar.lade_letzten_trading_radar_von_drive()
    assert result == f"Trading_Radar({older}).txt"
    assert radar._TRADING_RADAR_VORBERICHT_STATUS == "VERIFIZIERT"


def test_drive_error_does_not_claim_local_report_is_the_latest(tmp_path, monkeypatch):
    today = date.today()
    local = tmp_path / f"Trading_Radar({(today - timedelta(days=1)).isoformat()}).txt"
    local.write_text(report(["1. ISM Manufacturing PMI bei 55.5."]), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(radar, "get_drive_service", lambda: None)
    assert radar.lade_letzten_trading_radar_von_drive() is None
    assert radar._TRADING_RADAR_VORBERICHT_STATUS == "NICHT_VERIFIZIERBAR_DRIVE_NICHT_VERFUEGBAR"


def test_auswertung_file_is_never_used_as_trading_radar_predecessor(tmp_path, monkeypatch):
    today = date.today()
    fake_previous = report(["1. ISM Manufacturing PMI bei 55.5."])
    (tmp_path / f"Auswertung({(today - timedelta(days=1)).isoformat()}).txt").write_text(
        fake_previous, encoding="utf-8"
    )
    monkeypatch.chdir(tmp_path)

    class Request:
        def execute(self):
            return {"files": []}

    class Files:
        def list(self, **kwargs):
            return Request()

    class Service:
        def files(self):
            return Files()

    monkeypatch.setattr(radar, "get_drive_service", lambda: Service())
    assert radar.lade_letzten_trading_radar_von_drive() is None
    assert radar._TRADING_RADAR_VORBERICHT_STATUS == "NICHT_VERIFIZIERBAR_KEIN_GUELTIGER_VORBERICHT"


def test_drive_download_failure_is_not_mistaken_for_an_older_valid_predecessor(tmp_path, monkeypatch):
    today = date.today()
    newest = (today - timedelta(days=1)).isoformat()
    older = (today - timedelta(days=2)).isoformat()
    older_local = tmp_path / f"Trading_Radar({older}).txt"
    older_local.write_text(report(["1. ISM Manufacturing PMI bei 54.5."]), encoding="utf-8")

    class Request:
        def execute(self):
            return {"files": [{
                "id": "newest", "name": f"Trading_Radar({newest}).txt",
                "modifiedTime": "2026-12-01T06:00:00Z",
            }]}

    class Files:
        def list(self, **kwargs):
            return Request()

    class Service:
        def files(self):
            return Files()

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(radar, "get_drive_service", lambda: Service())

    def fail_download(*_args, **_kwargs):
        raise OSError("temporary download failure")

    monkeypatch.setattr(radar, "_download_drive_text_file", fail_download)
    assert radar.lade_letzten_trading_radar_von_drive() is None
    assert radar._TRADING_RADAR_VORBERICHT_STATUS == "NICHT_VERIFIZIERBAR_DRIVE_DOWNLOAD_FEHLER"


def test_newer_local_report_wins_over_older_drive_report(tmp_path, monkeypatch):
    today = date.today()
    local_date = (today - timedelta(days=1)).isoformat()
    drive_date = (today - timedelta(days=2)).isoformat()
    local_path = tmp_path / f"Trading_Radar({local_date}).txt"
    local_path.write_text(report(["1. ISM Manufacturing PMI bei 55.5."]), encoding="utf-8")

    class Request:
        def execute(self):
            return {"files": [{
                "id": "drive-old", "name": f"Trading_Radar({drive_date}).txt",
                "modifiedTime": "2026-11-30T06:00:00Z",
            }]}

    class Files:
        def list(self, **kwargs):
            return Request()

    class Service:
        def files(self):
            return Files()

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(radar, "get_drive_service", lambda: Service())
    monkeypatch.setattr(
        radar, "_download_drive_text_file",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("older Drive file must not be downloaded")),
    )
    assert radar.lade_letzten_trading_radar_von_drive() == local_path.name


def test_invalid_newer_local_report_does_not_hide_older_valid_local_report(tmp_path, monkeypatch):
    today = date.today()
    newest = tmp_path / f"Trading_Radar({(today - timedelta(days=1)).isoformat()}).txt"
    older = tmp_path / f"Trading_Radar({(today - timedelta(days=2)).isoformat()}).txt"
    newest.write_text("corrupt", encoding="utf-8")
    older.write_text(report(["1. ISM Manufacturing PMI bei 54.5."]), encoding="utf-8")

    class Request:
        def execute(self):
            return {"files": []}

    class Files:
        def list(self, **kwargs):
            return Request()

    class Service:
        def files(self):
            return Files()

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(radar, "get_drive_service", lambda: Service())
    assert radar.lade_letzten_trading_radar_von_drive() == older.name


def test_unchanged_metric_in_previous_report_body_is_not_marked_new():
    old = report(["1. ISM Manufacturing PMI bei 55.5."])
    old = old.replace(
        "Stärkste Belege: ISM Manufacturing PMI.",
        "Stärkste Belege: ISM Manufacturing PMI. Fed Funds Effective Rate 3.8800 % (Datenstand 2026-11-24).",
    )
    new = report([
        "1. ISM Manufacturing PMI bei 55.5.",
        "2. Fed Funds Effective Rate liegt unverändert bei 3,8800 %.",
    ])
    result = radar.vergleiche_trading_radar_vorberichte(old, new)
    assert result["neu"] == []
    assert any("Fed Funds Effective Rate" in item["aussage"] for item in result["unveraendert"])


def test_output_gate_requires_verified_classifications_and_before_after_evidence():
    previous = report(["1. ISM Manufacturing PMI bei 55.5."])
    current = report([
        "1. [GEÄNDERT] ISM Manufacturing PMI bei 56.0 (Vorher: 55.5 → Nachher: 56.0).",
    ])
    current = current.replace(
        "Wichtigste Veränderungen seit dem letzten Bericht:",
        "Wichtigste Veränderungen seit dem letzten Bericht:\nVorberichtvergleich: VERIFIZIERT",
    )
    assert radar._pruefe_trading_radar_vorberichtsausgabe(current, previous) == []

    missing_evidence = current.replace("Vorher: 55.5 → Nachher: 56.0", "Wert aktuell 56.0")
    errors = radar._pruefe_trading_radar_vorberichtsausgabe(missing_evidence, previous)
    assert any("Vorher-/Nachher-Beleg" in error for error in errors)


def test_output_gate_requires_not_verifiable_without_predecessor():
    current = report([])
    current = current.replace(
        "Wichtigste Veränderungen seit dem letzten Bericht:",
        "Wichtigste Veränderungen seit dem letzten Bericht:\nVorberichtvergleich: NICHT VERIFIZIERBAR",
    )
    assert radar._pruefe_trading_radar_vorberichtsausgabe(current, None) == []

    unsupported_claim = report(["1. ISM Manufacturing PMI bei 55.5."])
    unsupported_claim = unsupported_claim.replace(
        "Wichtigste Veränderungen seit dem letzten Bericht:",
        "Wichtigste Veränderungen seit dem letzten Bericht:\nVorberichtvergleich: NICHT VERIFIZIERBAR",
    )
    errors = radar._pruefe_trading_radar_vorberichtsausgabe(unsupported_claim, None)
    assert any("Delta-Liste leer bleiben" in error for error in errors)


def test_output_gate_rejects_unchanged_claim_without_predecessor():
    current = report(["1. [UNVERÄNDERT] ISM Manufacturing PMI bei 55.5."])
    current = current.replace(
        "Wichtigste Veränderungen seit dem letzten Bericht:",
        "Wichtigste Veränderungen seit dem letzten Bericht:\nVorberichtvergleich: NICHT VERIFIZIERBAR",
    )
    errors = radar._pruefe_trading_radar_vorberichtsausgabe(current, None)
    assert any("UNVERÄNDERT" in error for error in errors)


def test_output_gate_rejects_duplicate_predecessor_status():
    previous = report(["1. ISM Manufacturing PMI bei 55.5."])
    current = report(["1. [UNVERÄNDERT] ISM Manufacturing PMI bei 55.5."])
    current = current.replace(
        "Wichtigste Veränderungen seit dem letzten Bericht:",
        "Wichtigste Veränderungen seit dem letzten Bericht:\n"
        "Vorberichtvergleich: VERIFIZIERT\nVorberichtvergleich: VERIFIZIERT",
    )
    errors = radar._pruefe_trading_radar_vorberichtsausgabe(current, previous)
    assert any("genau einmal" in error for error in errors)


def test_drive_service_initialization_exception_is_fail_closed(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        radar, "get_drive_service",
        lambda: (_ for _ in ()).throw(RuntimeError("auth init failed")),
    )
    assert radar.lade_letzten_trading_radar_von_drive() is None
    assert radar._TRADING_RADAR_VORBERICHT_STATUS == "NICHT_VERIFIZIERBAR_DRIVE_NICHT_VERFUEGBAR"


def test_output_gate_rejects_neu_statement_already_present_elsewhere_in_full_report():
    previous = report(["1. ISM Manufacturing PMI bei 55.5."])
    previous = previous.replace(
        "Stärkste Belege: ISM Manufacturing PMI.",
        "Stärkste Belege: ISM Manufacturing PMI. Chicago Fed NFCI -0.4440 bleibt negativ.",
    )
    current = report(["1. [NEU] Chicago Fed NFCI -0.4440 bleibt negativ."])
    current = current.replace(
        "Wichtigste Veränderungen seit dem letzten Bericht:",
        "Wichtigste Veränderungen seit dem letzten Bericht:\nVorberichtvergleich: VERIFIZIERT",
    )
    errors = radar._pruefe_trading_radar_vorberichtsausgabe(current, previous)
    assert any("vollständigen Vorbericht bereits enthalten" in error for error in errors)


def test_output_gate_requires_every_removed_delta_statement_to_be_listed():
    previous = report([
        "1. ISM Manufacturing PMI bei 55.5.",
        "2. VIX bei 23.81.",
    ])
    current = report(["1. [UNVERÄNDERT] ISM Manufacturing PMI bei 55.5."])
    current = current.replace(
        "Wichtigste Veränderungen seit dem letzten Bericht:",
        "Wichtigste Veränderungen seit dem letzten Bericht:\nVorberichtvergleich: VERIFIZIERT",
    )
    errors = radar._pruefe_trading_radar_vorberichtsausgabe(current, previous)
    assert any("ENTFALLEN-Liste ist unvollständig" in error for error in errors)


def test_output_gate_rejects_fabricated_before_after_numbers():
    previous = report(["1. US10Y_NOMINAL beträgt 4.85 %."])
    current = report([
        "1. [GEÄNDERT] US10Y Treasury beträgt 4.94 % (Vorher: 9.00 % → Nachher: 4.94 %)."
    ])
    current = current.replace(
        "Wichtigste Veränderungen seit dem letzten Bericht:",
        "Wichtigste Veränderungen seit dem letzten Bericht:\nVorberichtvergleich: VERIFIZIERT",
    )
    errors = radar._pruefe_trading_radar_vorberichtsausgabe(current, previous)
    assert any(
        "Vorher-/Nachher-Belege" in error
        or "deterministische Gegenprüfung" in error
        for error in errors
    )


def test_legacy_mode_uses_only_trading_radar_predecessor(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(radar, "DATEIMUSTER", {})
    monkeypatch.setattr(radar, "PFLICHT_DATEIEN", [])
    monkeypatch.setattr(radar, "_GEMINI_TRADING_RADAR_ONLY_MODE", False, raising=False)
    monkeypatch.setattr(radar, "finde_datei", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(radar, "lade_beobachtungsliste_von_drive", lambda: None)
    monkeypatch.setattr(
        radar, "lade_letzte_auswertung_von_drive",
        lambda: (_ for _ in ()).throw(AssertionError("Auswertung must never be loaded")),
    )
    monkeypatch.setattr(radar, "lade_gemini_historie_von_drive", lambda: None)
    monkeypatch.setattr(radar, "lade_short_dateien_von_drive", lambda: {})
    monkeypatch.setattr(radar, "lade_langfrist_dateien_von_drive", lambda: {})
    monkeypatch.setattr(radar, "write_trade_story_universe", lambda *_args, **_kwargs: None)
    expected = "Trading_Radar(2026-12-01).txt"
    monkeypatch.setattr(radar, "lade_letzten_trading_radar_von_drive", lambda: expected)
    result = radar.sammle_eingabedateien()
    assert result["Letzter_Trading_Radar(...).txt"] == expected
    assert "Letzte_Auswertung(...).txt" not in result


def test_radar_only_mode_uses_trading_radar_selector_not_legacy_selector(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(radar, "DATEIMUSTER", {})
    monkeypatch.setattr(radar, "PFLICHT_DATEIEN", [])
    monkeypatch.setattr(radar, "_GEMINI_TRADING_RADAR_ONLY_MODE", True, raising=False)
    monkeypatch.setattr(radar, "finde_datei", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(radar, "lade_beobachtungsliste_von_drive", lambda: None)
    monkeypatch.setattr(
        radar, "lade_letzte_auswertung_von_drive",
        lambda: (_ for _ in ()).throw(AssertionError("Radar mode must not load Auswertung")),
    )
    monkeypatch.setattr(radar, "lade_gemini_historie_von_drive", lambda: None)
    monkeypatch.setattr(radar, "lade_short_dateien_von_drive", lambda: {})
    monkeypatch.setattr(radar, "lade_langfrist_dateien_von_drive", lambda: {})
    monkeypatch.setattr(radar, "write_trade_story_universe", lambda *_args, **_kwargs: None)
    expected = "Trading_Radar(2026-12-01).txt"
    monkeypatch.setattr(radar, "lade_letzten_trading_radar_von_drive", lambda: expected)
    result = radar.sammle_eingabedateien()
    assert result["Letzter_Trading_Radar(...).txt"] == expected
    assert "Letzte_Auswertung(...).txt" not in result


def test_output_gate_rejects_semantic_paraphrase_as_new_when_prior_report_already_says_it():
    previous = report(["1. ISM Manufacturing PMI bei 55.5."])
    previous = previous.replace(
        "Stärkste Belege: ISM Manufacturing PMI.",
        "Stärkste Belege: ISM Manufacturing PMI. Chicago Fed NFCI bleibt mit -0.4440 im negativen Bereich.",
    )
    current = report(["1. [NEU] Der Chicago Fed NFCI liegt mit -0.4440 weiterhin unter null."])
    current = current.replace(
        "Wichtigste Veränderungen seit dem letzten Bericht:",
        "Wichtigste Veränderungen seit dem letzten Bericht:\nVorberichtvergleich: VERIFIZIERT",
    ).replace(
        "Stärkste Belege:",
        "ENTFALLEN AUS DER DELTA-LISTE:\n- ISM Manufacturing PMI bei 55.5.\nStärkste Belege:",
    )
    errors = radar._pruefe_trading_radar_vorberichtsausgabe(current, previous)
    assert any("Neuheit ist nicht belegt" in error for error in errors)


def test_output_gate_rejects_duplicate_delta_claims():
    previous = report(["1. ISM Manufacturing PMI bei 55.5."])
    current = report([
        "1. [UNVERÄNDERT] ISM Manufacturing PMI bei 55.5.",
        "2. [UNVERÄNDERT] ISM Manufacturing PMI bei 55.5.",
    ])
    current = current.replace(
        "Wichtigste Veränderungen seit dem letzten Bericht:",
        "Wichtigste Veränderungen seit dem letzten Bericht:\nVorberichtvergleich: VERIFIZIERT",
    )
    errors = radar._pruefe_trading_radar_vorberichtsausgabe(current, previous)
    assert any("doppelt aufgeführt" in error for error in errors)



def test_output_gate_accepts_grounded_non_primary_metric_change():
    previous = report(["1. VIX bei 23.81."])
    current = report([
        "1. [GEÄNDERT] VIX bei 21.96 (Vorher: VIX bei 23.81 → Nachher: VIX bei 21.96).",
    ])
    current = current.replace(
        "Wichtigste Veränderungen seit dem letzten Bericht:",
        "Wichtigste Veränderungen seit dem letzten Bericht:\nVorberichtvergleich: VERIFIZIERT",
    )
    assert radar._pruefe_trading_radar_vorberichtsausgabe(current, previous) == []



def test_report_with_duplicate_or_reordered_section_is_rejected():
    valid = report(["1. ISM Manufacturing PMI bei 55.5."])
    duplicate = valid.replace(
        "2. Thesen-Update",
        "2. Thesen-Update\n2. Thesen-Update",
    )
    reordered = valid.replace(
        "3. Ereignisradar",
        "4. Ereignisradar",
    )
    assert not radar._trading_radar_vorbericht_text_gueltig(duplicate)
    assert not radar._trading_radar_vorbericht_text_gueltig(reordered)


def test_us10y_value_in_full_predecessor_report_body_is_paired_as_changed():
    previous = report(["1. VIX bei 23.81."])
    previous = previous.replace(
        "Stärkste Belege: ISM Manufacturing PMI.",
        "Stärkste Belege: ISM Manufacturing PMI. US10Y nominal yield: 4.8500 %.",
    )
    current = report([
        "1. [GEÄNDERT] US10Y nominal yield: 5.0600 % "
        "(Vorher: 4.8500 % → Nachher: 5.0600 %).",
    ])
    current = current.replace(
        "Wichtigste Veränderungen seit dem letzten Bericht:",
        "Wichtigste Veränderungen seit dem letzten Bericht:\nVorberichtvergleich: VERIFIZIERT",
    ).replace(
        "Stärkste Belege:",
        "ENTFALLEN AUS DER DELTA-LISTE:\n- VIX bei 23.81.\nStärkste Belege:",
    )

    comparison_input = current.replace("[GEÄNDERT] ", "").replace(
        " (Vorher: 4.8500 % → Nachher: 5.0600 %)", ""
    )
    result = radar.vergleiche_trading_radar_vorberichte(previous, comparison_input)
    assert result["status"] == "VERIFIZIERT"
    assert len(result["geaendert"]) == 1
    assert result["geaendert"][0]["vorher"] == "US10Y_NOMINAL 4.85 %"
    assert result["entfallen"] == ["VIX bei 23.81."]
    assert radar._pruefe_trading_radar_vorberichtsausgabe(current, previous) == []


def test_output_gate_rejects_multiple_measurements_in_one_before_after_fragment():
    previous = report(["1. Fed Funds Effective Rate bei 3.8800 %."])
    previous = previous.replace(
        "Stärkste Belege: ISM Manufacturing PMI.",
        "Stärkste Belege: ISM Manufacturing PMI. "
        "Fed Funds Effective Rate 3.8800 % und US2Y Treasury 4.6300 %.",
    )
    current = report([
        "1. [GEÄNDERT] Fed Funds Effective Rate bei 3.8900 % "
        "(Vorher: Fed Funds Effective Rate 3.8800 % und US2Y Treasury 4.6300 % "
        "→ Nachher: Fed Funds Effective Rate 3.8900 %).",
    ])
    current = current.replace(
        "Wichtigste Veränderungen seit dem letzten Bericht:",
        "Wichtigste Veränderungen seit dem letzten Bericht:\nVorberichtvergleich: VERIFIZIERT",
    )

    errors = radar._pruefe_trading_radar_vorberichtsausgabe(current, previous)
    assert any("Vorher-/Nachher-Belege" in error for error in errors)


def test_conflicting_full_report_values_make_metric_comparison_not_verifiable():
    previous = report(["1. VIX bei 23.81."])
    previous = previous.replace(
        "Stärkste Belege: ISM Manufacturing PMI.",
        "Stärkste Belege: ISM Manufacturing PMI. "
        "US10Y nominal yield: 4.8500 %. "
        "US10Y nominal yield: 4.9000 %.",
    )
    current = report(["1. US10Y nominal yield: 5.0600 %."])

    result = radar.vergleiche_trading_radar_vorberichte(previous, current)
    assert result["status"] == "NICHT_VERIFIZIERBAR"
    assert result["neu"] == []
    assert result["geaendert"] == []



def test_fed_funds_and_tips_are_separately_paired_from_full_report_values():
    previous = report(["1. VIX bei 23.81."])
    previous = previous.replace(
        "Stärkste Belege: ISM Manufacturing PMI.",
        "Stärkste Belege: ISM Manufacturing PMI. "
        "Fed Funds Effective Rate: 3.8800 %. Realzins (10Y TIPS): 2.7900 %.",
    )
    current = report([
        "1. [GEÄNDERT] Fed Funds Effective Rate: 3.8900 % "
        "(Vorher: 3.8800 % → Nachher: 3.8900 %).",
        "2. [GEÄNDERT] Realzins (10Y TIPS): 2.7800 % "
        "(Vorher: 2.7900 % → Nachher: 2.7800 %).",
    ])
    current = current.replace(
        "Wichtigste Veränderungen seit dem letzten Bericht:",
        "Wichtigste Veränderungen seit dem letzten Bericht:\nVorberichtvergleich: VERIFIZIERT",
    ).replace(
        "Stärkste Belege:",
        "ENTFALLEN AUS DER DELTA-LISTE:\n- VIX bei 23.81.\nStärkste Belege:",
    )

    assert radar._pruefe_trading_radar_vorberichtsausgabe(current, previous) == []


def test_tips_scenario_threshold_is_not_treated_as_observed_previous_value():
    previous = report(["1. VIX bei 23.81."])
    previous = previous.replace(
        "Stärkste Belege: ISM Manufacturing PMI.",
        "Stärkste Belege: ISM Manufacturing PMI. Realzins (10Y TIPS) unter 2.50 %.",
    )
    assert radar._trading_radar_kennzahlwerte(
        previous, "US10Y_TIPS_REAL_YIELD"
    ) == []
    assert radar._trading_radar_hauptkennzahl(
        "Realzins (10Y TIPS) unter 2.50 %"
    ) is None


def test_tips_metric_requires_an_immediately_associated_observed_percentage():
    assert radar._trading_radar_kennzahlwerte(
        "Realzins (10Y TIPS): 2.7900 %", "US10Y_TIPS_REAL_YIELD"
    ) == [2.79]
    assert radar._trading_radar_kennzahlwerte(
        "Realzins (10Y TIPS) Daten fehlen. VIX 22.50",
        "US10Y_TIPS_REAL_YIELD",
    ) == []
    assert radar._trading_radar_kennzahlwerte(
        "10Y TIPS real yield not available; current VIX 22.50",
        "US10Y_TIPS_REAL_YIELD",
    ) == []
    assert radar._trading_radar_kennzahlwerte(
        "Realzins (10Y TIPS) wird beobachtet; Schwelle 2.50 %, aktueller Wert fehlt",
        "US10Y_TIPS_REAL_YIELD",
    ) == []
    assert radar._trading_radar_hauptkennzahl(
        "Realzins (10Y TIPS) unter 2.50 %"
    ) is None


def test_us10y_metric_requires_an_immediately_associated_observed_percentage():
    assert radar._trading_radar_kennzahlwerte(
        "US10Y nominal yield: 4.8500 %", "US10Y_NOMINAL"
    ) == [4.85]
    assert radar._trading_radar_kennzahlwerte(
        "US10Y nominal yield not available. VIX 22.50",
        "US10Y_NOMINAL",
    ) == []
    assert radar._trading_radar_kennzahlwerte(
        "US10Y nominal yield threshold below 4.00%; current VIX 22.50",
        "US10Y_NOMINAL",
    ) == []
    assert radar._trading_radar_kennzahlwerte(
        "10Y Treasury yield unavailable; S&P 500 6200",
        "US10Y_NOMINAL",
    ) == []
    assert radar._trading_radar_hauptkennzahl(
        "US10Y nominal yield not available. VIX 22.50"
    ) is None


def test_strict_yield_parsers_require_metric_label_word_boundaries():
    assert radar._trading_radar_us10y_nominal_values(
        "XUS10Y nominal yield 4.8500 %"
    ) == []
    assert radar._trading_radar_tips_real_yield_values(
        "XRealzins (10Y TIPS) 2.7900 %"
    ) == []


def test_output_gate_rejects_multiple_strict_metrics_in_one_changed_claim():
    previous = report(["1. US10Y nominal yield: 4.8500 %."])
    current = report([
        "1. [GEÄNDERT] US10Y nominal yield: 5.0600 % und "
        "Realzins (10Y TIPS): 2.7800 % "
        "(Vorher: 4.8500 % → Nachher: 5.0600 %).",
    ])
    current = current.replace(
        "Wichtigste Veränderungen seit dem letzten Bericht:",
        "Wichtigste Veränderungen seit dem letzten Bericht:\nVorberichtvergleich: VERIFIZIERT",
    )
    errors = radar._pruefe_trading_radar_vorberichtsausgabe(current, previous)
    assert any("Vorher-/Nachher-Belege" in error for error in errors)


def test_output_gate_rejects_two_values_for_same_strict_metric_in_one_claim():
    previous = report(["1. US10Y nominal yield: 4.8500 %."])
    current = report([
        "1. [GEÄNDERT] US10Y nominal yield: 5.0600 %; "
        "US10Y nominal yield: 5.1000 % "
        "(Vorher: 4.8500 % → Nachher: 5.0600 %).",
    ])
    current = current.replace(
        "Wichtigste Veränderungen seit dem letzten Bericht:",
        "Wichtigste Veränderungen seit dem letzten Bericht:\nVorberichtvergleich: VERIFIZIERT",
    )
    errors = radar._pruefe_trading_radar_vorberichtsausgabe(current, previous)
    assert any(
        "Vorher-/Nachher-Belege" in error
        or "deterministische Gegenprüfung" in error
        for error in errors
    )



def test_fed_funds_threshold_is_not_misread_as_observed_rate():
    text = (
        "Fed Funds Effective Rate: Ziel unter 3.50 %. "
        "Aktueller beobachteter Wert 3.75 %."
    )
    assert radar._trading_radar_kennzahlwerte(
        text, "FED_FUNDS_EFFECTIVE_RATE"
    ) == []
    assert radar._trading_radar_kennzahlwerte(
        "Fed Funds Effective Rate liegt bei 3,88%.",
        "FED_FUNDS_EFFECTIVE_RATE",
    ) == [3.88]


def test_ism_threshold_is_not_misread_as_observed_pmi():
    text = (
        "ISM Manufacturing PMI: Schwelle mindestens 50.0; "
        "letzter Wert 52.3."
    )
    assert radar._trading_radar_kennzahlwerte(
        text, "ISM_MANUFACTURING_PMI"
    ) == []
    assert radar._trading_radar_kennzahlwerte(
        "ISM Manufacturing PMI bei 55.5.",
        "ISM_MANUFACTURING_PMI",
    ) == [55.5]


def test_full_report_threshold_does_not_create_false_fed_funds_change():
    previous = report(["1. VIX bei 23.81."])
    previous = previous.replace(
        "Stärkste Belege: ISM Manufacturing PMI.",
        "Stärkste Belege: ISM Manufacturing PMI. "
        "Fed Funds Effective Rate: Ziel unter 3.50 %.",
    )
    current = report(["1. Fed Funds Effective Rate bei 3.75 %."])
    result = radar.vergleiche_trading_radar_vorberichte(previous, current)
    assert result["status"] == "VERIFIZIERT"
    assert result["neu"] == ["Fed Funds Effective Rate bei 3.75 %."]
    assert result["geaendert"] == []


def test_full_report_threshold_does_not_create_false_ism_change():
    previous = report(["1. VIX bei 23.81."])
    previous = previous.replace(
        "Stärkste Belege: ISM Manufacturing PMI.",
        "Stärkste Belege: ISM Manufacturing PMI: Schwelle mindestens 50.0.",
    )
    current = report(["1. ISM Manufacturing PMI bei 55.5."])
    result = radar.vergleiche_trading_radar_vorberichte(previous, current)
    assert result["status"] == "VERIFIZIERT"
    assert result["neu"] == ["ISM Manufacturing PMI bei 55.5."]
    assert result["geaendert"] == []


def test_missing_trading_radar_predecessor_is_fail_closed_without_auswertung_fallback(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "Auswertung(2026-12-11).txt").write_text("legacy report", encoding="utf-8")
    monkeypatch.setattr(radar, "DATEIMUSTER", {})
    monkeypatch.setattr(radar, "PFLICHT_DATEIEN", [])
    monkeypatch.setattr(radar, "finde_datei", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(radar, "lade_beobachtungsliste_von_drive", lambda: None)
    monkeypatch.setattr(radar, "lade_gemini_historie_von_drive", lambda: None)
    monkeypatch.setattr(radar, "lade_short_dateien_von_drive", lambda: {})
    monkeypatch.setattr(radar, "lade_langfrist_dateien_von_drive", lambda: {})
    monkeypatch.setattr(radar, "write_trade_story_universe", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(radar, "lade_letzten_trading_radar_von_drive", lambda: None)
    monkeypatch.setattr(radar, "_TRADING_RADAR_VORBERICHT_STATUS", "NICHT_VERIFIZIERBAR_KEIN_GUELTIGER_VORBERICHT")
    monkeypatch.setattr(radar, "lade_letzte_auswertung_von_drive", lambda: (_ for _ in ()).throw(AssertionError("forbidden fallback")))
    result = radar.sammle_eingabedateien()
    assert result.get("Letzter_Trading_Radar(...).txt") is None
    assert "Letzte_Auswertung(...).txt" not in result
    assert radar._TRADING_RADAR_VORBERICHT_STATUS.startswith("NICHT_VERIFIZIERBAR")


def test_legacy_gemini_engine_uses_trading_radar_and_never_auswertung(tmp_path, monkeypatch):
    import gemini_auswertung as legacy
    monkeypatch.chdir(tmp_path)
    radar_report = report(["1. ISM Manufacturing PMI bei 55.5."])
    (tmp_path / "Trading_Radar(2026-12-11).txt").write_text(radar_report, encoding="utf-8")
    (tmp_path / "Auswertung(2026-12-10).txt").write_text("must not be used", encoding="utf-8")
    monkeypatch.setattr(legacy, "DATEIMUSTER", {})
    monkeypatch.setattr(legacy, "PFLICHT_DATEIEN", [])
    monkeypatch.setattr(legacy, "lade_beobachtungsliste_von_drive", lambda: None)
    monkeypatch.setattr(legacy, "lade_gemini_historie_von_drive", lambda: None)
    monkeypatch.setattr(legacy, "lade_short_dateien_von_drive", lambda: {})
    monkeypatch.setattr(legacy, "lade_langfrist_dateien_von_drive", lambda: {})
    monkeypatch.setattr(legacy, "write_trade_story_universe", lambda *_args, **_kwargs: None)
    class _Files:
        def list(self, **_kwargs):
            class _Request:
                def execute(self):
                    return {"files": []}
            return _Request()
    class _Drive:
        def files(self):
            return _Files()
    monkeypatch.setattr(legacy, "get_drive_service", lambda: _Drive())
    result = legacy.sammle_eingabedateien()
    assert result["Letzter_Trading_Radar(...).txt"] == "Trading_Radar(2026-12-11).txt"
    assert "Letzte_Auswertung(...).txt" not in result


def test_legacy_gemini_engine_does_not_fall_back_to_auswertung_when_radar_missing(tmp_path, monkeypatch):
    import gemini_auswertung as legacy
    monkeypatch.chdir(tmp_path)
    (tmp_path / "Auswertung(2026-12-11).txt").write_text("legacy report", encoding="utf-8")
    monkeypatch.setattr(legacy, "DATEIMUSTER", {})
    monkeypatch.setattr(legacy, "PFLICHT_DATEIEN", [])
    monkeypatch.setattr(legacy, "lade_beobachtungsliste_von_drive", lambda: None)
    monkeypatch.setattr(legacy, "lade_gemini_historie_von_drive", lambda: None)
    monkeypatch.setattr(legacy, "lade_short_dateien_von_drive", lambda: {})
    monkeypatch.setattr(legacy, "lade_langfrist_dateien_von_drive", lambda: {})
    monkeypatch.setattr(legacy, "write_trade_story_universe", lambda *_args, **_kwargs: None)
    class _Files:
        def list(self, **_kwargs):
            class _Request:
                def execute(self):
                    return {"files": []}
            return _Request()
    class _Drive:
        def files(self):
            return _Files()
    monkeypatch.setattr(legacy, "get_drive_service", lambda: _Drive())
    result = legacy.sammle_eingabedateien()
    assert result.get("Letzter_Trading_Radar(...).txt") is None
    assert "Letzte_Auswertung(...).txt" not in result
    assert legacy._TRADING_RADAR_VORBERICHT_STATUS == "NICHT_VERIFIZIERBAR_KEIN_GUELTIGER_VORBERICHT"


def test_unanchored_percent_only_delta_is_not_promoted_to_new_claim():
    previous = report([
        "1. [UNVERÄNDERT] US10Y_NOMINAL 4.93 %",
        "2. [UNVERÄNDERT] VIX 26.23.",
    ]).replace(
        "Wichtigste Veränderungen seit dem letzten Bericht:",
        "Wichtigste Veränderungen seit dem letzten Bericht:\nVorberichtvergleich: VERIFIZIERT",
    )
    current = report([
        "1. [NEU] . 4.93%",
        "2. [GEÄNDERT] VIX 23.25 (Vorher: 26.23 → Nachher: 23.25).",
    ]).replace(
        "Wichtigste Veränderungen seit dem letzten Bericht:",
        "Wichtigste Veränderungen seit dem letzten Bericht:\nVorberichtvergleich: VERIFIZIERT",
    )

    comparison = radar.vergleiche_trading_radar_vorberichte(previous, current)
    assert comparison["status"] == "VERIFIZIERT"
    assert comparison["neu"] == []
    assert len(comparison["geaendert"]) == 1
    assert comparison["entfallen"] == ["US10Y_NOMINAL 4.93 %"]

    # The independent gate must reject the malformed source-less line rather
    # than misreporting a numeric substring as a duplicate narrative claim.
    findings = radar._pruefe_trading_radar_vorberichtsausgabe(current, previous)
    assert any("Klassifikation NEU" in item for item in findings)
    assert not any("Neuheit ist nicht belegt" in item for item in findings)

    normalized = radar._trading_radar_vorbericht_delta_ausgabe_kanonisieren(
        current, previous
    )
    assert ". 4.93%" not in normalized
    assert "[GEÄNDERT] VIX 23.25" in normalized


def test_macro_phase_us10y_echo_is_removed_but_tips_evidence_is_preserved():
    text = """1. Trading-Radar
MAKROPHASE
Kurzbegründung: restriktive Zinsen (Fed Funds Rate 3.89 %, 10Y Nominalrendite bei 4.93 %) stützen das Umfeld.
Stützende Evidenz: Realzins 10Y TIPS bei 2.90 %.
Makro-Gate: FREIGEGEBEN

2. Thesen-Update
Kurzbegründung: 10Y Nominalrendite bei 4.93 % bleibt im Registertext.
"""
    cleaned = radar._trading_radar_makrophase_us10y_narrative_sperren(text)
    macro = cleaned.split("2. Thesen-Update", 1)[0]
    remainder = cleaned.split("2. Thesen-Update", 1)[1]

    assert "4.93 %" not in macro
    assert "erhöhte Nominalrendite" in macro
    assert "Realzins 10Y TIPS bei 2.90 %" in macro
    assert "10Y Nominalrendite bei 4.93 %" in remainder


def test_macro_phase_open_us10y_conflict_is_rendered_as_a_complete_sentence():
    text = """1. Trading-Radar
MAKROPHASE
Status: ÜBERGANG
Phase: Mittlerer Zyklus
Kurzbegründung: Der ISM Manufacturing PMI verbleibt mit 55.4 im expansiven Bereich, während nominale und reale Zinsen (Name nicht aufgelöst (US10Y_NOMINAL: offener Quellenkonflikt; keine numerische Änderung ohne eindeutige Einzelprovenienz freigegeben.
Makro-Gate: FREIGEGEBEN

2. Thesen-Update
Thesenregister.
"""
    cleaned = radar._trading_radar_makrophase_us10y_narrative_sperren(text)
    macro = cleaned.split("2. Thesen-Update", 1)[0]
    rationale = next(line for line in macro.splitlines() if line.startswith("Kurzbegründung:"))

    assert rationale == (
        "Kurzbegründung: Der ISM Manufacturing PMI verbleibt mit 55.4 im expansiven Bereich; "
        "Für die Makro-Bewertung gilt die quellengebundene DGS10-Constant-Maturity-Reihe "
        "(primär FRED, offizieller U.S.-Treasury-Fallback). Yahoo/Cboe ^TNX ist ein separater "
        "Marktindikator; wegen abweichender Referenzmethodik und Beobachtungszeit sind "
        "beide Werte nicht 1:1 vergleichbar."
    )
    assert "Name nicht aufgelöst" not in macro
    assert "keine numerische Änderung ohne eindeutige Einzelprovenienz freigegeben" not in macro
    assert "offener Quellenkonflikt" not in macro
    assert "Yahoo/Cboe ^TNX" in macro
    assert "DGS10-Constant-Maturity-Reihe" in macro
    assert "Makro-Gate: FREIGEGEBEN" in macro
    assert "Thesenregister." in cleaned


def test_macro_phase_us10y_conflict_with_empty_rationale_keeps_label_colon():
    text = """1. Trading-Radar
MAKROPHASE
Kurzbegründung: Name nicht aufgelöst (US10Y_NOMINAL: offener Quellenkonflikt; keine numerische Änderung ohne eindeutige Einzelprovenienz freigegeben.
Makro-Gate: FREIGEGEBEN

2. Thesen-Update
"""
    cleaned = radar._trading_radar_makrophase_us10y_narrative_sperren(text)
    rationale = next(line for line in cleaned.splitlines() if line.startswith("Kurzbegründung:"))
    assert rationale.startswith("Kurzbegründung: Für die Makro-Bewertung gilt")
    assert "Kurzbegründung;" not in rationale
    assert "Kurzbegründung:" in rationale


def test_macro_phase_us10y_sanitizer_preserves_complete_macro_gate_line():
    text = """1. Trading-Radar
MAKROPHASE
Kurzbegründung: Name nicht aufgelöst (US10Y_NOMINAL: offener Quellenkonflikt; keine numerische Änderung ohne eindeutige Einzelprovenienz freigegeben.
Makro-Gate: GESPERRT – US10Y bei 5.00 % wegen fehlender Quellenprovenienz

2. Thesen-Update
"""
    cleaned = radar._trading_radar_makrophase_us10y_narrative_sperren(text)
    gate = next(line for line in cleaned.splitlines() if line.startswith("Makro-Gate:"))
    assert gate == "Makro-Gate: GESPERRT – US10Y bei 5.00 % wegen fehlender Quellenprovenienz"


def _with_sp500_snapshot(text, close, one_month):
    snapshot = (
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_START -->\n"
        f"- Index S&P 500 (^GSPC): letzter Schluss {close:.2f}; 1M {one_month:+.2f}%; 3M +0.00%.\n"
        "<!-- TRADING_RADAR_LIVE_MARKET_SNAPSHOT_END -->"
    )
    return text.replace(
        "Stärkste Belege: ISM Manufacturing PMI.",
        "Stärkste Belege: ISM Manufacturing PMI.\n" + snapshot,
        1,
    )


def test_sp500_snapshot_delta_is_split_into_atomic_close_and_one_month_claims():
    previous = _with_sp500_snapshot(
        report(["1. S&P 500 Index (^GSPC) bei 6974.08 Punkten; 1M -5.97%."]),
        6974.08, -5.97,
    )
    current = _with_sp500_snapshot(
        report([
            "1. [GEÄNDERT] S&P 500 Index (^GSPC) bei 7301.33 Punkten; 1M -0.30% "
            "(Vorher: 6974.08; -5.97% → Nachher: 7301.33; -0.30%)."
        ]).replace(
            "Wichtigste Veränderungen seit dem letzten Bericht:",
            "Wichtigste Veränderungen seit dem letzten Bericht:\nVorberichtvergleich: VERIFIZIERT",
        ),
        7301.33, -0.30,
    )

    repaired = radar._trading_radar_live_snapshot_delta_ausgabe_synchronisieren(
        current, previous
    )
    delta = repaired.split("Stärkste Belege:", 1)[0]
    assert "S&P 500 Index (^GSPC) Schlusskurs 7301.33 Punkte" in delta
    assert "S&P 500 Index (^GSPC) 1M-Performance -0.30%" in delta
    assert "Vorher: 6974.08 → Nachher: 7301.33" in delta
    assert "Vorher: -5.97% → Nachher: -0.30%" in delta
    assert radar._pruefe_trading_radar_vorberichtsausgabe(repaired, previous) == []


def test_sp500_delta_evidence_keeps_strict_single_metric_rule_for_wrong_pairs():
    previous = _with_sp500_snapshot(
        report(["1. S&P 500 Index (^GSPC) bei 6974.08 Punkten; 1M -5.97%."]),
        6974.08, -5.97,
    )
    current = _with_sp500_snapshot(
        report([
            "1. [GEÄNDERT] S&P 500 Index (^GSPC) Schlusskurs 7301.33 Punkte "
            "(Vorher: 6974.08 → Nachher: 7000.00)."
        ]).replace(
            "Wichtigste Veränderungen seit dem letzten Bericht:",
            "Wichtigste Veränderungen seit dem letzten Bericht:\nVorberichtvergleich: VERIFIZIERT",
        ),
        7301.33, -0.30,
    )
    errors = radar._pruefe_trading_radar_vorberichtsausgabe(current, previous)
    assert any("Vorher-/Nachher-Belege" in error for error in errors), errors



def public_report(delta_lines):
    return f"""1. Gesamtmarkt und Marktregime
Hauptthese: Beispiel.
Wichtigste Veränderungen seit dem letzten Bericht:
Vorberichtvergleich: VERIFIZIERT
{delta_lines}

Marktregime: Datenlage gemischt.
Zinsen/Renditen: 4.8%.
2. Relative Stärke und Kapitalrotation
Matrix.
3. Thesen, Szenarien und Vorschau
Thesen.
4. Technische Kandidaten und Trading
Keine.
5. Portfolio-Auswirkung
Portfolio.
TRADING_RADAR_FACHLICH_FINAL=FINAL
"""


def test_public_delta_canonicalizer_uses_current_evidence_boundary_and_emits_removed_list():
    previous = public_report(
        "1. ISM Manufacturing PMI bei 55.5.\n2. VIX bei 23.81."
    )
    current = public_report("1. [GEÄNDERT] ISM Manufacturing PMI bei 56.0.")

    canonical = radar._trading_radar_vorbericht_delta_ausgabe_kanonisieren(
        current, previous
    )

    assert "[GEÄNDERT] ISM Manufacturing PMI 56.0 (Vorher: 55.5 → Nachher: 56.0)." in canonical
    assert "ENTFALLEN AUS DER DELTA-LISTE:" in canonical
    assert "- VIX bei 23.81." in canonical
    assert canonical.index("ENTFALLEN AUS DER DELTA-LISTE:") < canonical.index("Marktregime:")


def test_public_post_render_audit_accepts_canonical_delta_and_markers():
    previous = public_report(
        "1. ISM Manufacturing PMI bei 55.5.\n2. VIX bei 23.81."
    )
    current = public_report("1. [GEÄNDERT] ISM Manufacturing PMI bei 56.0.")
    canonical = radar._trading_radar_vorbericht_delta_ausgabe_kanonisieren(
        current, previous
    )
    marked, findings = radar._trading_radar_historische_delta_grenzen_markieren(canonical)

    assert findings == []
    assert marked.count("TRADING_RADAR_HISTORICAL_DELTA_START") == 1
    assert marked.count("TRADING_RADAR_HISTORICAL_DELTA_END") == 1
    assert radar._pruefe_trading_radar_vorberichtsausgabe(marked, previous) == []



def test_public_delta_canonicalizer_lists_all_removed_claims_when_no_current_claim_remains():
    previous = public_report("1. VIX bei 23.81.")
    current = public_report("")
    canonical = radar._trading_radar_vorbericht_delta_ausgabe_kanonisieren(
        current, previous
    )
    assert "Vorberichtvergleich: VERIFIZIERT" in canonical
    assert "ENTFALLEN AUS DER DELTA-LISTE:" in canonical
    assert "- VIX bei 23.81." in canonical


def test_post_render_delta_fail_closed_removes_unverified_classifications():
    current = public_report(
        "1. [GEÄNDERT] S&P 500 (^GSPC) bei 6974.08 "
        "(Vorher: 6984.58 → Nachher: 6974.08)."
    )
    marked, findings = radar._trading_radar_historische_delta_grenzen_markieren(current)
    assert findings == []
    safe, findings = radar._trading_radar_vorbericht_delta_nicht_verifizierbar(marked)
    assert findings == []
    assert "Vorberichtvergleich: NICHT VERIFIZIERBAR" in safe
    assert "Keine verifizierbaren Delta-Aussagen." in safe
    assert "[GEÄNDERT]" not in safe
    assert "6974.08" not in safe



def test_sp500_multi_metric_delta_is_split_and_keeps_original_before_after_provenance():
    previous_claim = (
        "Der S&P 500 Index (^GSPC) verzeichnet einen letzten Schlusskurs von 6984.58 "
        "bei einer 1M-Performance von -8.01% "
        "(Quelle: Yahoo Finance (^GSPC), Datenstichtag: 2026-12-14)."
    )
    current_claim = (
        "Der S&P 500 Index (^GSPC) verzeichnet einen letzten Schlusskurs von 6974.08 "
        "bei einer 1M-Performance von -5.97% "
        "(Quelle: Yahoo Finance (^GSPC), Datenstichtag: 2026-12-16) "
        "(Vorher: „Der S&P 500 Index (^GSPC) verzeichnet einen letzten Schlusskurs von "
        "6984.58 bei einer 1M-Performance von -8.01% "
        "(Quelle: Yahoo Finance (^GSPC), Datenstichtag: 2026-12-14).“ → "
        "Nachher: „Der S&P 500 Index (^GSPC) verzeichnet einen letzten Schlusskurs von "
        "6974.08 bei einer 1M-Performance von -5.97% "
        "(Quelle: Yahoo Finance (^GSPC), Datenstichtag: 2026-12-16).“)."
    )
    previous = public_report("1. " + previous_claim)
    current = public_report("1. [GEÄNDERT] " + current_claim)

    canonical = radar._trading_radar_vorbericht_delta_ausgabe_kanonisieren(
        current, previous
    )

    assert canonical.count("[GEÄNDERT]") == 2
    assert "S&P 500 Index (^GSPC) Schlusskurs 6974.08 Punkte" in canonical
    assert "S&P 500 Index (^GSPC) 1M-Performance -5.97%" in canonical
    assert "Vorher: 6984.58 (Datenstichtag: 2026-12-14)" in canonical
    assert "Nachher: 6974.08 (Datenstichtag: 2026-12-16)" in canonical
    assert "Vorher: -8.01% (Datenstichtag: 2026-12-14)" in canonical
    assert "Nachher: -5.97% (Datenstichtag: 2026-12-16)" in canonical
    assert "Quelle: Yahoo Finance (^GSPC)" in canonical
    assert radar._pruefe_trading_radar_vorberichtsausgabe(canonical, previous) == []
