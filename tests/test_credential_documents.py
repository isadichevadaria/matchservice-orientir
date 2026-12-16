"""Загрузка, разграничение доступа и модерация вложений через реальное API."""
from io import BytesIO
from pathlib import Path
from uuid import uuid4

from PIL import Image
import pytest
import requests
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from .conftest import login


def image_bytes(fmt="PNG"):
    data = BytesIO()
    Image.new("RGB", (4, 4), "white").save(data, format=fmt)
    return data.getvalue()


@pytest.fixture
def document_case(base_url):
    email = f"document-{uuid4().hex}@test.ru"
    result = requests.post(base_url + "/api/auth/register", json={
        "email": email, "password": "secret123", "role": "specialist",
        "full_name": "Специалист с документом", "consent": True,
    }, timeout=10)
    assert result.status_code == 201
    specialist = login(base_url, email, "secret123")
    profile = specialist.put("/api/me/profile", {
        "specialist_type": "mentor", "experience_years": 5, "price": 3000,
        "session_format": "online", "direction_ids": [],
    }).json()["profile"]
    credential = specialist.post("/api/me/credentials", {
        "kind": "education", "title": "Диплом", "organization": "Университет", "year": 2020,
    }).json()
    return specialist, profile["id"], credential["id"]


def upload(base_url, specialist, credential_id, content=None, name="diploma.png"):
    return requests.post(base_url + f"/api/me/credentials/{credential_id}/document",
                         headers=specialist._h(),
                         files={"file": (name, image_bytes() if content is None else content, "application/octet-stream")},
                         timeout=10)


def test_document_lifecycle_and_permissions(base_url, document_case, new_client, anon, qualification_upload_dir):
    specialist, profile_id, credential_id = document_case
    seeded = set(qualification_upload_dir.iterdir())     # документы тестовых данных db/seed.py

    def own_files():
        return set(qualification_upload_dir.iterdir()) - seeded
    content = image_bytes()
    assert upload(base_url, specialist, credential_id, content, "../../диплом.png").status_code == 200
    initial_files = own_files()
    assert len(initial_files) == 1
    path = f"/api/credentials/{credential_id}/document"
    downloaded = specialist.get(path)
    assert downloaded.status_code == 200 and downloaded.content == content
    assert downloaded.headers["content-type"] == "image/png"
    assert downloaded.headers["cache-control"] == "no-store"
    assert "attachment" in downloaded.headers["content-disposition"]
    assert anon.get(path).status_code == 401
    client = new_client()
    assert client.get(path).status_code == 404
    assert upload(base_url, client, credential_id).status_code == 403
    admin = login(base_url, "admin@demo.ru", "admin12345")
    assert admin.get(path).content == content
    profile = specialist.get("/api/me/profile").json()["profile"]
    c = profile["credentials"][0]
    assert c["file_name"] == "диплом.png" and "file_key" not in c
    assert specialist.post("/api/me/profile/submit").status_code == 200
    review = f"/api/admin/profiles/{profile_id}/review"
    viewed = admin.get(f"/api/admin/profiles/{profile_id}").json()
    # Замена файла с теми же именем и содержимым тоже требует повторного просмотра.
    assert upload(base_url, specialist, credential_id, content, "диплом.png").status_code == 200
    assert all(not file.exists() for file in initial_files)
    initial_files = own_files()
    assert len(initial_files) == 1
    stale = admin.post(review, {"decision": "verified", "checked_credentials": [credential_id],
                                "review_version": viewed["review_version"]})
    assert stale.status_code == 409, stale.text
    assert "Профиль изменился после открытия" in stale.json()["detail"]
    current = admin.get(f"/api/admin/profiles/{profile_id}").json()
    assert current["verification_status"] == "pending"
    assert current["review_version"] != viewed["review_version"]
    assert admin.post(review, {"decision": "verified", "checked_credentials": [credential_id],
                               "review_version": current["review_version"]}).status_code == 200
    public = anon.get(f"/api/specialists/{profile_id}").json()
    assert all(not any(key.startswith("file_") for key in c) for c in public["credentials"])

    replacement = image_bytes("JPEG")
    assert upload(base_url, specialist, credential_id, replacement, "new.jpg").status_code == 200
    assert all(not file.exists() for file in initial_files)
    assert len(own_files()) == 1
    profile = specialist.get("/api/me/profile").json()["profile"]
    assert profile["verification_status"] == "pending"
    assert profile["credentials"][0]["is_checked"] is False
    assert specialist.get(path).content == replacement
    assert requests.delete(base_url + f"/api/me/credentials/{credential_id}/document",
                           headers=specialist._h(), timeout=10).status_code == 204
    assert specialist.get(path).status_code == 404
    assert not own_files()
    # без единого документа профиль снимается с проверки
    assert specialist.get("/api/me/profile").json()["profile"]["verification_status"] == "draft"
    assert upload(base_url, specialist, credential_id).status_code == 200
    assert requests.delete(base_url + f"/api/me/credentials/{credential_id}",
                           headers=specialist._h(), timeout=10).status_code == 204
    assert admin.get(path).status_code == 404
    assert not own_files()


