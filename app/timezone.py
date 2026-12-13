"""Единая шкала времени сервиса: московское время (Europe/Moscow, UTC+3).

В базе данных моменты времени хранятся как timestamptz, поэтому значение
не зависит от часового пояса сервера, контейнера или браузера."""
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

MSK = ZoneInfo("Europe/Moscow")


def now() -> datetime:
    return datetime.now(MSK)


def today() -> date:
    return now().date()


def to_msk(value: datetime) -> datetime:
    """Время без пояса считается московским, время с поясом переводится в МСК."""
    return value.replace(tzinfo=MSK) if value.tzinfo is None else value.astimezone(MSK)


def day_start(day: date) -> datetime:
    return datetime.combine(day, time.min, tzinfo=MSK)


def day_end(day: date) -> datetime:
    """Начало следующих суток: граница периода [day_start; day_end)."""
    return day_start(day + timedelta(days=1))
