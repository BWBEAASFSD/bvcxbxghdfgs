"""
Telegram bot for selling access to private channels.
Features:
  - Category photos
  - Editable bot messages via admin panel
  - Card payment (with multiple methods) + screenshot verification
  - CryptoBot invoice payment
"""

import asyncio
import logging
import os
import uuid
from datetime import datetime, timedelta
from functools import wraps

from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    BufferedInputFile,
    CallbackQuery,
    ErrorEvent,
    FSInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
)

from database.db import Database
from bot.config import Config
from bot.crypto import CryptoBotClient, make_qr_png
from bot.images import ImageValidationError, process_category_image
from bot.logging_middleware import MessageLoggingMiddleware
from bot.tg_utils import smart_edit as _smart_edit
from bot.webhook import build_webhook_app, start_webhook_server

logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s")
logger = logging.getLogger(__name__)


# ─── FSM States ────────────────────────────────────────────────────────────────

class AdminStates(StatesGroup):
    # Category management
    waiting_cat_name = State()
    waiting_cat_description = State()
    waiting_cat_channel_id = State()
    waiting_cat_photo = State()

    # Plan management
    waiting_plan_name = State()
    waiting_plan_duration = State()
    waiting_plan_price = State()

    # Editing
    editing_cat_field = State()
    editing_plan_field = State()

    # Broadcast
    waiting_broadcast_text = State()

    # Bot texts editing
    editing_bot_text_key = State()
    editing_bot_text_value = State()

    # Card payment methods
    waiting_card_method_name = State()
    waiting_card_method_details = State()
    editing_card_method_field = State()

    # Products
    waiting_product_type = State()
    waiting_product_title = State()
    waiting_product_sku = State()
    waiting_product_price = State()
    waiting_product_description = State()
    waiting_product_category = State()
    editing_product_field = State()

    # Support
    replying_support = State()


class UserStates(StatesGroup):
    waiting_screenshot = State()
    waiting_product_screenshot = State()


# ─── Keyboards ─────────────────────────────────────────────────────────────────

def categories_grid_kb(categories: list) -> InlineKeyboardMarkup:
    """Сетка (grid) inline-кнопок категорий под приветственным фото."""
    buttons, row = [], []
    for i, cat in enumerate(categories, 1):
        row.append(InlineKeyboardButton(
            text=f"📌 {cat['name']}",
            callback_data=f"view_cat_{cat['id']}",
        ))
        if i % 2 == 0:
            buttons.append(row)
            row = []
    if row:
        buttons.append(row)
    if not buttons:
        buttons.append([InlineKeyboardButton(text="📦 Открыть каталог", callback_data="catalog")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def reply_main_kb(btn_catalog: str, btn_subs: str, btn_help: str,
                  btn_admin: str, is_admin: bool = False) -> ReplyKeyboardMarkup:
    """Постоянное меню под полем ввода (reply keyboard), видно в любом чате с ботом."""
    rows = [
        [KeyboardButton(text=btn_catalog), KeyboardButton(text=btn_subs)],
        [KeyboardButton(text=btn_help)],
    ]
    if is_admin:
        rows.append([KeyboardButton(text=btn_admin)])
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True, is_persistent=True)


def admin_panel_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🛍 Товары", callback_data="admin_products")],
        [InlineKeyboardButton(text="📁 Категории", callback_data="admin_categories"),
         InlineKeyboardButton(text="💳 Тарифы", callback_data="admin_plans")],
        [InlineKeyboardButton(text="👥 Пользователи", callback_data="admin_users"),
         InlineKeyboardButton(text="📊 Статистика", callback_data="admin_stats")],
        [InlineKeyboardButton(text="💬 Поддержка", callback_data="admin_support"),
         InlineKeyboardButton(text="📣 Рассылка", callback_data="admin_broadcast")],
        [InlineKeyboardButton(text="✏️ Тексты бота", callback_data="admin_texts")],
        [InlineKeyboardButton(text="💳 Способы оплаты картой", callback_data="admin_card_methods")],
        [InlineKeyboardButton(text="⏳ Ожидают проверки", callback_data="admin_pending_payments")],
        [InlineKeyboardButton(text="🏠 Главное меню", callback_data="main_menu")],
    ])


def categories_admin_kb(categories: list) -> InlineKeyboardMarkup:
    buttons = []
    for cat in categories:
        status = "✅" if cat["is_active"] else "❌"
        buttons.append([InlineKeyboardButton(
            text=f"{status} {cat['name']}",
            callback_data=f"admin_cat_{cat['id']}"
        )])
    buttons.append([InlineKeyboardButton(text="➕ Добавить категорию", callback_data="admin_add_cat")])
    buttons.append([InlineKeyboardButton(text="◀️ Назад", callback_data="admin_panel")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def category_manage_kb(cat_id: int, is_active: bool) -> InlineKeyboardMarkup:
    toggle_text = "❌ Отключить" if is_active else "✅ Включить"
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✏️ Название", callback_data=f"edit_cat_name_{cat_id}"),
         InlineKeyboardButton(text="📝 Описание", callback_data=f"edit_cat_desc_{cat_id}")],
        [InlineKeyboardButton(text="🖼 Фото", callback_data=f"edit_cat_photo_{cat_id}"),
         InlineKeyboardButton(text="📡 ID канала", callback_data=f"edit_cat_channel_{cat_id}")],
        [InlineKeyboardButton(text="💳 Тарифы категории", callback_data=f"cat_plans_{cat_id}")],
        [InlineKeyboardButton(text=toggle_text, callback_data=f"toggle_cat_{cat_id}")],
        [InlineKeyboardButton(text="🗑 Удалить", callback_data=f"delete_cat_{cat_id}")],
        [InlineKeyboardButton(text="◀️ Назад", callback_data="admin_categories")],
    ])


def plans_in_category_kb(cat_id: int, plans: list) -> InlineKeyboardMarkup:
    buttons = []
    for plan in plans:
        status = "✅" if plan["is_active"] else "❌"
        price_str = f"{plan['price']} ₽"
        buttons.append([InlineKeyboardButton(
            text=f"{status} {plan['name']} — {price_str}",
            callback_data=f"admin_plan_{plan['id']}"
        )])
    buttons.append([InlineKeyboardButton(text="➕ Добавить тариф", callback_data=f"add_plan_{cat_id}")])
    buttons.append([InlineKeyboardButton(text="◀️ Назад", callback_data=f"admin_cat_{cat_id}")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def plan_manage_kb(plan_id: int, cat_id: int, is_active: bool) -> InlineKeyboardMarkup:
    toggle_text = "❌ Отключить" if is_active else "✅ Включить"
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✏️ Название", callback_data=f"edit_plan_name_{plan_id}"),
         InlineKeyboardButton(text="⏳ Длительность", callback_data=f"edit_plan_dur_{plan_id}")],
        [InlineKeyboardButton(text="💰 Цена", callback_data=f"edit_plan_price_{plan_id}")],
        [InlineKeyboardButton(text=toggle_text, callback_data=f"toggle_plan_{plan_id}")],
        [InlineKeyboardButton(text="🗑 Удалить", callback_data=f"delete_plan_{plan_id}")],
        [InlineKeyboardButton(text="◀️ Назад", callback_data=f"cat_plans_{cat_id}")],
    ])


def catalog_kb(categories: list) -> InlineKeyboardMarkup:
    buttons = []
    for cat in categories:
        buttons.append([InlineKeyboardButton(
            text=f"📌 {cat['name']}",
            callback_data=f"view_cat_{cat['id']}"
        )])
    buttons.append([InlineKeyboardButton(text="◀️ Назад", callback_data="main_menu")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def products_catalog_kb(products: list, back: bool = True) -> InlineKeyboardMarkup:
    buttons = []
    for product in products:
        prefix = f"{product['emoji_prefix']} " if product.get("emoji_prefix") else ""
        buttons.append([InlineKeyboardButton(
            text=f"{prefix}{product['title']} — {product['price']} {product['currency']}",
            callback_data=f"view_product_{product['id']}",
        )])
    if back:
        buttons.append([InlineKeyboardButton(text="◀️ Назад", callback_data="main_menu")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def product_open_kb(product_id: int, btn_pay: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=btn_pay, callback_data=f"buy_product_{product_id}")],
        [InlineKeyboardButton(text="◀️ К каталогу", callback_data="catalog")],
    ])


def product_payment_method_kb(product_id: int, card_methods: list,
                              btn_crypto: str, btn_card: str,
                              has_crypto: bool) -> InlineKeyboardMarkup:
    buttons = []
    if has_crypto:
        buttons.append([InlineKeyboardButton(text=btn_crypto, callback_data=f"pay_product_crypto_{product_id}")])
    for method in card_methods:
        buttons.append([InlineKeyboardButton(
            text=f"{btn_card}: {method['name']}",
            callback_data=f"pay_product_card_{product_id}_{method['id']}",
        )])
    buttons.append([InlineKeyboardButton(text="◀️ Отмена", callback_data=f"view_product_{product_id}")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def paid_product_button_kb(request_id: int, btn_paid: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=btn_paid, callback_data=f"user_product_paid_{request_id}")],
        [InlineKeyboardButton(text="◀️ Отмена", callback_data="catalog")],
    ])


def admin_review_product_payment_kb(request_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Активировать", callback_data=f"approve_product_payment_{request_id}"),
         InlineKeyboardButton(text="❌ Отменить заказ", callback_data=f"reject_product_payment_{request_id}")],
    ])


def products_admin_kb(products: list) -> InlineKeyboardMarkup:
    buttons = []
    for product in products:
        status = "✅" if product["is_active"] else "❌"
        visible = "👁" if product["visible_in_catalog"] else "🙈"
        buttons.append([InlineKeyboardButton(
            text=f"{status}{visible} {product['title']} — {product['price']} {product['currency']}",
            callback_data=f"admin_product_{product['id']}",
        )])
    buttons.append([InlineKeyboardButton(text="➕ Добавить товар", callback_data="admin_add_product")])
    buttons.append([InlineKeyboardButton(text="◀️ Назад", callback_data="admin_panel")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def product_manage_kb(product: dict) -> InlineKeyboardMarkup:
    product_id = product["id"]
    active_text = "❌ Отключить продажи" if product["is_active"] else "✅ Включить продажи"
    visible_text = "🙈 Скрыть в каталоге" if product["visible_in_catalog"] else "👁 Показать в каталоге"
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✏️ Название", callback_data=f"edit_product_title_{product_id}"),
         InlineKeyboardButton(text="🏷 SKU", callback_data=f"edit_product_sku_{product_id}")],
        [InlineKeyboardButton(text="💰 Цена", callback_data=f"edit_product_price_{product_id}"),
         InlineKeyboardButton(text="💱 Валюта", callback_data=f"edit_product_currency_{product_id}")],
        [InlineKeyboardButton(text="📝 Описание/ссылка", callback_data=f"edit_product_description_{product_id}"),
         InlineKeyboardButton(text="✨ Emoji", callback_data=f"edit_product_emoji_{product_id}")],
        [InlineKeyboardButton(text="📡 Категория канала", callback_data=f"edit_product_category_{product_id}"),
         InlineKeyboardButton(text="⏳ Срок доступа", callback_data=f"edit_product_duration_{product_id}")],
        [InlineKeyboardButton(text=visible_text, callback_data=f"toggle_product_visible_{product_id}")],
        [InlineKeyboardButton(text=active_text, callback_data=f"toggle_product_active_{product_id}")],
        [InlineKeyboardButton(text="🗑 Удалить", callback_data=f"delete_product_{product_id}")],
        [InlineKeyboardButton(text="◀️ Назад", callback_data="admin_products")],
    ])


def support_tickets_kb(tickets: list) -> InlineKeyboardMarkup:
    buttons = []
    for ticket in tickets:
        status = {"new": "🆕", "in_progress": "⏳", "resolved": "✅"}.get(ticket["status"], "•")
        buttons.append([InlineKeyboardButton(
            text=f"{status} support#{ticket['id']} — {ticket['user_name'] or ticket['user_id']}",
            callback_data=f"support_ticket_{ticket['id']}",
        )])
    buttons.append([InlineKeyboardButton(text="◀️ Назад", callback_data="admin_panel")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def support_ticket_kb(ticket_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="💬 Ответить", callback_data=f"reply_support_{ticket_id}")],
        [InlineKeyboardButton(text="⏳ В работу", callback_data=f"set_support_in_progress_{ticket_id}"),
         InlineKeyboardButton(text="✅ Закрыть", callback_data=f"set_support_resolved_{ticket_id}")],
        [InlineKeyboardButton(text="◀️ К заявкам", callback_data="admin_support")],
    ])


