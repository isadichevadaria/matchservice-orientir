"""Интеграционные тесты REST API на реальной СУБД PostgreSQL."""
import threading
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import requests
from sqlalchemy import text

from .conftest import ROOT, login


def make_request(client, directions, **kw):
    d = directions("psychologist")
    body = {"specialist_type": "psychologist",
            "directions": [d["Выгорание"], d["Стресс на работе"], d["Самооценка"]],
            "extras": [d["Когнитивно-поведенческая терапия (КПТ)"]],
            "max_price": 4000, "session_format": "online"}
    body.update(kw)
    r = client.post("/api/requests", body)
    assert r.status_code == 201, r.text
    return r.json()


def test_registration_requires_consent(anon):
    r = anon.post("/api/auth/register", {"email": "x@test.ru", "password": "secret123",
                                         "full_name": "Без согласия", "role": "client", "consent": False})
    assert r.status_code == 422


def test_registration_normalizes_name_and_hashes_password(anon):
    from app.db import engine
    from app.security import verify_password

    cases = (
        ("  анна   ИВАНОВА  ", "Анна Иванова"),
        ("анна-мария иванова-петрова", "Анна-Мария Иванова-Петрова"),
        ("Анна McDonald", "Анна McDonald"),
    )
    for full_name, expected in cases:
        response = anon.post("/api/auth/register", {
            "email": f"registration-{uuid4().hex}@test.ru", "password": "secret123",
            "full_name": full_name, "role": "client", "consent": True,
        })
        assert response.status_code == 201, response.text
        user = response.json()["user"]
        assert user["full_name"] == expected
        with engine.begin() as conn:
            stored = conn.execute(text("SELECT full_name, password_hash FROM users WHERE id = :id"),
                                  {"id": user["id"]}).mappings().one()
        assert stored["full_name"] == expected
        assert stored["password_hash"].startswith("pbkdf2_sha256$")
        assert stored["password_hash"] != "secret123"
        assert verify_password("secret123", stored["password_hash"])


def test_roles_are_enforced(anon, new_client, base_url):
    client = new_client()
    assert anon.get("/api/requests").status_code == 401
    assert client.get("/api/admin/stats").status_code == 403
    spec = login(base_url, "psy1@demo.ru", "demo12345")
    assert spec.post("/api/requests", {}).status_code == 403
    assert login(base_url, "admin@demo.ru", "admin12345").get("/api/admin/stats").status_code == 200


def test_recommendations_satisfy_constraints(new_client, directions, anon):
    client = new_client()
    res = make_request(client, directions, max_price=3500, min_experience=5)
    known = directions("psychologist")
    main_ids = {known[name] for name in ("Выгорание", "Стресс на работе", "Самооценка")}
    extra_ids = {known["Когнитивно-поведенческая терапия (КПТ)"]}
    saved = client.get(f"/api/requests/{res['id']}")
    assert saved.status_code == 200, saved.text
    for data in (res, saved.json()):
        assert {d["id"] for d in data["directions"]} == main_ids
        assert {d["id"] for d in data["extras"]} == extra_ids
        assert all(d["is_primary"] is True for d in data["directions"])
        assert all(d["is_primary"] is False for d in data["extras"])
    recs = res["recommendations"]
    assert 0 < len(recs) <= 5
    for r in recs:
        p = anon.get(f"/api/specialists/{r['specialist_id']}").json()
        assert p["verification_status"] == "verified"
        assert float(p["price"]) <= 3500 and p["experience_years"] >= 5
        assert p["session_format"] in ("online", "both")
        e = r["explanation"]
        assert abs(sum(c["points"] for c in e["criteria"]) - e["total_points"]) <= 0.3
    scores = [float(r["total_score"]) for r in recs]
    assert scores == sorted(scores, reverse=True)


def test_empty_result_returns_hint(new_client, directions):
    res = make_request(new_client(), directions, max_price=500)
    assert res["recommendations"] == []
    assert res["hint"]["constraint"] == "c3_price"


