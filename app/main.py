"""Точка входа серверного приложения (модульный монолит, ADR-2)."""
from pathlib import Path

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.staticfiles import StaticFiles

from .errors import validation_handler
from .routers import admin, applications, auth, cabinet, catalog, documents, requests

app = FastAPI(
    title="Сервис подбора психолога или ментора",
    version="1.1.0",
    description="REST API: анкета, подбор с объяснением, запись к специалисту, проверка профилей.",
)
app.add_exception_handler(RequestValidationError, validation_handler)

for module in (auth, catalog, requests, applications, cabinet, admin, documents):
    app.include_router(module.router)


@app.get("/api/health", tags=["service"])
def health():
    return {"status": "ok"}


# веб-клиент (HTML, CSS, JavaScript) раздается тем же приложением
app.mount("/", StaticFiles(directory=Path(__file__).resolve().parent.parent / "static", html=True), name="static")