def plans_buy_kb(plans: list, cat_id: int) -> InlineKeyboardMarkup:
    buttons = []
    for plan in plans:
        duration_text = f"{plan['duration_days']} дн."
        buttons.append([InlineKeyboardButton(
            text=f"💳 {plan['name']} — {plan['price']} ₽ / {duration_text}",
            callback_data=f"buy_plan_{plan['id']}"
        )])
    buttons.append([InlineKeyboardButton(text="◀️ Назад", callback_data="catalog")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def payment_method_kb(plan_id: int, card_methods: list,
                      btn_crypto: str, btn_card: str,
                      has_crypto: bool) -> InlineKeyboardMarkup:
    buttons = []
    if has_crypto:
        buttons.append([InlineKeyboardButton(
            text=btn_crypto,
            callback_data=f"pay_crypto_{plan_id}"
        )])
    for method in card_methods:
        buttons.append([InlineKeyboardButton(
            text=f"{btn_card}: {method['name']}",
            callback_data=f"pay_card_{plan_id}_{method['id']}"
        )])
    buttons.append([InlineKeyboardButton(text="◀️ Отмена", callback_data="catalog")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def paid_button_kb(request_id: int, btn_paid: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=btn_paid, callback_data=f"user_paid_{request_id}")],
        [InlineKeyboardButton(text="◀️ Отмена", callback_data="catalog")],
    ])


def admin_review_payment_kb(request_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Подтвердить", callback_data=f"approve_payment_{request_id}"),
         InlineKeyboardButton(text="❌ Отклонить", callback_data=f"reject_payment_{request_id}")],
    ])


def back_to_admin_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="◀️ В админ панель", callback_data="admin_panel")]
    ])


def confirm_delete_kb(entity: str, entity_id: int, back_to: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🗑 Да, удалить", callback_data=f"confirm_delete_{entity}_{entity_id}"),
         InlineKeyboardButton(text="◀️ Отмена", callback_data=back_to)],
    ])


def card_methods_admin_kb(methods: list) -> InlineKeyboardMarkup:
    buttons = []
    for m in methods:
        status = "✅" if m["is_active"] else "❌"
        buttons.append([InlineKeyboardButton(
            text=f"{status} {m['name']}",
            callback_data=f"admin_card_method_{m['id']}"
        )])
    buttons.append([InlineKeyboardButton(text="➕ Добавить способ", callback_data="admin_add_card_method")])
    buttons.append([InlineKeyboardButton(text="◀️ Назад", callback_data="admin_panel")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def card_method_manage_kb(method_id: int, is_active: bool) -> InlineKeyboardMarkup:
    toggle_text = "❌ Отключить" if is_active else "✅ Включить"
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✏️ Изменить", callback_data=f"edit_card_method_{method_id}")],
        [InlineKeyboardButton(text=toggle_text, callback_data=f"toggle_card_method_{method_id}")],
        [InlineKeyboardButton(text="🗑 Удалить", callback_data=f"delete_card_method_{method_id}")],
        [InlineKeyboardButton(text="◀️ Назад", callback_data="admin_card_methods")],
    ])


# ─── Bot Setup ─────────────────────────────────────────────────────────────────

