"""Оформление и обработка заявок - процесс 3 диаграммы DFD (хранилища D5, D6).

Сценарий записи:
1) клиент выбирает слот и формат встречи (онлайн или очно);
2) специалист принимает заявку;
3) клиент подтверждает демонстрационную оплату;
4) онлайн - выдается ссылка на встречу;
5) очно - специалист вводит адрес, до этого клиент видит «Ожидается адрес».

Создание заявки и бронирование слота выполняются в одной транзакции."""
from uuid import uuid4

from fastapi import HTTPException, status
from sqlalchemy import Connection
from sqlalchemy.exc import IntegrityError

from .. import config, notifications, timezone
from ..db import execute, row, scalar
from .matching_service import period_bounds

ACTIVE = ("new", "accepted")
FORMAT_TITLES = {"online": "онлайн", "offline": "очно"}


def allowed_formats(request_format: str, specialist_format: str) -> list[str]:
    """Форматы встречи, допустимые и для запроса клиента, и для специалиста."""
    offered = ["online", "offline"] if specialist_format == "both" else [specialist_format]
    return [f for f in offered if request_format in ("any", f)]


def choose_format(request_format: str, specialist_format: str, chosen: str | None) -> str:
    allowed = allowed_formats(request_format, specialist_format)
    if not allowed:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "Формат работы специалиста не подходит под условия запроса. Выполните новый подбор")
    if chosen is None:
        if len(allowed) > 1:
            raise HTTPException(status.HTTP_400_BAD_REQUEST,
                                "Специалист работает онлайн и очно: выберите формат встречи")
        return allowed[0]
    if chosen not in allowed:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Выбранный формат встречи недоступен для этой записи")
    return chosen


def create_application(db: Connection, user: dict, data) -> dict:
    # Блокировка строки запроса: параллельные заявки по одному запросу выполняются по очереди.
    req = row(db, """SELECT id, user_id, specialist_type, max_price, min_experience,
                             session_format, date_from, date_to FROM match_requests
                      WHERE id = :id FOR UPDATE""", id=data.request_id)
    if not req or req["user_id"] != user["id"]:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Запрос не найден")
    if not scalar(db, "SELECT 1 FROM recommendations WHERE request_id = :r AND specialist_id = :s",
                  r=data.request_id, s=data.specialist_id):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Специалист отсутствует в подборке по этому запросу")
    if scalar(db, "SELECT 1 FROM applications WHERE request_id = :r AND status IN ('new', 'accepted')",
              r=data.request_id):
        raise HTTPException(status.HTTP_409_CONFLICT, "По этому запросу уже есть действующая заявка")

    # Подборка могла устареть даже после повторного одобрения профиля.
    # Проверяем текущие обязательные условия под блокировкой до создания заявки.
    spec = row(db, """SELECT p.specialist_type, p.price, p.experience_years,
                            p.session_format, p.verification_status, u.email
                        FROM specialist_profiles p JOIN users u ON u.id = p.user_id
                       WHERE p.id = :id FOR SHARE OF p""", id=data.specialist_id)
    if not spec or spec["verification_status"] != "verified":
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "Профиль специалиста сейчас на проверке. Выберите другого кандидата из подборки")
    if spec["specialist_type"] != req["specialist_type"]:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "Тип специалиста изменился и не соответствует анкете. Выполните новый подбор")
    if spec["price"] > req["max_price"]:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "Стоимость встречи изменилась и превышает ваш бюджет. Выполните новый подбор")
    if req["min_experience"] is not None and spec["experience_years"] < req["min_experience"]:
        raise HTTPException(status.HTTP_409_CONFLICT,
                            "Стаж специалиста изменился и не соответствует анкете. Выполните новый подбор")
    meeting_format = choose_format(req["session_format"], spec["session_format"], data.meeting_format)

    # блокировка строки слота до конца транзакции: параллельная заявка ждет и видит is_booked
    slot = row(db, """SELECT id, specialist_id, starts_at, is_booked FROM availability_slots
                       WHERE id = :id FOR UPDATE""", id=data.slot_id)
    if not slot or slot["specialist_id"] != data.specialist_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Слот не найден")
    if slot["is_booked"]:
        raise HTTPException(status.HTTP_409_CONFLICT, "Слот уже забронирован, выберите другое время")
    now = timezone.now()
    if slot["starts_at"] <= now:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Слот уже прошел")
    start, end = period_bounds(req["date_from"], req["date_to"], now)
    if not start <= slot["starts_at"] < end:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Слот не входит в период, указанный в анкете")

    try:
        app_id = scalar(db, """INSERT INTO applications (request_id, slot_id, status, message, meeting_format)
                               VALUES (:r, :slot, 'new', :m, :f) RETURNING id""",
                        r=data.request_id, slot=data.slot_id, m=data.message,
                        f=meeting_format)
    except IntegrityError:  # частичные уникальные индексы по слоту и по запросу
        raise HTTPException(status.HTTP_409_CONFLICT, "Слот уже забронирован, выберите другое время")
    execute(db, "UPDATE availability_slots SET is_booked = true WHERE id = :id", id=data.slot_id)

    when = timezone.to_msk(slot["starts_at"])
    notifications.send(spec["email"], "Новая заявка на консультацию",
                       f"Пользователь {user['full_name']} записался на {when:%d.%m.%Y %H:%M} МСК "
                       f"({FORMAT_TITLES[meeting_format]}).")
    return get_application(db, app_id)


