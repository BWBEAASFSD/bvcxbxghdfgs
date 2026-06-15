"""
Безопасная обработка изображений категорий.

Решает типичные причины ошибки «добавление картинки в категорию»:
  - валидация по MIME и размеру;
  - безопасное сохранение с уникальным именем (uuid + расширение);
  - аккуратная обработка ошибок (исключения с понятным текстом для админа).

Бот рассылает картинки по Telegram file_id, поэтому основной идентификатор —
photo_file_id. Локальная копия (image_path) сохраняется для бэкапа/панели.
"""
import logging
import os
import uuid
from typing import Optional, Tuple

from aiogram import Bot
from aiogram.types import Message

logger = logging.getLogger("images")

MIME_TO_EXT = {
    "image/jpeg": "jpg",
    "image/jpg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
}


class ImageValidationError(Exception):
    """Картинка не прошла валидацию (тип/размер/формат). Текст — для админа."""


def extract_image(message: Message) -> Tuple[str, str, int]:
    """
    Достаёт изображение из сообщения (как фото или как файл-картинку).
    Возвращает (file_id, mime, size_bytes). Бросает ImageValidationError.
    """
    if message.photo:
        # Telegram сжимает фото в JPEG; берём максимальный размер.
        photo = message.photo[-1]
        return photo.file_id, "image/jpeg", (photo.file_size or 0)

    if message.document and (message.document.mime_type or "").lower().startswith("image/"):
        doc = message.document
        return doc.file_id, doc.mime_type.lower(), (doc.file_size or 0)

    raise ImageValidationError(
        "Это не изображение. Отправьте фото или файл-картинку (JPEG/PNG/WEBP)."
    )


def validate(mime: str, size: int, allowed_mime, max_bytes: int):
    if mime not in allowed_mime:
        allowed = ", ".join(sorted(allowed_mime))
        raise ImageValidationError(
            f"Недопустимый формат «{mime}». Разрешены: {allowed}."
        )
    if size and size > max_bytes:
        raise ImageValidationError(
            f"Файл слишком большой ({size / 1024 / 1024:.1f} МБ). "
            f"Максимум — {max_bytes // 1024 // 1024} МБ."
        )


async def process_category_image(
    bot: Bot, message: Message, *, media_dir: str, allowed_mime, max_bytes: int,
) -> Tuple[str, Optional[str]]:
    """
    Полный безопасный цикл: извлечь → проверить → скачать и сохранить.
    Возвращает (photo_file_id, image_path|None). Бросает ImageValidationError
    при некорректном файле. Сбой локального сохранения не критичен — file_id
    всё равно возвращается (картинка работает в боте).
    """
    file_id, mime, size = extract_image(message)
    validate(mime, size, allowed_mime, max_bytes)

    image_path: Optional[str] = None
    try:
        os.makedirs(media_dir, exist_ok=True)
        ext = MIME_TO_EXT.get(mime, "jpg")
        filename = f"{uuid.uuid4().hex}.{ext}"
        dest = os.path.join(media_dir, filename)
        tg_file = await bot.get_file(file_id)
        await bot.download_file(tg_file.file_path, destination=dest)
        image_path = dest
    except Exception as e:
        # Локальная копия не обязательна — не валим весь апдейт категории.
        logger.warning(f"Не удалось сохранить локальную копию картинки: {e}")
        image_path = None

    return file_id, image_path