@pytest.mark.parametrize("name, content, code", [
    ("fake.pdf", b"<html>not a PDF</html>", 400),
    ("empty.pdf", b"", 400),
    ("script.html", b"<script>alert(1)</script>", 400),
    ("fake.png", b"\x89PNG\r\n\x1a\ninvalid", 400),
    ("large.pdf", b"x" * (10 * 1024 * 1024 + 1), 413),
])
def test_invalid_document_does_not_replace_existing(base_url, document_case, name, content, code):
    specialist, _, credential_id = document_case
    original = image_bytes()
    assert upload(base_url, specialist, credential_id, original).status_code == 200
    assert upload(base_url, specialist, credential_id, content, name).status_code == code
    assert specialist.get(f"/api/credentials/{credential_id}/document").content == original


def test_other_specialist_cannot_access_document(base_url, document_case):
    specialist, _, credential_id = document_case
    assert upload(base_url, specialist, credential_id).status_code == 200
    other = login(base_url, "mentor1@demo.ru", "demo12345")
    assert other.get(f"/api/credentials/{credential_id}/document").status_code == 404
    assert upload(base_url, other, credential_id).status_code == 404
    assert requests.delete(base_url + f"/api/me/credentials/{credential_id}/document",
                           headers=other._h(), timeout=10).status_code == 404


def test_accepts_real_pdf(base_url, document_case):
    specialist, _, credential_id = document_case
    content = image_bytes("PDF")
    assert upload(base_url, specialist, credential_id, content, "diploma.pdf").status_code == 200
    assert specialist.get(f"/api/credentials/{credential_id}/document").content == content


def test_submission_requires_own_document(base_url, document_case):
    specialist, _, credential_id = document_case
    response = specialist.post("/api/me/profile/submit")
    assert response.status_code == 400
    assert "Прикрепите хотя бы один документ" in response.json()["detail"]
    assert specialist.get("/api/me/profile").json()["profile"]["verification_status"] == "draft"
    assert upload(base_url, specialist, credential_id).status_code == 200
    assert specialist.post("/api/me/profile/submit").status_code == 200
    assert requests.delete(base_url + f"/api/me/credentials/{credential_id}/document",
                           headers=specialist._h(), timeout=10).status_code == 204
    assert specialist.post("/api/me/profile/submit").status_code == 400


def test_submission_rejects_missing_file_in_storage(base_url, document_case, qualification_upload_dir):
    from app.db import engine
    specialist, _, credential_id = document_case
    assert upload(base_url, specialist, credential_id).status_code == 200
    with engine.begin() as conn:
        key = conn.execute(text("SELECT file_key FROM credentials WHERE id = :id"), {"id": credential_id}).scalar()
    (qualification_upload_dir / key).unlink()
    assert specialist.post("/api/me/profile/submit").status_code == 400


def test_migration_preserves_existing_data(base_url):
    from app.db import engine
    from db.migrate import migrate
    with engine.begin() as conn:
        before = conn.execute(text("SELECT count(*) FROM credentials")).scalar()
    migrate()
    migrate()
    with engine.begin() as conn:
        assert conn.execute(text("SELECT count(*) FROM credentials")).scalar() == before

        # Временная таблица воспроизводит схему, в которой слот был уникален всегда.
        conn.exec_driver_sql(
            "CREATE TEMP TABLE applications (id bigint PRIMARY KEY, slot_id bigint UNIQUE, "
            "status varchar(20)) ON COMMIT DROP"
        )
        conn.exec_driver_sql("INSERT INTO applications VALUES (1, 42, 'cancelled')")
        migration = (
            Path(__file__).resolve().parents[1] / "db/migrations/004_active_slot_uniqueness.sql"
        ).read_text(encoding="utf-8")
        for _ in range(2):
            conn.exec_driver_sql(migration, execution_options={"no_parameters": True})

        conn.exec_driver_sql("INSERT INTO applications VALUES (2, 42, 'new')")
        assert conn.exec_driver_sql("SELECT id FROM applications ORDER BY id").scalars().all() == [1, 2]
        with pytest.raises(IntegrityError), conn.begin_nested():
            conn.exec_driver_sql("INSERT INTO applications VALUES (3, 42, 'accepted')")

    with engine.begin() as conn:
        _check_normalization_migration(conn)

    with engine.begin() as conn:
        _check_direction_categories_migration(conn)