APPLICATION_SQL = """
SELECT a.id, a.request_id, s.specialist_id, a.slot_id, a.status, a.message,
       a.created_at, a.updated_at, a.payment_status, a.meeting_format, a.meeting_link, a.meeting_address,
       s.starts_at, s.ends_at, su.full_name AS specialist_name, cu.full_name AS client_name,
       m.specialist_type, p.district, p.metro
  FROM applications a
  JOIN availability_slots s ON s.id = a.slot_id
  JOIN specialist_profiles p ON p.id = s.specialist_id
  JOIN users su ON su.id = p.user_id
  JOIN match_requests m ON m.id = a.request_id
  JOIN users cu ON cu.id = m.user_id
"""


def get_application(db: Connection, app_id: int) -> dict | None:
    return row(db, APPLICATION_SQL + " WHERE a.id = :id", id=app_id)


def _release_slot(db: Connection, slot_id: int) -> None:
    execute(db, "UPDATE availability_slots SET is_booked = false WHERE id = :id", id=slot_id)


def decide(db: Connection, user: dict, app_id: int, decision: str) -> dict:
    app = row(db, """SELECT a.*, p.user_id AS spec_user, cu.email AS client_email
                       FROM applications a
                       JOIN availability_slots s ON s.id = a.slot_id
                       JOIN specialist_profiles p ON p.id = s.specialist_id
                       JOIN match_requests m ON m.id = a.request_id
                       JOIN users cu ON cu.id = m.user_id
                      WHERE a.id = :id FOR UPDATE OF a""", id=app_id)
    if not app or app["spec_user"] != user["id"]:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Заявка не найдена")
    if app["status"] != "new":
        raise HTTPException(status.HTTP_409_CONFLICT, "Решение по заявке уже принято")
    accepted = decision == "accept"
    # Статус и состояние оплаты передаются отдельными параметрами: один параметр
    # в двух выражениях разного типа PostgreSQL отклоняет (ошибка 42P08).
    execute(db, """UPDATE applications SET status = :st, payment_status = :pay, updated_at = now()
                    WHERE id = :id""",
            st="accepted" if accepted else "rejected", pay="pending" if accepted else "cancelled", id=app_id)
    if not accepted:
        _release_slot(db, app["slot_id"])     # ФТ-14: слот освобождается
    notifications.send(app["client_email"],
                       "Заявка принята" if accepted else "Заявка отклонена",
                       f"Заявка к специалисту {user['full_name']} "
                       + ("подтверждена. Подтвердите статус оплаты в разделе «Мои заявки»." if accepted
                          else "отклонена. Откройте подборку - вам предложен следующий кандидат."))
    return get_application(db, app_id)


