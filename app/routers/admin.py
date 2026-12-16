"""Функции администратора: проверка профилей (ФТ-11) и ведение справочника."""
import hashlib
import json

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import Connection
from sqlalchemy.exc import IntegrityError

from .. import notifications
from ..db import execute, get_db, row, rows, scalar
from ..schemas import DirectionIn, ReviewIn
from ..security import admin_only
from ..services.credential_documents import has_document
from .catalog import profile_details

router = APIRouter(prefix="/api/admin", tags=["admin"])


def _review_version(db: Connection, profile: dict) -> str:
    """Версия просматриваемых сведений, включая замену файла с тем же именем."""
    fields = ("id", "user_id", "name", "specialist_type", "about", "experience_years",
              "price", "session_format", "city", "district", "metro", "verification_status")
    snapshot = {field: profile[field] for field in fields}
    snapshot["directions"] = sorted(profile["directions"], key=lambda item: item["id"])
    snapshot["credentials"] = sorted(profile["credentials"], key=lambda item: item["id"])
    snapshot["documents"] = rows(db, """SELECT id, file_key FROM credentials
                                        WHERE specialist_id = :id ORDER BY id""", id=profile["id"])
    payload = json.dumps(snapshot, ensure_ascii=False, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


@router.get("/profiles")
def list_profiles(status_filter: str = "pending", admin: dict = Depends(admin_only),
                  db: Connection = Depends(get_db, scope="function")):
    return rows(db, """SELECT p.id, u.full_name AS name, u.email, p.specialist_type, p.experience_years,
                              p.price, p.verification_status, p.created_at,
                              (SELECT count(*) FROM credentials c WHERE c.specialist_id = p.id) AS credentials
                         FROM specialist_profiles p JOIN users u ON u.id = p.user_id
                        WHERE p.verification_status = :st ORDER BY p.created_at""", st=status_filter)


@router.get("/profiles/{profile_id}")
def profile(profile_id: int, admin: dict = Depends(admin_only), db: Connection = Depends(get_db, scope="function")):
    # Сведения и версия читаются под одной блокировкой до завершения HTTP-запроса.
    if not row(db, "SELECT id FROM specialist_profiles WHERE id = :id FOR SHARE", id=profile_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Профиль не найден")
    p = profile_details(db, profile_id, include_documents=True)
    p["review_version"] = _review_version(db, p)
    p["reviews"] = rows(db, """SELECT r.decision, r.comment, r.created_at, u.full_name AS admin
                                 FROM verification_reviews r JOIN users u ON u.id = r.admin_id
                                WHERE r.specialist_id = :id ORDER BY r.created_at DESC""", id=profile_id)
    return p


@router.post("/profiles/{profile_id}/review")
def review(profile_id: int, data: ReviewIn, admin: dict = Depends(admin_only), db: Connection = Depends(get_db, scope="function")):
    spec = row(db, """SELECT p.id, p.verification_status, u.email FROM specialist_profiles p
                        JOIN users u ON u.id = p.user_id WHERE p.id = :id FOR UPDATE OF p""", id=profile_id)
    if not spec:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Профиль не найден")
    if spec["verification_status"] != "pending":
        raise HTTPException(status.HTTP_409_CONFLICT, "Профиль не находится на проверке")
    # Блокировка записей квалификации: специалист не удалит документ во время решения.
    credentials = {c["id"]: c for c in rows(db, """SELECT id, file_key FROM credentials
                                                    WHERE specialist_id = :s FOR UPDATE""", s=profile_id)}
    current = profile_details(db, profile_id, include_documents=True)
    if data.review_version != _review_version(db, current):
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "Профиль изменился после открытия. Обновите данные и повторите проверку")
    if data.decision == "verified" and not data.checked_credentials:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Отметьте проверенные сведения о квалификации")
    if not set(data.checked_credentials) <= credentials.keys():
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Сведения о квалификации не относятся к этому профилю")
    if data.decision == "verified" and not all(has_document(credentials[i]) for i in data.checked_credentials):
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "Подтвердить можно только сведения с прикрепленным документом")
    if data.decision == "rejected" and not data.comment.strip():
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Укажите причину возврата профиля на доработку")
    execute(db, "UPDATE credentials SET is_checked = (id = ANY(:ids)) WHERE specialist_id = :s",
            ids=data.checked_credentials, s=profile_id)
    execute(db, "UPDATE specialist_profiles SET verification_status = :st WHERE id = :id",
            st=data.decision, id=profile_id)
    execute(db, """INSERT INTO verification_reviews (specialist_id, admin_id, decision, comment)
                   VALUES (:s, :a, :d, :c)""", s=profile_id, a=admin["id"], d=data.decision, c=data.comment)
    notifications.send(spec["email"], "Результат проверки профиля",
                       "Профиль проверен и доступен в подборке." if data.decision == "verified"
                       else f"Профиль возвращен на доработку: {data.comment}")
    return {"id": profile_id, "verification_status": data.decision}


