"""Модуль «Аутентификация и роли» (ФТ-1) и обращение в поддержку (ФТ-15)."""
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import Connection
from sqlalchemy.exc import IntegrityError

from .. import config, notifications, timezone
from ..db import get_db, row, scalar
from ..schemas import LoginIn, RegisterIn, SupportIn
from ..security import create_token, current_user, hash_password, verify_password

router = APIRouter(prefix="/api", tags=["auth"])


@router.post("/auth/register", status_code=201)
def register(data: RegisterIn, db: Connection = Depends(get_db, scope="function")):
    email = data.email.strip().lower()
    if scalar(db, "SELECT 1 FROM users WHERE email = :e", e=email):
        raise HTTPException(status.HTTP_409_CONFLICT, "Пользователь с таким email уже зарегистрирован")
    try:
        user = row(db, """INSERT INTO users (email, password_hash, role, full_name, consent_pd_at)
                          VALUES (:e, :h, :r, :n, :c) RETURNING id, email, role, full_name""",
                   e=email, h=hash_password(data.password), r=data.role, n=data.full_name.strip(),
                   c=timezone.now())
    except IntegrityError:
        raise HTTPException(status.HTTP_409_CONFLICT, "Пользователь с таким email уже зарегистрирован")
    return {"token": create_token(user["id"], user["role"]), "user": user}


@router.post("/auth/login")
def login(data: LoginIn, db: Connection = Depends(get_db, scope="function")):
    user = row(db, "SELECT id, email, role, full_name, password_hash FROM users WHERE email = :e",
               e=data.email.strip().lower())
    if not user or not verify_password(data.password, user.pop("password_hash")):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Неверный email или пароль")
    return {"token": create_token(user["id"], user["role"]), "user": user}


@router.get("/auth/me")
def me(user: dict = Depends(current_user)):
    return user


@router.post("/support", status_code=202)
def support(data: SupportIn, user: dict = Depends(current_user)):
    notifications.send(config.ADMIN_EMAIL, f"Обращение в поддержку: {data.subject}",
                       f"От {user['full_name']} <{user['email']}>: {data.message}",
                       reply_to=user["email"])
    return {"status": "accepted"}
