import os
import json
import hashlib
import re
from pathlib import Path

print(f"Aktuelles Arbeitsverzeichnis: {os.getcwd()}")
print("Gefundene Dateien im Ordner:")
print(os.listdir('.'))


def get_drive_service():
    from google.oauth2.credentials import Credentials
    from google.auth.transport.requests import Request
    from googleapiclient.discovery import build

    """Baut den Drive-Service auf und sorgt dafür, dass der Access-Token
    aktuell ist - inklusive klarer Fehlermeldungen, falls das Refreshen
    fehlschlägt (z.B. weil das Secret unvollständig ist oder der Google-
    OAuth-Client noch im "Testing"-Status mit 7-Tage-Ablauf steht)."""
    token_str = os.environ.get("GDRIVE_TOKEN")

    if not token_str:
        print("FEHLER: Umgebungsvariable GDRIVE_TOKEN nicht gefunden!")
        raise EnvironmentError("GDRIVE_TOKEN ist nicht gesetzt.")

    try:
        token_data = json.loads(token_str)
        # NEU (09.08.2026): zeigt den im Token gespeicherten Scope im Log an -
        # Google speichert ihn beim Erstellen mit ab, wird nirgends im Code selbst
        # festgelegt. Damit muss niemand mehr in alten Dateien danach suchen -
        # steht beim naechsten Lauf einfach direkt im GitHub-Actions-Log.
        print(f"DEBUG: Im GDRIVE_TOKEN gespeicherter Scope: {token_data.get('scope', token_data.get('scopes', 'NICHT GEFUNDEN'))}")
    except Exception as e:
        print(f"FEHLER beim Parsen des Tokens (kein gültiges JSON): {e}")
        raise

    # Prüfen, ob alle für ein automatisches Refresh nötigen Felder vorhanden sind.
    # Fehlt eines davon, kann die Bibliothek einen abgelaufenen Access-Token
    # NICHT automatisch erneuern - das ist die häufigste Ursache dafür, dass
    # ein Upload manuell kurz nach dem Erzeugen des Tokens klappt, beim
    # automatischen Cron-Lauf Stunden später aber stillschweigend scheitert.
    required_fields = ["refresh_token", "client_id", "client_secret", "token_uri"]
    fehlende_felder = [f for f in required_fields if not token_data.get(f)]
    if fehlende_felder:
        print(f"FEHLER: GDRIVE_TOKEN fehlen folgende Felder für ein automatisches "
              f"Token-Refresh: {fehlende_felder}. Ohne diese kann der Token nach "
              f"Ablauf (Access-Token: ~1 Stunde) nicht erneuert werden.")
        raise EnvironmentError(f"GDRIVE_TOKEN unvollständig: {fehlende_felder} fehlen.")

    try:
        creds = Credentials.from_authorized_user_info(token_data)
    except Exception as e:
        print(f"FEHLER beim Erstellen der Credentials aus dem Token: {e}")
        raise

    # Access-Token aktiv erneuern, falls abgelaufen oder ungültig - statt
    # darauf zu vertrauen, dass die Bibliothek das beim ersten API-Call
    # automatisch und stillschweigend erledigt.
    if not creds.valid:
        if creds.expired and creds.refresh_token:
            print("Access-Token abgelaufen - versuche Refresh...")
            try:
                creds.refresh(Request())
                print("Token-Refresh erfolgreich.")
            except Exception as e:
                print(f"FEHLER beim Token-Refresh: {e}")
                print("Mögliche Ursachen: Refresh-Token widerrufen/abgelaufen "
                      "(z.B. 7-Tage-Ablauf bei OAuth-Client im 'Testing'-Status "
                      "in der Google Cloud Console), falsche client_id/client_secret "
                      "im Secret, oder Google-Server-Problem.")
                raise
        else:
            print("FEHLER: Token ist ungültig und kann nicht automatisch erneuert "
                  "werden (kein Refresh-Token vorhanden oder anderer Grund).")
            raise EnvironmentError("GDRIVE_TOKEN: Credentials ungültig, kein Refresh möglich.")

    return build('drive', 'v3', credentials=creds)


# Arbeitsverzeichnis festlegen
os.chdir(os.path.dirname(os.path.abspath(__file__)))



def validierter_gemini_report(status, fachlich_final, report_path, report_check, skip_upload=False):
    """Gibt nur den exakt geprüften aktuellen Reportpfad zur Veröffentlichung frei."""
    if skip_upload or status != "SUCCESS" or fachlich_final != "FINAL":
        return None
    if report_check != "success" or not report_path:
        return None
    if not os.path.isfile(report_path) or os.path.getsize(report_path) == 0:
        return None
    name = os.path.basename(report_path)
    if "Auswertung" not in name or not name.endswith(".txt"):
        return None
    return report_path

