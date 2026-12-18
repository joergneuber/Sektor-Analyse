"""Send an independent email when the daily Trading-Radar workflow fails.

This notifier runs via workflow_run, so it is not gated by steps inside the
failed production workflow. It sends run metadata and attaches the failed-step
log; it never republishes a report or changes production state.
"""
from __future__ import annotations

import os
import smtplib
from email.message import EmailMessage
from pathlib import Path


def build_failure_message(env: dict[str, str] | None = None, log_path: str | Path | None = None) -> EmailMessage:
    env = dict(os.environ if env is None else env)
    required = ("SMTP_HOST", "SMTP_PORT", "SMTP_USER", "SMTP_PASSWORD", "MAIL_EMPFAENGER")
    missing = [key for key in required if not str(env.get(key, "")).strip()]
    if missing:
        raise RuntimeError("Fehlerbenachrichtigung nicht versendbar; fehlende SMTP-Konfiguration: " + ", ".join(missing))

    run_number = env.get("TRADING_RADAR_RUN_NUMBER", "unbekannt")
    run_id = env.get("TRADING_RADAR_RUN_ID", "unbekannt")
    workflow = env.get("TRADING_RADAR_WORKFLOW", "tägliche Analyse Sektoren")
    branch = env.get("TRADING_RADAR_BRANCH", "unbekannt")
    commit = env.get("TRADING_RADAR_HEAD_SHA", "unbekannt")
    conclusion = env.get("TRADING_RADAR_CONCLUSION", "failure")
    run_url = env.get("TRADING_RADAR_RUN_URL", "")

    message = EmailMessage()
    message["Subject"] = f"FEHLER: Trading-Radar Lauf #{run_number} ({conclusion})"
    message["From"] = env["SMTP_USER"]
    message["To"] = env["MAIL_EMPFAENGER"]
    message.set_content(
        "Der tägliche Trading-Radar-Workflow ist technisch fehlgeschlagen.\n\n"
        f"Workflow: {workflow}\n"
        f"Run: #{run_number} (ID {run_id})\n"
        f"Branch: {branch}\n"
        f"Commit: {commit}\n"
        f"Ergebnis: {conclusion}\n\n"
        "Dies ist eine technische Fehlerbenachrichtigung, keine Trading-Auswertung "
        "und keine Freigabe eines Berichts.\n"
        f"GitHub-Run und vollständige Protokolle: {run_url or 'URL nicht verfügbar'}\n"
    )

    path = Path(log_path) if log_path is not None else Path("trading_radar_failure.log")
    if path.is_file():
        data = path.read_bytes()
        # Keep the attachment bounded; the full log remains available in GitHub.
        if len(data) > 1_500_000:
            data = b"[Log attachment truncated to last 1.5 MB]\n" + data[-1_500_000:]
        message.add_attachment(
            data,
            maintype="text",
            subtype="plain",
            filename="trading_radar_failure.log",
        )
    return message


def send_failure_mail(env: dict[str, str] | None = None, log_path: str | Path | None = None) -> None:
    env = dict(os.environ if env is None else env)
    message = build_failure_message(env, log_path)
    host = env["SMTP_HOST"]
    port = int(env["SMTP_PORT"])
    with smtplib.SMTP(host, port, timeout=30) as smtp:
        smtp.starttls()
        smtp.login(env["SMTP_USER"], env["SMTP_PASSWORD"])
        smtp.send_message(message)


if __name__ == "__main__":
    send_failure_mail()