def test_invalid_input_rejected(new_client, directions):
    c = new_client()
    assert c.post("/api/requests", {"specialist_type": "psychologist", "directions": [],
                                    "max_price": 1000}).status_code == 422
    assert c.post("/api/requests", {"specialist_type": "psychologist", "directions": [1],
                                    "max_price": -5}).status_code == 422


def test_double_booking_is_impossible(new_client, directions):
    a, b = new_client(), new_client()
    ra, rb = make_request(a, directions), make_request(b, directions)
    spec_id = ra["recommendations"][0]["specialist_id"]
    assert any(r["specialist_id"] == spec_id for r in rb["recommendations"])
    slot_id = a.get(f"/api/specialists/{spec_id}").json()["free_slots"][0]["id"]
    results = []

    def book(client, req):
        r = client.post("/api/applications", {"request_id": req["id"], "specialist_id": spec_id, "slot_id": slot_id})
        results.append(r.status_code)
    threads = [threading.Thread(target=book, args=(a, ra)), threading.Thread(target=book, args=(b, rb))]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(results) == [201, 409]


def test_reject_frees_slot_and_offers_next_candidate(new_client, directions, base_url):
    c = new_client()
    req = make_request(c, directions)
    first = req["recommendations"][0]
    prof = c.get(f"/api/specialists/{first['specialist_id']}").json()
    slot_id = prof["free_slots"][0]["id"]
    app = c.post("/api/applications", {"request_id": req["id"], "specialist_id": first["specialist_id"],
                                       "slot_id": slot_id}).json()
    assert app["status"] == "new"
    assert c.get(f"/api/requests/{req['id']}/next").json()["candidate"]["specialist_id"] != first["specialist_id"]
    # повторная заявка по тому же запросу запрещена, пока первая действует
    second = req["recommendations"][1]
    s2 = c.get(f"/api/specialists/{second['specialist_id']}").json()["free_slots"][0]["id"]
    assert c.post("/api/applications", {"request_id": req["id"], "specialist_id": second["specialist_id"],
                                        "slot_id": s2}).status_code == 409

    from app.db import engine
    with engine.begin() as conn:
        email = conn.execute(text("""SELECT u.email FROM specialist_profiles p JOIN users u ON u.id = p.user_id
                                      WHERE p.id = :id"""), {"id": first["specialist_id"]}).scalar()
    spec = login(base_url, email, "demo12345")
    assert spec.post(f"/api/applications/{app['id']}/decision", {"decision": "reject"}).json()["status"] == "rejected"
    assert slot_id in [s["id"] for s in c.get(f"/api/specialists/{first['specialist_id']}").json()["free_slots"]]
    nxt = c.get(f"/api/requests/{req['id']}/next").json()["candidate"]
    assert nxt and nxt["position"] > first["position"]
    assert spec.post(f"/api/applications/{app['id']}/decision", {"decision": "accept"}).status_code == 409


def test_cancel_frees_slot(new_client, directions):
    from app.db import engine

    c = new_client()
    req = make_request(c, directions)
    rec = req["recommendations"][0]
    slot_id = c.get(f"/api/specialists/{rec['specialist_id']}").json()["free_slots"][0]["id"]
    app = c.post("/api/applications", {"request_id": req["id"], "specialist_id": rec["specialist_id"],
                                       "slot_id": slot_id}).json()
    assert app["specialist_id"] == rec["specialist_id"]
    with engine.connect() as conn:
        specialist_email = conn.execute(text("""SELECT u.email FROM specialist_profiles p
                                                 JOIN users u ON u.id = p.user_id WHERE p.id = :id"""),
                                        {"id": rec["specialist_id"]}).scalar_one()
    client_name = c.get("/api/auth/me").json()["full_name"]
    log_path = ROOT / "tests" / "notifications_test.log"
    before = log_path.read_text(encoding="utf-8") if log_path.exists() else ""
    cancelled = c.post(f"/api/applications/{app['id']}/cancel")
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["status"] == "cancelled"
    assert cancelled.json()["specialist_id"] == rec["specialist_id"]
    assert slot_id in [s["id"] for s in c.get(f"/api/specialists/{rec['specialist_id']}").json()["free_slots"]]
    after = log_path.read_text(encoding="utf-8")
    messages = after[len(before):].splitlines()
    assert len(messages) == 1
    assert f"| to={specialist_email} | Заявка отменена клиентом |" in messages[0]
    assert f"Пользователь {client_name} отменил заявку на " in messages[0]
    when = datetime.fromisoformat(app["starts_at"]).astimezone(timezone(timedelta(hours=3)))
    assert when.strftime("%d.%m.%Y %H:%M МСК") in messages[0]
    assert "(онлайн)" in messages[0]
    assert c.post(f"/api/applications/{app['id']}/cancel").status_code == 409
    assert log_path.read_text(encoding="utf-8") == after


