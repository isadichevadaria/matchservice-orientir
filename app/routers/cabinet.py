"""Модуль «Профили специалистов»: личный кабинет специалиста (ФТ-10, ФТ-12)."""
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import Connection
from sqlalchemy.exc import IntegrityError

from .. import timezone
from ..db import execute, get_db, row, rows, scalar
from ..schemas import CredentialIn, ProfileIn, SlotIn
from ..security import specialist_only
from .catalog import profile_details
from .documents import owned_credential
from ..services.credential_documents import has_document, remove_file, reset_verification

router = APIRouter(prefix="/api/me", tags=["specialist cabinet"])


def _profile_id(db: Connection, user: dict, required: bool = True) -> int | None:
    pid = scalar(db, "SELECT id FROM specialist_profiles WHERE user_id = :u", u=user["id"])
    if required and not pid:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Сначала заполните профиль специалиста")
    return pid


@router.get("/profile")
def get_profile(user: dict = Depends(specialist_only), db: Connection = Depends(get_db, scope="function")):
    pid = _profile_id(db, user, required=False)
    if not pid:
        return {"profile": None}
    p = profile_details(db, pid, date_to=timezone.today() + timedelta(days=60), include_documents=True)
    p["reviews"] = rows(db, """SELECT decision, comment, created_at FROM verification_reviews
                                WHERE specialist_id = :id ORDER BY created_at DESC""", id=pid)
    return {"profile": p}


@router.put("/profile")
def save_profile(data: ProfileIn, user: dict = Depends(specialist_only), db: Connection = Depends(get_db, scope="function")):
    valid = {r["id"] for r in rows(db, """SELECT d.id FROM directions d
                                         JOIN direction_categories dc ON dc.category = d.category
                                        WHERE dc.specialist_type = :t AND d.id = ANY(:ids)""",
                                    t=data.specialist_type, ids=data.direction_ids)}
    pid = _profile_id(db, user, required=False)
    if pid:
        row(db, "SELECT id FROM specialist_profiles WHERE id = :id FOR UPDATE", id=pid)
        previous_directions = {r["direction_id"] for r in rows(
            db, "SELECT direction_id FROM specialist_directions WHERE specialist_id = :id", id=pid)}
        # Повторная проверка нужна только при изменении полей или набора направлений (ФТ-11).
        execute(db, """UPDATE specialist_profiles SET specialist_type = :t, about = :a, experience_years = :e,
                              price = :p, session_format = :f, district = :di, metro = :me,
                              verification_status = CASE WHEN verification_status = 'verified'
                                    AND (:directions_changed OR
                                         ROW(specialist_type, about, experience_years, price,
                                             session_format, district, metro)
                                         IS DISTINCT FROM
                                         ROW(CAST(:t AS varchar(20)), CAST(:a AS text),
                                             CAST(:e AS smallint), CAST(:p AS numeric(10,2)),
                                             CAST(:f AS varchar(20)), CAST(:di AS varchar(100)),
                                             CAST(:me AS varchar(100))))
                                                         THEN 'pending' ELSE verification_status END
                        WHERE id = :id""",
                t=data.specialist_type, a=data.about, e=data.experience_years, p=data.price,
                f=data.session_format, di=data.district, me=data.metro, id=pid,
                directions_changed=valid != previous_directions)
        execute(db, "DELETE FROM specialist_directions WHERE specialist_id = :id", id=pid)
    else:
        pid = scalar(db, """INSERT INTO specialist_profiles (user_id, specialist_type, about, experience_years,
                                                            price, session_format, district, metro)
                            VALUES (:u, :t, :a, :e, :p, :f, :di, :me) RETURNING id""",
                     u=user["id"], t=data.specialist_type, a=data.about, e=data.experience_years,
                     p=data.price, f=data.session_format, di=data.district, me=data.metro)
    for d in valid:
        execute(db, "INSERT INTO specialist_directions VALUES (:s, :d)", s=pid, d=d)
    return get_profile(user, db)


@router.post("/profile/submit")
def submit_for_review(user: dict = Depends(specialist_only), db: Connection = Depends(get_db, scope="function")):
    pid = _profile_id(db, user)
    row(db, "SELECT id FROM specialist_profiles WHERE id = :id FOR UPDATE", id=pid)
    credentials = rows(db, "SELECT file_key FROM credentials WHERE specialist_id = :id", id=pid)
    if not credentials:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Добавьте сведения об образовании или опыте")
    if not any(has_document(c) for c in credentials):
        raise HTTPException(status.HTTP_400_BAD_REQUEST,
                            "Прикрепите хотя бы один документ об образовании или опыте перед отправкой на проверку")
    execute(db, "UPDATE specialist_profiles SET verification_status = 'pending' WHERE id = :id", id=pid)
    return {"status": "pending"}


