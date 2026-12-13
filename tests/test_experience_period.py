"""Периоды опыта: валидация, сохранение, модерация и миграция старых данных."""
from datetime import date, timedelta
from pathlib import Path

import pytest
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.schemas import CredentialIn
from app.timezone import today
from .conftest import login
from .test_credential_documents import document_case, upload


WORK = {
    "kind": "experience", "title": "Руководитель направления", "organization": "Компания",
    "start_date": "2020-09-01", "end_date": "2023-06-01",
}


@pytest.mark.parametrize("changes, message", [
    ({"start_date": None}, "Укажите начало"),
    ({"end_date": None}, "Укажите окончание"),
    ({"is_current": True}, "дата окончания должна отсутствовать"),
    ({"end_date": "2019-01-01"}, "раньше начала"),
    ({"start_date": "1949-12-01"}, "от 1950 года"),
    ({"start_date": "bad-date"}, None),
    ({"end_date": "bad-date"}, None),
    ({"year": 2020}, "вместо года"),
    ({"kind": "education"}, "только для опыта"),
    ({"kind": "training"}, "только для опыта"),
    ({"kind": "education", "start_date": None, "end_date": None, "is_current": True}, "только для опыта"),
])
def test_invalid_period(changes, message):
    with pytest.raises(ValidationError) as error:
        CredentialIn(**(WORK | changes))
    if message:
        assert message in str(error.value)


@pytest.mark.parametrize("field", ["start_date", "end_date"])
def test_future_work_date_rejected(field):
    with pytest.raises(ValidationError, match="до текущей даты"):
        CredentialIn(**(WORK | {field: (today() + timedelta(days=1)).isoformat()}))


def test_same_month_and_current_month_are_allowed():
    month = today().replace(day=1)
    finished = CredentialIn(**(WORK | {"start_date": month, "end_date": month}))
    current = CredentialIn(**(WORK | {"start_date": month, "end_date": None, "is_current": True}))
    assert finished.end_date == current.start_date == month


@pytest.mark.parametrize("is_current", [False, True])
def test_work_period_lifecycle(base_url, document_case, anon, is_current):
    from app.db import engine

    specialist, profile_id, _ = document_case
    payload = WORK | {"is_current": is_current, "end_date": None if is_current else WORK["end_date"]}
    response = specialist.post("/api/me/credentials", payload)
    assert response.status_code == 201, response.text
    credential_id = response.json()["id"]
    assert response.json()["year"] is None
    assert upload(base_url, specialist, credential_id).status_code == 200

    with engine.connect() as conn:
        record = conn.execute(text("SELECT * FROM credentials WHERE id = :id"), {"id": credential_id}).mappings().one()
        assert record["start_date"] == date(2020, 9, 1)
        assert record["end_date"] == (None if is_current else date(2023, 6, 1))
        assert record["is_current"] is is_current
        assert record["year"] is None

    admin = login(base_url, "admin@demo.ru", "admin12345")
    profiles = [specialist.get("/api/me/profile").json()["profile"],
                admin.get(f"/api/admin/profiles/{profile_id}").json()]
    assert specialist.post("/api/me/profile/submit").status_code == 200
    version = admin.get(f"/api/admin/profiles/{profile_id}").json()["review_version"]
    assert admin.post(f"/api/admin/profiles/{profile_id}/review", {
        "decision": "verified", "checked_credentials": [credential_id], "review_version": version,
    }).status_code == 200
    public = anon.get(f"/api/specialists/{profile_id}")
    assert public.status_code == 200
    profiles.append(public.json())
    for profile in profiles:
        credential = next(c for c in profile["credentials"] if c["id"] == credential_id)
        for field in ("start_date", "end_date", "is_current"):
            assert credential[field] == payload[field]
        assert profile["experience_years"] == 5  # стаж по-прежнему ручной


def test_api_rejects_invalid_period_without_saving(document_case):
    specialist, _, _ = document_case
    before = specialist.get("/api/me/profile").json()["profile"]["credentials"]
    response = specialist.post("/api/me/credentials", WORK | {"end_date": "2019-01-01"})
    assert response.status_code == 422
    assert "раньше начала" in response.json()["detail"][0]["msg"]
    assert specialist.get("/api/me/profile").json()["profile"]["credentials"] == before


def test_period_migration_preserves_legacy_years_and_enforces_consistency(base_url):
    from app.db import engine

    migration = (Path(__file__).resolve().parents[1] / "db/migrations/005_experience_period.sql").read_text()
    with engine.begin() as conn:
        conn.exec_driver_sql("""CREATE TEMP TABLE credentials (
            id bigint, kind varchar(20), title text, year smallint
        ) ON COMMIT DROP""")
        conn.exec_driver_sql("""INSERT INTO credentials VALUES
            (1, 'education', 'Диплом', 2010), (2, 'experience', 'Работа', 2015)""")
        for _ in range(2):
            conn.exec_driver_sql(migration)
        old = conn.exec_driver_sql("SELECT * FROM credentials ORDER BY id").mappings().all()
        assert [r["year"] for r in old] == [2010, 2015]
        assert all(r["start_date"] is None and r["end_date"] is None and not r["is_current"] for r in old)
        conn.exec_driver_sql("""INSERT INTO credentials (id, kind, start_date, is_current)
            VALUES (3, 'experience', '2020-09-01', true)""")
        conn.exec_driver_sql("""INSERT INTO credentials (id, kind, start_date, end_date)
            VALUES (4, 'experience', '2020-09-01', '2023-06-01')""")
        for values in [
            "('experience', NULL, '2020-01-01', '2019-01-01', false)",
            "('experience', NULL, '2020-01-01', '2021-01-01', true)",
            "('experience', NULL, NULL, NULL, true)",
            "('experience', NULL, '2020-01-01', NULL, false)",
            "('education', NULL, '2020-01-01', NULL, true)",
            "('experience', 2020, '2020-01-01', NULL, true)",
        ]:
            with pytest.raises(IntegrityError), conn.begin_nested():
                conn.exec_driver_sql("INSERT INTO credentials (kind, year, start_date, end_date, is_current) VALUES " + values)
