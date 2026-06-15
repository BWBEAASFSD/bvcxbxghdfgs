"""Утилиты для безопасной работы с сообщениями Telegram."""


async def smart_edit(message, text, reply_markup=None, parse_mode="HTML"):
    """
    Безопасно обновляет сообщение.

    Если сообщение — фото/медиа (у него нет .text), вызвать edit_text нельзя
    (Telegram: "there is no text in the message to edit"). В этом случае старое
    сообщение удаляется и отправляется новое текстовое.
    """
    try:
        if getattr(message, "text", None) is not None:
            await message.edit_text(text, reply_markup=reply_markup, parse_mode=parse_mode)
            return
    except Exception:
        pass
    try:
        await message.delete()
    except Exception:
        pass
    await message.answer(text, reply_markup=reply_markup, parse_mode=parse_mode)
