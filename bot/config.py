"""
Конфигурация бота, загружаемая из переменных окружения (.env).
"""
import os
from dataclasses import dataclass, field
from typing import List, Tuple


def _parse_bool(raw: str) -> bool:
    return str(raw).strip().lower() in {"1", "true", "yes", "y", "on"}


@dataclass
class Config:
    # ── Основное ────────────────────────────────────────────────────────────
    BOT_TOKEN: str = ""
    ADMIN_IDS: List[int] = field(default_factory=list)
    SUPPORT_USERNAME: str = "support"
    DATABASE_URL: str = "sqlite+aiosqlite:///./bot.db"

    # ── Режим разработки / мониторинг ──────────────────────────────────────
    # DEBUG=true включает построчный вывод входящих сообщений в консоль (stdout).
    DEBUG: bool = False

    # ── Приветственное фото на /start ──────────────────────────────────────
    # Можно указать локальный путь (START_PHOTO_PATH) ИЛИ готовый Telegram file_id
    # (START_PHOTO_FILE_ID). file_id имеет приоритет — он быстрее.
    START_PHOTO_PATH: str = "assets/start.jpg"
    START_PHOTO_FILE_ID: str = ""

    # ── CryptoBot (платежи криптой) ────────────────────────────────────────
    # Токен из @CryptoBot → Crypto Pay → My Apps → Create App.
    CRYPTO_BOT_TOKEN: str = ""
    CRYPTO_API_BASE: str = "https://pay.crypt.bot/api"   # тестнет: https://testnet-pay.crypt.bot/api
    CRYPTO_ASSET: str = "USDT"          # актив инвойса: USDT / TON / BTC / ETH ...
    CRYPTO_RUB_PER_UNIT: float = 90.0   # грубый курс RUB→ASSET (1 USDT ≈ 90 ₽)
    CRYPTO_POLL_INTERVAL: int = 15      # как часто (сек) опрашивать статус инвойсов
    CRYPTO_INVOICE_TTL_MIN: int = 60    # время жизни инвойса в минутах

    # Webhook CryptoBot (необязательно — по умолчанию работает polling).
    USE_CRYPTO_WEBHOOK: bool = False
    WEBHOOK_HOST: str = "0.0.0.0"
    WEBHOOK_PORT: int = 8080
    WEBHOOK_PATH: str = "/cryptobot/webhook"

    # ── Загрузка изображений категорий ─────────────────────────────────────
    MEDIA_DIR: str = "media/categories"
    MAX_IMAGE_MB: int = 10
    ALLOWED_IMAGE_MIME: Tuple[str, ...] = (
        "image/jpeg", "image/png", "image/webp",
    )

    @property
    def max_image_bytes(self) -> int:
        return self.MAX_IMAGE_MB * 1024 * 1024

    @classmethod
    def from_env(cls) -> "Config":
        admin_ids_raw = os.getenv("ADMIN_IDS", "")
        admin_ids = [int(x.strip()) for x in admin_ids_raw.split(",") if x.strip().lstrip("-").isdigit()]
        return cls(
            BOT_TOKEN=os.getenv("BOT_TOKEN", ""),
            ADMIN_IDS=admin_ids,
            SUPPORT_USERNAME=os.getenv("SUPPORT_USERNAME", "support"),
            DATABASE_URL=os.getenv("DATABASE_URL", "sqlite+aiosqlite:///./bot.db"),
            DEBUG=_parse_bool(os.getenv("DEBUG", "false")),
            START_PHOTO_PATH=os.getenv("START_PHOTO_PATH", "assets/start.jpg"),
            START_PHOTO_FILE_ID=os.getenv("START_PHOTO_FILE_ID", ""),
            CRYPTO_BOT_TOKEN=os.getenv("CRYPTO_BOT_TOKEN", ""),
            CRYPTO_API_BASE=os.getenv("CRYPTO_API_BASE", "https://pay.crypt.bot/api"),
            CRYPTO_ASSET=os.getenv("CRYPTO_ASSET", "USDT"),
            CRYPTO_RUB_PER_UNIT=float(os.getenv("CRYPTO_RUB_PER_UNIT", "90")),
            CRYPTO_POLL_INTERVAL=int(os.getenv("CRYPTO_POLL_INTERVAL", "15")),
            CRYPTO_INVOICE_TTL_MIN=int(os.getenv("CRYPTO_INVOICE_TTL_MIN", "60")),
            USE_CRYPTO_WEBHOOK=_parse_bool(os.getenv("USE_CRYPTO_WEBHOOK", "false")),
            WEBHOOK_HOST=os.getenv("WEBHOOK_HOST", "0.0.0.0"),
            WEBHOOK_PORT=int(os.getenv("WEBHOOK_PORT", "8080")),
            WEBHOOK_PATH=os.getenv("WEBHOOK_PATH", "/cryptobot/webhook"),
            MEDIA_DIR=os.getenv("MEDIA_DIR", "media/categories"),
            MAX_IMAGE_MB=int(os.getenv("MAX_IMAGE_MB", "10")),
        )
