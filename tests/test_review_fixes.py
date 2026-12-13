"""Сценарий записи: клиент выбирает формат -> специалист принимает заявку ->
клиент подтверждает демонстрационную оплату -> онлайн: ссылка, очно: адрес."""
import ssl
import threading
import time
from datetime import timedelta
from unittest.mock import MagicMock

import pytest
import requests
from sqlalchemy import text

from .conftest import login
from .test_credential_documents import image_bytes, upload

MSK_OFFSET = "+03:00"


def msk_today():
    from app.timezone import today
    return today()


def slot_time(days, hour=12):
    return f"{msk_today() + timedelta(days=days)}T{hour:02d}:00:00"


@pytest.fixture
def make_specialist(base_url):
    """Новый проверенный ментор с уникальным направлением и слотами через заданное число дней."""
    admin = login(base_url, "admin@demo.ru", "admin12345")

    def make(session_format="online", slot_days=(3,), district=None, metro=None):
        tag = time.time_ns()
        direction = admin.post("/api/admin/directions", {"specialist_type": "mentor", "category": "area",
                                                         "name": f"Направление проверки {tag}"}).json()
        email = f"spec{tag}@test.ru"
        assert requests.post(base_url + "/api/auth/register", json={
            "email": email, "password": "secret123", "full_name": f"Специалист {tag}",
            "role": "specialist", "consent": True}, timeout=10).status_code == 201
        spec = login(base_url, email, "secret123")
        r = spec.put("/api/me/profile", {"specialist_type": "mentor", "experience_years": 12, "price": 2000,
                                         "session_format": session_format, "district": district, "metro": metro,
                                         "direction_ids": [direction["id"]]})
        assert r.status_code == 200, r.text
        profile_id = r.json()["profile"]["id"]
        response = spec.post("/api/me/credentials", {"kind": "education", "title": "Диплом",
                                                     "organization": "Университет", "year": 2015})
        assert response.status_code == 201, response.text
        cred = response.json()
        assert upload(base_url, spec, cred["id"]).status_code == 200
        assert spec.post("/api/me/profile/submit").status_code == 200
        version = admin.get(f"/api/admin/profiles/{profile_id}").json()["review_version"]
        assert admin.post(f"/api/admin/profiles/{profile_id}/review",
                          {"decision": "verified", "checked_credentials": [cred["id"]],
                           "review_version": version}).status_code == 200
        slots = []
        for d in slot_days:
            r = spec.post("/api/me/slots", {"starts_at": slot_time(d), "duration_minutes": 60})
            assert r.status_code == 201, r.text
            slots.append(r.json()["id"])
        return {"client": spec, "profile_id": profile_id, "direction": direction["id"], "slots": slots,
                "credential": cred["id"], "email": email}
    return make


def mentor_request(client, spec, session_format="any", days=14, date_from=0):
    r = client.post("/api/requests", {"specialist_type": "mentor", "directions": [spec["direction"]],
                                      "max_price": 3000, "session_format": session_format,
                                      "date_from": str(msk_today() + timedelta(days=date_from)),
                                      "date_to": str(msk_today() + timedelta(days=days))})
    assert r.status_code == 201, r.text
    return r.json()


def book(client, req, spec, slot_id, meeting_format=None):
    body = {"request_id": req["id"], "specialist_id": spec["profile_id"], "slot_id": slot_id}
    if meeting_format:
        body["meeting_format"] = meeting_format
    return client.post("/api/applications", body)


# 1. Принятие и отклонение заявки больше не завершаются ошибкой 500
def test_accept_and_reject_return_200(new_client, make_specialist):
    spec = make_specialist(slot_days=(2, 3))
    for decision, expected in (("accept", "accepted"), ("reject", "rejected")):
        client = new_client()
        req = mentor_request(client, spec)
        slot = spec["slots"][0] if decision == "accept" else spec["slots"][1]
        app = book(client, req, spec, slot).json()
        r = spec["client"].post(f"/api/applications/{app['id']}/decision", {"decision": decision})
        assert r.status_code == 200, r.text
        assert r.json()["status"] == expected
        assert r.json()["payment_status"] == ("pending" if decision == "accept" else "cancelled")