def validierter_trading_radar_report(status, fachlich_final, report_path, report_check, skip_upload=False):
    """Gibt nur den im aktuellen Lauf geprüften Trading-Radar-Bericht frei."""
    if skip_upload or status != "SUCCESS" or fachlich_final != "FINAL":
        return None
    if report_check != "success" or not report_path:
        return None
    if not os.path.isfile(report_path) or os.path.getsize(report_path) == 0:
        return None
    name = os.path.basename(report_path)
    if not name.startswith("Trading_Radar(") or not name.endswith(").txt"):
        return None
    try:
        with open(report_path, "r", encoding="utf-8-sig") as handle:
            report_text = handle.read()
        from trading_radar_five_part import FIVE_SECTION_NAMES, FIVE_HEADER_RE, validate_five_part_structure
        # Historical reports retain their former release path. The current
        # production entrypoint marks an incomplete five-part conversion
        # NICHT_FINAL, so this compatibility branch cannot bypass the new gate.
        is_five_part = bool(FIVE_HEADER_RE.search(report_text))
        if is_five_part:
            if validate_five_part_structure(report_text):
                return None
            if not validierter_trading_radar_annex(report_path):
                return None
    except Exception:
        return None
    return report_path

def validierter_trading_radar_annex(report_path):
    """Return the report-referenced annex only after hash and manifest gates pass."""
    try:
        with open(report_path, "r", encoding="utf-8-sig") as handle:
            report_text = handle.read()
        name_match = re.search(
            r"(?im)^Datei:\s*(Trading_Radar_Anlage\([^\r\n]+\)\.zip)\s*$",
            report_text,
        )
        hash_match = re.search(r"(?im)^SHA-256:\s*([0-9a-f]{64})\s*$", report_text)
        if not name_match or not hash_match:
            return None
        annex_path = os.path.join(os.path.dirname(os.path.abspath(report_path)), name_match.group(1))
        if not os.path.isfile(annex_path):
            return None
        digest = hashlib.sha256()
        with open(annex_path, "rb") as annex_handle:
            for chunk in iter(lambda: annex_handle.read(1024 * 1024), b""):
                digest.update(chunk)
        if digest.hexdigest() != hash_match.group(1):
            return None
        from trading_radar_five_part import validate_technical_annex
        if validate_technical_annex(Path(annex_path), hash_match.group(1)):
            return None
        return annex_path
    except Exception:
        return None


def upload_file(filename, folder_id, service):
    from googleapiclient.http import MediaFileUpload

    # Sicherheitsreihenfolge: Die bestehende Datei wird NICHT vor dem Upload
    # gelöscht. Ein transienter Drive-/SSL-Timeout darf niemals dazu führen,
    # dass der letzte erfolgreiche Stand verloren geht. Erst nach bestätigtem
    # Upload werden vorhandene gleichnamige Altdateien entfernt.
    try:
        query = f"name = '{filename}' and '{folder_id}' in parents and trashed = false"
        alte_dateien = service.files().list(
            q=query, fields="files(id,name,modifiedTime)", orderBy="modifiedTime desc"
        ).execute().get("files", [])
    except Exception as e:
        alte_dateien = []
        print(f"  WARNUNG: Konnte vorhandene Versionen von '{filename}' nicht prüfen ({e}) - Upload wird trotzdem versucht.")

    file_metadata = {'name': filename, 'parents': [folder_id]}
    letzter_fehler = None
    neue_datei = None

    for versuch in range(1, 4):
        try:
            # Pro Versuch einen frischen Upload-Stream erzeugen.
            media = MediaFileUpload(filename, resumable=True)
            neue_datei = service.files().create(
                body=file_metadata, media_body=media, fields='id'
            ).execute(num_retries=3)
            if not neue_datei.get('id'):
                raise RuntimeError("Google Drive meldete keine Datei-ID nach dem Upload.")
            print(f"Datei '{filename}' erfolgreich hochgeladen. ID: {neue_datei['id']} (Versuch {versuch}/3)")
            break
        except Exception as e:
            letzter_fehler = e
            # Bei einem Timeout kann Google den Upload bereits angenommen haben,
            # bevor die Antwort den Runner erreicht. Vor einem erneuten Upload
            # deshalb prüfen, ob bereits eine neue gleichnamige Datei entstanden ist.
            try:
                aktuelle_dateien = service.files().list(
                    q=query, fields="files(id,name,modifiedTime)", orderBy="modifiedTime desc"
                ).execute().get("files", [])
                alte_ids = {alt.get('id') for alt in alte_dateien}
                neue_kandidaten = [f for f in aktuelle_dateien if f.get('id') not in alte_ids]
                if neue_kandidaten:
                    neue_datei = neue_kandidaten[0]
                    print(f"  INFO: Upload wurde trotz Fehlermeldung offenbar bereits angenommen. Verwende neue Datei-ID {neue_datei['id']}.")
                    break
            except Exception as pruef_fehler:
                print(f"  DEBUG: Prüfung auf bereits angenommenen Upload nicht möglich ({pruef_fehler}).")

            if versuch < 3:
                wartezeit = 2 ** (versuch - 1)
                print(f"  WARNUNG: Upload von '{filename}' fehlgeschlagen ({e}). Retry {versuch + 1}/3 in {wartezeit}s...")
                import time
                time.sleep(wartezeit)
            else:
                raise

    neue_id = neue_datei['id']

    # Erst jetzt die alten gleichnamigen Dateien löschen. Dadurch bleibt der
    # letzte funktionierende Stand bei einem Upload-Timeout erhalten.
    for alt in alte_dateien:
        if alt.get('id') == neue_id:
            continue
        try:
            service.files().delete(fileId=alt['id']).execute(num_retries=3)
            print(f"  (alte Version von '{filename}' gelöscht, ID: {alt['id']})")
        except Exception as e:
            # Ein Aufräumfehler darf einen bereits erfolgreichen Upload nicht
            # nachträglich zum Workflow-Abbruch machen.
            print(f"  WARNUNG: Alte Version von '{filename}' konnte nicht gelöscht werden ({e}).")


