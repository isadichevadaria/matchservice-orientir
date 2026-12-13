"""SMTP-проверки без сетевых запросов и без обращения к базе данных."""
import smtplib
import ssl
from unittest.mock import MagicMock

import pytest

from app import config, notifications


@pytest.fixture
def smtp_setup(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "SMTP_HOST", "smtp.example.com")
    monkeypatch.setattr(config, "SMTP_PORT", 587)
    monkeypatch.setattr(config, "SMTP_USER", "sender@example.com")
    monkeypatch.setattr(config, "SMTP_PASSWORD", "test-app-password")
    path = tmp_path / "notifications.log"
    monkeypatch.setattr(config, "NOTIFY_LOG", str(path))
    smtp = MagicMock()
    monkeypatch.setattr(notifications.smtplib, "SMTP", smtp)
    return smtp, path


def test_sends_with_verified_tls_and_configured_sender(smtp_setup):
    smtp, path = smtp_setup
    notifications.send("recipient@example.com", "Тема", "Текст письма")
    smtp.assert_called_once_with("smtp.example.com", 587, timeout=10)
    connection = smtp.return_value.__enter__.return_value
    context = connection.starttls.call_args.kwargs["context"]
    assert context.check_hostname
    assert context.verify_mode == ssl.CERT_REQUIRED
    connection.login.assert_called_once_with("sender@example.com", "test-app-password")
    message = connection.send_message.call_args.args[0]
    assert message["From"] == "sender@example.com"
    assert message["To"] == "recipient@example.com"
    assert message["Subject"] == "Тема"
    assert message["Reply-To"] is None
    assert message.get_content().strip() == "Текст письма"
    assert not path.exists()


def test_support_reply_goes_to_registered_user(smtp_setup, monkeypatch):
    from app.routers.auth import support
    from app.schemas import SupportIn

    smtp, _ = smtp_setup
    monkeypatch.setattr(config, "ADMIN_EMAIL", "admin@example.com")
    result = support(
        SupportIn(subject="Вопрос", message="Помогите с записью"),
        user={"full_name": "Анна Смирнова", "email": "anna@example.com"},
    )
    assert result == {"status": "accepted"}
    message = smtp.return_value.__enter__.return_value.send_message.call_args.args[0]
    assert message["From"] == "sender@example.com"
    assert message["To"] == "admin@example.com"
    assert message["Reply-To"] == "anna@example.com"


def test_reply_address_is_preserved_when_mail_is_logged(smtp_setup, monkeypatch):
    _, path = smtp_setup
    monkeypatch.setattr(config, "SMTP_PASSWORD", "")
    notifications.send("admin@example.com", "Тема", "Текст", reply_to="anna@example.com")
    assert "reply_to=anna@example.com" in path.read_text(encoding="utf-8")


def test_missing_password_uses_log_without_connecting(smtp_setup, monkeypatch):
    smtp, path = smtp_setup
    monkeypatch.setattr(config, "SMTP_PASSWORD", "")
    notifications.send("recipient@example.com", "Тема", "Текст")
    smtp.assert_not_called()
    assert "recipient@example.com" in path.read_text(encoding="utf-8")


@pytest.mark.parametrize("error", [
    smtplib.SMTPAuthenticationError(535, b"Authentication failed"),
    smtplib.SMTPNotSupportedError("STARTTLS not supported"),
    OSError("Connection failed"),
])
def test_smtp_error_preserves_notification_in_log(smtp_setup, error):
    smtp, path = smtp_setup
    smtp.return_value.__enter__.return_value.starttls.side_effect = error
    notifications.send("recipient@example.com", "Тема", "Текст")
    content = path.read_text(encoding="utf-8")
    assert "Тема | Текст" in content
    assert "test-app-password" not in content
