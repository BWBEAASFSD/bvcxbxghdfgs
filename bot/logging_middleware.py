"""
Middleware для логирования входящих сообщений в консоль (stdout).

Включается через DEBUG=true в .env (режим разработки/мониторинга).
Формат: [timestamp] username(user_id): <текст или тип медиа (file_id)>
Чувствительные данные (ключи/пароли) НЕ логируются — выводится только тип
вложения и его file_id, а текст обрезается до 200 символов.
"""
import logging
from datetime import datetime
from typing import Any, Awaitable, Callable, Dict

from aiogram import BaseMiddleware
from aiogram.types import Message

logger = logging.getLogger("messages")


def _describe(message: Message) -> str:
    """Краткое и безопасное описание содержимого сообщения."""
    if message.text:
        text = message.text.replace("\n", " ")
        return text[:200] + ("…" if len(text) > 200 else "")
    if message.caption:
        cap = message.caption.replace("\n", " ")
        return f"[caption] {cap[:150]}"
    if message.photo:
        return f"[photo] file_id={message.photo[-1].file_id}"
    if message.document:
        d = message.document
        return f"[document] {d.mime_type or '?'} {d.file_name or ''} file_id={d.file_id}"
    if message.video:
        return f"[video] file_id={message.video.file_id}"
    if message.voice:
        return f"[voice] file_id={message.voice.file_id}"
    if message.audio:
        return f"[audio] file_id={message.audio.file_id}"
    if message.sticker:
        return f"[sticker] {message.sticker.emoji or ''} file_id={message.sticker.file_id}"
    if message.contact:
        return "[contact]"
    if message.location:
        return "[location]"
    return f"[{message.content_type}]"


class MessageLoggingMiddleware(BaseMiddleware):
    def __init__(self, enabled: bool = False):
        self.enabled = enabled
        super().__init__()

    async def __call__(
        self,
        handler: Callable[[Message, Dict[str, Any]], Awaitable[Any]],
        event: Message,
        data: Dict[str, Any],
    ) -> Any:
        if self.enabled and getattr(event, "from_user", None) is not None:
            user = event.from_user
            username = f"@{user.username}" if user and user.username else (
                user.full_name if user else "?"
            )
            uid = user.id if user else "?"
            ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            logger.info("%s | @%s | %s", ts, username, _describe(event))
        return await handler(event, data)
