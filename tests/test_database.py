import os
import tempfile

import pytest

from database.db import Database


@pytest.mark.asyncio
async def test_product_and_support_storage():
    path = tempfile.mktemp(suffix='.db')
    try:
        db = Database(path)
        await db.init()
        product_id = await db.create_product(
            'Тест ссылка', 'link-1', 199, 'RUB', '<b>Материал</b>', '🔗', 'link'
        )
        products = await db.get_catalog_products(limit=6)
        assert products[0]['id'] == product_id
        assert products[0]['type'] == 'link'
        assert products[0]['visible_in_catalog'] == 1

        await db.upsert_user(123, 'user', 'User Name')
        ticket_id = await db.create_support_ticket(
            123, 'User Name', 'Вопрос', [{'type': 'photo', 'file_id': 'abc'}]
        )
        await db.add_support_response(ticket_id, 999, 'Ответ')
        ticket = await db.get_support_ticket(ticket_id)
        assert ticket['attachments'][0]['file_id'] == 'abc'
        assert ticket['admin_responses'][0]['message'] == 'Ответ'

        await db.create_product_payment(123, product_id, 199, 'RUB', 'card')
        payments = await db.get_user_product_payments(123)
        assert payments[0]['product_title'] == 'Тест ссылка'
    finally:
        if os.path.exists(path):
            os.remove(path)