if __name__ == '__main__':
    # HIER DEINE FOLDER-ID EINTRAGEN
    FOLDER_ID = '1BaKFsiqVVOP3uOrYDYXV4PPnFnWZBnjL'

    # Service EINMAL aufbauen (inkl. Refresh-Check) statt bei jedem Upload neu -
    # spart unnötige Refresh-Versuche und macht Fehler früher sichtbar.
    drive_service = get_drive_service()

    print("Suche nach neuen Dateien zum Hochladen...")
    found = False
    # HEBELTRADER-State ist autoritativ und darf nur vom HEBELTRADER-Workflow
    # geschrieben werden. Der Hauptworkflow darf seine lokal synchronisierte
    # Kopie niemals wieder nach Drive hochladen und damit einen neueren Stand
    # (z.B. 166/26) überschreiben.
    upload_hebeltrader = os.getenv("UPLOAD_HEBELTRADER", "0").strip().lower() in {"1", "true", "yes"}
    skip_radar_upload = os.getenv("SKIP_TRADING_RADAR_UPLOAD", os.getenv("SKIP_AUSWERTUNG_UPLOAD", "0")).strip().lower() in {"1", "true", "yes"}
    radar_status = os.getenv("TRADING_RADAR_STATUS", "").strip()
    radar_final = os.getenv("TRADING_RADAR_FACHLICH_FINAL", "").strip()
    radar_report = os.getenv("TRADING_RADAR_DATEI", "").strip()
    report_check = os.getenv("TRADING_RADAR_REPORT_CHECK_OUTCOME", "").strip()
    verified_report = validierter_trading_radar_report(
        radar_status, radar_final, radar_report, report_check,
        skip_upload=skip_radar_upload,
    )
    if verified_report:
        filename = os.path.basename(verified_report)
        with open(verified_report, "r", encoding="utf-8-sig") as report_handle:
            report_text = report_handle.read()
        from trading_radar_five_part import FIVE_SECTION_NAMES, FIVE_HEADER_RE
        is_five_part = bool(FIVE_HEADER_RE.search(report_text))
        if is_five_part:
            annex_path = validierter_trading_radar_annex(verified_report)
            if not annex_path:
                print("Trading-Radar-Upload gesperrt: technische Anlage fehlt oder Integritäts-/Vollständigkeitsprüfung nicht bestanden.")
            else:
                print(f"Lade referenzierte technische Anlage '{os.path.basename(annex_path)}' hoch...")
                upload_file(annex_path, FOLDER_ID, drive_service)
                print(f"Lade verifizierten Trading-Radar-Bericht '{filename}' hoch...")
                upload_file(verified_report, FOLDER_ID, drive_service)
                found = True
        else:
            print(f"Lade verifizierten Legacy-Trading-Radar-Bericht '{filename}' hoch (Bestandskompatibilität)...")
            upload_file(verified_report, FOLDER_ID, drive_service)
            found = True
    else:
        print("Trading-Radar-Upload gesperrt: kein gültiger/verifizierter aktueller Bericht.")

    for filename in os.listdir('.'):
        # Scannt nach Performance, Setups (CSV) ODER Briefing (TXT) - "in" statt
        # "startswith", damit auch Trendwende_Setups(...).csv und
        # Trendwende_Briefing(...).txt erfasst werden (eigener Scanner, eigene
        # Dateien, siehe trendwende_scanner.py).
        if filename.startswith("Trade_Story_Setup_Rohuniversum(") and filename.endswith(".csv"):
            print(f"Lade '{filename}' hoch...")
            upload_file(filename, FOLDER_ID, drive_service)
            found = True
        elif filename.startswith("Trade_Story_Universum(") and filename.endswith(".json"):
            print(f"Lade '{filename}' hoch...")
            upload_file(filename, FOLDER_ID, drive_service)
            found = True
        elif filename.startswith("Trade_Story_Bitcoin(") and filename.endswith(".json"):
            print(f"Lade '{filename}' hoch...")
            upload_file(filename, FOLDER_ID, drive_service)
            found = True
        elif ("Performance" in filename or "Setups" in filename or "Langfrist_Bewertung" in filename) and filename.endswith(".csv"):
            print(f"Lade '{filename}' hoch...")
            upload_file(filename, FOLDER_ID, drive_service)
            found = True
        elif (filename.startswith("Einzel_Check_Aufstiege(") or
              filename.startswith("Einzel_Check_A_Meldungen(")) and filename.endswith(".txt"):
            # Einzel-Check-A-Informationen: echte B/C -> A-Aufstiege und
            # separate Meldung aller aktuellen A-Kandidaten.
            print(f"Lade '{filename}' hoch...")
            upload_file(filename, FOLDER_ID, drive_service)
            found = True
        elif filename == "einzel_check_historie.jsonl":
            # Persistente technische Tages-Snapshots des Einzel-Checks.
            # Sie liefern Gemini die bereits berechneten technischen Felder
            # auch für A-Kandidaten, die nicht aus HEBELTRADER stammen.
            print(f"Lade '{filename}' hoch...")
            upload_file(filename, FOLDER_ID, drive_service)
            found = True
        elif filename == "hebeltrader_einzel_check.json":
            # Persistenter HEBELTRADER-State: ausschließlich der dedizierte
            # HEBELTRADER-Workflow darf ihn nach Drive schreiben. Der Hauptlauf
            # lädt diesen State nur synchronisiert und darf ihn nicht zurück-
            # schreiben, weil seine lokale Kopie dadurch einen neueren Drive-
            # Stand überschreiben könnte.
            if upload_hebeltrader:
                print(f"Lade '{filename}' hoch...")
                upload_file(filename, FOLDER_ID, drive_service)
                found = True
            else:
                print(f"Überspringe '{filename}': HEBELTRADER-State wird nur vom dedizierten HEBELTRADER-Workflow hochgeladen.")
        elif filename == "einzel_check_beobachtung.json":
            # Persistente Beobachtungsliste des manuellen Einzel-Checks:
            # A/B/C und bereits beobachtete KEIN-KANDIDAT-Titel bleiben erhalten;
            # >45 Tage ohne A/B/C oder technische Ausschlüsse werden entfernt.
            print(f"Lade '{filename}' hoch...")
            upload_file(filename, FOLDER_ID, drive_service)
            found = True
        elif filename == "Gemini_Auswertung_Historie.txt":
            # Persistenter Langzeitkontext der Gemini-Auswertung.
            # Dieser wird erst nach einer erfolgreichen echten Gemini-Auswertung
            # lokal erzeugt und muss deshalb mit demselben Drive-Lauf dauerhaft
            # gespeichert werden. Der erste erfolgreiche Lauf legt die Historie
            # erstmals an; bei spaeteren Laeufen wird die neue rollierende Version
            # hochgeladen und die bisherige Version erst nach bestaetigtem Upload
            # entfernt (upload_file).
            print(f"Lade '{filename}' hoch...")
            upload_file(filename, FOLDER_ID, drive_service)
            found = True
        elif "Briefing" in filename and filename.endswith(".txt"):
            # Briefings bleiben unabhängig vom Gemini-Auswertungsstatus uploadbar.
            print(f"Lade '{filename}' hoch...")
            upload_file(filename, FOLDER_ID, drive_service)
            found = True

    if not found:
        print("Keine passenden Dateien zum Hochladen gefunden.")