def setup_bot(config: Config, db: Database):
    bot = Bot(token=config.BOT_TOKEN)
    dp = Dispatcher(storage=MemoryStorage())

    crypto = CryptoBotClient(config.CRYPTO_BOT_TOKEN, config.CRYPTO_API_BASE)

    # Логирование входящих сообщений в консоль (включается DEBUG=true).
    dp.message.middleware(MessageLoggingMiddleware(enabled=config.DEBUG))

    # ── Helpers ────────────────────────────────────────────────────────────────

    async def txt(key: str) -> str:
        return await db.get_text(key)

    async def smart_edit(message, text, reply_markup=None):
        await _smart_edit(message, text, reply_markup=reply_markup)

    async def reply_menu(is_admin: bool) -> ReplyKeyboardMarkup:
        return reply_main_kb(
            await txt("btn_catalog"), await txt("btn_my_subs"),
            await txt("btn_help"), await txt("btn_admin"), is_admin,
        )

    async def send_welcome(message: Message):
        """
        /start: одно сообщение — приветствие и короткий каталог до 6 товаров.
        """
        user = message.from_user
        await db.upsert_user(user.id, user.username, user.full_name)
        products = await db.get_catalog_products(limit=6)
        welcome = (await txt("welcome")).format(name=user.first_name)
        if products:
            lines = [welcome, "", await txt("start_catalog_intro")]
            for product in products:
                prefix = f"{product['emoji_prefix']} " if product.get("emoji_prefix") else ""
                lines.append(f"• {prefix}<b>{product['title']}</b> — {product['price']} {product['currency']}")
            text = "\n".join(lines)
        else:
            text = f"{welcome}\n\n{await txt('empty_catalog')}"
        await message.answer(text, reply_markup=products_catalog_kb(products, back=False), parse_mode="HTML")

    def product_delivery_text(product: dict, link: str | None = None, expires_at: datetime | None = None) -> str:
        if product.get("product_type") == "channel" or product.get("type") == "channel":
            expires = expires_at.strftime("%d.%m.%Y") if expires_at else "—"
            return (
                f"⏳ Доступ до: <b>{expires}</b>\n\n"
                f"🔗 Ссылка для вступления:\n{link or '⚠️ Ссылка будет отправлена администратором вручную.'}\n\n"
                "⚠️ Ссылка одноразовая!"
            )
        return product.get("custom_description") or "✅ Товар оплачен. Администратор отправит материалы вручную."

    async def deliver_product(product: dict, user_id: int, payment_type: str, success_key: str):
        expires_at = datetime.now() + timedelta(days=int(product.get("duration_days") or 30))
        link = None
        if (product.get("product_type") == "channel" or product.get("type") == "channel") and product.get("channel_id"):
            try:
                invite = await bot.create_chat_invite_link(
                    chat_id=product["channel_id"],
                    member_limit=1,
                    expire_date=int(expires_at.timestamp()),
                )
                link = invite.invite_link
            except Exception as e:
                logger.error(f"Не удалось создать invite-ссылку для товара {product.get('id')}: {e}")
                await notify_admins(
                    f"⚠️ Оплата товара <b>{product.get('product_title') or product.get('title')}</b> получена, "
                    f"но ссылка в канал не создана: {e}"
                )
        await db.create_product_payment(
            user_id,
            product["product_id"] if "product_id" in product else product["id"],
            float(product["price"] if "price" in product else product["fiat_amount"]),
            product.get("product_currency") or product.get("currency") or "RUB",
            payment_type,
        )
        tpl = await txt(success_key)
        product_title = product.get("product_title") or product.get("title")
        user_text = tpl.format(
            product_title=product_title,
            delivery=product_delivery_text(product, link, expires_at),
        )
        try:
            await bot.send_message(user_id, user_text, parse_mode="HTML")
        except Exception as e:
            logger.error(f"Не удалось уведомить пользователя {user_id}: {e}")

    async def create_crypto_invoice(plan_id: int, plan_name: str, price: float,
                                    category_id: int, channel_id: int, user_id: int):
        """
        Создаёт инвойс в CryptoBot и пишет его в БД.
        Возвращает dict(order_id, pay_url, amount, asset, qr) или None.
        """
        if not crypto.enabled:
            return None
        asset = config.CRYPTO_ASSET
        amount = round(price / config.CRYPTO_RUB_PER_UNIT, 2)
        order_id = uuid.uuid4().hex[:16]
        # Сначала фиксируем заказ в БД (даже до ответа API).
        await db.create_crypto_invoice(order_id, user_id, plan_id, category_id,
                                       amount, asset, price)
        try:
            me = await bot.get_me()
            result = await crypto.create_invoice(
                asset=asset,
                amount=str(amount),
                description=f"{plan_name} (order {order_id})",
                payload=order_id,
                paid_btn_url=f"https://t.me/{me.username}",
                expires_in=config.CRYPTO_INVOICE_TTL_MIN * 60,
            )
        except Exception as e:
            logger.error(f"CryptoBot createInvoice error: {e}")
            await db.mark_crypto_invoice_status(order_id, "expired")
            return None

        invoice_id = result.get("invoice_id")
        pay_url = result.get("pay_url") or result.get("bot_invoice_url")
        await db.attach_crypto_invoice_id(order_id, invoice_id, pay_url)
        return {
            "order_id": order_id, "invoice_id": invoice_id, "pay_url": pay_url,
            "amount": amount, "asset": asset, "qr": make_qr_png(pay_url) if pay_url else None,
        }

    async def create_product_crypto_invoice(product: dict, user_id: int):
        if not crypto.enabled:
            return None
        asset = config.CRYPTO_ASSET
        amount = round(float(product["price"]) / config.CRYPTO_RUB_PER_UNIT, 2)
        order_id = f"p_{uuid.uuid4().hex[:14]}"
        await db.create_product_crypto_invoice(order_id, user_id, product["id"], amount, asset, product["price"])
        try:
            me = await bot.get_me()
            result = await crypto.create_invoice(
                asset=asset,
                amount=str(amount),
                description=f"{product['title']} (order {order_id})",
                payload=order_id,
                paid_btn_url=f"https://t.me/{me.username}",
                expires_in=config.CRYPTO_INVOICE_TTL_MIN * 60,
            )
        except Exception as e:
            logger.error(f"CryptoBot product createInvoice error: {e}")
            await db.mark_product_crypto_invoice_status(order_id, "expired")
            return None
        invoice_id = result.get("invoice_id")
        pay_url = result.get("pay_url") or result.get("bot_invoice_url")
        await db.attach_product_crypto_invoice_id(order_id, invoice_id, pay_url)
        return {
            "order_id": order_id, "invoice_id": invoice_id, "pay_url": pay_url,
            "amount": amount, "asset": asset, "qr": make_qr_png(pay_url) if pay_url else None,
        }

    async def deliver_subscription(inv: dict, payment_type: str, success_key: str):
        """
        Выдаёт доступ: создаёт подписку, генерирует одноразовую ссылку, уведомляет
        пользователя. Идемпотентно — повторный вызов для уже выданного инвойса
        не создаёт дублей (защита по статусу в БД).
        """
        if inv.get("status") == "delivered":
            return
        expires_at = datetime.now() + timedelta(days=inv["duration_days"])
        await db.create_subscription(
            inv["user_id"], inv["plan_id"], inv["category_id"],
            expires_at, payment_type=payment_type,
        )
        link = None
        try:
            invite = await bot.create_chat_invite_link(
                chat_id=inv["channel_id"], member_limit=1,
                expire_date=int(expires_at.timestamp()),
            )
            link = invite.invite_link
        except Exception as e:
            logger.error(f"Не удалось создать invite-ссылку: {e}")
            await notify_admins(f"⚠️ Оплата получена (order {inv.get('order_id')}), "
                                f"но не удалось создать ссылку в канал {inv['channel_id']}: {e}")
        tpl = await txt(success_key)
        user_text = tpl.format(
            cat_name=inv["cat_name"],
            expires=expires_at.strftime("%d.%m.%Y"),
            link=link or "⚠️ Ссылка будет отправлена администратором вручную.",
        )
        try:
            await bot.send_message(inv["user_id"], user_text, parse_mode="HTML")
        except Exception as e:
            logger.error(f"Не удалось уведомить пользователя {inv['user_id']}: {e}")
        if inv.get("order_id"):
            await db.mark_crypto_invoice_status(inv["order_id"], "delivered")

    async def notify_admins(text: str):
        for admin_id in config.ADMIN_IDS:
            try:
                await bot.send_message(admin_id, text, parse_mode="HTML")
            except Exception as e:
                logger.error(f"Не удалось уведомить админа {admin_id}: {e}")

    async def handle_paid_invoice_by_order(order_id: str):
        """Общая точка выдачи для polling и webhook."""
        inv = await db.get_crypto_invoice_by_order(order_id)
        if not inv or inv["status"] == "delivered":
            return
        await db.mark_crypto_invoice_status(order_id, "paid")
        inv = await db.get_crypto_invoice_by_order(order_id)
        await deliver_subscription(inv, payment_type="crypto", success_key="crypto_success")

    async def handle_paid_product_invoice_by_order(order_id: str):
        inv = await db.get_product_crypto_invoice_by_order(order_id)
        if not inv or inv["status"] == "delivered":
            return False
        await db.mark_product_crypto_invoice_status(order_id, "paid")
        inv = await db.get_product_crypto_invoice_by_order(order_id)
        await deliver_product(inv, inv["user_id"], payment_type="crypto", success_key="crypto_success")
        await db.mark_product_crypto_invoice_status(order_id, "delivered")
        return True

    async def crypto_polling_loop():
        """Фоновая проверка статуса активных инвойсов (работает без публичного URL)."""
        logger.info("CryptoBot polling запущен (интервал %ss)", config.CRYPTO_POLL_INTERVAL)
        while True:
            try:
                active = await db.get_active_crypto_invoices()
                ids = [i["invoice_id"] for i in active if i.get("invoice_id")]
                if ids:
                    items = await crypto.get_invoices(ids)
                    for it in items:
                        if it.get("status") == "paid":
                            order_id = it.get("payload")
                            if order_id:
                                await handle_paid_invoice_by_order(order_id)
                product_active = await db.get_active_product_crypto_invoices()
                product_ids = [i["invoice_id"] for i in product_active if i.get("invoice_id")]
                if product_ids:
                    items = await crypto.get_invoices(product_ids)
                    for it in items:
                        if it.get("status") == "paid":
                            order_id = it.get("payload")
                            if order_id:
                                await handle_paid_product_invoice_by_order(order_id)
            except Exception as e:
                logger.error(f"Ошибка в crypto_polling_loop: {e}")
            await asyncio.sleep(config.CRYPTO_POLL_INTERVAL)

    async def webhook_deliver(invoice: dict):
        """Колбэк webhook: invoice — объект из payload вебхука invoice_paid."""
        if invoice.get("status") == "paid":
            order_id = invoice.get("payload")
            if order_id:
                if not await handle_paid_product_invoice_by_order(order_id):
                    await handle_paid_invoice_by_order(order_id)

    # ── Background services (startup / shutdown) ───────────────────────────────

    _bg = {}

    async def on_startup():
        if crypto.enabled:
            _bg["poll"] = asyncio.create_task(crypto_polling_loop())
            if config.USE_CRYPTO_WEBHOOK:
                app = build_webhook_app(crypto, webhook_deliver, config.WEBHOOK_PATH)
                _bg["runner"] = await start_webhook_server(
                    app, config.WEBHOOK_HOST, config.WEBHOOK_PORT
                )
        else:
            logger.info("CryptoBot отключён (CRYPTO_BOT_TOKEN не задан)")

    async def on_shutdown():
        task = _bg.get("poll")
        if task:
            task.cancel()
        runner = _bg.get("runner")
        if runner:
            await runner.cleanup()

    dp.startup.register(on_startup)
    dp.shutdown.register(on_shutdown)

    # ── Global error handler ───────────────────────────────────────────────────

    @dp.errors()
    async def on_error(event: ErrorEvent):
        logger.exception("Необработанная ошибка: %s", event.exception)
        try:
            await notify_admins(f"⚠️ Ошибка в боте: <code>{type(event.exception).__name__}</code>: "
                                f"{str(event.exception)[:300]}")
        except Exception:
            pass
        return True

    # ── Admin decorators ───────────────────────────────────────────────────────

    def admin_only(func):
        @wraps(func)
        async def wrapper(cb: CallbackQuery, *args, **kwargs):
            if cb.from_user.id not in config.ADMIN_IDS:
                await cb.answer("⛔ Нет доступа", show_alert=True)
                return
            kwargs.pop("dispatcher", None)
            return await func(cb, *args, **kwargs)
        return wrapper

    # ── /start ─────────────────────────────────────────────────────────────────

    @dp.message(CommandStart())
    async def cmd_start(message: Message, state: FSMContext):
        await state.clear()

        await db.add_user(
            user_id=message.from_user.id,
            username=message.from_user.username,
            full_name=message.from_user.full_name
        )

        await send_welcome(message)

    @dp.callback_query(F.data == "main_menu")
    async def back_main_menu(cb: CallbackQuery):
        title = await txt("main_menu_title")
        products = await db.get_catalog_products(limit=6)
        text = f"{title}\n\n{await txt('start_catalog_intro') if products else await txt('empty_catalog')}"
        try:
            await cb.message.edit_text(text, reply_markup=products_catalog_kb(products, back=False), parse_mode="HTML")
        except Exception:
            await cb.message.answer(text, reply_markup=products_catalog_kb(products, back=False), parse_mode="HTML")
        await cb.answer()

    # ── CATALOG ────────────────────────────────────────────────────────────────

    @dp.callback_query(F.data == "catalog")
    async def show_catalog(cb: CallbackQuery):
        products = await db.get_catalog_products()
        if not products:
            await cb.answer(await txt("empty_catalog"), show_alert=True)
            return
        catalog_title = await txt("catalog_title")
        await smart_edit(cb.message, catalog_title, reply_markup=products_catalog_kb(products))

    @dp.callback_query(F.data.startswith("view_product_"))
    async def view_product(cb: CallbackQuery):
        product_id = int(cb.data.split("_")[-1])
        product = await db.get_product(product_id)
        if not product or not product["is_active"]:
            await cb.answer("Товар не найден", show_alert=True)
            return
        tpl = await txt("product_open")
        emoji = f"{product['emoji_prefix']} " if product.get("emoji_prefix") else ""
        text = tpl.format(
            emoji=emoji,
            title=product["title"],
            description=product.get("custom_description") or "",
            price=product["price"],
            currency=product["currency"],
        )
        await smart_edit(cb.message, text, reply_markup=product_open_kb(product_id, await txt("btn_pay")))

    @dp.callback_query(F.data.startswith("buy_product_"))
    async def buy_product(cb: CallbackQuery):
        product_id = int(cb.data.split("_")[-1])
        product = await db.get_product(product_id)
        if not product or not product["is_active"]:
            await cb.answer("Товар не найден", show_alert=True)
            return
        card_methods = await db.get_all_card_methods(active_only=True)
        has_crypto = bool(config.CRYPTO_BOT_TOKEN)
        tpl = await txt("payment_choose_method")
        text = tpl.format(
            product_title=product["title"],
            price=product["price"],
            currency=product["currency"],
            cat_name=product.get("category_name") or product["title"],
            plan_name=product["title"],
            duration=product.get("duration_days") or 30,
        )
        await smart_edit(
            cb.message,
            text,
            reply_markup=product_payment_method_kb(
                product_id,
                card_methods,
                await txt("btn_pay_crypto"),
                await txt("btn_pay_card"),
                has_crypto,
            ),
        )

    @dp.callback_query(F.data.startswith("pay_product_crypto_"))
    async def pay_product_crypto(cb: CallbackQuery):
        product_id = int(cb.data.split("_")[-1])
        product = await db.get_product(product_id)
        if not product:
            await cb.answer("Товар не найден", show_alert=True)
            return
        await cb.answer("⏳ Создаю инвойс…")
        inv = await create_product_crypto_invoice(product, cb.from_user.id)
        if not inv or not inv.get("pay_url"):
            await cb.answer("❌ CryptoBot не настроен или недоступен. Обратитесь к администратору.", show_alert=True)
            return
        text = (
            "🔐 <b>Оплата через CryptoBot</b>\n\n"
            f"🛍 Товар: <b>{product['title']}</b>\n"
            f"💰 Сумма: <b>{inv['amount']} {inv['asset']}</b> (≈ {product['price']} {product['currency']})\n"
            f"🆔 Заказ: <code>{inv['order_id']}</code>\n\n"
            "Отсканируйте QR или нажмите кнопку ниже. После оплаты товар выдаётся автоматически."
        )
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="💎 Оплатить в CryptoBot", url=inv["pay_url"])],
            [InlineKeyboardButton(text="◀️ Назад", callback_data=f"buy_product_{product_id}")],
        ])
        try:
            if inv.get("qr"):
                await cb.message.delete()
                await cb.message.answer_photo(BufferedInputFile(inv["qr"], filename="invoice_qr.png"), caption=text, reply_markup=kb, parse_mode="HTML")
            else:
                await cb.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
        except Exception:
            await cb.message.answer(text, reply_markup=kb, parse_mode="HTML")

    @dp.callback_query(F.data.startswith("pay_product_card_"))
    async def pay_product_card(cb: CallbackQuery):
        parts = cb.data.split("_")
        product_id = int(parts[3])
        method_id = int(parts[4])
        product = await db.get_product(product_id)
        method = await db.get_card_method(method_id)
        if not product or not method:
            await cb.answer("Товар или способ оплаты не найден", show_alert=True)
            return
        request_id = await db.create_product_card_request(cb.from_user.id, product_id, method_id)
        tpl = await txt("card_payment_instruction")
        text = tpl.format(
            product_title=product["title"],
            price=product["price"],
            currency=product["currency"],
            card_details=method["details"],
            cat_name=product.get("category_name") or product["title"],
            plan_name=product["title"],
            duration=product.get("duration_days") or 30,
        )
        await smart_edit(cb.message, text, reply_markup=paid_product_button_kb(request_id, await txt("btn_paid")))

    @dp.callback_query(F.data.startswith("user_product_paid_"))
    async def user_product_paid(cb: CallbackQuery, state: FSMContext):
        request_id = int(cb.data.split("_")[-1])
        req = await db.get_product_card_request(request_id)
        if not req:
            await cb.answer("Заявка не найдена", show_alert=True)
            return
        if req["user_id"] != cb.from_user.id:
            await cb.answer("⛔ Нет доступа", show_alert=True)
            return
        if req["status"] not in ("pending",):
            await cb.answer("Эта заявка уже обрабатывается", show_alert=True)
            return
        await state.set_state(UserStates.waiting_product_screenshot)
        await state.update_data(product_request_id=request_id)
        await smart_edit(cb.message, await txt("send_screenshot"))

    @dp.message(UserStates.waiting_product_screenshot)
    async def receive_product_screenshot(message: Message, state: FSMContext):
        if not message.photo:
            await message.answer("📸 Пожалуйста, отправьте именно фото (скриншот чека).")
            return
        data = await state.get_data()
        request_id = data.get("product_request_id")
        if not request_id:
            await state.clear()
            return
        screenshot_file_id = message.photo[-1].file_id
        await db.update_product_card_request_screenshot(request_id, screenshot_file_id)
        await state.clear()
        req = await db.get_product_card_request(request_id)
        user_tag = f"@{message.from_user.username}" if message.from_user.username else str(message.from_user.id)
        caption = (
            f"📥 <b>Новая оплата товара!</b>\n\n"
            f"👤 Пользователь: {user_tag} (<code>{message.from_user.id}</code>)\n"
            f"🛍 Товар: <b>{req['product_title']}</b>\n"
            f"💰 Сумма: <b>{req['price']} {req['currency']}</b>\n"
            f"💳 Способ: <b>{req['method_name']}</b>\n\n"
            f"🆔 Заявка #{request_id}"
        )
        for admin_id in config.ADMIN_IDS:
            try:
                sent = await bot.send_photo(
                    admin_id,
                    photo=screenshot_file_id,
                    caption=caption,
                    reply_markup=admin_review_product_payment_kb(request_id),
                    parse_mode="HTML",
                )
                await db.update_product_card_request_admin_msg(request_id, sent.message_id)
            except Exception as e:
                logger.error(f"Failed to notify admin {admin_id}: {e}")
        await message.answer(await txt("payment_pending"), parse_mode="HTML")

    @dp.callback_query(F.data.startswith("view_cat_"))
    async def view_category(cb: CallbackQuery):
        cat_id = int(cb.data.split("_")[-1])
        cat = await db.get_category(cat_id)
        plans = await db.get_plans_by_category(cat_id, active_only=True)
        if not cat:
            await cb.answer("Категория не найдена", show_alert=True)
            return
        text = (
            f"📌 <b>{cat['name']}</b>\n\n"
            f"{cat['description'] or ''}\n\n"
            "Выберите тариф для покупки:"
        )
        kb = plans_buy_kb(plans, cat_id)
        photo = cat.get("photo_file_id")
        if photo:
            try:
                await cb.message.delete()
            except Exception:
                pass
            try:
                await cb.message.answer_photo(
                    photo=photo,
                    caption=text,
                    reply_markup=kb,
                    parse_mode="HTML",
                )
            except Exception:
                await cb.message.answer(text, reply_markup=kb, parse_mode="HTML")
        else:
            await smart_edit(cb.message, text, reply_markup=kb)

    # ── BUY PLAN — choose payment method ───────────────────────────────────────

    @dp.callback_query(F.data.startswith("buy_plan_"))
    async def buy_plan(cb: CallbackQuery):
        plan_id = int(cb.data.split("_")[-1])
        plan = await db.get_plan(plan_id)
        if not plan:
            await cb.answer("Тариф не найден", show_alert=True)
            return
        cat = await db.get_category(plan["category_id"])
        card_methods = await db.get_all_card_methods(active_only=True)
        has_crypto = bool(config.CRYPTO_BOT_TOKEN)

        tpl = await txt("payment_choose_method")
        text = tpl.format(
            cat_name=cat["name"],
            plan_name=plan["name"],
            duration=plan["duration_days"],
            price=plan["price"],
        )
        kb = payment_method_kb(
            plan_id,
            card_methods,
            await txt("btn_pay_crypto"),
            await txt("btn_pay_card"),
            has_crypto,
        )
        await smart_edit(cb.message, text, reply_markup=kb)

    # ── PAY VIA CRYPTOBOT ──────────────────────────────────────────────────────

    @dp.callback_query(F.data.startswith("pay_crypto_"))
    async def pay_crypto(cb: CallbackQuery):
        plan_id = int(cb.data.split("_")[-1])
        plan = await db.get_plan(plan_id)
        if not plan:
            await cb.answer("Тариф не найден", show_alert=True)
            return
        cat = await db.get_category(plan["category_id"])
        if not cat:
            await cb.answer("Категория не найдена", show_alert=True)
            return

        await cb.answer("⏳ Создаю инвойс…")
        inv = await create_crypto_invoice(
            plan_id, plan["name"], plan["price"],
            plan["category_id"], cat["channel_id"], cb.from_user.id,
        )
        if not inv or not inv.get("pay_url"):
            await cb.answer("❌ CryptoBot не настроен или недоступен. Обратитесь к администратору.",
                            show_alert=True)
            return

        text = (
            "🔐 <b>Оплата через CryptoBot</b>\n\n"
            f"📌 Канал: <b>{cat['name']}</b>\n"
            f"💰 Сумма: <b>{inv['amount']} {inv['asset']}</b> "
            f"(≈ {plan['price']} ₽)\n"
            f"🆔 Заказ: <code>{inv['order_id']}</code>\n\n"
            "Отсканируйте QR или нажмите кнопку ниже.\n"
            "После оплаты доступ выдаётся <b>автоматически</b>."
        )
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="💎 Оплатить в CryptoBot", url=inv["pay_url"])],
            [InlineKeyboardButton(text="◀️ Назад", callback_data=f"buy_plan_{plan_id}")],
        ])
        # QR-картинкой, если доступна генерация; иначе обычным текстом.
        try:
            if inv.get("qr"):
                await cb.message.delete()
                await cb.message.answer_photo(
                    BufferedInputFile(inv["qr"], filename="invoice_qr.png"),
                    caption=text, reply_markup=kb, parse_mode="HTML",
                )
            else:
                await cb.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
        except Exception:
            await cb.message.answer(text, reply_markup=kb, parse_mode="HTML")

    # ── PAY VIA CARD ───────────────────────────────────────────────────────────

    @dp.callback_query(F.data.startswith("pay_card_"))
    async def pay_card(cb: CallbackQuery):
        # pay_card_{plan_id}_{method_id}
        parts = cb.data.split("_")
        plan_id = int(parts[2])
        method_id = int(parts[3])

        plan = await db.get_plan(plan_id)
        if not plan:
            await cb.answer("Тариф не найден", show_alert=True)
            return
        cat = await db.get_category(plan["category_id"])
        method = await db.get_card_method(method_id)
        if not method:
            await cb.answer("Способ оплаты не найден", show_alert=True)
            return

        # Create a pending payment request
        request_id = await db.create_card_payment_request(
            cb.from_user.id, plan_id, method_id
        )

        tpl = await txt("card_payment_instruction")
        text = tpl.format(
            cat_name=cat["name"],
            plan_name=plan["name"],
            duration=plan["duration_days"],
            price=plan["price"],
            card_details=method["details"],
        )
        btn_paid = await txt("btn_paid")
        kb = paid_button_kb(request_id, btn_paid)
        await smart_edit(cb.message, text, reply_markup=kb)

    # ── USER PRESSED "I PAID" ──────────────────────────────────────────────────

    @dp.callback_query(F.data.startswith("user_paid_"))
    async def user_paid(cb: CallbackQuery, state: FSMContext):
        request_id = int(cb.data.split("_")[-1])
        req = await db.get_card_request(request_id)
        if not req:
            await cb.answer("Заявка не найдена", show_alert=True)
            return
        if req["user_id"] != cb.from_user.id:
            await cb.answer("⛔ Нет доступа", show_alert=True)
            return
        if req["status"] not in ("pending",):
            await cb.answer("Эта заявка уже обрабатывается", show_alert=True)
            return

        await state.set_state(UserStates.waiting_screenshot)
        await state.update_data(request_id=request_id)

        send_screenshot_text = await txt("send_screenshot")
        await smart_edit(cb.message, send_screenshot_text)

    @dp.message(UserStates.waiting_screenshot)
    async def receive_screenshot(message: Message, state: FSMContext):
        if not message.photo:
            await message.answer("📸 Пожалуйста, отправьте именно фото (скриншот чека).")
            return

        data = await state.get_data()
        request_id = data.get("request_id")
        if not request_id:
            await state.clear()
            return

        screenshot_file_id = message.photo[-1].file_id
        await db.update_card_request_screenshot(request_id, screenshot_file_id)
        await state.clear()

        req = await db.get_card_request(request_id)

        # Notify admins
        user_tag = f"@{message.from_user.username}" if message.from_user.username else str(message.from_user.id)
        caption = (
            f"📥 <b>Новая заявка на оплату картой!</b>\n\n"
            f"👤 Пользователь: {user_tag} (<code>{message.from_user.id}</code>)\n"
            f"📌 Канал: <b>{req['cat_name']}</b>\n"
            f"📋 Тариф: <b>{req['plan_name']}</b>\n"
            f"💰 Сумма: <b>{req['price']} ₽</b>\n"
            f"💳 Способ: <b>{req['method_name']}</b>\n\n"
            f"🆔 Заявка #{request_id}"
        )
        kb = admin_review_payment_kb(request_id)

        for admin_id in config.ADMIN_IDS:
            try:
                sent = await bot.send_photo(
                    admin_id,
                    photo=screenshot_file_id,
                    caption=caption,
                    reply_markup=kb,
                    parse_mode="HTML",
                )
                await db.update_card_request_admin_msg(request_id, sent.message_id)
            except Exception as e:
                logger.error(f"Failed to notify admin {admin_id}: {e}")

        pending_text = await txt("payment_pending")
        await message.answer(pending_text, parse_mode="HTML")

    # ── ADMIN: APPROVE PAYMENT ─────────────────────────────────────────────────

    @dp.callback_query(F.data.startswith("approve_payment_"))
    @admin_only
    async def approve_payment(cb: CallbackQuery):
        request_id = int(cb.data.split("_")[-1])
        req = await db.get_card_request(request_id)
        if not req:
            await cb.answer("Заявка не найдена", show_alert=True)
            return
        if req["status"] not in ("screenshot_sent",):
            await cb.answer("Заявка уже обработана", show_alert=True)
            return

        expires_at = datetime.now() + timedelta(days=req["duration_days"])
        await db.create_subscription(
            req["user_id"], req["plan_id"], req["category_id"],
            expires_at, payment_type="card"
        )
        await db.set_card_request_status(request_id, "approved")

        # Create invite link
        link = None
        try:
            invite = await bot.create_chat_invite_link(
                chat_id=req["channel_id"],
                member_limit=1,
                expire_date=int(expires_at.timestamp()),
            )
            link = invite.invite_link
        except Exception as e:
            logger.error(f"Failed to create invite link: {e}")

        tpl = await txt("payment_approved")
        user_text = tpl.format(
            cat_name=req["cat_name"],
            expires=expires_at.strftime("%d.%m.%Y"),
            link=link or "⚠️ Ссылка будет отправлена администратором вручную.",
        )
        try:
            await bot.send_message(req["user_id"], user_text, parse_mode="HTML")
        except Exception as e:
            logger.error(f"Failed to notify user: {e}")

        await cb.message.edit_caption(
            caption=cb.message.caption + "\n\n✅ <b>ОДОБРЕНО</b>",
            parse_mode="HTML",
        )
        await cb.answer("✅ Оплата подтверждена!")

    # ── ADMIN: REJECT PAYMENT ──────────────────────────────────────────────────

    @dp.callback_query(F.data.startswith("reject_payment_"))
    @admin_only
    async def reject_payment(cb: CallbackQuery):
        request_id = int(cb.data.split("_")[-1])
        req = await db.get_card_request(request_id)
        if not req:
            await cb.answer("Заявка не найдена", show_alert=True)
            return
        if req["status"] not in ("screenshot_sent",):
            await cb.answer("Заявка уже обработана", show_alert=True)
            return

        await db.set_card_request_status(request_id, "rejected")

        tpl = await txt("payment_rejected")
        user_text = tpl.format(support=config.SUPPORT_USERNAME)
        try:
            await bot.send_message(req["user_id"], user_text, parse_mode="HTML")
        except Exception as e:
            logger.error(f"Failed to notify user: {e}")

        await cb.message.edit_caption(
            caption=cb.message.caption + "\n\n❌ <b>ОТКЛОНЕНО</b>",
            parse_mode="HTML",
        )
        await cb.answer("❌ Оплата отклонена.")

    @dp.callback_query(F.data.startswith("approve_product_payment_"))
    @admin_only
    async def approve_product_payment(cb: CallbackQuery):
        request_id = int(cb.data.split("_")[-1])
        req = await db.get_product_card_request(request_id)
        if not req:
            await cb.answer("Заявка не найдена", show_alert=True)
            return
        if req["status"] not in ("screenshot_sent",):
            await cb.answer("Заявка уже обработана", show_alert=True)
            return
        await deliver_product(req, req["user_id"], payment_type="card", success_key="product_payment_approved")
        await db.set_product_card_request_status(request_id, "approved")
        await cb.message.edit_caption(caption=cb.message.caption + "\n\n✅ <b>АКТИВИРОВАНО</b>", parse_mode="HTML")
        await cb.answer("✅ Товар активирован/выдан.")

    @dp.callback_query(F.data.startswith("reject_product_payment_"))
    @admin_only
    async def reject_product_payment(cb: CallbackQuery):
        request_id = int(cb.data.split("_")[-1])
        req = await db.get_product_card_request(request_id)
        if not req:
            await cb.answer("Заявка не найдена", show_alert=True)
            return
        if req["status"] not in ("screenshot_sent",):
            await cb.answer("Заявка уже обработана", show_alert=True)
            return
        await db.set_product_card_request_status(request_id, "rejected")
        user_text = (await txt("payment_rejected")).format(support=config.SUPPORT_USERNAME)
        try:
            await bot.send_message(req["user_id"], user_text, parse_mode="HTML")
        except Exception as e:
            logger.error(f"Failed to notify user: {e}")
        await cb.message.edit_caption(caption=cb.message.caption + "\n\n❌ <b>ОТМЕНЕНО</b>", parse_mode="HTML")
        await cb.answer("❌ Заказ отменён.")

    # ── MY SUBS ────────────────────────────────────────────────────────────────

    @dp.callback_query(F.data == "my_subs")
    async def my_subs(cb: CallbackQuery):
        subs = await db.get_user_subscriptions(cb.from_user.id)
        products = await db.get_user_product_payments(cb.from_user.id)
        if not subs and not products:
            no_subs_text = await txt("no_subs")
            await smart_edit(
                cb.message, no_subs_text,
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                    [InlineKeyboardButton(text="📦 Каталог", callback_data="catalog")],
                    [InlineKeyboardButton(text="◀️ Назад", callback_data="main_menu")],
                ])
            )
            return

        title = await txt("my_subs_title")
        text = title
        for product in products:
            text += (
                f"🛍 <b>{product['product_title']}</b>\n"
                f"   Тип: {product['product_type']}\n"
                f"   Оплата: {product['amount']} {product['currency']}\n"
                f"   Дата: {product['created_at']}\n\n"
            )
        for sub in subs:
            status = "✅ Активна" if sub["expires_at"] > datetime.now() else "❌ Истекла"
            text += (
                f"📌 <b>{sub['category_name']}</b>\n"
                f"   Тариф: {sub['plan_name']}\n"
                f"   До: {sub['expires_at'].strftime('%d.%m.%Y')}\n"
                f"   Статус: {status}\n\n"
            )
        await smart_edit(
            cb.message, text,
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="◀️ Назад", callback_data="main_menu")]
            ]),
        )

    # ── HELP ───────────────────────────────────────────────────────────────────

    @dp.callback_query(F.data == "help")
    async def show_help(cb: CallbackQuery):
        help_text = (await txt("help_text")).format(support=config.SUPPORT_USERNAME)
        await smart_edit(
            cb.message, help_text,
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="◀️ Назад", callback_data="main_menu")]
            ]),
        )

    # ─────────────────────────────────────────────────────────────────────────
    # ADMIN PANEL
    # ─────────────────────────────────────────────────────────────────────────

    @dp.callback_query(F.data == "admin_panel")
    @admin_only
    async def admin_panel(cb: CallbackQuery, state: FSMContext):
        await state.clear()
        await cb.message.edit_text("⚙️ <b>Админ панель</b>", reply_markup=admin_panel_kb(), parse_mode="HTML")

    # ── STATISTICS ─────────────────────────────────────────────────────────────

    @dp.callback_query(F.data == "admin_stats")
    @admin_only
    async def admin_stats(cb: CallbackQuery):
        stats = await db.get_stats()
        text = (
            "📊 <b>Статистика</b>\n\n"
            f"👥 Всего пользователей: <b>{stats['total_users']}</b>\n"
            f"🆕 Новых сегодня: <b>{stats['new_today']}</b>\n\n"
            f"🎫 Всего подписок: <b>{stats['total_subs']}</b>\n"
            f"✅ Активных: <b>{stats['active_subs']}</b>\n\n"
            f"⏳ Ожидают проверки: <b>{stats['pending_payments']}</b>\n\n"
            f"💰 Доход за сегодня: <b>{stats['revenue_today']} ₽</b>\n"
            f"💰 Доход за месяц: <b>{stats['revenue_month']} ₽</b>\n"
            f"💰 Доход всего: <b>{stats['revenue_total']} ₽</b>"
        )
        await cb.message.edit_text(text, reply_markup=back_to_admin_kb(), parse_mode="HTML")

    # ── PENDING PAYMENTS ───────────────────────────────────────────────────────

    @dp.callback_query(F.data == "admin_pending_payments")
    @admin_only
    async def admin_pending_payments(cb: CallbackQuery):
        pending = await db.get_pending_card_requests()
        product_pending = await db.get_pending_product_card_requests()
        if not pending and not product_pending:
            await cb.message.edit_text(
                "✅ Нет заявок, ожидающих проверки.",
                reply_markup=back_to_admin_kb()
            )
            return
        text = f"⏳ <b>Ожидают проверки: {len(pending) + len(product_pending)}</b>\n\n"
        for req in pending:
            user_tag = f"@{req['username']}" if req["username"] else req["full_name"]
            text += f"• Канал #{req['id']} — {user_tag} — {req['cat_name']} — {req['price']} ₽\n"
        for req in product_pending:
            user_tag = f"@{req['username']}" if req["username"] else req["full_name"]
            text += f"• Товар #{req['id']} — {user_tag} — {req['product_title']} — {req['price']} {req['currency']}\n"
        text += "\n<i>Чеки со скриншотами были отправлены вам в чат. Найдите нужное сообщение и подтвердите/отмените.</i>"
        await cb.message.edit_text(text, reply_markup=back_to_admin_kb(), parse_mode="HTML")

    # ── USERS ──────────────────────────────────────────────────────────────────

    @dp.callback_query(F.data == "admin_users")
    @admin_only
    async def admin_users(cb: CallbackQuery):
        users = await db.get_recent_users(20)
        text = "👥 <b>Последние 20 пользователей:</b>\n\n"
        for u in users:
            username = f"@{u['username']}" if u["username"] else "—"
            text += f"• {u['full_name']} {username} | {u['created_at'].strftime('%d.%m.%Y')}\n"
        await cb.message.edit_text(text, reply_markup=back_to_admin_kb(), parse_mode="HTML")

    # ── BOT TEXTS ──────────────────────────────────────────────────────────────

    @dp.callback_query(F.data == "admin_texts")
    @admin_only
    async def admin_texts(cb: CallbackQuery, state: FSMContext):
        await state.clear()
        texts = await db.get_all_texts()
        buttons = []
        for t in texts:
            buttons.append([InlineKeyboardButton(
                text=f"✏️ {t.get('russian_label') or t['key']}",
                callback_data=f"edit_text_{t['key']}"
            )])
        buttons.append([InlineKeyboardButton(text="◀️ Назад", callback_data="admin_panel")])
        await cb.message.edit_text(
            "✏️ <b>Редактирование текстов бота</b>\n\n"
            "Нажмите на ключ, чтобы изменить соответствующий текст:",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
            parse_mode="HTML",
        )

    @dp.callback_query(F.data.startswith("edit_text_"))
    @admin_only
    async def edit_text_start(cb: CallbackQuery, state: FSMContext):
        key = cb.data[len("edit_text_"):]
        current = await db.get_text(key)
        texts = await db.get_all_texts()
        item = next((t for t in texts if t["key"] == key), {})
        description = item.get("russian_label") or item.get("description") or ""
        preview = item.get("sample_preview") or ""
        supports = "да" if item.get("supports_markdown") else "нет"

        await state.set_state(AdminStates.editing_bot_text_value)
        await state.update_data(editing_text_key=key)
        await cb.message.edit_text(
            f"✏️ <b>Редактирование: <code>{key}</code></b>\n\n"
            f"🇷🇺 Поле: {description}\n"
            f"🧩 Markdown/HTML: {supports}\n"
            f"👁 Пример: <code>{preview}</code>\n\n"
            f"Текущее значение:\n<code>{current}</code>\n\n"
            "Отправьте новый текст:",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="❌ Отмена", callback_data="admin_texts")]
            ]),
            parse_mode="HTML",
        )

    @dp.message(AdminStates.editing_bot_text_value)
    async def save_bot_text(message: Message, state: FSMContext):
        if message.from_user.id not in config.ADMIN_IDS:
            return
        data = await state.get_data()
        key = data.get("editing_text_key")
        if not key:
            await state.clear()
            return
        await db.set_text(key, message.text)
        await state.clear()
        await message.answer(
            f"✅ Текст <code>{key}</code> обновлён!",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="◀️ К текстам", callback_data="admin_texts")]
            ])
        )

    # ── CARD PAYMENT METHODS ADMIN ─────────────────────────────────────────────

    @dp.callback_query(F.data == "admin_card_methods")
    @admin_only
    async def admin_card_methods(cb: CallbackQuery, state: FSMContext):
        await state.clear()
        methods = await db.get_all_card_methods()
        await cb.message.edit_text(
            "💳 <b>Способы оплаты картой</b>\n\n"
            "Здесь вы можете добавить несколько способов оплаты картой (разные банки, карты и т.д.)",
            reply_markup=card_methods_admin_kb(methods),
            parse_mode="HTML",
        )

    @dp.callback_query(F.data == "admin_add_card_method")
    @admin_only
    async def admin_add_card_method_start(cb: CallbackQuery, state: FSMContext):
        await state.set_state(AdminStates.waiting_card_method_name)
        await cb.message.edit_text(
            "💳 <b>Новый способ оплаты</b>\n\nВведите название (например: «Сбербанк» или «Тинькофф»):",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="❌ Отмена", callback_data="admin_card_methods")]
            ]),
            parse_mode="HTML",
        )

    @dp.message(AdminStates.waiting_card_method_name)
    async def admin_add_card_method_name(message: Message, state: FSMContext):
        if message.from_user.id not in config.ADMIN_IDS:
            return
        await state.update_data(card_method_name=message.text)
        await state.set_state(AdminStates.waiting_card_method_details)
        await message.answer(
            "📋 Введите реквизиты для оплаты (номер карты, телефон, получатель и т.д.):\n\n"
            "<i>Это сообщение увидит пользователь при выборе данного способа оплаты</i>",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="❌ Отмена", callback_data="admin_card_methods")]
            ]),
            parse_mode="HTML",
        )

    @dp.message(AdminStates.waiting_card_method_details)
    async def admin_add_card_method_details(message: Message, state: FSMContext):
        if message.from_user.id not in config.ADMIN_IDS:
            return
        data = await state.get_data()
        method_id = await db.create_card_method(data["card_method_name"], message.text)
        await state.clear()
        await message.answer(
            f"✅ Способ оплаты <b>{data['card_method_name']}</b> добавлен!",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="◀️ К способам оплаты", callback_data="admin_card_methods")]
            ])
        )

    @dp.callback_query(F.data.startswith("admin_card_method_"))
    @admin_only
    async def admin_manage_card_method(cb: CallbackQuery):
        method_id = int(cb.data.split("_")[-1])
        method = await db.get_card_method(method_id)
        if not method:
            await cb.answer("Способ оплаты не найден", show_alert=True)
            return
        status = "✅ Активен" if method["is_active"] else "❌ Отключён"
        text = (
            f"💳 <b>{method['name']}</b>\n\n"
            f"📋 Реквизиты:\n<code>{method['details']}</code>\n\n"
            f"Статус: {status}"
        )
        await cb.message.edit_text(
            text,
            reply_markup=card_method_manage_kb(method_id, method["is_active"]),
            parse_mode="HTML",
        )

    @dp.callback_query(F.data.startswith("toggle_card_method_"))
    @admin_only
    async def toggle_card_method(cb: CallbackQuery):
        method_id = int(cb.data.split("_")[-1])
        method = await db.toggle_card_method(method_id)
        await cb.answer(f"{'✅ Включён' if method['is_active'] else '❌ Отключён'}")
        await admin_manage_card_method(cb)

    @dp.callback_query(F.data.startswith("delete_card_method_"))
    @admin_only
    async def delete_card_method_confirm(cb: CallbackQuery):
        method_id = int(cb.data.split("_")[-1])
        method = await db.get_card_method(method_id)
        await cb.message.edit_text(
            f"🗑 Удалить способ оплаты <b>{method['name']}</b>?",
            reply_markup=confirm_delete_kb("cardmethod", method_id, f"admin_card_method_{method_id}"),
            parse_mode="HTML",
        )

    @dp.callback_query(F.data.startswith("confirm_delete_cardmethod_"))
    @admin_only
    async def delete_card_method_exec(cb: CallbackQuery):
        method_id = int(cb.data.split("_")[-1])
        await db.delete_card_method(method_id)
        await cb.answer("✅ Способ оплаты удалён")
        methods = await db.get_all_card_methods()
        await cb.message.edit_text(
            "💳 <b>Способы оплаты картой</b>",
            reply_markup=card_methods_admin_kb(methods),
            parse_mode="HTML",
        )

    @dp.callback_query(F.data.startswith("edit_card_method_"))
    @admin_only
    async def edit_card_method_start(cb: CallbackQuery, state: FSMContext):
        method_id = int(cb.data.split("_")[-1])
        method = await db.get_card_method(method_id)
        await state.set_state(AdminStates.editing_card_method_field)
        await state.update_data(editing_card_method_id=method_id, editing_card_method_step="name")
        await cb.message.edit_text(
            f"✏️ Введите новое название (текущее: <b>{method['name']}</b>):",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="❌ Отмена", callback_data=f"admin_card_method_{method_id}")]
            ]),
            parse_mode="HTML",
        )

    @dp.message(AdminStates.editing_card_method_field)
    async def save_card_method_field(message: Message, state: FSMContext):
        if message.from_user.id not in config.ADMIN_IDS:
            return
        data = await state.get_data()
        method_id = data["editing_card_method_id"]
        step = data["editing_card_method_step"]

        if step == "name":
            await state.update_data(new_card_method_name=message.text, editing_card_method_step="details")
            await message.answer("📋 Введите новые реквизиты:")
        elif step == "details":
            new_name = data["new_card_method_name"]
            await db.update_card_method(method_id, new_name, message.text)
            await state.clear()
            await message.answer(
                "✅ Способ оплаты обновлён!",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                    [InlineKeyboardButton(text="◀️ Назад", callback_data=f"admin_card_method_{method_id}")]
                ])
            )

    # ── PRODUCTS ADMIN ───────────────────────────────────────────────────────────

    @dp.callback_query(F.data == "admin_products")
    @admin_only
    async def admin_products(cb: CallbackQuery, state: FSMContext):
        await state.clear()
        products = await db.get_all_products()
        await cb.message.edit_text(
            "🛍 <b>Товары</b>\n\n"
            "Товар может быть ссылкой/текстом или доступом в канал. Пользователь сразу видит кнопку «Оплатить».",
            reply_markup=products_admin_kb(products),
            parse_mode="HTML",
        )

    @dp.callback_query(F.data == "admin_add_product")
    @admin_only
    async def admin_add_product_start(cb: CallbackQuery, state: FSMContext):
        await state.set_state(AdminStates.waiting_product_type)
        await cb.message.edit_text(
            "🛍 <b>Новый товар</b>\n\nВведите тип товара: <code>link</code> или <code>channel</code>.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="❌ Отмена", callback_data="admin_products")]
            ]),
            parse_mode="HTML",
        )

    @dp.message(AdminStates.waiting_product_type)
    async def admin_product_type(message: Message, state: FSMContext):
        if message.from_user.id not in config.ADMIN_IDS:
            return
        product_type = (message.text or "").strip().lower()
        if product_type not in ("link", "channel"):
            await message.answer("❌ Введите строго <code>link</code> или <code>channel</code>.", parse_mode="HTML")
            return
        await state.update_data(product_type=product_type)
        await state.set_state(AdminStates.waiting_product_title)
        await message.answer("✏️ Введите название товара:")

    @dp.message(AdminStates.waiting_product_title)
    async def admin_product_title(message: Message, state: FSMContext):
        if message.from_user.id not in config.ADMIN_IDS:
            return
        await state.update_data(product_title=message.text)
        await state.set_state(AdminStates.waiting_product_sku)
        await message.answer("🏷 Введите SKU товара (уникальный артикул):")

    @dp.message(AdminStates.waiting_product_sku)
    async def admin_product_sku(message: Message, state: FSMContext):
        if message.from_user.id not in config.ADMIN_IDS:
            return
        await state.update_data(product_sku=message.text.strip())
        await state.set_state(AdminStates.waiting_product_price)
        await message.answer("💰 Введите цену (например: 499 или 99.90):")

    @dp.message(AdminStates.waiting_product_price)
    async def admin_product_price(message: Message, state: FSMContext):
        if message.from_user.id not in config.ADMIN_IDS:
            return
        try:
            price = float(message.text.strip().replace(",", "."))
            if price <= 0:
                raise ValueError
        except ValueError:
            await message.answer("❌ Введите корректную положительную цену:")
            return
        await state.update_data(product_price=price)
        await state.set_state(AdminStates.waiting_product_description)
        await message.answer("📝 Введите описание/выдаваемый текст товара (HTML/Markdown можно, «-» чтобы пусто):")

    @dp.message(AdminStates.waiting_product_description)
    async def admin_product_description(message: Message, state: FSMContext):
        if message.from_user.id not in config.ADMIN_IDS:
            return
        desc = "" if message.text == "-" else message.text
        data = await state.get_data()
        await state.update_data(product_description=desc)
        if data["product_type"] == "channel":
            cats = await db.get_all_categories()
            text = "📡 Введите ID категории канала из списка (или «-», если выдача ссылки будет вручную):\n\n"
            for cat in cats:
                text += f"• <code>{cat['id']}</code> — {cat['name']} ({cat['channel_id']})\n"
            await state.set_state(AdminStates.waiting_product_category)
            await message.answer(text, parse_mode="HTML")
            return
        await create_product_from_state(message, state, category_id=None)

    @dp.message(AdminStates.waiting_product_category)
    async def admin_product_category(message: Message, state: FSMContext):
        if message.from_user.id not in config.ADMIN_IDS:
            return
        category_id = None
        if message.text.strip() != "-":
            try:
                category_id = int(message.text.strip())
            except ValueError:
                await message.answer("❌ Введите числовой ID категории или «-».")
                return
        await create_product_from_state(message, state, category_id=category_id)

    async def create_product_from_state(message: Message, state: FSMContext, category_id: int | None):
        data = await state.get_data()
        try:
            product_id = await db.create_product(
                title=data["product_title"],
                sku=data["product_sku"],
                price=data["product_price"],
                currency="RUB",
                custom_description=data.get("product_description") or "",
                emoji_prefix="",
                product_type=data["product_type"],
                category_id=category_id,
                duration_days=30,
            )
        except Exception as e:
            await message.answer(f"❌ Не удалось создать товар: {e}")
            return
        await state.clear()
        await message.answer(
            f"✅ Товар создан: <b>{data['product_title']}</b>",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="◀️ К товару", callback_data=f"admin_product_{product_id}")]
            ]),
        )

    @dp.callback_query(F.data.startswith("admin_product_"))
    @admin_only
    async def admin_manage_product(cb: CallbackQuery):
        product_id = int(cb.data.split("_")[-1])
        product = await db.get_product(product_id)
        if not product:
            await cb.answer("Товар не найден", show_alert=True)
            return
        active = "✅ продаётся" if product["is_active"] else "❌ продажи отключены"
        visible = "✅ виден" if product["visible_in_catalog"] else "❌ скрыт"
        text = (
            f"🛍 <b>{product['title']}</b>\n\n"
            f"ID: <code>{product['id']}</code>\n"
            f"SKU: <code>{product['sku']}</code>\n"
            f"Тип: <code>{product['type']}</code>\n"
            f"Цена: <b>{product['price']} {product['currency']}</b>\n"
            f"Emoji: {product['emoji_prefix'] or '—'}\n"
            f"Каталог: {visible}\n"
            f"Статус: {active}\n"
            f"Категория канала: {product.get('category_id') or '—'}\n"
            f"Срок доступа: {product.get('duration_days') or 30} дн.\n\n"
            f"Описание/выдача:\n{product.get('custom_description') or '—'}"
        )
        await cb.message.edit_text(text, reply_markup=product_manage_kb(product), parse_mode="HTML")

    @dp.callback_query(F.data.startswith("toggle_product_visible_"))
    @admin_only
    async def toggle_product_visible(cb: CallbackQuery):
        product_id = int(cb.data.split("_")[-1])
        product = await db.toggle_product_visible(product_id)
        await cb.answer("👁 Видимость обновлена")
        cb.data = f"admin_product_{product['id']}"
        await admin_manage_product(cb)

    @dp.callback_query(F.data.startswith("toggle_product_active_"))
    @admin_only
    async def toggle_product_active(cb: CallbackQuery):
        product_id = int(cb.data.split("_")[-1])
        product = await db.toggle_product_active(product_id)
        await cb.answer("✅ Статус продаж обновлён")
        cb.data = f"admin_product_{product['id']}"
        await admin_manage_product(cb)

    @dp.callback_query(F.data.startswith("delete_product_"))
    @admin_only
    async def delete_product_confirm(cb: CallbackQuery):
        product_id = int(cb.data.split("_")[-1])
        product = await db.get_product(product_id)
        await cb.message.edit_text(
            f"🗑 Удалить товар <b>{product['title']}</b>?",
            reply_markup=confirm_delete_kb("product", product_id, f"admin_product_{product_id}"),
            parse_mode="HTML",
        )

    @dp.callback_query(F.data.startswith("confirm_delete_product_"))
    @admin_only
    async def delete_product_exec(cb: CallbackQuery):
        product_id = int(cb.data.split("_")[-1])
        await db.delete_product(product_id)
        await cb.answer("✅ Товар удалён")
        products = await db.get_all_products()
        await cb.message.edit_text("🛍 <b>Товары</b>", reply_markup=products_admin_kb(products), parse_mode="HTML")

    @dp.callback_query(F.data.startswith("edit_product_"))
    @admin_only
    async def edit_product_field(cb: CallbackQuery, state: FSMContext):
        parts = cb.data.split("_")
        field = parts[2]
        product_id = int(parts[3])
        prompts = {
            "title": "✏️ Введите новое название:",
            "sku": "🏷 Введите новый SKU:",
            "price": "💰 Введите новую цену:",
            "currency": "💱 Введите валюту (например RUB, USD, USDT):",
            "description": "📝 Введите новое описание/выдаваемый текст («-» чтобы очистить):",
            "emoji": "✨ Введите emoji_prefix («-» чтобы очистить):",
            "category": "📡 Введите ID категории канала («-» чтобы очистить):",
            "duration": "⏳ Введите срок доступа в днях:",
        }
        await state.set_state(AdminStates.editing_product_field)
        await state.update_data(edit_product_id=product_id, edit_product_field=field)
        await cb.message.edit_text(
            prompts[field],
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="❌ Отмена", callback_data=f"admin_product_{product_id}")]
            ]),
        )

    @dp.message(AdminStates.editing_product_field)
    async def save_product_field(message: Message, state: FSMContext):
        if message.from_user.id not in config.ADMIN_IDS:
            return
        data = await state.get_data()
        product_id = data["edit_product_id"]
        field = data["edit_product_field"]
        raw = message.text.strip()
        try:
            if field == "price":
                value = float(raw.replace(",", "."))
                if value <= 0:
                    raise ValueError
            elif field == "duration":
                value = int(raw)
                if value <= 0:
                    raise ValueError
            elif field == "category":
                value = None if raw == "-" else int(raw)
            elif field in ("description", "emoji"):
                value = "" if raw == "-" else message.text
            elif field == "currency":
                value = raw.upper()
            else:
                value = message.text
        except ValueError:
            await message.answer("❌ Неверный формат значения.")
            return
        await db.update_product_field(product_id, field, value)
        await state.clear()
        await message.answer(
            "✅ Изменения сохранены!",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="◀️ К товару", callback_data=f"admin_product_{product_id}")]
            ]),
        )

    # ── SUPPORT ADMIN ────────────────────────────────────────────────────────────

    @dp.callback_query(F.data == "admin_support")
    @admin_only
    async def admin_support(cb: CallbackQuery, state: FSMContext):
        await state.clear()
        tickets = await db.get_support_tickets(limit=20)
        await cb.message.edit_text(
            "💬 <b>Заявки поддержки</b>\n\nНовые, в работе и закрытые заявки пользователей:",
            reply_markup=support_tickets_kb(tickets),
            parse_mode="HTML",
        )

    @dp.callback_query(F.data.startswith("support_ticket_"))
    @admin_only
    async def view_support_ticket(cb: CallbackQuery):
        ticket_id = int(cb.data.split("_")[-1])
        ticket = await db.get_support_ticket(ticket_id)
        if not ticket:
            await cb.answer("Заявка не найдена", show_alert=True)
            return
        responses = ticket.get("admin_responses", [])
        text = (
            f"💬 <b>support#{ticket['id']}</b>\n\n"
            f"Статус: <code>{ticket['status']}</code>\n"
            f"Пользователь: {ticket['user_name'] or '—'} (<code>{ticket['user_id']}</code>)\n"
            f"Создана: {ticket['created_at']}\n\n"
            f"Сообщение:\n{ticket['message']}\n"
        )
        if responses:
            text += "\n<b>Ответы админа:</b>\n"
            for r in responses[-5:]:
                text += f"• {r['created_at']}: {r['message'][:120]}\n"
        await cb.message.edit_text(text, reply_markup=support_ticket_kb(ticket_id), parse_mode="HTML")

    @dp.callback_query(F.data.startswith("reply_support_"))
    @admin_only
    async def reply_support_start(cb: CallbackQuery, state: FSMContext):
        ticket_id = int(cb.data.split("_")[-1])
        await state.set_state(AdminStates.replying_support)
        await state.update_data(reply_ticket_id=ticket_id)
        await cb.message.edit_text(
            f"💬 Введите ответ пользователю по support#{ticket_id}:",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="❌ Отмена", callback_data=f"support_ticket_{ticket_id}")]
            ]),
        )

    @dp.message(AdminStates.replying_support)
    async def send_support_reply(message: Message, state: FSMContext):
        if message.from_user.id not in config.ADMIN_IDS:
            return
        data = await state.get_data()
        ticket_id = data["reply_ticket_id"]
        ticket = await db.get_support_ticket(ticket_id)
        if not ticket:
            await state.clear()
            await message.answer("❌ Заявка не найдена.")
            return
        await db.add_support_response(ticket_id, message.from_user.id, message.text)
        text = (await txt("support_admin_reply")).format(id=ticket_id, message=message.text)
        try:
            await bot.send_message(ticket["user_id"], text, parse_mode="HTML")
        except Exception as e:
            await message.answer(f"⚠️ Ответ сохранён, но не отправлен пользователю: {e}")
            return
        await state.clear()
        await message.answer(
            "✅ Ответ отправлен пользователю.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="◀️ К заявке", callback_data=f"support_ticket_{ticket_id}")]
            ]),
        )

    @dp.callback_query(F.data.startswith("set_support_"))
    @admin_only
    async def set_support_status(cb: CallbackQuery):
        raw = cb.data[len("set_support_"):]
        status, ticket_id_raw = raw.rsplit("_", 1)
        ticket_id = int(ticket_id_raw)
        await db.set_support_ticket_status(ticket_id, status)
        await cb.answer("✅ Статус обновлён")
        cb.data = f"support_ticket_{ticket_id}"
        await view_support_ticket(cb)


    # ── CATEGORIES ─────────────────────────────────────────────────────────────

    @dp.callback_query(F.data == "admin_categories")
    @admin_only
    async def admin_categories(cb: CallbackQuery, state: FSMContext):
        await state.clear()
        categories = await db.get_all_categories()
        await cb.message.edit_text(
            "📁 <b>Управление категориями</b>",
            reply_markup=categories_admin_kb(categories),
            parse_mode="HTML",
        )

    @dp.callback_query(F.data == "admin_add_cat")
    @admin_only
    async def admin_add_cat_start(cb: CallbackQuery, state: FSMContext):
        await state.set_state(AdminStates.waiting_cat_name)
        await cb.message.edit_text(
            "📁 <b>Новая категория</b>\n\nВведите название категории:",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="❌ Отмена", callback_data="admin_categories")]
            ]),
            parse_mode="HTML",
        )

    @dp.message(AdminStates.waiting_cat_name)
    async def admin_add_cat_name(message: Message, state: FSMContext):
        if message.from_user.id not in config.ADMIN_IDS:
            return
        await state.update_data(cat_name=message.text)
        await state.set_state(AdminStates.waiting_cat_description)
        await message.answer(
            "📝 Введите описание категории (или отправьте «-» чтобы пропустить):",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="❌ Отмена", callback_data="admin_categories")]
            ]),
        )

    @dp.message(AdminStates.waiting_cat_description)
    async def admin_add_cat_description(message: Message, state: FSMContext):
        if message.from_user.id not in config.ADMIN_IDS:
            return
        desc = None if message.text == "-" else message.text
        await state.update_data(cat_description=desc)
        await state.set_state(AdminStates.waiting_cat_channel_id)
        await message.answer(
            "📡 Введите ID канала (например: -1001234567890)\n\n"
            "<i>Бот должен быть администратором в этом канале!</i>",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="❌ Отмена", callback_data="admin_categories")]
            ]),
            parse_mode="HTML",
        )

    @dp.message(AdminStates.waiting_cat_channel_id)
    async def admin_add_cat_channel(message: Message, state: FSMContext):
        if message.from_user.id not in config.ADMIN_IDS:
            return
        try:
            channel_id = int(message.text.strip())
        except ValueError:
            await message.answer("❌ Неверный формат ID. Введите числовой ID канала:")
            return

        data = await state.get_data()
        cat_id = await db.create_category(data["cat_name"], data.get("cat_description"), channel_id)
        await state.update_data(created_cat_id=cat_id)
        await state.set_state(AdminStates.waiting_cat_photo)
        await message.answer(
            f"✅ Категория <b>{data['cat_name']}</b> создана!\n\n"
            "🖼 Отправьте фото для категории или нажмите «Пропустить»:",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="⏭ Пропустить", callback_data=f"skip_cat_photo_{cat_id}")],
                [InlineKeyboardButton(text="◀️ К категориям", callback_data="admin_categories")],
            ])
        )

    @dp.message(AdminStates.waiting_cat_photo)
    async def admin_cat_photo(message: Message, state: FSMContext):
        """
        Единый обработчик фото категории — и для создания, и для редактирования.
        Раньше здесь было ДВА обработчика на одно и то же состояние, из-за чего
        срабатывал только первый, а ветка редактирования/удаления была мёртвой.
        """
        if message.from_user.id not in config.ADMIN_IDS:
            return
        data = await state.get_data()
        cat_id = data.get("created_cat_id")
        is_editing = data.get("is_editing", False)
        if not cat_id:
            await state.clear()
            return

        # Удаление текущего фото (только в режиме редактирования): «-».
        if is_editing and message.text and message.text.strip() == "-":
            try:
                await db.set_category_image(cat_id, None, None)
            except Exception as e:
                logger.exception("Ошибка удаления фото категории")
                await message.answer(f"❌ Не удалось удалить фото: {e}")
                return
            await state.clear()
            await message.answer(
                "✅ Фото удалено!",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                    [InlineKeyboardButton(text="◀️ К категории", callback_data=f"admin_cat_{cat_id}")]
                ])
            )
            return

        # Валидация + безопасное сохранение. При ошибке валидации не сбрасываем
        # состояние — даём админу отправить корректный файл повторно.
        try:
            file_id, image_path = await process_category_image(
                bot, message,
                media_dir=config.MEDIA_DIR,
                allowed_mime=config.ALLOWED_IMAGE_MIME,
                max_bytes=config.max_image_bytes,
            )
        except ImageValidationError as e:
            hint = " или «-», чтобы удалить" if is_editing else " или нажмите «Пропустить»"
            await message.answer(f"❌ {e}\n\nОтправьте корректное изображение{hint}.")
            return
        except Exception as e:
            logger.exception("Ошибка обработки изображения категории")
            await message.answer(f"❌ Не удалось обработать изображение: {e}")
            return

        # Запись в БД с обработкой ошибок (откат состояния при сбое).
        try:
            await db.set_category_image(cat_id, file_id, image_path)
        except Exception as e:
            logger.exception("Ошибка сохранения фото в БД")
            await message.answer(f"❌ Не удалось сохранить фото в базу: {e}\nПопробуйте ещё раз.")
            return

        await state.clear()
        if is_editing:
            await message.answer(
                "✅ Фото обновлено!",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                    [InlineKeyboardButton(text="◀️ К категории", callback_data=f"admin_cat_{cat_id}")]
                ])
            )
        else:
            await message.answer(
                "✅ Фото добавлено! Теперь добавьте тарифы в категорию.",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                    [InlineKeyboardButton(text="💳 Добавить тариф", callback_data=f"add_plan_{cat_id}")],
                    [InlineKeyboardButton(text="◀️ К категориям", callback_data="admin_categories")],
                ])
            )

    @dp.callback_query(F.data.startswith("skip_cat_photo_"))
    @admin_only
    async def skip_cat_photo(cb: CallbackQuery, state: FSMContext):
        cat_id = int(cb.data.split("_")[-1])
        await state.clear()
        await cb.message.edit_text(
            "Фото пропущено. Добавьте тарифы в категорию:",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="💳 Добавить тариф", callback_data=f"add_plan_{cat_id}")],
                [InlineKeyboardButton(text="◀️ К категориям", callback_data="admin_categories")],
            ])
        )

    @dp.callback_query(F.data.startswith("admin_cat_"))
    @admin_only
    async def admin_manage_cat(cb: CallbackQuery):
        cat_id = int(cb.data.split("_")[-1])
        cat = await db.get_category(cat_id)
        if not cat:
            await cb.answer("Категория не найдена", show_alert=True)
            return
        status = "✅ Активна" if cat["is_active"] else "❌ Отключена"
        photo_status = "✅ Есть" if cat.get("photo_file_id") else "❌ Нет"
        text = (
            f"📁 <b>{cat['name']}</b>\n\n"
            f"📝 Описание: {cat['description'] or '—'}\n"
            f"📡 ID канала: <code>{cat['channel_id']}</code>\n"
            f"🖼 Фото: {photo_status}\n"
            f"Статус: {status}"
        )
        await cb.message.edit_text(
            text,
            reply_markup=category_manage_kb(cat_id, cat["is_active"]),
            parse_mode="HTML",
        )

    @dp.callback_query(F.data.startswith("toggle_cat_"))
    @admin_only
    async def toggle_category(cb: CallbackQuery):
        cat_id = int(cb.data.split("_")[-1])
        cat = await db.toggle_category(cat_id)
        await cb.answer(f"{'✅ Включена' if cat['is_active'] else '❌ Отключена'}")
        await admin_manage_cat(cb)

    @dp.callback_query(F.data.startswith("delete_cat_"))
    @admin_only
    async def delete_cat_confirm(cb: CallbackQuery):
        cat_id = int(cb.data.split("_")[-1])
        cat = await db.get_category(cat_id)
        await cb.message.edit_text(
            f"🗑 Удалить категорию <b>{cat['name']}</b>?\n\n"
            "⚠️ Все тарифы и подписки этой категории тоже будут удалены!",
            reply_markup=confirm_delete_kb("cat", cat_id, f"admin_cat_{cat_id}"),
            parse_mode="HTML",
        )

    @dp.callback_query(F.data.startswith("confirm_delete_cat_"))
    @admin_only
    async def delete_cat_exec(cb: CallbackQuery):
        cat_id = int(cb.data.split("_")[-1])
        await db.delete_category(cat_id)
        await cb.answer("✅ Категория удалена")
        categories = await db.get_all_categories()
        await cb.message.edit_text(
            "📁 <b>Управление категориями</b>",
            reply_markup=categories_admin_kb(categories),
            parse_mode="HTML",
        )

    # Category field editing (name, desc, channel, photo)
    @dp.callback_query(F.data.startswith("edit_cat_"))
    @admin_only
    async def edit_cat_field(cb: CallbackQuery, state: FSMContext):
        parts = cb.data.split("_")
        field = parts[2]   # name, desc, channel, photo
        cat_id = int(parts[3])
        prompts = {
            "name": "Введите новое название категории:",
            "desc": "Введите новое описание (или «-» чтобы очистить):",
            "channel": "Введите новый ID канала:",
            "photo": "Отправьте новое фото для категории (или «-» чтобы удалить фото):",
        }
        await state.update_data(edit_field=field, edit_cat_id=cat_id)
        if field == "photo":
            await state.set_state(AdminStates.waiting_cat_photo)
            await state.update_data(created_cat_id=cat_id, is_editing=True)
        else:
            await state.set_state(AdminStates.editing_cat_field)
        await cb.message.edit_text(
            prompts[field],
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="❌ Отмена", callback_data=f"admin_cat_{cat_id}")]
            ]),
        )

    @dp.message(AdminStates.editing_cat_field)
    async def save_cat_field(message: Message, state: FSMContext):
        if message.from_user.id not in config.ADMIN_IDS:
            return
        data = await state.get_data()
        field = data["edit_field"]
        cat_id = data["edit_cat_id"]
        value = None if (field == "desc" and message.text == "-") else message.text

        if field == "channel":
            try:
                value = int(message.text.strip())
            except ValueError:
                await message.answer("❌ Неверный формат ID.")
                return

        await db.update_category_field(cat_id, field, value)
        await state.clear()
        await message.answer(
            "✅ Изменения сохранены!",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="◀️ К категории", callback_data=f"admin_cat_{cat_id}")]
            ])
        )

    # ── PLANS ──────────────────────────────────────────────────────────────────

    @dp.callback_query(F.data == "admin_plans")
    @admin_only
    async def admin_all_plans(cb: CallbackQuery):
        plans = await db.get_all_plans()
        text = "💳 <b>Все тарифы</b>\n\n"
        if not plans:
            text += "Тарифов пока нет. Добавьте их через управление категориями."
        else:
            for p in plans:
                status = "✅" if p["is_active"] else "❌"
                text += f"{status} <b>{p['plan_name']}</b> | {p['category_name']} | {p['price']} ₽ / {p['duration_days']} дн.\n"
        await cb.message.edit_text(text, reply_markup=back_to_admin_kb(), parse_mode="HTML")

    @dp.callback_query(F.data.startswith("cat_plans_"))
    @admin_only
    async def cat_plans(cb: CallbackQuery):
        cat_id = int(cb.data.split("_")[-1])
        cat = await db.get_category(cat_id)
        plans = await db.get_plans_by_category(cat_id)
        await cb.message.edit_text(
            f"💳 <b>Тарифы: {cat['name']}</b>",
            reply_markup=plans_in_category_kb(cat_id, plans),
            parse_mode="HTML",
        )

    @dp.callback_query(F.data.startswith("add_plan_"))
    @admin_only
    async def add_plan_start(cb: CallbackQuery, state: FSMContext):
        cat_id = int(cb.data.split("_")[-1])
        await state.set_state(AdminStates.waiting_plan_name)
        await state.update_data(plan_cat_id=cat_id)
        await cb.message.edit_text(
            "💳 <b>Новый тариф</b>\n\nВведите название тарифа:",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="❌ Отмена", callback_data=f"cat_plans_{cat_id}")]
            ]),
            parse_mode="HTML",
        )

    @dp.message(AdminStates.waiting_plan_name)
    async def add_plan_name(message: Message, state: FSMContext):
        if message.from_user.id not in config.ADMIN_IDS:
            return
        await state.update_data(plan_name=message.text)
        await state.set_state(AdminStates.waiting_plan_duration)
        data = await state.get_data()
        await message.answer(
            "⏳ Введите длительность в днях (например: 30):",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="❌ Отмена", callback_data=f"cat_plans_{data['plan_cat_id']}")]
            ]),
        )

    @dp.message(AdminStates.waiting_plan_duration)
    async def add_plan_duration(message: Message, state: FSMContext):
        if message.from_user.id not in config.ADMIN_IDS:
            return
        try:
            days = int(message.text.strip())
            if days <= 0:
                raise ValueError
        except ValueError:
            await message.answer("❌ Введите положительное целое число (дней):")
            return
        await state.update_data(plan_duration=days)
        await state.set_state(AdminStates.waiting_plan_price)
        data = await state.get_data()
        await message.answer(
            "💰 Введите цену в рублях (например: 299):",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="❌ Отмена", callback_data=f"cat_plans_{data['plan_cat_id']}")]
            ]),
        )

    @dp.message(AdminStates.waiting_plan_price)
    async def add_plan_price(message: Message, state: FSMContext):
        if message.from_user.id not in config.ADMIN_IDS:
            return
        try:
            price = float(message.text.strip().replace(",", "."))
            if price <= 0:
                raise ValueError
        except ValueError:
            await message.answer("❌ Введите корректную цену (например: 299 или 99.90):")
            return

        data = await state.get_data()
        await db.create_plan(data["plan_cat_id"], data["plan_name"], data["plan_duration"], price)
        await state.clear()
        await message.answer(
            f"✅ Тариф <b>{data['plan_name']}</b> создан!\n"
            f"⏳ {data['plan_duration']} дней | 💰 {price} ₽",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="◀️ К тарифам", callback_data=f"cat_plans_{data['plan_cat_id']}")]
            ])
        )

    @dp.callback_query(F.data.startswith("admin_plan_"))
    @admin_only
    async def admin_manage_plan(cb: CallbackQuery):
        plan_id = int(cb.data.split("_")[-1])
        plan = await db.get_plan(plan_id)
        if not plan:
            await cb.answer("Тариф не найден", show_alert=True)
            return
        status = "✅ Активен" if plan["is_active"] else "❌ Отключён"
        text = (
            f"💳 <b>{plan['name']}</b>\n\n"
            f"⏳ Длительность: {plan['duration_days']} дней\n"
            f"💰 Цена: {plan['price']} ₽\n"
            f"Статус: {status}"
        )
        await cb.message.edit_text(
            text,
            reply_markup=plan_manage_kb(plan_id, plan["category_id"], plan["is_active"]),
            parse_mode="HTML",
        )

    @dp.callback_query(F.data.startswith("toggle_plan_"))
    @admin_only
    async def toggle_plan(cb: CallbackQuery):
        plan_id = int(cb.data.split("_")[-1])
        plan = await db.toggle_plan(plan_id)
        await cb.answer(f"{'✅ Включён' if plan['is_active'] else '❌ Отключён'}")
        await admin_manage_plan(cb)

    @dp.callback_query(F.data.startswith("delete_plan_"))
    @admin_only
    async def delete_plan_confirm(cb: CallbackQuery):
        plan_id = int(cb.data.split("_")[-1])
        plan = await db.get_plan(plan_id)
        await cb.message.edit_text(
            f"🗑 Удалить тариф <b>{plan['name']}</b>?",
            reply_markup=confirm_delete_kb("plan", plan_id, f"admin_plan_{plan_id}"),
            parse_mode="HTML",
        )

    @dp.callback_query(F.data.startswith("confirm_delete_plan_"))
    @admin_only
    async def delete_plan_exec(cb: CallbackQuery):
        plan_id = int(cb.data.split("_")[-1])
        plan = await db.get_plan(plan_id)
        cat_id = plan["category_id"]
        await db.delete_plan(plan_id)
        await cb.answer("✅ Тариф удалён")
        plans = await db.get_plans_by_category(cat_id)
        cat = await db.get_category(cat_id)
        await cb.message.edit_text(
            f"💳 <b>Тарифы: {cat['name']}</b>",
            reply_markup=plans_in_category_kb(cat_id, plans),
            parse_mode="HTML",
        )

    # Plan field editing
    @dp.callback_query(F.data.startswith("edit_plan_"))
    @admin_only
    async def edit_plan_field(cb: CallbackQuery, state: FSMContext):
        parts = cb.data.split("_")
        field = parts[2]   # name, dur, price
        plan_id = int(parts[3])
        prompts = {
            "name": "Введите новое название тарифа:",
            "dur": "Введите новую длительность в днях:",
            "price": "Введите новую цену в рублях:",
        }
        await state.set_state(AdminStates.editing_plan_field)
        await state.update_data(edit_field=field, edit_plan_id=plan_id)
        await cb.message.edit_text(
            prompts[field],
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="❌ Отмена", callback_data=f"admin_plan_{plan_id}")]
            ]),
        )

    @dp.message(AdminStates.editing_plan_field)
    async def save_plan_field(message: Message, state: FSMContext):
        if message.from_user.id not in config.ADMIN_IDS:
            return
        data = await state.get_data()
        field = data["edit_field"]
        plan_id = data["edit_plan_id"]

        if field in ("dur", "price"):
            try:
                value = int(message.text.strip()) if field == "dur" else float(message.text.strip().replace(",", "."))
                if value <= 0:
                    raise ValueError
            except ValueError:
                await message.answer("❌ Неверный формат. Введите число:")
                return
        else:
            value = message.text

        await db.update_plan_field(plan_id, field, value)
        await state.clear()
        await message.answer(
            "✅ Изменения сохранены!",
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[
                    [InlineKeyboardButton(
                        text="◀️ К тарифу",
                        callback_data=f"admin_plan_{plan_id}"
                    )]
                ]
            )
        )

    # ── BROADCAST ─────────────────────────────────────────────

    @dp.callback_query(F.data == "admin_broadcast")
    @admin_only
    async def admin_broadcast(cb: CallbackQuery, state: FSMContext):
        await state.set_state(AdminStates.waiting_broadcast_text)

        await cb.message.edit_text(
            "📣 Отправьте сообщение для рассылки всем пользователям",
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[
                    [InlineKeyboardButton(
                        text="❌ Отмена",
                        callback_data="admin_panel"
                    )]
                ]
            )
        )

    @dp.message(AdminStates.waiting_broadcast_text)
    async def send_broadcast(message: Message, state: FSMContext):
        if message.from_user.id not in config.ADMIN_IDS:
            return

        users = await db.get_all_user_ids()
        print("USERS:", users)
        print("COUNT:", len(users))

        await state.clear()

        sent = 0
        failed = 0

        status_msg = await message.answer(
            f"⏳ Начинаю рассылку ({len(users)} пользователей)..."
        )

        for user_id in users:
            try:
                await message.copy_to(user_id)
                sent += 1
                await asyncio.sleep(0.05)

            except Exception as e:
                failed += 1
                print(f"Broadcast error {user_id}: {e}")

        await status_msg.edit_text(
            f"✅ Рассылка завершена\n\n"
            f"📤 Отправлено: {sent}\n"
            f"❌ Ошибок: {failed}",
            reply_markup=back_to_admin_kb()
        )

    # ── Admin /command ─────────────────────────────────────────────────────────

    @dp.message(Command("admin"))
    async def cmd_admin(message: Message, state: FSMContext):
        if message.from_user.id not in config.ADMIN_IDS:
            return
        await state.clear()
        await message.answer("⚙️ <b>Админ панель</b>", reply_markup=admin_panel_kb(), parse_mode="HTML")

    # ── Reply-keyboard router (нижнее меню) ────────────────────────────────────
    # Регистрируется ПОСЛЕДНИМ и только для состояния None, чтобы не перехватывать
    # команды (/start, /admin) и пошаговые сценарии (FSM).

    async def show_catalog_message(message: Message):
        categories = await db.get_active_categories()
        if not categories:
            await message.answer("Каталог пуст. Скоро здесь появятся каналы!")
            return
        await message.answer(await txt("catalog_title"),
                             reply_markup=catalog_kb(categories), parse_mode="HTML")

    async def show_subs_message(message: Message):
        subs = await db.get_user_subscriptions(message.from_user.id)
        products = await db.get_user_product_payments(message.from_user.id)
        if not subs and not products:
            await message.answer(await txt("no_subs"),
                                 reply_markup=InlineKeyboardMarkup(inline_keyboard=[
                                     [InlineKeyboardButton(text="📦 Каталог", callback_data="catalog")],
                                 ]))
            return
        text = await txt("my_subs_title")
        for product in products:
            text += (f"🛍 <b>{product['product_title']}</b>\n"
                     f"   Оплата: {product['amount']} {product['currency']}\n"
                     f"   Дата: {product['created_at']}\n\n")
        for sub in subs:
            status = "✅ Активна" if sub["expires_at"] > datetime.now() else "❌ Истекла"
            text += (f"📌 <b>{sub['category_name']}</b>\n"
                     f"   Тариф: {sub['plan_name']}\n"
                     f"   До: {sub['expires_at'].strftime('%d.%m.%Y')}\n"
                     f"   Статус: {status}\n\n")
        await message.answer(text, parse_mode="HTML")

    @dp.message(StateFilter(None), F.photo | F.document | F.video)
    async def support_attachment_router(message: Message):
        user_name = message.from_user.full_name or message.from_user.username or str(message.from_user.id)
        text = message.caption or "Вложение без текста"
        attachments = []
        if message.photo:
            attachments.append({"type": "photo", "file_id": message.photo[-1].file_id})
        if message.document:
            attachments.append({
                "type": "document",
                "file_id": message.document.file_id,
                "file_name": message.document.file_name,
            })
        if message.video:
            attachments.append({"type": "video", "file_id": message.video.file_id})
        ticket_id = await db.create_support_ticket(message.from_user.id, user_name, text, attachments)
        await message.answer((await txt("support_created")).format(id=ticket_id), parse_mode="HTML")
        user_tag = f"@{message.from_user.username}" if message.from_user.username else user_name
        await notify_admins(
            f"💬 <b>Новая заявка support#{ticket_id}</b>\n\n"
            f"👤 {user_tag} (<code>{message.from_user.id}</code>)\n"
            f"📎 Вложений: {len(attachments)}\n\n"
            f"{text}"
        )

    @dp.message(StateFilter(None), F.text)
    async def reply_keyboard_router(message: Message, state: FSMContext):
        label = (message.text or "").strip()
        labels = {
            "catalog": await txt("btn_catalog"),
            "subs": await txt("btn_my_subs"),
            "help": await txt("btn_help"),
            "admin": await txt("btn_admin"),
        }
        is_admin = message.from_user.id in config.ADMIN_IDS
        if label == labels["catalog"]:
            await show_catalog_message(message)
        elif label == labels["subs"]:
            await show_subs_message(message)
        elif label == labels["help"]:
            help_text = (await txt("help_text")).format(support=config.SUPPORT_USERNAME)
            await message.answer(help_text, parse_mode="HTML")
        elif label == labels["admin"] and is_admin:
            await message.answer("⚙️ <b>Админ панель</b>",
                                 reply_markup=admin_panel_kb(), parse_mode="HTML")
        else:
            user_name = message.from_user.full_name or message.from_user.username or str(message.from_user.id)
            ticket_id = await db.create_support_ticket(message.from_user.id, user_name, message.text)
            await message.answer((await txt("support_created")).format(id=ticket_id), parse_mode="HTML")
            user_tag = f"@{message.from_user.username}" if message.from_user.username else user_name
            await notify_admins(
                f"💬 <b>Новая заявка support#{ticket_id}</b>\n\n"
                f"👤 {user_tag} (<code>{message.from_user.id}</code>)\n\n"
                f"{message.text}"
            )

    return bot, dp