def _check_direction_categories_migration(conn):
    migration = (Path(__file__).resolve().parents[1] / "db/migrations/007_direction_categories.sql").read_text()
    # Отдельная схема позволяет проверить создание нового справочника и не менять таблицы сервиса.
    with conn.begin_nested() as isolated:
        schema = "migration_directions_" + uuid4().hex
        conn.exec_driver_sql(f"CREATE SCHEMA {schema}")
        conn.exec_driver_sql(f"SET LOCAL search_path TO {schema}")
        conn.exec_driver_sql("""
            CREATE TABLE directions (
                id bigserial PRIMARY KEY,
                specialist_type varchar(20) NOT NULL CHECK (specialist_type IN ('psychologist', 'mentor')),
                category varchar(30) NOT NULL CHECK (category IN ('topic', 'method', 'area', 'technology', 'goal')),
                name varchar(150) NOT NULL UNIQUE
            );
            CREATE TABLE saved_direction_links (direction_id bigint REFERENCES directions(id));
            INSERT INTO directions (specialist_type, category, name) VALUES
                ('psychologist', 'topic', 'Выгорание'), ('psychologist', 'method', 'КПТ'),
                ('mentor', 'area', 'Разработка'), ('mentor', 'technology', 'Python'),
                ('mentor', 'goal', 'Смена профессии');
            INSERT INTO saved_direction_links VALUES (1), (2), (5);
        """)
        before = conn.exec_driver_sql("SELECT id, specialist_type, category, name FROM directions ORDER BY id").all()
        for update, message in [
            ("UPDATE directions SET specialist_type = 'mentor' WHERE category = 'method'", "не соответствует категории"),
            ("UPDATE directions SET category = 'unknown' WHERE id = 1", "неизвестная категория"),
        ]:
            with conn.begin_nested() as trial:
                conn.exec_driver_sql("ALTER TABLE directions DROP CONSTRAINT directions_category_check")
                conn.exec_driver_sql(update)
                with pytest.raises(IntegrityError, match=message), conn.begin_nested():
                    conn.exec_driver_sql(migration, execution_options={"no_parameters": True})
                trial.rollback()

        for _ in range(2):
            conn.exec_driver_sql(migration, execution_options={"no_parameters": True})
            current = conn.exec_driver_sql("""SELECT d.id, dc.specialist_type, d.category, d.name
                FROM directions d JOIN direction_categories dc ON dc.category = d.category ORDER BY d.id""").all()
            assert current == before
            assert conn.exec_driver_sql("SELECT count(*) FROM direction_categories").scalar() == 5
            assert conn.exec_driver_sql("SELECT direction_id FROM saved_direction_links ORDER BY direction_id").scalars().all() == [1, 2, 5]
        assert set(conn.exec_driver_sql("SELECT * FROM directions LIMIT 0").keys()) == {'id', 'category', 'name'}

        with conn.begin_nested() as trial:
            conn.exec_driver_sql("UPDATE direction_categories SET specialist_type = 'mentor' WHERE category = 'topic'")
            with pytest.raises(IntegrityError, match="неподходящим типом"), conn.begin_nested():
                conn.exec_driver_sql(migration, execution_options={"no_parameters": True})
            trial.rollback()
        with pytest.raises(IntegrityError), conn.begin_nested():
            conn.exec_driver_sql("INSERT INTO directions (category, name) VALUES ('unknown', 'Неизвестная категория')")
        with pytest.raises(IntegrityError), conn.begin_nested():
            conn.exec_driver_sql("DELETE FROM direction_categories WHERE category = 'topic'")
        next_id = conn.exec_driver_sql("INSERT INTO directions (category, name) VALUES ('area', 'Новое направление') RETURNING id").scalar()
        assert next_id > max(r[0] for r in before)
        isolated.rollback()


