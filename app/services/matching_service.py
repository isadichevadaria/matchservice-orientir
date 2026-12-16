"""Связь модуля подбора с базой данных: загрузка профилей (хранилища D2, D3, D5),
сохранение запроса (D1) и подборки с объяснением (D4) - процесс 2 диаграммы DFD."""
import json
from datetime import date, datetime, timedelta

from sqlalchemy import Connection

from .. import config, timezone
from ..db import execute, row, rows, scalar
from ..matching import Profile, Query, match

MAIN_CATEGORIES = {"topic", "area", "technology"}
EXTRA_CATEGORIES = {"method", "goal"}

PROFILES_SQL = """
SELECT p.id, u.full_name AS name, p.specialist_type, p.verification_status,
       p.price, p.session_format, p.experience_years,
       COALESCE((SELECT json_agg(json_build_object('id', d.id, 'cat', d.category))
                   FROM specialist_directions sd JOIN directions d ON d.id = sd.direction_id
                  WHERE sd.specialist_id = p.id), '[]') AS dirs,
       COALESCE((SELECT json_agg(s.starts_at ORDER BY s.starts_at)
                   FROM availability_slots s
                  WHERE s.specialist_id = p.id AND NOT s.is_booked
                    AND s.starts_at >= :now AND s.starts_at < :until), '[]') AS slots
  FROM specialist_profiles p
  JOIN users u ON u.id = p.user_id
 WHERE p.specialist_type = :stype
"""


def period_bounds(date_from: date, date_to: date, now: datetime) -> tuple[datetime, datetime]:
    """Границы периода анкеты в МСК: [max(сейчас, начало date_from); начало дня после date_to).
    Одни и те же границы используются в подборе (c6) и при показе слотов для записи."""
    return max(now, timezone.day_start(date_from)), timezone.day_end(date_to)


def load_profiles(db: Connection, stype: str, now: datetime, until: date) -> list[Profile]:
    result = []
    for r in rows(db, PROFILES_SQL, stype=stype, now=now, until=timezone.day_end(until)):
        dirs = r["dirs"] if isinstance(r["dirs"], list) else json.loads(r["dirs"])
        slots = r["slots"] if isinstance(r["slots"], list) else json.loads(r["slots"])
        result.append(Profile(
            id=r["id"], name=r["name"], specialist_type=r["specialist_type"],
            verified=r["verification_status"] == "verified", price=float(r["price"]),
            session_format=r["session_format"], experience_years=r["experience_years"],
            directions={d["id"] for d in dirs if d["cat"] in MAIN_CATEGORIES},
            extras={d["id"] for d in dirs if d["cat"] in EXTRA_CATEGORIES},
            free_slots=[timezone.to_msk(datetime.fromisoformat(s)) for s in slots],
        ))
    return result


def direction_names(db: Connection, ids) -> dict[int, str]:
    ids = list(ids)
    if not ids:
        return {}
    return {r["id"]: r["name"] for r in rows(db, "SELECT id, name FROM directions WHERE id = ANY(:ids)", ids=ids)}


def create_and_match(db: Connection, user_id: int, data) -> dict:
    now = timezone.now()
    date_from = max(data.date_from or now.date(), now.date())
    date_to = data.date_to or (date_from + timedelta(days=config.HORIZON_DAYS))

    # направления должны относиться к выбранному типу специалиста и нужной категории
    known = {r["id"]: r for r in rows(db, """SELECT d.id, d.category FROM directions d
                                             JOIN direction_categories dc ON dc.category = d.category
                                            WHERE dc.specialist_type = :t""",
                                       t=data.specialist_type)}
    main = {d for d in data.directions if d in known and known[d]["category"] in MAIN_CATEGORIES}
    extra = {d for d in data.extras if d in known and known[d]["category"] in EXTRA_CATEGORIES}
    if not main:
        raise ValueError("Выберите хотя бы одно направление из справочника")

    q = Query(specialist_type=data.specialist_type, max_price=data.max_price,
              session_format=data.session_format, date_from=date_from, date_to=date_to,
              directions=main, extras=extra, min_experience=data.min_experience,
              ranks=dict(data.ranks or {}))
    result = match(q, load_profiles(db, data.specialist_type, now, date_to), now=now)

    # Сохраняем результат подбора: оценки и объяснение при повторном открытии не пересчитываются.
    request_id = scalar(db, """
        INSERT INTO match_requests (user_id, specialist_type, max_price, session_format,
                                    min_experience, date_from, date_to, hint)
        VALUES (:u, :t, :p, :f, :e, :df, :dt, CAST(:h AS jsonb)) RETURNING id""",
        u=user_id, t=data.specialist_type, p=data.max_price, f=data.session_format,
        e=data.min_experience, df=date_from, dt=date_to,
        h=json.dumps(result.hint, ensure_ascii=False) if result.hint else None)
    for d in main | extra:
        execute(db, "INSERT INTO request_directions (request_id, direction_id) VALUES (:r, :d)",
                r=request_id, d=d)
    for c, rank in result.ranks.items():
        execute(db, "INSERT INTO criterion_weights VALUES (:r, :c, :rank, :w)",
                r=request_id, c=c, rank=rank, w=round(result.weights[c], 4))
    for cand in result.candidates:
        expl = cand.explanation()
        expl["matched_directions"] = sorted(q.directions & cand.profile.directions)
        expl["matched_extras"] = sorted(q.extras & cand.profile.extras)
        execute(db, """INSERT INTO recommendations (request_id, specialist_id, position, total_score, explanation)
                       VALUES (:r, :s, :pos, :score, CAST(:e AS jsonb))""",
                r=request_id, s=cand.profile.id, pos=cand.position,
                score=round(cand.total, 4), e=json.dumps(expl, ensure_ascii=False))

    response = get_request(db, request_id, user_id)
    response["admissible_count"] = result.admissible_count
    response["excluded"] = result.excluded
    return response


