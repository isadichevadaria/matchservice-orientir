"""Модуль «Справочник направлений» и публичный профиль специалиста."""
from datetime import date, timedelta
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import Connection

from .. import config, timezone
from ..db import get_db, row, rows
from ..security import decode_token
from ..services.matching_service import period_bounds

router = APIRouter(prefix="/api", tags=["catalog"])


@router.get("/directions")
def list_directions(specialist_type: Optional[str] = None, db: Connection = Depends(get_db, scope="function")):
    sql = """SELECT d.id, dc.specialist_type, d.category, d.name FROM directions d
               JOIN direction_categories dc ON dc.category = d.category"""
    if specialist_type:
        return rows(db, sql + " WHERE dc.specialist_type = :t ORDER BY d.category, d.name", t=specialist_type)
    return rows(db, sql + " ORDER BY dc.specialist_type, d.category, d.name")


def profile_details(db: Connection, profile_id: int, date_from: Optional[date] = None,
                    date_to: Optional[date] = None, include_documents: bool = False) -> dict | None:
    """Профиль и свободные слоты в периоде [date_from; date_to] по московскому времени.
    Без периода показываются слоты на горизонт планирования T от текущего дня."""
    p = row(db, """SELECT p.id, p.user_id, u.full_name AS name, p.specialist_type, p.about,
                          p.experience_years, p.price, p.session_format, p.city, p.district, p.metro,
                          p.verification_status
                     FROM specialist_profiles p JOIN users u ON u.id = p.user_id WHERE p.id = :id""", id=profile_id)
    if not p:
        return None
    p["directions"] = rows(db, """SELECT d.id, d.category, d.name FROM specialist_directions sd
                                    JOIN directions d ON d.id = sd.direction_id
                                   WHERE sd.specialist_id = :id ORDER BY d.category, d.name""", id=profile_id)
    p["credentials"] = rows(db, """SELECT id, kind, title, organization, year, start_date, end_date,
                                         (start_date IS NOT NULL AND end_date IS NULL) AS is_current,
                                         is_checked FROM credentials
                                    WHERE specialist_id = :id
                                    ORDER BY COALESCE(start_date, make_date(year, 1, 1)) DESC NULLS LAST,
                                             id DESC""", id=profile_id)
    if include_documents:
        files = {c["id"]: c for c in rows(db, """SELECT id, file_name, file_size FROM credentials
                                                 WHERE specialist_id = :id""", id=profile_id)}
        for credential in p["credentials"]:
            credential.update(files[credential["id"]])
    now = timezone.now()
    date_from = date_from or now.date()
    date_to = date_to or date_from + timedelta(days=config.HORIZON_DAYS)
    start, end = period_bounds(date_from, date_to, now)
    p["free_slots"] = rows(db, """SELECT id, starts_at, ends_at FROM availability_slots
                                   WHERE specialist_id = :id AND NOT is_booked
                                     AND starts_at >= :start AND starts_at < :end
                                   ORDER BY starts_at""", id=profile_id, start=start, end=end)
    return p


@router.get("/specialists/{profile_id}")
def get_specialist(profile_id: int, request: Request, date_from: Optional[date] = None,
                   date_to: Optional[date] = None, db: Connection = Depends(get_db, scope="function")):
    if date_from and date_to and (date_to < date_from or (date_to - date_from).days > config.MAX_PERIOD_DAYS):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Некорректный период")
    p = profile_details(db, profile_id, date_from, date_to)
    if not p:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Профиль не найден")
    if p["verification_status"] != "verified":
        # непроверенный профиль виден только владельцу и администратору (ролевая матрица)
        header = request.headers.get("Authorization", "")
        payload = decode_token(header[7:]) if header.startswith("Bearer ") else {}
        if not (payload.get("role") == "admin" or payload.get("sub") == p["user_id"]):
            if p["verification_status"] == "pending":
                raise HTTPException(status.HTTP_404_NOT_FOUND,
                                    "Профиль временно недоступен: проходит проверку. "
                                    "Выберите другого специалиста или выполните новый подбор")
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Профиль не найден")
    p.pop("user_id")
    p["credentials"] = [c for c in p["credentials"] if c["is_checked"]] if p["verification_status"] == "verified" else p["credentials"]
    return p