def _check_normalization_migration(conn):
    migration = (Path(__file__).resolve().parents[1] / "db/migrations/006_normalize_schema.sql").read_text()
    # Временные таблицы воспроизводят старую структуру, не затрагивая данные сервиса.
    conn.exec_driver_sql("""
        CREATE TEMP TABLE availability_slots (id bigint PRIMARY KEY, specialist_id bigint NOT NULL) ON COMMIT DROP;
        CREATE TEMP TABLE applications (
            id bigint PRIMARY KEY, request_id bigint, specialist_id bigint NOT NULL,
            slot_id bigint NOT NULL REFERENCES availability_slots(id), status varchar(20)
        ) ON COMMIT DROP;
        CREATE INDEX ix_applications_spec ON applications (specialist_id, status);
        CREATE TEMP TABLE directions (id bigint PRIMARY KEY, category varchar(30)) ON COMMIT DROP;
        CREATE TEMP TABLE request_directions (
            request_id bigint, direction_id bigint REFERENCES directions(id), is_primary boolean NOT NULL,
            PRIMARY KEY (request_id, direction_id)
        ) ON COMMIT DROP;
        CREATE TEMP TABLE credentials (
            id bigint PRIMARY KEY, kind varchar(20) NOT NULL, title text, year smallint,
            start_date date, end_date date, is_current boolean NOT NULL DEFAULT false,
            file_name text, file_key text, file_type text, file_size integer,
            CONSTRAINT ck_credentials_work_period CHECK (
                (start_date IS NULL AND end_date IS NULL AND NOT is_current)
                OR (kind = 'experience' AND year IS NULL AND start_date IS NOT NULL
                    AND ((is_current AND end_date IS NULL)
                         OR (NOT is_current AND end_date IS NOT NULL AND end_date >= start_date)))
            )
        ) ON COMMIT DROP;
        INSERT INTO availability_slots VALUES (11, 21), (12, 22);
        INSERT INTO applications VALUES (1, 31, 21, 11, 'accepted'), (2, 32, 22, 12, 'new');
        INSERT INTO directions VALUES (41, 'topic'), (42, 'method'), (43, 'technology'), (44, 'goal');
        INSERT INTO request_directions VALUES (31, 41, true), (31, 42, false), (32, 43, true), (32, 44, false);
        INSERT INTO credentials (id, kind, title, year, start_date, end_date, is_current,
                                 file_name, file_key, file_type, file_size) VALUES
            (1, 'education', 'Диплом', 2010, NULL, NULL, false,
             'диплом.pdf', 'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.pdf', 'application/pdf', 123),
            (2, 'experience', 'Текущая работа', NULL, '2020-01-01', NULL, true, NULL, NULL, NULL, NULL),
            (3, 'experience', 'Прошлая работа', NULL, '2017-01-01', '2019-01-01', false, NULL, NULL, NULL, NULL),
            (4, 'experience', 'Старая запись с годом', 2015, NULL, NULL, false, NULL, NULL, NULL, NULL);
    """)
    for update, message, drop_period_check in [
        ("UPDATE applications SET specialist_id = 22 WHERE id = 1", "владельцем слота", False),
        ("UPDATE request_directions SET is_primary = false WHERE direction_id = 41", "категорией", False),
        ("UPDATE credentials SET is_current = false WHERE id = 2", "датами периода", True),
        ("UPDATE credentials SET end_date = '2016-01-01' WHERE id = 3", "некорректный период", True),
    ]:
        with conn.begin_nested() as trial:
            if drop_period_check:
                conn.exec_driver_sql("ALTER TABLE credentials DROP CONSTRAINT ck_credentials_work_period")
            conn.exec_driver_sql(update)
            with pytest.raises(IntegrityError, match=message), conn.begin_nested():
                conn.exec_driver_sql(migration, execution_options={"no_parameters": True})
            trial.rollback()

    queries = [
        "SELECT id, request_id, slot_id, status FROM applications ORDER BY id",
        "SELECT request_id, direction_id FROM request_directions ORDER BY request_id, direction_id",
        "SELECT id, kind, title, year, start_date, end_date, file_name, file_key, file_type, file_size "
        "FROM credentials ORDER BY id",
    ]
    before = [conn.exec_driver_sql(query).all() for query in queries]
    for _ in range(2):
        conn.exec_driver_sql(migration, execution_options={"no_parameters": True})
        assert [conn.exec_driver_sql(query).all() for query in queries] == before
    for table, removed in [
        ("applications", "specialist_id"), ("request_directions", "is_primary"), ("credentials", "is_current"),
    ]:
        assert removed not in conn.exec_driver_sql(f"SELECT * FROM {table} LIMIT 0").keys()
    with pytest.raises(IntegrityError), conn.begin_nested():
        conn.exec_driver_sql("INSERT INTO credentials (id, kind, start_date) VALUES (5, 'education', '2020-01-01')")
    conn.exec_driver_sql("DELETE FROM availability_slots WHERE id = 11")
    assert conn.exec_driver_sql("SELECT id FROM applications ORDER BY id").scalars().all() == [2]


def test_migration_upgrades_old_credentials_table(base_url):
    from app.db import engine
    sql = (Path(__file__).resolve().parent.parent / "db/migrations/001_credential_documents.sql").read_text()
    with engine.begin() as conn:
        # Временная таблица скрывает настоящую только в этом соединении.
        conn.exec_driver_sql("CREATE TEMP TABLE credentials (id bigint, title text) ON COMMIT DROP")
        conn.exec_driver_sql("INSERT INTO credentials VALUES (1, 'Существующий диплом')")
        conn.exec_driver_sql(sql)
        record = conn.execute(text("SELECT * FROM credentials")).mappings().one()
        assert record["title"] == "Существующий диплом"
        assert all(record[key] is None for key in ["file_name", "file_key", "file_type", "file_size"])
