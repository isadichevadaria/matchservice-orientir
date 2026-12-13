"""Конфигурация сервиса. Параметры алгоритма вынесены сюда
(требование сопровождаемости, таблица 7) и переопределяются переменными окружения."""
import os
from pathlib import Path

from dotenv import load_dotenv

# Переменные окружения (в том числе из Docker) имеют приоритет над .env.
load_dotenv(Path(__file__).resolve().parent.parent / ".env", override=False)


def _int(name: str, default: int) -> int:
    return int(os.getenv(name, default))


DATABASE_URL = os.getenv("DATABASE_URL", "postgresql+psycopg://postgres:postgres@localhost:5432/matching")
SECRET_KEY = os.getenv("SECRET_KEY", "change-me-in-production")
TOKEN_TTL_HOURS = _int("TOKEN_TTL_HOURS", 12)

# Параметры алгоритма подбора (параграф 2.2)
TOP_N = _int("MATCH_TOP_N", 5)                    # число кандидатов в подборке, N
HORIZON_DAYS = _int("MATCH_HORIZON_DAYS", 14)     # горизонт планирования T, формула (6)
REFERENCE_EXPERIENCE = _int("MATCH_E_REF", 10)    # эталонный стаж e_ref, формула (4)

# Период анкеты и показ слотов в профиле используют одну и ту же границу
MAX_PERIOD_DAYS = _int("MATCH_MAX_PERIOD_DAYS", 60)

# Очные консультации проводятся только в Москве (бизнес-правило сервиса)
OFFLINE_CITY = "Москва"

# Порядок критериев по умолчанию: x1, x2, x3, x5, x4
DEFAULT_ORDER = ["directions", "extras", "experience", "availability", "price"]

ADMIN_EMAIL = os.getenv("ADMIN_EMAIL", "admin@demo.ru")
NOTIFY_LOG = os.getenv("NOTIFY_LOG", "notifications.log")
SMTP_HOST = os.getenv("SMTP_HOST", "").strip()
SMTP_PORT = _int("SMTP_PORT", 587)
SMTP_USER = os.getenv("SMTP_USER", "").strip()
SMTP_PASSWORD = os.getenv("SMTP_PASSWORD", "")

QUALIFICATION_UPLOAD_DIR = Path(os.getenv(
    "QUALIFICATION_UPLOAD_DIR",
    str(Path(__file__).resolve().parent.parent / "uploads" / "qualifications"),
))
QUALIFICATION_MAX_BYTES = 10 * 1024 * 1024
