# CryptoBot — webhook и проверка оплаты

Бот подтверждает криптоплатежи **двумя независимыми способами**. Оба ведут к одной
и той же выдаче доступа (`deliver_subscription`), а повторная выдача защищена
статусом в БД (идемпотентность).

| Способ | Когда использовать | Требует публичный URL |
|--------|--------------------|------------------------|
| **Polling** (по умолчанию) | Всегда работает «из коробки» | Нет |
| **Webhook** (опционально) | Если есть публичный HTTPS-домен | Да |

---

## 1. Polling (по умолчанию)

Фоновая задача каждые `CRYPTO_POLL_INTERVAL` секунд (по умолчанию 15) опрашивает
`getInvoices` по активным инвойсам из таблицы `crypto_invoices`. Как только статус
инвойса становится `paid` — пользователю создаётся подписка и одноразовая
ссылка-приглашение. Ничего настраивать не нужно: достаточно задать
`CRYPTO_BOT_TOKEN` в `.env`.

---

## 2. Webhook (для продакшена с доменом)

### Включение

В `.env`:

```env
USE_CRYPTO_WEBHOOK=true
WEBHOOK_HOST=0.0.0.0
WEBHOOK_PORT=8080
WEBHOOK_PATH=/cryptobot/webhook
```

В настройках приложения в **@CryptoBot → Crypto Pay → My Apps → Webhooks**
укажите URL:

```
https://ВАШ_ДОМЕН/cryptobot/webhook
```

> CryptoBot требует HTTPS. Если бот слушает HTTP-порт, поставьте перед ним
> reverse-proxy (nginx/Caddy) с TLS-сертификатом.

### Endpoint

```
POST {WEBHOOK_PATH}
Content-Type: application/json
crypto-pay-api-signature: <hex HMAC-SHA256>
```

### Проверка подписи

Подпись считается так:

```
secret    = SHA256(CRYPTO_BOT_TOKEN)            # бинарный дайджест
signature = HMAC_SHA256(secret, RAW_BODY)       # hex
```

Сервер сравнивает её с заголовком `crypto-pay-api-signature`. При несовпадении —
ответ `401`, запрос игнорируется. Реализация: `CryptoBotClient.check_webhook_signature`.

### Пример payload (`invoice_paid`)

```json
{
  "update_id": 12345,
  "update_type": "invoice_paid",
  "request_date": "2026-06-15T10:20:30.000Z",
  "payload": {
    "invoice_id": 528890,
    "status": "paid",
    "hash": "IVDoTcNBYEfk",
    "asset": "USDT",
    "amount": "3.32",
    "fiat": "RUB",
    "description": "Месяц (order a1b2c3d4e5f6a7b8)",
    "payload": "a1b2c3d4e5f6a7b8",
    "paid_at": "2026-06-15T10:20:29.000Z",
    "paid_anonymously": false
  }
}
```

Ключевое поле — **`payload.payload`**: это наш внутренний `order_id`, по которому
бот находит заказ в таблице `crypto_invoices` и выдаёт доступ.

### Ответы сервера

| Код | Значение |
|-----|----------|
| `200 ok` | Принято (в т.ч. если доставка упала — polling подстрахует) |
| `400 bad json` | Тело не распарсилось |
| `401 invalid signature` | Подпись не прошла проверку |

---

## Логирование транзакций

Каждый инвойс пишется в таблицу `crypto_invoices`:

| Поле | Описание |
|------|----------|
| `order_id` | внутренний ID заказа (наш payload) |
| `invoice_id` | ID инвойса в CryptoBot |
| `amount` / `currency` | сумма и актив (например `3.32` / `USDT`) |
| `fiat_amount` | исходная сумма в ₽ (для отчётности) |
| `status` | `active` → `paid` → `delivered` (или `expired`) |
| `created_at` / `paid_at` | временные метки |

Приватные ключи и секреты **не сохраняются** — токен берётся только из окружения.
