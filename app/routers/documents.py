"""Загрузка и выдача файлов только владельцу квалификации и администратору."""
from fastapi import APIRouter, Depends, HTTPException, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import Connection

from ..db import execute, get_db, row
from ..security import current_user, specialist_only
from ..services.credential_documents import (
    document_path, read_document, remove_file, reset_verification, save_file,
)

router = APIRouter(prefix="/api", tags=["credential documents"])


def owned_credential(db, user, cred_id):
    # Порядок блокировок совпадает с модерацией: сначала профиль, затем квалификация.
    profile = row(db, "SELECT id FROM specialist_profiles WHERE user_id = :u FOR UPDATE", u=user["id"])
    credential = row(db, "SELECT * FROM credentials WHERE id = :id AND specialist_id = :s FOR UPDATE",
                     id=cred_id, s=profile["id"]) if profile else None
    if not credential:
        raise HTTPException(404, "Запись не найдена")
    return credential


@router.post("/me/credentials/{cred_id}/document")
def upload_document(cred_id: int, file: UploadFile, user: dict = Depends(specialist_only),
                    db: Connection = Depends(get_db, scope="function")):
    credential = owned_credential(db, user, cred_id)
    data, name, mime, suffix = read_document(file)
    key = save_file(data, suffix)
    try:
        execute(db, """UPDATE credentials SET file_name = :n, file_key = :k, file_type = :t,
                       file_size = :s, is_checked = false WHERE id = :id""",
                n=name, k=key, t=mime, s=len(data), id=cred_id)
        reset_verification(db, credential["specialist_id"])
        # Удаляем предыдущий файл только после фиксации ссылки на новый.
        db.commit()
    except Exception:
        remove_file(key)
        raise
    remove_file(credential["file_key"])
    return {"file_name": name, "file_size": len(data)}


@router.delete("/me/credentials/{cred_id}/document", status_code=204)
def delete_document(cred_id: int, user: dict = Depends(specialist_only), db: Connection = Depends(get_db, scope="function")):
    credential = owned_credential(db, user, cred_id)
    if not credential["file_key"]:
        raise HTTPException(404, "Документ не найден")
    execute(db, """UPDATE credentials SET file_name = NULL, file_key = NULL, file_type = NULL,
                   file_size = NULL, is_checked = false WHERE id = :id""", id=cred_id)
    reset_verification(db, credential["specialist_id"])
    db.commit()
    remove_file(credential["file_key"])


@router.get("/credentials/{cred_id}/document")
def download_document(cred_id: int, user: dict = Depends(current_user), db: Connection = Depends(get_db, scope="function")):
    credential = row(db, """SELECT c.*, p.user_id FROM credentials c
                            JOIN specialist_profiles p ON p.id = c.specialist_id WHERE c.id = :id""", id=cred_id)
    if not credential or (user["role"] != "admin" and credential["user_id"] != user["id"]):
        raise HTTPException(404, "Документ не найден")
    if not credential["file_key"]:
        raise HTTPException(404, "Документ не найден")
    path = document_path(credential["file_key"])
    if not path.is_file():
        raise HTTPException(404, "Файл не найден в хранилище")
    return FileResponse(path, filename=credential["file_name"], media_type=credential["file_type"],
                        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})