@router.post("/credentials", status_code=201)
def add_credential(data: CredentialIn, user: dict = Depends(specialist_only), db: Connection = Depends(get_db, scope="function")):
    pid = _profile_id(db, user)
    row(db, "SELECT id FROM specialist_profiles WHERE id = :id FOR UPDATE", id=pid)
    reset_verification(db, pid)
    return row(db, """INSERT INTO credentials (specialist_id, kind, title, organization, year,
                                               start_date, end_date)
                      VALUES (:s, :k, :t, :o, :y, :sd, :ed)
                      RETURNING *, (start_date IS NOT NULL AND end_date IS NULL) AS is_current""",
               s=pid, k=data.kind, t=data.title, o=data.organization, y=data.year,
               sd=data.start_date, ed=data.end_date)


@router.delete("/credentials/{cred_id}", status_code=204)
def delete_credential(cred_id: int, user: dict = Depends(specialist_only), db: Connection = Depends(get_db, scope="function")):
    credential = owned_credential(db, user, cred_id)
    execute(db, "DELETE FROM credentials WHERE id = :id", id=cred_id)
    reset_verification(db, credential["specialist_id"])
    db.commit()
    remove_file(credential["file_key"])


@router.post("/slots", status_code=201)
def add_slot(data: SlotIn, user: dict = Depends(specialist_only), db: Connection = Depends(get_db, scope="function")):
    pid = _profile_id(db, user)
    # Блокировка профиля: слоты одного специалиста добавляются по очереди.
    if scalar(db, "SELECT verification_status FROM specialist_profiles WHERE id = :id FOR UPDATE",
              id=pid) != "verified":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Расписание доступно после проверки профиля")
    starts = timezone.to_msk(data.starts_at).replace(second=0, microsecond=0)   # время вводится по МСК
    if starts <= timezone.now():
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Нельзя создать слот в прошлом")
    ends = starts + timedelta(minutes=data.duration_minutes)
    if scalar(db, """SELECT 1 FROM availability_slots WHERE specialist_id = :s
                      AND starts_at < :e AND ends_at > :b""", s=pid, b=starts, e=ends):
        raise HTTPException(status.HTTP_409_CONFLICT, "Слот пересекается с существующим")
    try:
        return row(db, """INSERT INTO availability_slots (specialist_id, starts_at, ends_at)
                          VALUES (:s, :b, :e) RETURNING *""", s=pid, b=starts, e=ends)
    except IntegrityError:  # ограничение ex_slots_no_overlap или UNIQUE (specialist_id, starts_at)
        raise HTTPException(status.HTTP_409_CONFLICT, "Слот пересекается с существующим")


@router.get("/slots")
def list_slots(user: dict = Depends(specialist_only), db: Connection = Depends(get_db, scope="function")):
    return rows(db, """SELECT s.id, s.starts_at, s.ends_at, s.is_booked,
                              (SELECT a.status FROM applications a WHERE a.slot_id = s.id
                                ORDER BY a.created_at DESC LIMIT 1) AS application_status
                         FROM availability_slots s
                        WHERE s.specialist_id = :s AND s.starts_at >= :now ORDER BY s.starts_at""",
                    s=_profile_id(db, user), now=timezone.now() - timedelta(hours=1))


@router.delete("/slots/{slot_id}", status_code=204)
def delete_slot(slot_id: int, user: dict = Depends(specialist_only), db: Connection = Depends(get_db, scope="function")):
    pid = _profile_id(db, user)
    slot = row(db, "SELECT is_booked FROM availability_slots WHERE id = :id AND specialist_id = :s FOR UPDATE",
               id=slot_id, s=pid)
    if not slot:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Слот не найден")
    if slot["is_booked"] or scalar(db, "SELECT 1 FROM applications WHERE slot_id = :id", id=slot_id):
        raise HTTPException(status.HTTP_409_CONFLICT, "На слот есть заявка, удаление невозможно")
    execute(db, "DELETE FROM availability_slots WHERE id = :id", id=slot_id)
