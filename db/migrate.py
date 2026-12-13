"""Обновление существующей базы без пересоздания таблиц: python -m db.migrate."""
from pathlib import Path

from app.db import engine


def migrate():
    with engine.begin() as conn:
        for path in sorted((Path(__file__).parent / "migrations").glob("*.sql")):
            conn.exec_driver_sql(
                path.read_text(encoding="utf-8"),
                execution_options={"no_parameters": True},
            )
    print("Миграции применены. Существующие данные сохранены.")


if __name__ == "__main__":
    migrate()
