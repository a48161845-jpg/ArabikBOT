"""Проверка экранов панели без Telegram: тексты и размеры callback-данных."""

import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.context import Ctx
from db import DB
from panel import accounts as panel_accounts
from panel import campaigns as panel_campaigns
from panel import chats as panel_chats
from panel import leads as panel_leads
from panel import settings as panel_settings
from panel import start as panel_start
from panel import stats as panel_stats
from panel import texts as panel_texts


class StubPool:
    def ready(self, slot: int) -> bool:
        return slot in (1, 3)

    def session_exists(self, slot: int) -> bool:
        return slot in (1, 3)

    def has_credentials(self) -> bool:
        return True


def callback_datas(markup) -> list[str]:
    if markup is None:
        return []
    out = []
    for row in markup.inline_keyboard:
        for button in row:
            data = getattr(button, "callback_data", None)
            if data:
                out.append(data)
    return out


class ViewTests(unittest.TestCase):
    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self.db = DB(self.path)
        self.db.init()
        self.ctx = Ctx(cfg={"bot_token": "123:abc", "admin_ids": [1]}, db=self.db)
        self.ctx.pool = StubPool()
        self.ctx.admin_ids = [1]

        contact_id, _ = self.db.upsert_contact(
            tg_id=777, username="durov", first_name="Павел",
            source_chat="TikTok чат", source_ref="@tiktok_chat",
            found_by=1, seen="2026-01-01 10:00",
        )
        self.lead_id, _ = self.db.create_lead(contact_id, "reviews", next_at=0)
        self.db.update_lead(self.lead_id, state="link", account_id=3, step=2)
        self.db.add_message(self.lead_id, "out", "Привет!")
        self.db.add_message(self.lead_id, "in", "Давай ссылку")
        self.db.add_invite(self.lead_id, "reviews", "https://t.me/+abc", "lead1-x", time.time() + 3600)
        self.db.add_chat("@tiktok_chat", "TikTok чат")
        self.db.update_campaign("reviews", group_id=-1001234567890, group_title="Отзывы")
        self.db.update_campaign("reviews", project_link="https://example.com/ref")

    def tearDown(self):
        self.db.close()
        try:
            os.unlink(self.path)
        except OSError:
            pass

    def assert_ok(self, text, markup=None):
        self.assertIsInstance(text, str)
        self.assertTrue(text.strip())
        self.assertLessEqual(len(text), 4096)
        for data in callback_datas(markup):
            self.assertLessEqual(
                len(data.encode("utf-8")), 64,
                f"callback_data слишком длинный: {data}",
            )
        return text

    def test_home_help(self):
        self.assert_ok(panel_start.home_text(self.ctx))
        self.assert_ok(panel_start.help_text(self.ctx))

    def test_accounts(self):
        self.assert_ok(panel_accounts.accounts_text(self.ctx), panel_accounts.accounts_kb(self.ctx))
        for slot in (1, 2, 3, 4):
            text, markup = panel_accounts.account_view(self.ctx, slot)
            self.assert_ok(text, markup)

    def test_campaigns(self):
        self.assert_ok(panel_campaigns.campaigns_text(self.ctx), panel_campaigns.campaigns_kb(self.ctx))
        for slug in ("tiksaves", "reviews"):
            text, markup = panel_campaigns.campaign_view(self.ctx, slug)
            self.assert_ok(text, markup)

    def test_texts(self):
        for slug in ("tiksaves", "reviews"):
            text, markup = panel_texts.texts_view(self.ctx, slug)
            self.assert_ok(text, markup)
            for key in self.db.texts(slug):
                text, markup = panel_texts.key_view(self.ctx, slug, key)
                self.assert_ok(text, markup)

    def test_chats(self):
        self.assert_ok(panel_chats.chats_text(self.ctx), panel_chats.chats_kb(self.ctx))
        chat = self.db.chats()[0]
        text, markup = panel_chats.chat_view(self.ctx, chat["id"])
        self.assert_ok(text, markup)

    def test_leads(self):
        for flt in ("live", "new", "sent", "link", "joined", "review", "dead", "all"):
            self.assert_ok(panel_leads.leads_text(self.ctx, flt, 0), panel_leads.leads_kb(self.ctx, flt, 0))
        text, markup = panel_leads.lead_view(self.ctx, self.lead_id, "all", 0)
        text = self.assert_ok(text, markup)
        self.assertIn("durov", text)
        self.assertIn("lead1-x", text)
        self.assert_ok(*panel_leads.blacklist_view(self.ctx))

    def test_settings(self):
        self.assert_ok(panel_settings.settings_text(self.ctx), panel_settings.settings_kb(self.ctx))

    def test_stats(self):
        text, markup = panel_stats.stats_text(self.ctx), None
        self.assert_ok(text, markup)

    def test_settings_toggles(self):
        for key in panel_settings.TOGGLES:
            self.assertIn(key, self.db.all_settings())

    def test_health_finds_missing(self):
        class NoCreds(StubPool):
            def has_credentials(self) -> bool:
                return False

        self.ctx.pool = NoCreds()
        problems = panel_stats.health_problems(self.ctx)
        self.assertTrue(any("API" in p for p in problems))
        self.assertFalse(any("группа" in p for p in problems))


if __name__ == "__main__":
    unittest.main(verbosity=2)
