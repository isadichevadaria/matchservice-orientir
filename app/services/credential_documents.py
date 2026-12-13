"""Закрытое хранилище документов о квалификации. Один файл на запись."""
from io import BytesIO
import logging
from pathlib import Path
import re
from uuid import uuid4
import warnings

from fastapi import HTTPException, UploadFile
from PIL import Image, UnidentifiedImageError

from .. import config
from ..db import execute

log = logging.getLogger(__name__)


def document_path(key: str) -> Path:
    # Только сгенерированные сервером имена, без путей из пользовательского ввода.
    if not re.fullmatch(r"[0-9a-f]{32}\.(pdf|jpg|png)", key):
        raise HTTPException(404, "Документ не найден")
    return config.QUALIFICATION_UPLOAD_DIR / key


def remove_file(key: str | None):
    if key:
        try:
            document_path(key).unlink(missing_ok=True)
        except OSError:
            log.exception("Не удалось удалить файл квалификации %s", key)


def read_document(upload: UploadFile) -> tuple[bytes, str, str, str]:
    try:
        data = upload.file.read(config.QUALIFICATION_MAX_BYTES + 1)
    finally:
        upload.file.close()
    if len(data) > config.QUALIFICATION_MAX_BYTES:
        raise HTTPException(413, "Размер файла не должен превышать 10 МБ")
    if not data:
        raise HTTPException(400, "Выбран пустой файл")
    name = Path((upload.filename or "document").replace("\\", "/")).name
    name = "".join(c for c in name if c.isprintable())[:150] or "document"
    suffix = Path(name).suffix.lower()
    if suffix == ".pdf" and data.startswith(b"%PDF-") and b"%%EOF" in data[-1024:]:
        return data, name, "application/pdf", ".pdf"
    if suffix in {".jpg", ".jpeg", ".png"}:
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error", Image.DecompressionBombWarning)
                with Image.open(BytesIO(data)) as img:
                    expected = "PNG" if suffix == ".png" else "JPEG"
                    if img.format != expected:
                        raise ValueError("File format mismatch")
                    img.verify()
            return data, name, "image/png" if expected == "PNG" else "image/jpeg", ".png" if expected == "PNG" else ".jpg"
        except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError,
                Image.DecompressionBombWarning):
            pass
    raise HTTPException(400, "Прикрепите документ PDF, JPG или PNG соответствующего формата")


def save_file(data: bytes, suffix: str) -> str:
    directory = config.QUALIFICATION_UPLOAD_DIR
    key = uuid4().hex + suffix
    try:
        directory.mkdir(parents=True, exist_ok=True)
        with document_path(key).open("xb") as target:
            target.write(data)
        document_path(key).chmod(0o600)
    except OSError:
        remove_file(key)
        raise HTTPException(503, "Не удалось сохранить документ. Попробуйте позже")
    return key


def reset_verification(db, profile_id: int):
    """Переходы статуса профиля после изменения сведений о квалификации:
    проверенный профиль возвращается на проверку, а профиль без единого
    прикрепленного документа снимается с проверки (статус «черновик»)."""
    execute(db, """UPDATE specialist_profiles p SET verification_status = CASE
                       WHEN p.verification_status IN ('verified', 'pending')
                            AND NOT EXISTS (SELECT 1 FROM credentials c
                                             WHERE c.specialist_id = p.id AND c.file_key IS NOT NULL)
                       THEN 'draft'
                       WHEN p.verification_status = 'verified' THEN 'pending'
                       ELSE p.verification_status END
                   WHERE p.id = :id""", id=profile_id)


def has_document(credential: dict) -> bool:
    """Файл привязан к записи и действительно есть в хранилище."""
    return bool(credential.get("file_key")) and document_path(credential["file_key"]).is_file()
