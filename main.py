"""
Точка входа. Запуск: python main.py

Фоновые сервисы (polling статуса криптоинвойсов и, опционально, webhook-сервер
CryptoBot) стартуют автоматически вместе с диспетчером.
"""
import asyncio
import logging
import sys

from dotenv import load_dotenv

from bot.config import Config
from bot.bot import setup_bot
from database.db import Database

load_dotenv()

logger = logging.getLogger(__name__)


def configure_logging(debug: bool):
    root = logging.getLogger()

    root.handlers.clear()
    root.setLevel(logging.CRITICAL)

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter("%(message)s"))

    messages_logger = logging.getLogger("messages")
    messages_logger.handlers.clear()
    messages_logger.addHandler(handler)
    messages_logger.setLevel(logging.INFO)
    messages_logger.propagate = False


async def main():
    config = Config.from_env()
    configure_logging(config.DEBUG)

    if not config.BOT_TOKEN:
        raise ValueError("BOT_TOKEN не задан в .env")
    if not config.ADMIN_IDS:
        raise ValueError("ADMIN_IDS не задан в .env (укажите через запятую)")

    db = Database()
    await db.init()
    logger.info("База данных инициализирована")

    bot, dp = setup_bot(config, db)
    logger.info("Бот запущен%s", " (DEBUG: логи сообщений в консоли)" if config.DEBUG else "")

    try:
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