# 2. Профиль нельзя подтвердить без документа после удаления вложения
def test_profile_without_document_cannot_be_verified(base_url, make_specialist):
    admin = login(base_url, "admin@demo.ru", "admin12345")
    spec = make_specialist()
    client = spec["client"]
    # изменение проверенного профиля возвращает его на проверку
    assert upload(base_url, client, spec["credential"]).status_code == 200
    assert client.get("/api/me/profile").json()["profile"]["verification_status"] == "pending"
    # удаление единственного документа снимает профиль с проверки
    assert requests.delete(base_url + f"/api/me/credentials/{spec['credential']}/document",
                           headers=client._h(), timeout=10).status_code == 204
    assert client.get("/api/me/profile").json()["profile"]["verification_status"] == "draft"
    version = admin.get(f"/api/admin/profiles/{spec['profile_id']}").json()["review_version"]
    r = admin.post(f"/api/admin/profiles/{spec['profile_id']}/review",
                   {"decision": "verified", "checked_credentials": [spec["credential"]], "review_version": version})
    assert r.status_code == 409
    assert spec["profile_id"] not in [p["id"] for p in admin.get("/api/admin/profiles?status_filter=pending").json()]


def test_checked_credential_must_have_file(base_url, make_specialist):
    admin = login(base_url, "admin@demo.ru", "admin12345")
    spec = make_specialist()
    client = spec["client"]
    extra = client.post("/api/me/credentials", {"kind": "training", "title": "Курс",
                                                "organization": "Школа", "year": 2020}).json()
    assert client.get("/api/me/profile").json()["profile"]["verification_status"] == "pending"
    version = admin.get(f"/api/admin/profiles/{spec['profile_id']}").json()["review_version"]
    r = admin.post(f"/api/admin/profiles/{spec['profile_id']}/review",
                   {"decision": "verified", "checked_credentials": [spec["credential"], extra["id"]],
                    "review_version": version})
    assert r.status_code == 400
    assert "прикрепленным документом" in r.json()["detail"]


# Сохранение без изменений сохраняет статус проверенного профиля.
def test_profile_save_without_changes_keeps_verification(make_specialist):
    spec = make_specialist(slot_days=())
    data = {"specialist_type": "mentor", "experience_years": 12, "price": 2000,
            "session_format": "online", "direction_ids": [spec["direction"]]}
    # Повтор одного направления тоже не меняет набор специализаций.
    for direction_ids in ([spec["direction"]], [spec["direction"], spec["direction"]]):
        unchanged = spec["client"].put("/api/me/profile", {**data, "direction_ids": direction_ids})
        assert unchanged.status_code == 200, unchanged.text
        assert unchanged.json()["profile"]["verification_status"] == "verified"
        current = spec["client"].get("/api/me/profile").json()["profile"]
        assert current["verification_status"] == "verified"
        assert [d["id"] for d in current["directions"]] == [spec["direction"]]


@pytest.mark.parametrize("price, expected_status", [
    (1550, 200),
    (1550.5, 422),
    (0, 422),
    (1_000_001, 422),
])
def test_profile_price_validation(make_specialist, price, expected_status):
    spec = make_specialist(slot_days=())
    data = {"specialist_type": "mentor", "experience_years": 12, "price": price,
            "session_format": "online", "direction_ids": [spec["direction"]]}
    response = spec["client"].put("/api/me/profile", data)
    assert response.status_code == expected_status, response.text
    current = spec["client"].get("/api/me/profile").json()["profile"]
    if expected_status == 200:
        assert response.json()["profile"]["price"] == price
        assert current["price"] == price
    else:
        assert any(error["loc"] == ["body", "price"] for error in response.json()["detail"])
        assert current["price"] == 2000
        assert current["verification_status"] == "verified"


# 3. Запись по устаревшей подборке и вне периода анкеты запрещена
def test_booking_rejected_when_profile_on_moderation(new_client, make_specialist):
    spec = make_specialist()
    client = new_client()
    req = mentor_request(client, spec)
    assert req["recommendations"][0]["specialist_id"] == spec["profile_id"]
    data = {"specialist_type": "mentor", "experience_years": 13, "price": 2000,
            "session_format": "online", "direction_ids": [spec["direction"]]}
    r = spec["client"].put("/api/me/profile", data)
    assert r.status_code == 200, r.text
    assert r.json()["profile"]["verification_status"] == "pending"
    r = book(client, req, spec, spec["slots"][0])
    assert r.status_code == 409 and "на проверке" in r.json()["detail"]
    candidate = client.get(f"/api/requests/{req['id']}/next").json()["candidate"]
    assert candidate is None or candidate["specialist_id"] != spec["profile_id"]


