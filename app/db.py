"""Подключение к PostgreSQL через SQLAlchemy Core.
Каждый HTTP-запрос выполняется в одной транзакции: при исключении
изменения откатываются (требование надежности, таблица 7)."""
from collections.abc import Iterator
from pathlib import Path

from sqlalchemy import create_engine, text, Connection

from . import config

# Сеанс СУБД работает в московском времени: даты слотов и периоды анкеты
# сравниваются в той же шкале, что и на сервере и в веб-клиенте.
engine = create_engine(config.DATABASE_URL, pool_pre_ping=True,
                       connect_args={"options": "-c timezone=Europe/Moscow"})


def get_db() -> Iterator[Connection]:
    """Транзакция запроса; подключать через Depends(get_db, scope="function").

    Фиксация или откат выполняются до отправки ответа клиенту, чтобы следующий
    запрос видел сохраненные изменения и ошибки фиксации не скрывались за 2xx.
    """
    with engine.begin() as conn:
        yield conn


def rows(conn: Connection, sql: str, **params) -> list[dict]:
    return [dict(r) for r in conn.execute(text(sql), params).mappings().all()]


def row(conn: Connection, sql: str, **params) -> dict | None:
    r = conn.execute(text(sql), params).mappings().first()
    return dict(r) if r else None


def scalar(conn: Connection, sql: str, **params):
    return conn.execute(text(sql), params).scalar()


def execute(conn: Connection, sql: str, **params) -> int:
    return conn.execute(text(sql), params).rowcount


def init_schema() -> None:
    """Создает таблицы по скрипту db/schema.sql (физическая модель)."""
    ddl = (Path(__file__).resolve().parent.parent / "db" / "schema.sql").read_text(encoding="utf-8")
    with engine.begin() as conn:
        conn.exec_driver_sql(ddl)