@router.post("/directions", status_code=201)
def add_direction(data: DirectionIn, admin: dict = Depends(admin_only), db: Connection = Depends(get_db, scope="function")):
    category = row(db, "SELECT specialist_type FROM direction_categories WHERE category = :c", c=data.category)
    if not category or category["specialist_type"] != data.specialist_type:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Категория не соответствует типу специалиста")
    try:
        direction = row(db, """INSERT INTO directions (category, name) VALUES (:c, :n)
                               RETURNING *""", c=data.category, n=data.name.strip())
        return {**direction, "specialist_type": category["specialist_type"]}
    except IntegrityError:
        raise HTTPException(status.HTTP_409_CONFLICT, "Направление с таким названием уже есть")


@router.delete("/directions/{direction_id}", status_code=204)
def delete_direction(direction_id: int, admin: dict = Depends(admin_only), db: Connection = Depends(get_db, scope="function")):
    if scalar(db, "SELECT 1 FROM request_directions WHERE direction_id = :id LIMIT 1", id=direction_id):
        raise HTTPException(status.HTTP_409_CONFLICT, "Направление используется в запросах пользователей")
    if not execute(db, "DELETE FROM directions WHERE id = :id", id=direction_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Направление не найдено")


@router.get("/stats")
def stats(admin: dict = Depends(admin_only), db: Connection = Depends(get_db, scope="function")):
    return row(db, """SELECT
        (SELECT count(*) FROM users WHERE role = 'client') AS clients,
        (SELECT count(*) FROM specialist_profiles WHERE verification_status = 'verified') AS verified,
        (SELECT count(*) FROM specialist_profiles WHERE verification_status = 'pending') AS pending,
        (SELECT count(*) FROM match_requests) AS requests,
        (SELECT count(*) FROM applications) AS applications,
        (SELECT count(*) FROM applications WHERE status = 'accepted') AS accepted""")


@router.put("/directions/{direction_id}")
def update_direction(direction_id: int, data: DirectionIn, admin: dict = Depends(admin_only), db: Connection = Depends(get_db, scope="function")):
    old = row(db, """SELECT d.*, dc.specialist_type FROM directions d
                      JOIN direction_categories dc ON dc.category = d.category
                     WHERE d.id = :id FOR UPDATE OF d""", id=direction_id)
    if not old:
        raise HTTPException(404, "Направление не найдено")
    if (old['specialist_type'], old['category']) != (data.specialist_type, data.category):
        raise HTTPException(400, "Тип и категория существующего направления не изменяются")
    name = data.name.strip()
    if len(name) < 2:
        raise HTTPException(400, "Введите название направления")
    try:
        direction = row(db, "UPDATE directions SET name=:n WHERE id=:id RETURNING *", n=name, id=direction_id)
        return {**direction, "specialist_type": old["specialist_type"]}
    except IntegrityError:
        raise HTTPException(409, "Направление с таким названием уже есть")
