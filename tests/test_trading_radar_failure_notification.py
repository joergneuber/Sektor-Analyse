from email.message import EmailMessage
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import send_trading_radar_failure_mail as notifier


def _env():
    return {
        "SMTP_HOST": "smtp.example.test",
        "SMTP_PORT": "587",
        "SMTP_USER": "sender@example.test",
        "SMTP_PASSWORD": "test-secret",
        "MAIL_EMPFAENGER": "recipient@example.test",
        "TRADING_RADAR_RUN_ID": "50312860396",
        "TRADING_RADAR_RUN_NUMBER": "1432",
        "TRADING_RADAR_WORKFLOW": "tägliche Analyse Sektoren",
        "TRADING_RADAR_BRANCH": "main",
        "TRADING_RADAR_HEAD_SHA": "abc123",
        "TRADING_RADAR_CONCLUSION": "failure",
        "TRADING_RADAR_RUN_URL": "https://github.com/joergneuber/Sektor-Analyse/actions/runs/50312860396",
    }


def test_failure_mail_contains_run_metadata_and_log_attachment(tmp_path):
    log = tmp_path / "failure.log"
    log.write_text("NameError: eingabedateien is not defined", encoding="utf-8")
    message = notifier.build_failure_message(_env(), log)

    assert isinstance(message, EmailMessage)
    assert message["Subject"] == "FEHLER: Trading-Radar Lauf #1432 (failure)"
    assert "Commit: abc123" in message.get_body().get_content()
    assert "NICHT_FINAL" not in message.get_body().get_content()
    attachments = list(message.iter_attachments())
    assert len(attachments) == 1
    assert attachments[0].get_filename() == "trading_radar_failure.log"
    assert "NameError" in attachments[0].get_content()


def test_failure_mail_refuses_missing_smtp_configuration(tmp_path):
    env = _env()
    env["SMTP_PASSWORD"] = ""
    try:
        notifier.build_failure_message(env, tmp_path / "missing.log")
    except RuntimeError as exc:
        assert "SMTP_PASSWORD" in str(exc)
    else:
        raise AssertionError("missing SMTP password must fail closed")


def test_failure_notification_workflow_runs_after_main_failure_without_duplicate_mail():
    workflow = (Path(__file__).resolve().parents[1] / ".github/workflows/trading_radar_failure_notification.yml").read_text(encoding="utf-8")
    assert 'workflows: ["tägliche Analyse Sektoren"]' in workflow
    assert "github.event.workflow_run.conclusion == 'failure'" in workflow
    assert "TRADING_RADAR_EXISTING_MAIL_SENT=true" in workflow
    assert "env.TRADING_RADAR_EXISTING_MAIL_SENT != 'true'" in workflow


def test_send_failure_mail_uses_authenticated_starttls_without_network(monkeypatch, tmp_path):
    calls = []

    class FakeSMTP:
        def __init__(self, host, port, timeout):
            calls.append(("connect", host, port, timeout))

        def __enter__(self):
            return self

        def __exit__(self, *args):
            calls.append(("close",))

        def starttls(self):
            calls.append(("starttls",))

        def login(self, user, password):
            calls.append(("login", user, password))

        def send_message(self, message):
            calls.append(("send", message["To"], message["Subject"]))

    monkeypatch.setattr(notifier.smtplib, "SMTP", FakeSMTP)
    notifier.send_failure_mail(_env(), tmp_path / "not-present.log")

    assert calls[0] == ("connect", "smtp.example.test", 587, 30)
    assert ("starttls",) in calls
    assert ("login", "sender@example.test", "test-secret") in calls
    assert any(call[0] == "send" and call[1] == "recipient@example.test" for call in calls)
