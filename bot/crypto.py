"""
Клиент Crypto Pay API (@CryptoBot) + помощники для QR и проверки webhook-подписи.

Документация Crypto Pay: https://help.crypt.bot/crypto-pay-api
Безопасность: храним только invoice_id / order_id / статус. Приватные ключи и
секреты НИКОГДА не сохраняются в БД — токен берётся из окружения.
"""
import hashlib
import hmac
import io
import json
import logging
from typing import Any, Dict, List, Optional

import aiohttp

logger = logging.getLogger("crypto")


class CryptoBotError(Exception):
    """Ошибка обращения к Crypto Pay API."""


class CryptoBotClient:
    def __init__(self, token: str, api_base: str = "https://pay.crypt.bot/api"):
        self.token = token
        self.api_base = api_base.rstrip("/")

    @property
    def enabled(self) -> bool:
        return bool(self.token)

    async def _request(self, method: str, payload: Optional[Dict[str, Any]] = None) -> Dict:
        url = f"{self.api_base}/{method}"
        headers = {"Crypto-Pay-API-Token": self.token}
        async with aiohttp.ClientSession() as session:
            async with session.post(url, headers=headers, json=payload or {}) as resp:
                data = await resp.json()
        if not data.get("ok"):
            raise CryptoBotError(f"{method}: {data.get('error')}")
        return data["result"]

    async def create_invoice(
        self, *, asset: str, amount: str, description: str, payload: str,
        paid_btn_url: Optional[str] = None, expires_in: Optional[int] = None,
    ) -> Dict:
        """Создаёт инвойс. Возвращает result (invoice_id, status, pay_url, ...)."""
        body: Dict[str, Any] = {
            "asset": asset,
            "amount": amount,
            "description": description[:1024],
            "payload": payload,
            "allow_comments": False,
            "allow_anonymous": False,
        }
        if paid_btn_url:
            body["paid_btn_name"] = "openBot"
            body["paid_btn_url"] = paid_btn_url
        if expires_in:
            body["expires_in"] = expires_in
        return await self._request("createInvoice", body)

    async def get_invoices(self, invoice_ids: List[int]) -> List[Dict]:
        """Возвращает список инвойсов по их ID (для polling-проверки статуса)."""
        if not invoice_ids:
            return []
        result = await self._request(
            "getInvoices",
            {"invoice_ids": ",".join(str(i) for i in invoice_ids)},
        )
        # API может вернуть {"items": [...]} либо сразу список
        if isinstance(result, dict):
            return result.get("items", [])
        return result

    def check_webhook_signature(self, body_bytes: bytes, signature: str) -> bool:
        """
        Проверка подписи webhook от CryptoBot.
        secret = SHA256(token); HMAC-SHA256(secret, raw_body) == signature (hex).
        """
        if not signature:
            return False
        secret = hashlib.sha256(self.token.encode()).digest()
        expected = hmac.new(secret, body_bytes, hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, signature)


def make_qr_png(data: str) -> Optional[bytes]:
    """Генерирует PNG-QR для ссылки на оплату. Возвращает bytes или None."""
    try:
        import qrcode
        img = qrcode.make(data)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()
    except Exception as e:  # qrcode не установлен или ошибка отрисовки
        logger.warning(f"QR generation skipped: {e}")
        return None
