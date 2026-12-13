"""Модуль «Анкеты и запросы» и вызов модуля подбора (ФТ-2 - ФТ-9, ФТ-14)."""
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import Connection

from ..db import get_db, rows
from ..schemas import MatchRequestIn
from ..security import client_only
from ..services import matching_service

router = APIRouter(prefix="/api/requests", tags=["requests"])


@router.post("", status_code=201)
def create_request(data: MatchRequestIn, user: dict = Depends(client_only), db: Connection = Depends(get_db, scope="function")):
    if not user["consent_pd_at"]:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Нет согласия на обработку персональных данных")
    try:
        return matching_service.create_and_match(db, user["id"], data)
    except ValueError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))


@router.get("")
def my_requests(user: dict = Depends(client_only), db: Connection = Depends(get_db, scope="function")):
    return rows(db, """SELECT m.id, m.specialist_type, m.max_price, m.session_format, m.date_from, m.date_to,
                              m.created_at, (SELECT count(*) FROM recommendations r WHERE r.request_id = m.id) AS found
                         FROM match_requests m WHERE m.user_id = :u ORDER BY m.created_at DESC""", u=user["id"])


@router.get("/{request_id}")
def get_request(request_id: int, user: dict = Depends(client_only), db: Connection = Depends(get_db, scope="function")):
    req = matching_service.get_request(db, request_id, user["id"])
    if not req:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Запрос не найден")
    return req


@router.get("/{request_id}/next")
def next_candidate(request_id: int, user: dict = Depends(client_only), db: Connection = Depends(get_db, scope="function")):
    if not matching_service.get_request(db, request_id, user["id"]):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Запрос не найден")
    return {"candidate": matching_service.next_candidate(db, request_id)}