def test_booking_outside_request_period_rejected(new_client, make_specialist):
    spec = make_specialist(slot_days=(2, 10))
    client = new_client()
    req = mentor_request(client, spec, days=5)
    assert book(client, req, spec, spec["slots"][1]).status_code == 400
    assert book(client, req, spec, spec["slots"][0]).status_code == 201


# 4. Слот дальше двух недель, попавший в подборку, доступен для записи
def test_slot_beyond_two_weeks_is_bookable(new_client, anon, make_specialist):
    spec = make_specialist(slot_days=(20,))
    client = new_client()
    req = mentor_request(client, spec, days=25)
    assert req["recommendations"][0]["specialist_id"] == spec["profile_id"]
    default = anon.get(f"/api/specialists/{spec['profile_id']}").json()["free_slots"]
    assert default == []          # без периода показывается горизонт 14 дней
    p = anon.get(f"/api/specialists/{spec['profile_id']}?date_from={req['date_from']}&date_to={req['date_to']}").json()
    assert [s["id"] for s in p["free_slots"]] == spec["slots"]
    assert book(client, req, spec, spec["slots"][0]).status_code == 201


# 5. Одновременные запросы не создают две заявки и пересекающиеся слоты
def test_parallel_applications_for_one_request(new_client, make_specialist):
    spec = make_specialist(slot_days=(2, 3))
    client = new_client()
    req = mentor_request(client, spec)
    codes = []

    def worker(slot_id):
        codes.append(book(client, req, spec, slot_id).status_code)
    threads = [threading.Thread(target=worker, args=(s,)) for s in spec["slots"]]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(codes) == [201, 409]
    from app.db import engine
    with engine.begin() as db:
        active = db.execute(text("""SELECT count(*) FROM applications
                                     WHERE request_id = :r AND status IN ('new', 'accepted')"""),
                            {"r": req["id"]}).scalar()
    assert active == 1


