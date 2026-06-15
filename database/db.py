"""
Async database layer using aiosqlite.
Extended: category photos, bot messages/texts, card payments, CryptoBot invoices, payment screenshots review.
"""
import aiosqlite
import json
from datetime import datetime
from typing import Optional, List, Dict, Any


DB_PATH = "bot.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER UNIQUE NOT NULL,
    username    TEXT,
    full_name   TEXT,
    created_at  DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS categories (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL,
    description TEXT,
    photo_file_id TEXT,
    image_path  TEXT,
    channel_id  INTEGER NOT NULL,
    is_active   INTEGER DEFAULT 1,
    created_at  DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS plans (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    category_id   INTEGER NOT NULL REFERENCES categories(id) ON DELETE CASCADE,
    name          TEXT NOT NULL,
    duration_days INTEGER NOT NULL,
    price         REAL NOT NULL,
    is_active     INTEGER DEFAULT 1,
    created_at    DATETIME DEFAULT CURRENT_TIMESTAMP
);


CREATE TABLE IF NOT EXISTS products (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    title               TEXT NOT NULL,
    sku                 TEXT UNIQUE NOT NULL,
    price               REAL NOT NULL,
    currency            TEXT DEFAULT 'RUB',
    custom_description  TEXT,
    emoji_prefix        TEXT DEFAULT '',
    visible_in_catalog  INTEGER DEFAULT 1,
    type                TEXT NOT NULL CHECK(type IN ('link', 'channel')),
    category_id         INTEGER REFERENCES categories(id) ON DELETE SET NULL,
    duration_days       INTEGER DEFAULT 30,
    is_active           INTEGER DEFAULT 1,
    created_at          DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS product_card_payment_requests (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id         INTEGER NOT NULL REFERENCES users(id),
    product_id      INTEGER NOT NULL REFERENCES products(id),
    card_method_id  INTEGER NOT NULL REFERENCES card_payment_methods(id),
    screenshot_file_id TEXT,
    status          TEXT DEFAULT 'pending',
    admin_message_id INTEGER,
    created_at      DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS product_payments (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id       INTEGER NOT NULL,
    product_id    INTEGER NOT NULL REFERENCES products(id),
    amount        REAL NOT NULL,
    currency      TEXT DEFAULT 'RUB',
    payment_type  TEXT DEFAULT 'card',
    status        TEXT DEFAULT 'confirmed',
    created_at    DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS product_crypto_invoices (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id     TEXT NOT NULL UNIQUE,
    invoice_id   INTEGER,
    user_id      INTEGER NOT NULL,
    product_id   INTEGER NOT NULL REFERENCES products(id),
    amount       REAL NOT NULL,
    currency     TEXT NOT NULL,
    fiat_amount  REAL,
    status       TEXT DEFAULT 'active',
    pay_url      TEXT,
    created_at   DATETIME DEFAULT CURRENT_TIMESTAMP,
    paid_at      DATETIME
);

CREATE TABLE IF NOT EXISTS support_tickets (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL,
    user_name   TEXT,
    message     TEXT NOT NULL,
    attachments TEXT DEFAULT '[]',
    status      TEXT DEFAULT 'new' CHECK(status IN ('new', 'in_progress', 'resolved')),
    created_at  DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS support_responses (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    ticket_id   INTEGER NOT NULL REFERENCES support_tickets(id) ON DELETE CASCADE,
    admin_id    INTEGER NOT NULL,
    message     TEXT NOT NULL,
    created_at  DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS subscriptions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL REFERENCES users(id),
    plan_id     INTEGER NOT NULL REFERENCES plans(id),
    category_id INTEGER NOT NULL REFERENCES categories(id),
    expires_at  DATETIME NOT NULL,
    created_at  DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS payments (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL,
    plan_id     INTEGER NOT NULL,
    amount      REAL NOT NULL,
    payment_type TEXT DEFAULT 'telegram',
    status      TEXT DEFAULT 'confirmed',
    created_at  DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS card_payment_requests (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id         INTEGER NOT NULL REFERENCES users(id),
    plan_id         INTEGER NOT NULL REFERENCES plans(id),
    card_method_id  INTEGER NOT NULL REFERENCES card_payment_methods(id),
    screenshot_file_id TEXT,
    status          TEXT DEFAULT 'pending',
    admin_message_id INTEGER,
    created_at      DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS card_payment_methods (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL,
    details     TEXT NOT NULL,
    is_active   INTEGER DEFAULT 1,
    created_at  DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS bot_texts (
    key               TEXT PRIMARY KEY,
    russian_label     TEXT,
    value             TEXT NOT NULL,
    supports_markdown INTEGER DEFAULT 1,
    sample_preview    TEXT,
    description       TEXT
);

CREATE TABLE IF NOT EXISTS crypto_invoices (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id     TEXT NOT NULL UNIQUE,      -- наш внутренний ID заказа
    invoice_id   INTEGER,                   -- ID инвойса в CryptoBot
    user_id      INTEGER NOT NULL,
    plan_id      INTEGER NOT NULL,
    category_id  INTEGER NOT NULL,
    amount       REAL NOT NULL,             -- сумма в крипте (asset)
    currency     TEXT NOT NULL,             -- asset, например USDT
    fiat_amount  REAL,                      -- исходная сумма в ₽ (для логов)
    status       TEXT DEFAULT 'active',     -- active | paid | expired | delivered
    pay_url      TEXT,
    created_at   DATETIME DEFAULT CURRENT_TIMESTAMP,
    paid_at      DATETIME
);
"""

DEFAULT_TEXTS = {
    "welcome": {
        "value": "👋 Привет, {name}!\n\nЭто бот для покупки доступа к приватным каналам, ссылок и текстовых материалов.",
        "russian_label": "Приветствие на /start",
        "supports_markdown": True,
        "sample_preview": "👋 Привет, Иван!\n\nЭто бот для покупки доступа...",
    },
    "start_catalog_intro": {
        "value": "📦 <b>Каталог товаров</b>",
        "russian_label": "Заголовок каталога в /start",
        "supports_markdown": True,
        "sample_preview": "📦 Каталог товаров",
    },
    "catalog_title": {
        "value": "📦 <b>Каталог товаров</b>\n\nВыберите товар:",
        "russian_label": "Заголовок полного каталога",
        "supports_markdown": True,
        "sample_preview": "📦 Каталог товаров\n\nВыберите товар:",
    },
    "empty_catalog": {
        "value": "📦 Каталог скоро пополнится.",
        "russian_label": "Пустой каталог",
        "supports_markdown": True,
        "sample_preview": "📦 Каталог скоро пополнится.",
    },
    "product_open": {
        "value": "{emoji}<b>{title}</b>\n\n{description}\n\n💰 Цена: <b>{price} {currency}</b>",
        "russian_label": "Карточка товара",
        "supports_markdown": True,
        "sample_preview": "🔥 Название\n\nОписание\n\n💰 Цена: 500 RUB",
    },
    "btn_pay": {"value": "💳 Оплатить", "russian_label": "Кнопка оплаты", "supports_markdown": False, "sample_preview": "💳 Оплатить"},
    "main_menu_title": {"value": "🏠 Главное меню:", "russian_label": "Заголовок главного меню", "supports_markdown": True, "sample_preview": "🏠 Главное меню:"},
    "btn_catalog": {"value": "📦 Каталог товаров", "russian_label": "Кнопка «Каталог»", "supports_markdown": False, "sample_preview": "📦 Каталог товаров"},
    "btn_my_subs": {"value": "🎫 Мои покупки", "russian_label": "Кнопка «Мои покупки»", "supports_markdown": False, "sample_preview": "🎫 Мои покупки"},
    "btn_help": {"value": "❓ Поддержка", "russian_label": "Кнопка «Поддержка»", "supports_markdown": False, "sample_preview": "❓ Поддержка"},
    "btn_admin": {"value": "⚙️ Админ панель", "russian_label": "Кнопка «Админ панель»", "supports_markdown": False, "sample_preview": "⚙️ Админ панель"},
    "help_text": {
        "value": "❓ <b>Поддержка</b>\n\nОтправьте ваш вопрос обычным сообщением — мы создадим заявку и ответим здесь.",
        "russian_label": "Текст поддержки",
        "supports_markdown": True,
        "sample_preview": "❓ Поддержка\n\nОтправьте ваш вопрос...",
    },
    "support_created": {
        "value": "✅ Заявка support#{id} создана. Мы ответим в этом чате.",
        "russian_label": "Заявка поддержки создана",
        "supports_markdown": True,
        "sample_preview": "✅ Заявка support#12 создана.",
    },
    "support_admin_reply": {
        "value": "💬 <b>Ответ поддержки по заявке support#{id}</b>\n\n{message}",
        "russian_label": "Ответ поддержки пользователю",
        "supports_markdown": True,
        "sample_preview": "💬 Ответ поддержки по заявке support#12...",
    },
    "payment_choose_method": {
        "value": "💳 <b>Выберите способ оплаты</b>\n\n🛍 Товар: <b>{product_title}</b>\n💰 Стоимость: <b>{price} {currency}</b>",
        "russian_label": "Выбор способа оплаты",
        "supports_markdown": True,
        "sample_preview": "💳 Выберите способ оплаты...",
    },
    "btn_pay_crypto": {"value": "🔐 Оплата CryptoBot", "russian_label": "Кнопка CryptoBot", "supports_markdown": False, "sample_preview": "🔐 Оплата CryptoBot"},
    "btn_pay_card": {"value": "💳 Перевод на карту", "russian_label": "Кнопка оплаты картой", "supports_markdown": False, "sample_preview": "💳 Перевод на карту"},
    "card_payment_instruction": {
        "value": "💳 <b>Оплата переводом на карту</b>\n\n🛍 Товар: <b>{product_title}</b>\n💰 Сумма к оплате: <b>{price} {currency}</b>\n\n📲 Реквизиты:\n<b>{card_details}</b>\n\nПосле перевода нажмите кнопку ниже и отправьте скриншот чека.",
        "russian_label": "Инструкция оплаты картой",
        "supports_markdown": True,
        "sample_preview": "💳 Оплата переводом на карту...",
    },
    "btn_paid": {"value": "✅ Я оплатил", "russian_label": "Кнопка «Я оплатил»", "supports_markdown": False, "sample_preview": "✅ Я оплатил"},
    "send_screenshot": {"value": "📸 Пожалуйста, отправьте скриншот чека об оплате.", "russian_label": "Запрос скриншота", "supports_markdown": True, "sample_preview": "📸 Пожалуйста, отправьте скриншот..."},
    "payment_pending": {"value": "⏳ <b>Оплата на проверке</b>\n\nВаш чек получен и ожидает подтверждения администратором.", "russian_label": "Оплата ожидает проверки", "supports_markdown": True, "sample_preview": "⏳ Оплата на проверке..."},
    "product_payment_approved": {
        "value": "✅ <b>Оплата подтверждена!</b>\n\n🛍 Товар: <b>{product_title}</b>\n\n{delivery}",
        "russian_label": "Оплата товара подтверждена",
        "supports_markdown": True,
        "sample_preview": "✅ Оплата подтверждена!",
    },
    "payment_rejected": {"value": "❌ <b>Оплата отклонена</b>\n\nПожалуйста, свяжитесь с поддержкой: @{support}", "russian_label": "Оплата отклонена", "supports_markdown": True, "sample_preview": "❌ Оплата отклонена"},
    "crypto_success": {"value": "✅ <b>Оплата через CryptoBot прошла успешно!</b>\n\n🛍 Товар: <b>{product_title}</b>\n\n{delivery}", "russian_label": "Успешная оплата CryptoBot", "supports_markdown": True, "sample_preview": "✅ Оплата через CryptoBot прошла успешно!"},
    "no_subs": {"value": "🎫 У вас пока нет покупок. Перейдите в каталог, чтобы приобрести товар.", "russian_label": "Нет покупок", "supports_markdown": True, "sample_preview": "🎫 У вас пока нет покупок."},
    "my_subs_title": {"value": "🎫 <b>Ваши покупки:</b>\n\n", "russian_label": "Заголовок покупок", "supports_markdown": True, "sample_preview": "🎫 Ваши покупки:"},
}



class Database:
    def __init__(self, db_path: str = DB_PATH):
        self.db_path = db_path

    async def init(self):
        async with aiosqlite.connect(self.db_path) as db:
            await db.executescript(SCHEMA)
            await db.commit()
        await self._migrate()
        await self._seed_texts()

    async def add_user(self, user_id: int, username: str | None, full_name: str):
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """
                INSERT OR IGNORE INTO users
                (user_id, username, full_name)
                VALUES (?, ?, ?)
                """,
                (user_id, username, full_name)
            )
            await db.commit()

    async def _migrate(self):
        """Безопасно добавляет недостающие колонки в уже существующую БД."""
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute("PRAGMA table_info(categories)")
            cols = {row[1] for row in await cursor.fetchall()}
            if "image_path" not in cols:
                await db.execute("ALTER TABLE categories ADD COLUMN image_path TEXT")

            cursor = await db.execute("PRAGMA table_info(bot_texts)")
            text_cols = {row[1] for row in await cursor.fetchall()}
            for col, ddl in {
                "russian_label": "ALTER TABLE bot_texts ADD COLUMN russian_label TEXT",
                "supports_markdown": "ALTER TABLE bot_texts ADD COLUMN supports_markdown INTEGER DEFAULT 1",
                "sample_preview": "ALTER TABLE bot_texts ADD COLUMN sample_preview TEXT",
            }.items():
                if col not in text_cols:
                    await db.execute(ddl)
            await db.commit()

    async def _seed_texts(self):
        async with aiosqlite.connect(self.db_path) as db:
            for key, meta in DEFAULT_TEXTS.items():
                value = meta["value"] if isinstance(meta, dict) else meta[0]
                label = meta.get("russian_label", key) if isinstance(meta, dict) else meta[1]
                supports = 1 if (meta.get("supports_markdown", True) if isinstance(meta, dict) else True) else 0
                preview = meta.get("sample_preview", value[:80]) if isinstance(meta, dict) else value[:80]
                await db.execute(
                    """INSERT OR IGNORE INTO bot_texts
                       (key, russian_label, value, supports_markdown, sample_preview, description)
                       VALUES (?, ?, ?, ?, ?, ?)""",
                    (key, label, value, supports, preview, label),
                )
                await db.execute(
                    """UPDATE bot_texts
                       SET russian_label = COALESCE(russian_label, ?),
                           supports_markdown = COALESCE(supports_markdown, ?),
                           sample_preview = COALESCE(sample_preview, ?),
                           description = COALESCE(description, ?)
                       WHERE key = ?""",
                    (label, supports, preview, label, key),
                )
            await db.commit()

    # ── BOT TEXTS ──────────────────────────────────────────────────────────────

    async def get_text(self, key: str) -> str:
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute("SELECT value FROM bot_texts WHERE key = ?", (key,))
            row = await cursor.fetchone()
            if row:
                return row[0]
            meta = DEFAULT_TEXTS.get(key, {"value": ""})
            return meta["value"] if isinstance(meta, dict) else meta[0]

    async def set_text(self, key: str, value: str):
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """INSERT INTO bot_texts (key, value) VALUES (?, ?)
                   ON CONFLICT(key) DO UPDATE SET value = excluded.value""",
                (key, value),
            )
            await db.commit()

    async def get_all_texts(self) -> List[Dict]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute("SELECT key, russian_label, value, supports_markdown, sample_preview, description FROM bot_texts ORDER BY key")
            rows = await cursor.fetchall()
            return [dict(r) for r in rows]

    # ── USERS ──────────────────────────────────────────────────────────────────

    async def upsert_user(self, user_id: int, username: Optional[str], full_name: str):
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """
                INSERT OR IGNORE INTO users
                (user_id, username, full_name)
                VALUES (?, ?, ?)
                """,
                (user_id, username, full_name),
            )
            await db.commit()

    async def get_all_user_ids(self) -> List[int]:
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                "SELECT user_id FROM users"
            )
            rows = await cursor.fetchall()
            return [int(r[0]) for r in rows]

    async def get_recent_users(self, limit: int = 20) -> List[Dict]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                "SELECT id, username, full_name, created_at FROM users ORDER BY created_at DESC LIMIT ?",
                (limit,),
            )
            rows = await cursor.fetchall()
            result = []
            for r in rows:
                d = dict(r)
                d["created_at"] = datetime.fromisoformat(d["created_at"]) if d["created_at"] else datetime.now()
                result.append(d)
            return result

    # ── CATEGORIES ─────────────────────────────────────────────────────────────

    async def create_category(self, name: str, description: Optional[str], channel_id: int) -> int:
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                "INSERT INTO categories (name, description, channel_id) VALUES (?, ?, ?)",
                (name, description, channel_id),
            )
            await db.commit()
            return cursor.lastrowid

    async def get_category(self, cat_id: int) -> Optional[Dict]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute("SELECT * FROM categories WHERE id = ?", (cat_id,))
            row = await cursor.fetchone()
            return dict(row) if row else None

    async def get_all_categories(self) -> List[Dict]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute("SELECT * FROM categories ORDER BY name")
            rows = await cursor.fetchall()
            return [dict(r) for r in rows]

    async def get_active_categories(self) -> List[Dict]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute("SELECT * FROM categories WHERE is_active = 1 ORDER BY name")
            rows = await cursor.fetchall()
            return [dict(r) for r in rows]

    async def toggle_category(self, cat_id: int) -> Dict:
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                "UPDATE categories SET is_active = CASE WHEN is_active = 1 THEN 0 ELSE 1 END WHERE id = ?",
                (cat_id,),
            )
            await db.commit()
        return await self.get_category(cat_id)

    async def update_category_field(self, cat_id: int, field: str, value: Any):
        col_map = {
            "name": "name", "desc": "description", "channel": "channel_id",
            "photo": "photo_file_id", "image_path": "image_path",
        }
        col = col_map.get(field)
        if not col:
            raise ValueError(f"Неизвестное поле категории: {field}")
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(f"UPDATE categories SET {col} = ? WHERE id = ?", (value, cat_id))
            await db.commit()

    async def set_category_image(self, cat_id: int, photo_file_id: Optional[str],
                                 image_path: Optional[str]):
        """Атомарно обновляет file_id и локальный путь картинки одной транзакцией."""
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                "UPDATE categories SET photo_file_id = ?, image_path = ? WHERE id = ?",
                (photo_file_id, image_path, cat_id),
            )
            await db.commit()

    async def delete_category(self, cat_id: int):
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("DELETE FROM categories WHERE id = ?", (cat_id,))
            await db.commit()

    # ── PLANS ──────────────────────────────────────────────────────────────────

    async def create_plan(self, category_id: int, name: str, duration_days: int, price: float) -> int:
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                "INSERT INTO plans (category_id, name, duration_days, price) VALUES (?, ?, ?, ?)",
                (category_id, name, duration_days, price),
            )
            await db.commit()
            return cursor.lastrowid

    async def get_plan(self, plan_id: int) -> Optional[Dict]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute("SELECT * FROM plans WHERE id = ?", (plan_id,))
            row = await cursor.fetchone()
            return dict(row) if row else None

    async def get_plans_by_category(self, cat_id: int, active_only: bool = False) -> List[Dict]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            q = "SELECT * FROM plans WHERE category_id = ?"
            params = [cat_id]
            if active_only:
                q += " AND is_active = 1"
            q += " ORDER BY price"
            cursor = await db.execute(q, params)
            rows = await cursor.fetchall()
            return [dict(r) for r in rows]

    async def get_all_plans(self) -> List[Dict]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                """SELECT p.*, p.name as plan_name, c.name as category_name
                   FROM plans p JOIN categories c ON p.category_id = c.id
                   ORDER BY c.name, p.price"""
            )
            rows = await cursor.fetchall()
            return [dict(r) for r in rows]

    async def toggle_plan(self, plan_id: int) -> Dict:
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                "UPDATE plans SET is_active = CASE WHEN is_active = 1 THEN 0 ELSE 1 END WHERE id = ?",
                (plan_id,),
            )
            await db.commit()
        return await self.get_plan(plan_id)

    async def update_plan_field(self, plan_id: int, field: str, value: Any):
        col_map = {"name": "name", "dur": "duration_days", "price": "price"}
        col = col_map.get(field)
        if not col:
            return
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(f"UPDATE plans SET {col} = ? WHERE id = ?", (value, plan_id))
            await db.commit()

    async def delete_plan(self, plan_id: int):
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("DELETE FROM plans WHERE id = ?", (plan_id,))
            await db.commit()

    # ── CARD PAYMENT METHODS ───────────────────────────────────────────────────

    async def create_card_method(self, name: str, details: str) -> int:
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                "INSERT INTO card_payment_methods (name, details) VALUES (?, ?)",
                (name, details),
            )
            await db.commit()
            return cursor.lastrowid

    async def get_card_method(self, method_id: int) -> Optional[Dict]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                "SELECT * FROM card_payment_methods WHERE id = ?", (method_id,)
            )
            row = await cursor.fetchone()
            return dict(row) if row else None

    async def get_all_card_methods(self, active_only: bool = False) -> List[Dict]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            q = "SELECT * FROM card_payment_methods"
            if active_only:
                q += " WHERE is_active = 1"
            q += " ORDER BY id"
            cursor = await db.execute(q)
            rows = await cursor.fetchall()
            return [dict(r) for r in rows]

    async def update_card_method(self, method_id: int, name: str, details: str):
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                "UPDATE card_payment_methods SET name = ?, details = ? WHERE id = ?",
                (name, details, method_id),
            )
            await db.commit()

    async def toggle_card_method(self, method_id: int) -> Dict:
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                "UPDATE card_payment_methods SET is_active = CASE WHEN is_active = 1 THEN 0 ELSE 1 END WHERE id = ?",
                (method_id,),
            )
            await db.commit()
        return await self.get_card_method(method_id)

    async def delete_card_method(self, method_id: int):
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("DELETE FROM card_payment_methods WHERE id = ?", (method_id,))
            await db.commit()

    # ── CARD PAYMENT REQUESTS ──────────────────────────────────────────────────

    async def create_card_payment_request(
        self, user_id: int, plan_id: int, card_method_id: int
    ) -> int:
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                "INSERT INTO card_payment_requests (user_id, plan_id, card_method_id) VALUES (?, ?, ?)",
                (user_id, plan_id, card_method_id),
            )
            await db.commit()
            return cursor.lastrowid

    async def update_card_request_screenshot(self, request_id: int, screenshot_file_id: str):
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                "UPDATE card_payment_requests SET screenshot_file_id = ?, status = 'screenshot_sent' WHERE id = ?",
                (screenshot_file_id, request_id),
            )
            await db.commit()

    async def update_card_request_admin_msg(self, request_id: int, admin_message_id: int):
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                "UPDATE card_payment_requests SET admin_message_id = ? WHERE id = ?",
                (admin_message_id, request_id),
            )
            await db.commit()

    async def get_card_request(self, request_id: int) -> Optional[Dict]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                """SELECT cr.*, p.name as plan_name, p.duration_days, p.price, p.category_id,
                          c.name as cat_name, c.channel_id,
                          u.username, u.full_name,
                          cm.name as method_name, cm.details as method_details
                   FROM card_payment_requests cr
                   JOIN plans p ON cr.plan_id = p.id
                   JOIN categories c ON p.category_id = c.id
                   JOIN users u ON cr.user_id = u.id
                   JOIN card_payment_methods cm ON cr.card_method_id = cm.id
                   WHERE cr.id = ?""",
                (request_id,),
            )
            row = await cursor.fetchone()
            return dict(row) if row else None

    async def set_card_request_status(self, request_id: int, status: str):
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                "UPDATE card_payment_requests SET status = ? WHERE id = ?",
                (status, request_id),
            )
            await db.commit()

    async def get_pending_card_requests(self) -> List[Dict]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                """SELECT cr.*, p.name as plan_name, p.price,
                          c.name as cat_name, u.username, u.full_name
                   FROM card_payment_requests cr
                   JOIN plans p ON cr.plan_id = p.id
                   JOIN categories c ON p.category_id = c.id
                   JOIN users u ON cr.user_id = u.id
                   WHERE cr.status = 'screenshot_sent'
                   ORDER BY cr.created_at""",
            )
            rows = await cursor.fetchall()
            return [dict(r) for r in rows]

    # ── SUBSCRIPTIONS ──────────────────────────────────────────────────────────

    async def create_subscription(
        self, user_id: int, plan_id: int, category_id: int,
        expires_at: datetime, payment_type: str = "telegram"
    ):
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute("SELECT price FROM plans WHERE id = ?", (plan_id,))
            row = await cursor.fetchone()
            price = row[0] if row else 0

            await db.execute(
                "INSERT INTO subscriptions (user_id, plan_id, category_id, expires_at) VALUES (?, ?, ?, ?)",
                (user_id, plan_id, category_id, expires_at.isoformat()),
            )
            await db.execute(
                "INSERT INTO payments (user_id, plan_id, amount, payment_type, status) VALUES (?, ?, ?, ?, 'confirmed')",
                (user_id, plan_id, price, payment_type),
            )
            await db.commit()

    async def get_user_subscriptions(self, user_id: int) -> List[Dict]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                """SELECT s.*, p.name as plan_name, c.name as category_name
                   FROM subscriptions s
                   JOIN plans p ON s.plan_id = p.id
                   JOIN categories c ON s.category_id = c.id
                   WHERE s.user_id = ?
                   ORDER BY s.expires_at DESC""",
                (user_id,),
            )
            rows = await cursor.fetchall()
            result = []
            for r in rows:
                d = dict(r)
                d["expires_at"] = datetime.fromisoformat(d["expires_at"])
                result.append(d)
            return result

    async def get_user_product_payments(self, user_id: int) -> List[Dict]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                """SELECT pp.*, p.title AS product_title, p.type AS product_type
                   FROM product_payments pp
                   JOIN products p ON pp.product_id = p.id
                   WHERE pp.user_id = ?
                   ORDER BY pp.created_at DESC""",
                (user_id,),
            )
            rows = await cursor.fetchall()
            return [dict(r) for r in rows]

    # ── STATS ──────────────────────────────────────────────────────────────────

    async def get_stats(self) -> Dict:
        async with aiosqlite.connect(self.db_path) as db:
            now = datetime.now()
            today = now.date().isoformat()
            month_start = now.replace(day=1).date().isoformat()

            async def scalar(q, *params):
                c = await db.execute(q, params)
                row = await c.fetchone()
                return row[0] if row else 0

            total_users = await scalar("SELECT COUNT(*) FROM users")
            new_today = await scalar("SELECT COUNT(*) FROM users WHERE DATE(created_at) = ?", today)
            total_subs = await scalar("SELECT COUNT(*) FROM subscriptions")
            active_subs = await scalar(
                "SELECT COUNT(*) FROM subscriptions WHERE expires_at > ?", now.isoformat()
            )
            revenue_today = await scalar(
                "SELECT COALESCE(SUM(amount),0) FROM payments WHERE DATE(created_at) = ? AND status='confirmed'", today
            )
            revenue_month = await scalar(
                "SELECT COALESCE(SUM(amount),0) FROM payments WHERE DATE(created_at) >= ? AND status='confirmed'", month_start
            )
            revenue_total = await scalar(
                "SELECT COALESCE(SUM(amount),0) FROM payments WHERE status='confirmed'"
            ) + await scalar(
                "SELECT COALESCE(SUM(amount),0) FROM product_payments WHERE status='confirmed'"
            )
            pending_payments = await scalar(
                "SELECT COUNT(*) FROM card_payment_requests WHERE status = 'screenshot_sent'"
            ) + await scalar(
                "SELECT COUNT(*) FROM product_card_payment_requests WHERE status = 'screenshot_sent'"
            )

            return {
                "total_users": total_users,
                "new_today": new_today,
                "total_subs": total_subs,
                "active_subs": active_subs,
                "revenue_today": round(revenue_today, 2),
                "revenue_month": round(revenue_month, 2),
                "revenue_total": round(revenue_total, 2),
                "pending_payments": pending_payments,
            }


    # ── PRODUCTS ─────────────────────────────────────────────────────────────────

    async def create_product(
        self, title: str, sku: str, price: float, currency: str = "RUB",
        custom_description: str = "", emoji_prefix: str = "", product_type: str = "link",
        category_id: Optional[int] = None, duration_days: int = 30,
    ) -> int:
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                """INSERT INTO products
                   (title, sku, price, currency, custom_description, emoji_prefix, type, category_id, duration_days)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (title, sku, price, currency, custom_description, emoji_prefix, product_type, category_id, duration_days),
            )
            await db.commit()
            return cursor.lastrowid

    async def get_product(self, product_id: int) -> Optional[Dict]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                """SELECT p.*, c.name AS category_name, c.channel_id
                   FROM products p LEFT JOIN categories c ON p.category_id = c.id
                   WHERE p.id = ?""",
                (product_id,),
            )
            row = await cursor.fetchone()
            return dict(row) if row else None

    async def get_catalog_products(self, limit: Optional[int] = None) -> List[Dict]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            q = "SELECT * FROM products WHERE is_active = 1 AND visible_in_catalog = 1 ORDER BY id DESC"
            params = []
            if limit:
                q += " LIMIT ?"
                params.append(limit)
            cursor = await db.execute(q, params)
            rows = await cursor.fetchall()
            return [dict(r) for r in rows]

    async def get_all_products(self) -> List[Dict]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute("SELECT * FROM products ORDER BY id DESC")
            rows = await cursor.fetchall()
            return [dict(r) for r in rows]

    async def update_product_field(self, product_id: int, field: str, value: Any):
        col_map = {
            "title": "title", "sku": "sku", "price": "price", "currency": "currency",
            "description": "custom_description", "emoji": "emoji_prefix", "visible": "visible_in_catalog",
            "type": "type", "category": "category_id", "duration": "duration_days", "active": "is_active",
        }
        col = col_map.get(field)
        if not col:
            raise ValueError(f"Неизвестное поле товара: {field}")
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(f"UPDATE products SET {col} = ? WHERE id = ?", (value, product_id))
            await db.commit()

    async def toggle_product_visible(self, product_id: int) -> Dict:
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                "UPDATE products SET visible_in_catalog = CASE WHEN visible_in_catalog = 1 THEN 0 ELSE 1 END WHERE id = ?",
                (product_id,),
            )
            await db.commit()
        return await self.get_product(product_id)

    async def toggle_product_active(self, product_id: int) -> Dict:
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                "UPDATE products SET is_active = CASE WHEN is_active = 1 THEN 0 ELSE 1 END WHERE id = ?",
                (product_id,),
            )
            await db.commit()
        return await self.get_product(product_id)

    async def delete_product(self, product_id: int):
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("DELETE FROM products WHERE id = ?", (product_id,))
            await db.commit()

    async def create_product_card_request(self, user_id: int, product_id: int, card_method_id: int) -> int:
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                "INSERT INTO product_card_payment_requests (user_id, product_id, card_method_id) VALUES (?, ?, ?)",
                (user_id, product_id, card_method_id),
            )
            await db.commit()
            return cursor.lastrowid

    async def update_product_card_request_screenshot(self, request_id: int, screenshot_file_id: str):
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                "UPDATE product_card_payment_requests SET screenshot_file_id = ?, status = 'screenshot_sent' WHERE id = ?",
                (screenshot_file_id, request_id),
            )
            await db.commit()

    async def update_product_card_request_admin_msg(self, request_id: int, admin_message_id: int):
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                "UPDATE product_card_payment_requests SET admin_message_id = ? WHERE id = ?",
                (admin_message_id, request_id),
            )
            await db.commit()

    async def get_product_card_request(self, request_id: int) -> Optional[Dict]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                """SELECT pr.*, p.title AS product_title, p.price, p.currency, p.custom_description,
                          p.type AS product_type, p.category_id, p.duration_days, c.channel_id,
                          u.username, u.full_name, cm.name AS method_name, cm.details AS method_details
                   FROM product_card_payment_requests pr
                   JOIN products p ON pr.product_id = p.id
                   LEFT JOIN categories c ON p.category_id = c.id
                   JOIN users u ON pr.user_id = u.id
                   JOIN card_payment_methods cm ON pr.card_method_id = cm.id
                   WHERE pr.id = ?""",
                (request_id,),
            )
            row = await cursor.fetchone()
            return dict(row) if row else None

    async def set_product_card_request_status(self, request_id: int, status: str):
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("UPDATE product_card_payment_requests SET status = ? WHERE id = ?", (status, request_id))
            await db.commit()

    async def get_pending_product_card_requests(self) -> List[Dict]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                """SELECT pr.*, p.title AS product_title, p.price, p.currency, u.username, u.full_name
                   FROM product_card_payment_requests pr
                   JOIN products p ON pr.product_id = p.id
                   JOIN users u ON pr.user_id = u.id
                   WHERE pr.status = 'screenshot_sent'
                   ORDER BY pr.created_at"""
            )
            rows = await cursor.fetchall()
            return [dict(r) for r in rows]

    async def create_product_payment(self, user_id: int, product_id: int, amount: float, currency: str, payment_type: str):
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                "INSERT INTO product_payments (user_id, product_id, amount, currency, payment_type, status) VALUES (?, ?, ?, ?, ?, 'confirmed')",
                (user_id, product_id, amount, currency, payment_type),
            )
            await db.commit()

    async def create_product_crypto_invoice(self, order_id: str, user_id: int, product_id: int, amount: float, currency: str, fiat_amount: float) -> int:
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                """INSERT INTO product_crypto_invoices
                   (order_id, user_id, product_id, amount, currency, fiat_amount, status)
                   VALUES (?, ?, ?, ?, ?, ?, 'active')""",
                (order_id, user_id, product_id, amount, currency, fiat_amount),
            )
            await db.commit()
            return cursor.lastrowid

    async def attach_product_crypto_invoice_id(self, order_id: str, invoice_id: int, pay_url: str):
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("UPDATE product_crypto_invoices SET invoice_id = ?, pay_url = ? WHERE order_id = ?", (invoice_id, pay_url, order_id))
            await db.commit()

    async def get_product_crypto_invoice_by_order(self, order_id: str) -> Optional[Dict]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                """SELECT pi.*, p.title AS product_title, p.custom_description, p.type AS product_type,
                          p.category_id, p.duration_days, p.price, p.currency AS product_currency,
                          c.channel_id
                   FROM product_crypto_invoices pi
                   JOIN products p ON pi.product_id = p.id
                   LEFT JOIN categories c ON p.category_id = c.id
                   WHERE pi.order_id = ?""",
                (order_id,),
            )
            row = await cursor.fetchone()
            return dict(row) if row else None

    async def get_active_product_crypto_invoices(self) -> List[Dict]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute("SELECT * FROM product_crypto_invoices WHERE status = 'active' AND invoice_id IS NOT NULL")
            rows = await cursor.fetchall()
            return [dict(r) for r in rows]

    async def mark_product_crypto_invoice_status(self, order_id: str, status: str):
        paid_at = datetime.now().isoformat() if status in ("paid", "delivered") else None
        async with aiosqlite.connect(self.db_path) as db:
            if paid_at:
                await db.execute(
                    "UPDATE product_crypto_invoices SET status = ?, paid_at = COALESCE(paid_at, ?) WHERE order_id = ?",
                    (status, paid_at, order_id),
                )
            else:
                await db.execute("UPDATE product_crypto_invoices SET status = ? WHERE order_id = ?", (status, order_id))
            await db.commit()

    # ── SUPPORT ──────────────────────────────────────────────────────────────────

    async def create_support_ticket(self, user_id: int, user_name: str, message: str, attachments: Optional[List[Dict]] = None) -> int:
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                "INSERT INTO support_tickets (user_id, user_name, message, attachments) VALUES (?, ?, ?, ?)",
                (user_id, user_name, message, json.dumps(attachments or [], ensure_ascii=False)),
            )
            await db.commit()
            return cursor.lastrowid

    async def get_support_ticket(self, ticket_id: int) -> Optional[Dict]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute("SELECT * FROM support_tickets WHERE id = ?", (ticket_id,))
            row = await cursor.fetchone()
            if not row:
                return None
            ticket = dict(row)
            ticket["attachments"] = json.loads(ticket.get("attachments") or "[]")
            ticket["admin_responses"] = await self.get_support_responses(ticket_id)
            return ticket

    async def get_support_responses(self, ticket_id: int) -> List[Dict]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute("SELECT * FROM support_responses WHERE ticket_id = ? ORDER BY created_at", (ticket_id,))
            rows = await cursor.fetchall()
            return [dict(r) for r in rows]

    async def get_support_tickets(self, status: Optional[str] = None, limit: int = 20) -> List[Dict]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            if status:
                cursor = await db.execute("SELECT * FROM support_tickets WHERE status = ? ORDER BY created_at DESC LIMIT ?", (status, limit))
            else:
                cursor = await db.execute("SELECT * FROM support_tickets ORDER BY created_at DESC LIMIT ?", (limit,))
            rows = await cursor.fetchall()
            return [dict(r) for r in rows]

    async def set_support_ticket_status(self, ticket_id: int, status: str):
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute("UPDATE support_tickets SET status = ? WHERE id = ?", (status, ticket_id))
            await db.commit()

    async def add_support_response(self, ticket_id: int, admin_id: int, message: str):
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                "INSERT INTO support_responses (ticket_id, admin_id, message) VALUES (?, ?, ?)",
                (ticket_id, admin_id, message),
            )
            await db.execute("UPDATE support_tickets SET status = 'in_progress' WHERE id = ? AND status = 'new'", (ticket_id,))
            await db.commit()

    # ── CRYPTO INVOICES ────────────────────────────────────────────────────────

    async def create_crypto_invoice(
        self, order_id: str, user_id: int, plan_id: int, category_id: int,
        amount: float, currency: str, fiat_amount: float,
    ) -> int:
        """Записывает инвойс в БД ДО обращения к CryptoBot. Возвращает row id."""
        async with aiosqlite.connect(self.db_path) as db:
            cursor = await db.execute(
                """INSERT INTO crypto_invoices
                   (order_id, user_id, plan_id, category_id, amount, currency, fiat_amount, status)
                   VALUES (?, ?, ?, ?, ?, ?, ?, 'active')""",
                (order_id, user_id, plan_id, category_id, amount, currency, fiat_amount),
            )
            await db.commit()
            return cursor.lastrowid

    async def attach_crypto_invoice_id(self, order_id: str, invoice_id: int, pay_url: str):
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                "UPDATE crypto_invoices SET invoice_id = ?, pay_url = ? WHERE order_id = ?",
                (invoice_id, pay_url, order_id),
            )
            await db.commit()

    async def get_crypto_invoice_by_order(self, order_id: str) -> Optional[Dict]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                """SELECT ci.*, p.name AS plan_name, p.duration_days,
                          c.name AS cat_name, c.channel_id
                   FROM crypto_invoices ci
                   JOIN plans p ON ci.plan_id = p.id
                   JOIN categories c ON ci.category_id = c.id
                   WHERE ci.order_id = ?""",
                (order_id,),
            )
            row = await cursor.fetchone()
            return dict(row) if row else None

    async def get_crypto_invoice_by_invoice_id(self, invoice_id: int) -> Optional[Dict]:
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                """SELECT ci.*, p.name AS plan_name, p.duration_days,
                          c.name AS cat_name, c.channel_id
                   FROM crypto_invoices ci
                   JOIN plans p ON ci.plan_id = p.id
                   JOIN categories c ON ci.category_id = c.id
                   WHERE ci.invoice_id = ?""",
                (invoice_id,),
            )
            row = await cursor.fetchone()
            return dict(row) if row else None

    async def get_active_crypto_invoices(self) -> List[Dict]:
        """Активные (ещё не оплаченные) инвойсы — для polling-проверки."""
        async with aiosqlite.connect(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            cursor = await db.execute(
                "SELECT * FROM crypto_invoices WHERE status = 'active' AND invoice_id IS NOT NULL"
            )
            rows = await cursor.fetchall()
            return [dict(r) for r in rows]

    async def mark_crypto_invoice_status(self, order_id: str, status: str):
        paid_at = datetime.now().isoformat() if status in ("paid", "delivered") else None
        async with aiosqlite.connect(self.db_path) as db:
            if paid_at:
                await db.execute(
                    "UPDATE crypto_invoices SET status = ?, paid_at = COALESCE(paid_at, ?) WHERE order_id = ?",
                    (status, paid_at, order_id),
                )
            else:
                await db.execute(
                    "UPDATE crypto_invoices SET status = ? WHERE order_id = ?",
                    (status, order_id),
                )
            await db.commit()
