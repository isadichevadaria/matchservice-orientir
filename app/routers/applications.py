"""Модуль «Расписание и заявки»: заявки пользователей (ФТ-13, ФТ-14)."""
from fastapi import APIRouter, Depends
from sqlalchemy import Connection

from ..db import get_db, rows
from ..schemas import AddressIn, ApplicationIn, DecisionIn
from ..security import client_only, current_user, specialist_only
from ..services import booking

router = APIRouter(prefix="/api/applications", tags=["applications"])


@router.post("", status_code=201)
def create(data: ApplicationIn, user: dict = Depends(client_only), db: Connection = Depends(get_db, scope="function")):
    return booking.create_application(db, user, data)


@router.get("")
def my_applications(user: dict = Depends(current_user), db: Connection = Depends(get_db, scope="function")):
    if user["role"] == "specialist":
        return rows(db, booking.APPLICATION_SQL + " WHERE p.user_id = :u ORDER BY (a.status = 'new') DESC, s.starts_at",
                    u=user["id"])
    return rows(db, booking.APPLICATION_SQL + " WHERE m.user_id = :u ORDER BY a.created_at DESC", u=user["id"])


@router.post("/{app_id}/decision")
def decide(app_id: int, data: DecisionIn, user: dict = Depends(specialist_only), db: Connection = Depends(get_db, scope="function")):
    return booking.decide(db, user, app_id, data.decision)


@router.post("/{app_id}/cancel")
def cancel(app_id: int, user: dict = Depends(client_only), db: Connection = Depends(get_db, scope="function")):
    return booking.cancel(db, user, app_id)


@router.post("/{app_id}/demo-pay")
def demo_pay(app_id: int, user: dict = Depends(client_only), db: Connection = Depends(get_db, scope="function")):
    return booking.demo_pay(db, user, app_id)


@router.post("/{app_id}/address")
def set_address(app_id: int, data: AddressIn, user: dict = Depends(specialist_only),
                db: Connection = Depends(get_db, scope="function")):
    return booking.set_address(db, user, app_id, data.address)
