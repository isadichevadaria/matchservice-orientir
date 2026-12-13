"""Сохранённая подборка после изменения и повторной модерации профиля (PostgreSQL)."""
from datetime import timedelta

import pytest

from .conftest import login
from .test_review_fixes import book, make_specialist, msk_today


@pytest.mark.parametrize("changes, reason", [
    ({"price": 5000}, "бюджет"),
    ({"specialist_type": "psychologist"}, "Тип специалиста"),
    ({"experience_years": 4}, "Стаж специалиста"),
    ({"session_format": "offline", "district": "Арбат"}, "Формат работы"),
])
def test_reapproved_profile_must_still_match_request(base_url, new_client, make_specialist, changes, reason):
    spec = make_specialist()
    client = new_client()
    response = client.post("/api/requests", {
        "specialist_type": "mentor", "directions": [spec["direction"]],
        "max_price": 3000, "min_experience": 5, "session_format": "online",
        "date_from": str(msk_today()), "date_to": str(msk_today() + timedelta(days=14)),
    })
    assert response.status_code == 201, response.text
    req = response.json()
    assert spec["profile_id"] in [r["specialist_id"] for r in req["recommendations"]]
    data = dict(specialist_type="mentor", experience_years=12, price=2500,
                session_format="online", direction_ids=[spec["direction"]])
    data.update(changes)
    saved = spec["client"].put("/api/me/profile", data)
    assert saved.status_code == 200, saved.text
    assert saved.json()["profile"]["verification_status"] == "pending"
    admin = login(base_url, "admin@demo.ru", "admin12345")
    version = admin.get(f"/api/admin/profiles/{spec['profile_id']}").json()["review_version"]
    approved = admin.post(f"/api/admin/profiles/{spec['profile_id']}/review",
                          {"decision": "verified", "checked_credentials": [spec["credential"]],
                           "review_version": version})
    assert approved.status_code == 200, approved.text

    response = book(client, req, spec, spec["slots"][0])
    assert response.status_code == 409, response.text
    assert reason in response.json()["detail"]
    assert "новый подбор" in response.json()["detail"]
    assert client.get("/api/applications").json() == []
    slots = spec["client"].get("/api/me/slots").json()
    assert not next(s for s in slots if s["id"] == spec["slots"][0])["is_booked"]
    candidate = client.get(f"/api/requests/{req['id']}/next").json()["candidate"]
    assert candidate is None or candidate["specialist_id"] != spec["profile_id"]
    # Сохранённая история и оценка остаются прежними.
    history = client.get(f"/api/requests/{req['id']}").json()
    assert [(r["specialist_id"], r["total_score"], r["explanation"]) for r in history["recommendations"]] == [
        (r["specialist_id"], r["total_score"], r["explanation"]) for r in req["recommendations"]]

    # После возвращения допустимых условий старая подборка снова пригодна для записи.
    data.update(specialist_type="mentor", experience_years=5, price=3000,
                session_format="online", district=None)
    restored = spec["client"].put("/api/me/profile", data)
    assert restored.status_code == 200, restored.text
    version = admin.get(f"/api/admin/profiles/{spec['profile_id']}").json()["review_version"]
    assert admin.post(f"/api/admin/profiles/{spec['profile_id']}/review",
                      {"decision": "verified", "checked_credentials": [spec["credential"]],
                       "review_version": version}).status_code == 200
    candidate = client.get(f"/api/requests/{req['id']}/next").json()["candidate"]
    assert candidate is not None and candidate["specialist_id"] == spec["profile_id"]
    booked = book(client, req, spec, spec["slots"][0])
    assert booked.status_code == 201, booked.text
