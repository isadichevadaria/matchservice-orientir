"""Уведомления участникам через внешний почтовый сервис (рисунок 10).
Если SMTP не настроен (тестовый стенд), письма записываются в журнал."""
import logging
import smtplib
import ssl
from email.message import EmailMessage

from . import config
from .timezone import now

try:  # набор корневых сертификатов certifi не зависит от хранилища ОС (Windows, Docker)
    import certifi
except ImportError:  # pragma: no cover
    certifi = None

log = logging.getLogger("notifications")


def tls_context() -> ssl.SSLContext:
    """Контекст TLS с проверкой сертификата и имени сервера."""
    return ssl.create_default_context(cafile=certifi.where() if certifi else None)


def send(to: str, subject: str, body: str, *, reply_to: str | None = None) -> None:
    if config.SMTP_HOST and config.SMTP_USER and config.SMTP_PASSWORD:
        msg = EmailMessage()
        msg["From"], msg["To"], msg["Subject"] = config.SMTP_USER, to, subject
        if reply_to:
            msg["Reply-To"] = reply_to
        msg.set_content(body)
        try:
            with smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT, timeout=10) as s:
                s.starttls(context=tls_context())
                s.login(config.SMTP_USER, config.SMTP_PASSWORD)
                s.send_message(msg)
            return
        except (OSError, smtplib.SMTPException) as exc:  # сбой почты не должен отменять заявку
            log.warning("SMTP error: %s", exc)
    elif config.SMTP_HOST:
        log.warning("SMTP_USER или SMTP_PASSWORD не заданы; уведомление записано в журнал")
    with open(config.NOTIFY_LOG, "a", encoding="utf-8") as f:
        reply = f" | reply_to={reply_to}" if reply_to else ""
        f.write(f"{now():%Y-%m-%d %H:%M:%S} МСК | to={to}{reply} | {subject} | {body}\n")
