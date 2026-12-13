"""Повторная проверка условий при записи без подключения к PostgreSQL."""
from datetime import datetime, timedelta
from decimal import Decimal
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from app import timezone
from app.schemas import ApplicationIn
from app.services import booking


@pytest.fixture
def booking_context(monkeypatch):
    now = timezone.to_msk(datetime.fromisoformat("2026-12-03T12:00:00+03:00"))
    req = dict(id=1, user_id=7, specialist_type="mentor", max_price=Decimal("3000"),
               min_experience=5, session_format="online", date_from=now.date(),
               date_to=(now + timedelta(days=14)).date())
    spec = dict(specialist_type="mentor", price=Decimal("2500"), experience_years=12,
                session_format="online", verification_status="verified", email="spec@test.ru")
    slot = dict(id=3, specialist_id=2, starts_at=now + timedelta(days=2), is_booked=False)
    monkeypatch.setattr(booking, "row", Mock(side_effect=[req, spec, slot]))
    # Специалист есть в подборке, действующей заявки нет, новая получает id=4.
    monkeypatch.setattr(booking, "scalar", Mock(side_effect=[1, None, 4]))
    write = Mock()
    monkeypatch.setattr(booking, "execute", write)
    notify = Mock()
    monkeypatch.setattr(booking.notifications, "send", notify)
    monkeypatch.setattr(booking.timezone, "now", lambda: now)
    monkeypatch.setattr(booking, "get_application", Mock(return_value={"id": 4}))
    return req, spec, slot, write, notify


@pytest.mark.parametrize("changes, reason", [
    ({"price": Decimal("5000")}, "бюджет"),
    ({"specialist_type": "psychologist"}, "Тип специалиста"),
    ({"experience_years": 4}, "Стаж специалиста"),
    ({"session_format": "offline"}, "Формат работы"),
    ({"verification_status": "pending"}, "на проверке"),
])
def test_stale_recommendation_is_rejected_before_booking(booking_context, changes, reason):
    _, spec, _, write, notify = booking_context
    spec.update(changes)
    with pytest.raises(HTTPException) as exc:
        booking.create_application(Mock(), {"id": 7},
                                   ApplicationIn(request_id=1, specialist_id=2, slot_id=3))
    assert exc.value.status_code == 409
    assert reason in exc.value.detail
    if spec["verification_status"] == "verified":
        assert "новый подбор" in exc.value.detail
    assert booking.scalar.call_count == 2  # INSERT заявки не выполнялся.
    write.assert_not_called()             # Слот остался свободным.
    notify.assert_not_called()


@pytest.mark.parametrize("price, experience, minimum", [
    ("3000", 5, 5),        # Равенство граничным условиям допустимо.
    ("2500", 12, 5),
    ("2500", 0, None),     # Минимальный стаж не задан.
    ("2500", 0, 0),
])
def test_current_profile_within_constraints_is_bookable(booking_context, price, experience, minimum):
    req, spec, _, write, notify = booking_context
    req["min_experience"] = minimum
    spec.update(price=Decimal(price), experience_years=experience)
    result = booking.create_application(Mock(), {"id": 7, "full_name": "Клиент"},
                                        ApplicationIn(request_id=1, specialist_id=2, slot_id=3))
    assert result == {"id": 4}
    assert booking.scalar.call_count == 3
    assert "INSERT INTO applications" in booking.scalar.call_args.args[1]
    write.assert_called_once()
    notify.assert_called_once()