def test_unverified_profile_hidden_until_review(anon, base_url, new_client, directions):
    admin = login(base_url, "admin@demo.ru", "admin12345")
    pending = admin.get("/api/admin/profiles?status_filter=pending").json()
    target = next(p for p in pending if p["specialist_type"] == "psychologist")
    assert anon.get(f"/api/specialists/{target['id']}").status_code == 404
    viewed = admin.get(f"/api/admin/profiles/{target['id']}").json()
    creds = viewed["credentials"]
    assert admin.post(f"/api/admin/profiles/{target['id']}/review",
                      {"decision": "rejected", "comment": "", "review_version": viewed["review_version"]}).status_code == 400
    specialist = login(base_url, target["email"], "demo12345")
    data = {field: viewed[field] for field in ("specialist_type", "about", "experience_years", "price",
                                             "session_format", "district", "metro")}
    data["direction_ids"] = [d["id"] for d in viewed["directions"]]
    original_directions = data["direction_ids"]
    # Решение относится к просмотренным данным, даже если статус остался pending.
    for changes in ({"price": int(viewed["price"]) + 1}, {"direction_ids": []}):
        data.update(changes)
        saved = specialist.put("/api/me/profile", data)
        assert saved.status_code == 200, saved.text
        for decision in ("verified", "rejected"):
            stale = admin.post(f"/api/admin/profiles/{target['id']}/review", {
                "decision": decision, "comment": "Проверено", "checked_credentials": [c["id"] for c in creds],
                "review_version": viewed["review_version"],
            })
            assert stale.status_code == 409, stale.text
            assert "Профиль изменился после открытия" in stale.json()["detail"]
        current = admin.get(f"/api/admin/profiles/{target['id']}").json()
        assert current["verification_status"] == "pending"
        assert current["review_version"] != viewed["review_version"]
        assert anon.get(f"/api/specialists/{target['id']}").status_code == 404
        viewed = current
    data["direction_ids"] = original_directions
    assert specialist.put("/api/me/profile", data).status_code == 200
    viewed = admin.get(f"/api/admin/profiles/{target['id']}").json()
    r = admin.post(f"/api/admin/profiles/{target['id']}/review",
                   {"decision": "verified", "comment": "ok", "checked_credentials": [c["id"] for c in creds],
                    "review_version": viewed["review_version"]})
    assert r.status_code == 200, r.text
    assert r.json()["verification_status"] == "verified"
    assert anon.get(f"/api/specialists/{target['id']}").status_code == 200


def test_specialist_cannot_add_slots_before_verification(base_url):
    r = requests.post(base_url + "/api/auth/register", json={"email": "newspec@test.ru", "password": "secret123",
                      "full_name": "Новый Специалист", "role": "specialist", "consent": True})
    spec = login(base_url, "newspec@test.ru", "secret123")
    assert spec.put("/api/me/profile", {"specialist_type": "mentor", "experience_years": 5, "price": 3000,
                                        "session_format": "online", "direction_ids": []}).status_code == 200
    assert spec.post("/api/me/slots", {"starts_at": "2030-01-10T10:00:00"}).status_code == 403
