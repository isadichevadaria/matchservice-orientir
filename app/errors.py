"""Сообщения о неверных входных данных на русском языке (ответ с кодом 422)."""
from fastapi import Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

FIELDS = {
    "email": "Email", "password": "Пароль", "full_name": "Имя", "role": "Роль", "consent": "Согласие",
    "specialist_type": "Тип специалиста", "directions": "Направления", "extras": "Доп. предпочтения",
    "max_price": "Стоимость", "session_format": "Формат", "min_experience": "Стаж",
    "date_from": "Дата начала", "date_to": "Дата окончания", "ranks": "Ранги критериев",
    "request_id": "Запрос", "specialist_id": "Специалист", "slot_id": "Слот",
    "meeting_format": "Формат встречи", "message": "Комментарий", "decision": "Решение",
    "address": "Адрес", "about": "О себе", "experience_years": "Стаж", "price": "Стоимость",
    "district": "Район", "metro": "Метро", "direction_ids": "Направления", "kind": "Вид сведений",
    "title": "Название", "organization": "Организация", "year": "Год", "starts_at": "Начало",
    "duration_minutes": "Длительность", "comment": "Комментарий", "checked_credentials": "Сведения",
    "category": "Категория", "name": "Название", "subject": "Тема", "file": "Файл",
    "start_date": "Начало работы", "end_date": "Окончание работы", "is_current": "Работаю сейчас",
}


def _num(value):
    return f"{value:g}" if isinstance(value, float) else str(value)


def message(error: dict) -> str:
    kind, ctx = error.get("type", ""), error.get("ctx") or {}
    texts = {
        "missing": "обязательное поле",
        "greater_than": f"значение должно быть больше {_num(ctx.get('gt'))}",
        "greater_than_equal": f"значение должно быть не меньше {_num(ctx.get('ge'))}",
        "less_than": f"значение должно быть меньше {_num(ctx.get('lt'))}",
        "less_than_equal": f"значение должно быть не больше {_num(ctx.get('le'))}",
        "string_too_short": f"не короче {ctx.get('min_length')} символов",
        "string_too_long": f"не длиннее {ctx.get('max_length')} символов",
        "too_short": f"выберите не меньше {ctx.get('min_length')}",
        "too_long": f"выберите не больше {ctx.get('max_length')}",
        "int_parsing": "введите целое число", "int_type": "введите целое число",
        "int_from_float": "введите целое число",
        "float_parsing": "введите число", "float_type": "введите число",
        "bool_parsing": "некорректное значение", "bool_type": "некорректное значение",
        "date_parsing": "некорректная дата", "date_from_datetime_parsing": "некорректная дата",
        "datetime_parsing": "некорректные дата и время", "datetime_from_date_parsing": "некорректные дата и время",
        "literal_error": "недопустимое значение", "enum": "недопустимое значение",
        "string_pattern_mismatch": "неверный формат", "string_type": "ожидается текст",
        "list_type": "ожидается список", "dict_type": "ожидается набор значений",
        "json_invalid": "некорректный формат запроса", "model_attributes_type": "некорректный формат запроса",
    }
    if kind == "value_error":
        return str(ctx.get("error") or error.get("msg", "")).removeprefix("Value error, ")
    return texts.get(kind, "некорректное значение")


def translate(errors) -> list[dict]:
    result = []
    for e in errors:
        loc = [p for p in e.get("loc", ()) if p not in ("body", "query", "path")]
        field = next((FIELDS[p] for p in reversed(loc) if isinstance(p, str) and p in FIELDS), None)
        text = message(e)
        if field and e.get("type") != "value_error":
            text = f"{field}: {text}"
        result.append({"loc": e.get("loc"), "type": e.get("type"), "msg": text})
    return result


async def validation_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    return JSONResponse({"detail": jsonable_encoder(translate(exc.errors()))}, status_code=422)
