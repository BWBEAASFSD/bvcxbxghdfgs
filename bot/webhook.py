"""
Необязательный webhook-сервер для CryptoBot (Crypto Pay).

По умолчанию бот использует polling (не требует публичного URL). Если у вас есть
публичный HTTPS-домен, включите USE_CRYPTO_WEBHOOK=true и пропишите URL вида
https://ваш-домен{WEBHOOK_PATH} в настройках приложения @CryptoBot.

Документация payload и пример — см. docs/WEBHOOK.md.
"""
import logging
from typing import Awaitable, Callable

from aiohttp import web

from bot.crypto import CryptoBotClient

logger = logging.getLogger("webhook")

# Колбэк получает распарсенный объект invoice из поля payload вебхука.
DeliverCallback = Callable[[dict], Awaitable[None]]


def build_webhook_app(client: CryptoBotClient, deliver: DeliverCallback,
                      path: str) -> web.Application:
    async def handle(request: web.Request) -> web.Response:
        raw = await request.read()
        signature = request.headers.get("crypto-pay-api-signature", "")
        if not client.check_webhook_signature(raw, signature):
            logger.warning("Webhook: неверная подпись, запрос отклонён")
            return web.Response(status=401, text="invalid signature")

        try:
            data = await request.json()
        except Exception:
            return web.Response(status=400, text="bad json")

        if data.get("update_type") == "invoice_paid":
            invoice = data.get("payload", {})
            try:
                await deliver(invoice)
            except Exception as e:
                logger.exception(f"Webhook delivery error: {e}")
                # 200, чтобы CryptoBot не зацикливал повторы; polling подстрахует.
        return web.Response(text="ok")

    app = web.Application()
    app.router.add_post(path, handle)
    return app


async def start_webhook_server(app: web.Application, host: str, port: int) -> web.AppRunner:
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, host=host, port=port)
    await site.start()
    logger.info(f"CryptoBot webhook server started on {host}:{port}")
    return runner