def test_parallel_overlapping_slots(make_specialist):
    spec = make_specialist(slot_days=())
    codes = []

    def worker(minute):
        start = f"{msk_today() + timedelta(days=4)}T15:{minute:02d}:00"
        codes.append(spec["client"].post("/api/me/slots", {"starts_at": start, "duration_minutes": 60}).status_code)
    threads = [threading.Thread(target=worker, args=(m,)) for m in (0, 30)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(codes) == [201, 409]


def test_database_forbids_overlap_and_second_active_application():
    from app.db import engine
    with engine.begin() as db:
        names = {r[0] for r in db.execute(text("""SELECT conname FROM pg_constraint
                                                  UNION SELECT indexname FROM pg_indexes""")).all()}
    assert {"ex_slots_no_overlap", "ux_applications_active_request", "ux_applications_active_slot"} <= names


# 6. Очная встреча: формат, оплата, «Ожидается адрес», адрес
def test_offline_meeting_scenario(new_client, make_specialist):
    spec = make_specialist("both", slot_days=(2,), district="Хамовники", metro="Парк культуры")
    client = new_client()
    req = mentor_request(client, spec, session_format="any")
    r = book(client, req, spec, spec["slots"][0])
    assert r.status_code == 400 and "выберите формат" in r.json()["detail"]
    app = book(client, req, spec, spec["slots"][0], "offline").json()
    assert app["meeting_format"] == "offline" and app["metro"] == "Парк культуры"
    path = f"/api/applications/{app['id']}"
    assert spec["client"].post(path + "/address", {"address": "ул. Тимура Фрунзе, 11"}).status_code == 409
    assert spec["client"].post(path + "/decision", {"decision": "accept"}).status_code == 200
    paid = client.post(path + "/demo-pay").json()
    assert paid["payment_status"] == "paid_demo"
    assert paid["meeting_link"] is None and paid["meeting_address"] is None   # клиент видит «Ожидается адрес»
    r = spec["client"].post(path + "/address", {"address": "ул. Тимура Фрунзе, 11, офис 5"})
    assert r.status_code == 200
    mine = next(a for a in client.get("/api/applications").json() if a["id"] == app["id"])
    assert mine["meeting_address"] == "г. Москва, ул. Тимура Фрунзе, 11, офис 5"


def test_online_meeting_gets_link_and_no_address(new_client, make_specialist):
    spec = make_specialist("both", slot_days=(2,), district="Арбат", metro="Смоленская")
    client = new_client()
    req = mentor_request(client, spec, session_format="online")
    app = book(client, req, spec, spec["slots"][0]).json()       # формат задан анкетой
    assert app["meeting_format"] == "online"
    path = f"/api/applications/{app['id']}"
    spec["client"].post(path + "/decision", {"decision": "accept"})
    paid = client.post(path + "/demo-pay").json()
    assert paid["meeting_link"].startswith("/meeting.html?room=") and paid["meeting_address"] is None
    assert spec["client"].post(path + "/address", {"address": "ул. Арбат, 1"}).status_code == 400


def test_offline_profile_requires_district_or_metro(make_specialist):
    spec = make_specialist()
    r = spec["client"].put("/api/me/profile", {"specialist_type": "mentor", "experience_years": 5, "price": 2000,
                                               "session_format": "offline", "direction_ids": []})
    assert r.status_code == 422
    assert "район или станцию метро" in r.json()["detail"][0]["msg"]


# 7. Сертификаты почты из certifi
def test_smtp_uses_certifi_bundle(monkeypatch):
    import certifi
    from app import config, notifications
    monkeypatch.setattr(config, "SMTP_HOST", "smtp.example.com")
    monkeypatch.setattr(config, "SMTP_USER", "sender@example.com")
    monkeypatch.setattr(config, "SMTP_PASSWORD", "secret")
    created = MagicMock(wraps=ssl.create_default_context)
    monkeypatch.setattr(notifications.ssl, "create_default_context", created)
    monkeypatch.setattr(notifications.smtplib, "SMTP", MagicMock())
    notifications.send("a@example.com", "Тема", "Текст")
    assert created.call_args.kwargs["cafile"] == certifi.where()


# 8. Время хранится с часовым поясом и выдается по МСК
def test_slot_time_is_moscow(make_specialist):
    spec = make_specialist(slot_days=())
    r = spec["client"].post("/api/me/slots", {"starts_at": slot_time(5, 10)})
    assert r.json()["starts_at"] == slot_time(5, 10) + MSK_OFFSET
    from app.db import engine
    with engine.begin() as db:
        kind = db.execute(text("""SELECT data_type FROM information_schema.columns
                                   WHERE table_name = 'availability_slots' AND column_name = 'starts_at'""")).scalar()
    assert kind == "timestamp with time zone"


# 9. Ошибки ввода на русском языке
def test_validation_errors_in_russian(make_specialist, new_client):
    spec = make_specialist()
    r = spec["client"].post("/api/me/credentials", {"kind": "education", "title": "Диплом",
                                                    "organization": "Вуз", "year": 3000})
    assert r.status_code == 422
    assert "Год должен быть в диапазоне от 1950" in r.json()["detail"][0]["msg"]
    r = spec["client"].post("/api/me/credentials", {"kind": "education", "title": "Диплом",
                                                    "organization": "Вуз", "year": "abc"})
    assert r.json()["detail"][0]["msg"] == "Год: введите целое число"
    r = new_client().post("/api/requests", {"specialist_type": "psychologist", "directions": [1], "max_price": -5})
    assert r.json()["detail"][0]["msg"] == "Стоимость: значение должно быть больше 0"
    assert all("Input should" not in e["msg"] for e in r.json()["detail"])


# 10. Подсказка пустой подборки сохраняется на сервере
def test_empty_result_hint_survives_new_session(base_url, new_client, directions):
    client = new_client()
    d = directions("psychologist")
    req = client.post("/api/requests", {"specialist_type": "psychologist", "directions": [d["Выгорание"]],
                                        "max_price": 500, "session_format": "online"}).json()
    other_session = login(base_url, *client.credentials)
    saved = other_session.get(f"/api/requests/{req['id']}").json()
    assert saved["recommendations"] == [] and saved["hint"]["constraint"] == "c3_price"
