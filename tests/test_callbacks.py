"""Проверка callback-кнопок через настоящий диспетчер, без сети.

Ловит класс ошибок, когда кнопка шлёт «короткий» callback (camp:tiksaves,
chat:1), а обработчик ждёт «длинный» (camp:toggle:tiksaves) и отвечает
«не найдено».
"""

import asyncio
import os
import sys
import tempfile
import unittest
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from aiogram import Bot
from aiogram.client.session.base import BaseSession
from aiogram.types import CallbackQuery, Chat, Message, Update, User

from app import build
from db import DB

ADMIN_ID = 1


class FakeSession(BaseSession):
    """Вместо Telegram запоминает вызванные методы."""

    def __init__(self):
        super().__init__()
        self.sent = []

    async def close(self):
        return None

    async def stream_content(self, *args, **kwargs):
        return None

    async def make_request(self, bot, method, timeout=None):
        self.sent.append(method)
        return True

    def texts(self) -> list[str]:
        out = []
        for method in self.sent:
            name = type(method).__name__
            if name in ("EditMessageText", "SendMessage"):
                out.append(method.text or "")
        return out

    def answers(self) -> list[str]:
        return [
            method.text
            for method in self.sent
            if type(method).__name__ == "AnswerCallbackQuery" and method.text
        ]


class CallbackTests(unittest.TestCase):
    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self.db = DB(self.path)
        self.db.init()
        self.db.add_chat("@test_chat", "Тестовый чат")

        self.session = FakeSession()
        self.bot = Bot(token="1:abc", session=self.session)
        self.cfg = {"bot_token": "1:abc", "admin_ids": [ADMIN_ID], "db_path": self.path}
        _, self.dp, self.ctx = build(self.cfg, self.db, "1:abc")
        self.ctx.bot = self.bot

    def tearDown(self):
        self.db.close()
        try:
            os.unlink(self.path)
        except OSError:
            pass

    def click(self, data: str) -> None:
        self.session.sent.clear()
        update = Update(
            update_id=1,
            callback_query=CallbackQuery(
                id="1",
                from_user=User(id=ADMIN_ID, is_bot=False, first_name="T"),
                chat_instance="ci",
                data=data,
                message=Message(
                    message_id=10,
                    date=datetime.now(timezone.utc),
                    chat=Chat(id=ADMIN_ID, type="private"),
                    text="старое сообщение",
                ),
            ),
        )
        asyncio.run(self.dp.feed_update(self.bot, update))

    def test_campaign_button_opens_campaign(self):
        self.click("camp:tiksaves")
        self.assertEqual(self.session.answers(), [])
        self.assertTrue(any("TikSaves" in text for text in self.session.texts()))

    def test_back_from_texts_opens_campaign(self):
        self.click("texts:reviews")
        self.assertTrue(any("Тексты" in text for text in self.session.texts()))
        self.click("camp:reviews")
        self.assertEqual(self.session.answers(), [])
        page = self.session.texts()[-1]
        self.assertIn("Отзывы", page)
        self.assertIn("Статус", page)

    def test_chat_button_opens_chat(self):
        chat_id = self.db.chats()[0]["id"]
        self.click(f"chat:{chat_id}")
        self.assertEqual(self.session.answers(), [])
        self.assertTrue(any("Тестовый чат" in text for text in self.session.texts()))

    def test_unknown_campaign_reports_alert(self):
        self.click("camp:unknown")
        self.assertEqual(self.session.answers(), ["Кампания не найдена"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