def get_request(db: Connection, request_id: int, user_id: int | None) -> dict | None:
    req = row(db, "SELECT * FROM match_requests WHERE id = :id", id=request_id)
    if not req or (user_id is not None and req["user_id"] != user_id):
        return None
    dirs = rows(db, """SELECT d.id, d.name, d.category = ANY(:main_categories) AS is_primary
                         FROM request_directions rd
                         JOIN directions d ON d.id = rd.direction_id WHERE rd.request_id = :r ORDER BY d.name""",
                r=request_id, main_categories=sorted(MAIN_CATEGORIES))
    weights = rows(db, "SELECT criterion, rank, weight FROM criterion_weights WHERE request_id = :r ORDER BY rank",
                   r=request_id)
    recs = rows(db, """
        SELECT r.position, r.specialist_id, r.total_score, r.explanation,
               u.full_name AS name, p.price, p.experience_years, p.session_format, p.about,
               p.district, p.metro,
               (SELECT a.status FROM applications a
                 JOIN availability_slots booked ON booked.id = a.slot_id
                 WHERE a.request_id = r.request_id AND booked.specialist_id = r.specialist_id
                 ORDER BY a.created_at DESC LIMIT 1) AS application_status
          FROM recommendations r
          JOIN specialist_profiles p ON p.id = r.specialist_id
          JOIN users u ON u.id = p.user_id
         WHERE r.request_id = :r ORDER BY r.position""", r=request_id)
    names = direction_names(db, {i for rec in recs
                                 for i in rec["explanation"]["matched_directions"] + rec["explanation"]["matched_extras"]})
    for rec in recs:
        e = rec["explanation"]
        rec["matched_direction_names"] = [names[i] for i in e["matched_directions"] if i in names]
        rec["matched_extra_names"] = [names[i] for i in e["matched_extras"] if i in names]
    req["directions"] = [d for d in dirs if d["is_primary"]]
    req["extras"] = [d for d in dirs if not d["is_primary"]]
    req["weights"] = weights
    req["recommendations"] = recs
    return req


def next_candidate(db: Connection, request_id: int) -> dict | None:
    """ФТ-14: следующий кандидат из сохраненной подборки без повторного расчета.
    Текущий профиль и свободный слот должны отвечать обязательным условиям анкеты."""
    return row(db, """
        SELECT r.position, r.specialist_id, u.full_name AS name, r.explanation
          FROM recommendations r
          JOIN specialist_profiles p ON p.id = r.specialist_id
          JOIN users u ON u.id = p.user_id
          JOIN match_requests m ON m.id = r.request_id
         WHERE r.request_id = :r
           AND p.verification_status = 'verified'
           AND p.specialist_type = m.specialist_type
           AND p.price <= m.max_price
           AND (m.min_experience IS NULL OR p.experience_years >= m.min_experience)
           AND (m.session_format = 'any' OR p.session_format IN (m.session_format, 'both'))
           AND NOT EXISTS (SELECT 1 FROM applications a
                            JOIN availability_slots booked ON booked.id = a.slot_id
                            WHERE a.request_id = r.request_id AND booked.specialist_id = r.specialist_id)
           AND EXISTS (SELECT 1 FROM availability_slots s
                        WHERE s.specialist_id = r.specialist_id AND NOT s.is_booked
                          AND s.starts_at >= GREATEST(:now, m.date_from::timestamp AT TIME ZONE 'Europe/Moscow')
                          AND s.starts_at < (m.date_to + 1)::timestamp AT TIME ZONE 'Europe/Moscow')
         ORDER BY r.position LIMIT 1""", r=request_id, now=timezone.now())