def cancel(db: Connection, user: dict, app_id: int) -> dict:
    app = row(db, """SELECT a.*, m.user_id, u.email AS specialist_email, s.starts_at
                      FROM applications a
                      JOIN match_requests m ON m.id = a.request_id
                      JOIN availability_slots s ON s.id = a.slot_id
                      JOIN specialist_profiles p ON p.id = s.specialist_id
                      JOIN users u ON u.id = p.user_id
                      WHERE a.id = :id FOR UPDATE OF a""", id=app_id)
    if not app or app["user_id"] != user["id"]:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Заявка не найдена")
    if app["status"] not in ACTIVE:
        raise HTTPException(status.HTTP_409_CONFLICT, "Заявку уже нельзя отменить")
    execute(db, """UPDATE applications SET status = 'cancelled', payment_status = 'cancelled', meeting_link = NULL,
                          meeting_address = NULL, updated_at = now() WHERE id = :id""", id=app_id)
    _release_slot(db, app["slot_id"])
    when = timezone.to_msk(app["starts_at"])
    notifications.send(app["specialist_email"], "Заявка отменена клиентом",
                       f"Пользователь {user['full_name']} отменил заявку "
                       f"на {when:%d.%m.%Y %H:%M} МСК ({FORMAT_TITLES[app['meeting_format']]}). "
                       "Слот освобожден.")
    return get_application(db, app_id)


def demo_pay(db: Connection, user: dict, app_id: int) -> dict:
    app = row(db, """SELECT a.*, s.specialist_id, m.user_id
                       FROM applications a
                       JOIN availability_slots s ON s.id = a.slot_id
                       JOIN match_requests m ON m.id = a.request_id
                      WHERE a.id = :id FOR UPDATE OF a""", id=app_id)
    if not app or app["user_id"] != user["id"]:
        raise HTTPException(404, "Заявка не найдена")
    if app["status"] != "accepted" or app["payment_status"] not in ("pending", "paid_demo"):
        raise HTTPException(409, "Подтверждение статуса оплаты доступно после принятия заявки")
    if app["payment_status"] == "pending":
        # Онлайн - ссылка на встречу; очно - адрес позже введет специалист.
        link = "/meeting.html?room=" + uuid4().hex if app.get("meeting_format", "online") == "online" else None
        execute(db, """UPDATE applications SET payment_status='paid_demo', meeting_link=:link,
                       updated_at=now() WHERE id=:id""", id=app_id, link=link)
        if link is None:
            spec = row(db, """SELECT u.email FROM specialist_profiles p JOIN users u ON u.id = p.user_id
                               WHERE p.id = :id""", id=app["specialist_id"])
            if spec:
                notifications.send(spec["email"], "Укажите адрес очной встречи",
                                   "Клиент подтвердил статус оплаты. Укажите адрес встречи в кабинете специалиста.")
    return get_application(db, app_id)


def set_address(db: Connection, user: dict, app_id: int, address: str) -> dict:
    """Адрес очной встречи вводит специалист после подтверждения оплаты (только Москва)."""
    app = row(db, """SELECT a.*, p.user_id AS spec_user, cu.email AS client_email
                       FROM applications a
                       JOIN availability_slots s ON s.id = a.slot_id
                       JOIN specialist_profiles p ON p.id = s.specialist_id
                       JOIN match_requests m ON m.id = a.request_id
                       JOIN users cu ON cu.id = m.user_id
                      WHERE a.id = :id FOR UPDATE OF a""", id=app_id)
    if not app or app["spec_user"] != user["id"]:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Заявка не найдена")
    if app["meeting_format"] != "offline":
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Адрес указывается только для очной встречи")
    if app["status"] != "accepted" or app["payment_status"] != "paid_demo":
        raise HTTPException(status.HTTP_409_CONFLICT, "Адрес можно указать после подтверждения оплаты клиентом")
    address = " ".join(address.split())
    if config.OFFLINE_CITY.lower() not in address.lower():
        address = f"г. {config.OFFLINE_CITY}, {address}"
    execute(db, "UPDATE applications SET meeting_address = :a, updated_at = now() WHERE id = :id",
            a=address, id=app_id)
    notifications.send(app["client_email"], "Адрес очной встречи", f"Адрес встречи: {address}.")
    return get_application(db, app_id)
