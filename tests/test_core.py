"""Тесты без сети и без Telegram: логика, база, тексты, очередь."""

import os
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.context import Ctx
from core.limits import effective_cap
from core.queue import SenderLoop
from db import DB
from intent import classify
from util import in_work_hours, parse_hours, render, spintax, split_variants


class ReadyPool:
    def ready(self, slot: int) -> bool:
        return True

    def session_exists(self, slot: int) -> bool:
        return False


class SessionPool(ReadyPool):
    def session_exists(self, slot: int) -> bool:
        return True


class Base(unittest.TestCase):
    def setUp(self):
        fd, self.path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self.db = DB(self.path)
        self.db.init()
        self.ctx = Ctx(cfg={}, db=self.db)
        self.ctx.pool = ReadyPool()

    def tearDown(self):
        self.db.close()
        try:
            os.unlink(self.path)
        except OSError:
            pass


class SeedTests(Base):
    def test_accounts_and_teams(self):
        accounts = self.db.accounts()
        self.assertEqual(len(accounts), 4)
        self.assertEqual([a["team"] for a in accounts], ["tiksaves", "tiksaves", "reviews", "reviews"])

    def test_campaigns_seeded(self):
        slugs = sorted(c["slug"] for c in self.db.campaigns())
        self.assertEqual(slugs, ["reviews", "tiksaves"])
        self.assertEqual(self.db.campaign("tiksaves")["link"], "https://t.me/tiksavesbot")

    def test_defaults_settings(self):
        self.assertEqual(self.db.get_setting("dedupe_days"), 30)
        self.assertEqual(self.db.get_setting("invite_ttl_days"), 3)

    def test_texts_seeded(self):
        variants = self.db.text_variants("reviews", "opener")
        self.assertGreaterEqual(len(variants), 2)
        self.assertTrue(self.db.text_variants("tiksaves", "agree"))

    def test_idempotent_init(self):
        self.db.init()
        self.assertEqual(len(self.db.accounts()), 4)
        self.assertEqual(len(self.db.campaigns()), 2)


class IntentTests(unittest.TestCase):
    def test_agree(self):
        for text in ("да", "давай ссылку", "ок, кидай", "интересно", "скинь"):
            self.assertEqual(classify(text), "agree", text)

    def test_stop(self):
        for text in ("не пиши больше", "стоп", "отстань", "это спам"):
            self.assertEqual(classify(text), "stop", text)

    def test_refusal(self):
        for text in ("нет спасибо", "не интересно", "не актуально"):
            self.assertEqual(classify(text), "refusal", text)

    def test_question(self):
        for text in ("сколько платят?", "как это работает", "что нужно делать"):
            self.assertEqual(classify(text), "question", text)

    def test_source(self):
        self.assertEqual(classify("откуда у тебя мой номер"), "source")

    def test_greeting(self):
        self.assertEqual(classify("привет"), "greeting")

    def test_later(self):
        self.assertEqual(classify("давай позже"), "later")

    def test_empty(self):
        self.assertEqual(classify(""), "unclear")


class TextTests(unittest.TestCase):
    def test_spintax(self):
        for _ in range(20):
            value = spintax("{привет|здравствуй|добрый день}")
            self.assertIn(value, {"привет", "здравствуй", "добрый день"})

    def test_render(self):
        text = render("{привет|привет} {name}, вот {link}", name="Аня", link="https://t.me/x")
        self.assertEqual(text, "привет Аня, вот https://t.me/x")

    def test_split_variants(self):
        parts = split_variants("первый\n---\nвторой\n\n---\nтретий")
        self.assertEqual(parts, ["первый", "второй", "третий"])

    def test_parse_hours(self):
        self.assertEqual(parse_hours("10-21"), (10, 21))
        self.assertEqual(parse_hours("22 - 6"), (22, 6))
        self.assertIsNone(parse_hours("abc"))

    def test_work_hours(self):
        ts = datetime(2026, 1, 1, 12, 0, tzinfo=timezone(timedelta(hours=3))).timestamp()
        self.assertTrue(in_work_hours(10, 21, 3, ts))
        late = datetime(2026, 1, 1, 23, 0, tzinfo=timezone(timedelta(hours=3))).timestamp()
        self.assertFalse(in_work_hours(10, 21, 3, late))
        night = datetime(2026, 1, 1, 2, 0, tzinfo=timezone(timedelta(hours=3))).timestamp()
        self.assertTrue(in_work_hours(22, 6, 3, night))

    def test_effective_cap_warmup(self):
        acc = {"daily_cap": 20, "first_sent_at": 0}
        self.assertEqual(effective_cap(acc, True, time.time()), 3)
        acc["first_sent_at"] = time.time() - 5.5 * 86400
        self.assertEqual(effective_cap(acc, True, time.time()), 15)
        acc["first_sent_at"] = time.time() - 20 * 86400
        self.assertEqual(effective_cap(acc, True, time.time()), 20)
        self.assertEqual(effective_cap(acc, False, time.time()), 20)


class DbFlowTests(Base):
    def _contact(self, tg_id=1001, found_by=1):
        contact_id, created = self.db.upsert_contact(
            tg_id=tg_id, username="test", first_name="Тест",
            source_chat="TikTok чат", found_by=found_by, seen="2026-01-01",
        )
        self.assertTrue(created)
        return contact_id

    def test_contact_unique(self):
        cid = self._contact()
        again, created = self.db.upsert_contact(tg_id=1001, first_name="Новое")
        self.assertEqual(cid, again)
        self.assertFalse(created)
        self.assertEqual(self.db.contact(cid)["first_name"], "Новое")

    def test_lead_unique_and_dedupe(self):
        cid = self._contact()
        lead_id, created = self.db.create_lead(cid, "reviews")
        self.assertTrue(created)
        again, created2 = self.db.create_lead(cid, "reviews")
        self.assertEqual(lead_id, again)
        self.assertFalse(created2)

        self.assertFalse(self.db.contact_messaged_since(cid, time.time() - 86400, lead_id))
        self.db.update_lead(lead_id, last_msg_at=time.time())
        self.assertFalse(self.db.contact_messaged_since(cid, time.time() - 86400, lead_id))

        other_id, _ = self.db.create_lead(cid, "tiksaves")
        self.assertTrue(self.db.contact_messaged_since(cid, time.time() - 86400, other_id))

    def test_blacklist_removes_from_queue(self):
        cid = self._contact()
        lead_id, _ = self.db.create_lead(cid, "reviews", next_at=0)
        self.assertEqual(len(self.db.leads_due("reviews", time.time() + 1)), 1)
        self.db.blacklist_contact(cid, "стоп")
        self.assertEqual(len(self.db.leads_due("reviews", time.time() + 1)), 0)
        self.assertEqual(self.db.lead(lead_id)["state"], "stopped")

    def test_state_counts_and_queue(self):
        cid = self._contact()
        self.db.create_lead(cid, "reviews", next_at=0)
        counts = self.db.state_counts()
        self.assertEqual(counts["reviews"]["new"], 1)
        self.assertEqual(self.db.queue_len(), 1)

    def test_texts_update(self):
        self.db.set_texts("tiksaves", "opener", ["А", "Б"])
        self.assertEqual(self.db.text_variants("tiksaves", "opener"), ["А", "Б"])

    def test_invite_lookup(self):
        cid = self._contact()
        lead_id, _ = self.db.create_lead(cid, "reviews")
        inv_id = self.db.add_invite(lead_id, "reviews", "https://t.me/+abc", "lead1-ab", time.time() + 100)
        found = self.db.invite_by_name("lead1-ab")
        self.assertIsNotNone(found)
        self.assertEqual(found["id"], inv_id)
        self.assertEqual(self.db.unused_invite(lead_id)["id"], inv_id)
        self.db.mark_invite_used(inv_id, time.time())
        self.assertIsNone(self.db.unused_invite(lead_id))


class SenderTests(Base):
    def test_cross_account_rule(self):
        cid, _ = self.db.upsert_contact(tg_id=2002, first_name="Кто")
        lead_id, _ = self.db.create_lead(cid, "reviews", next_at=0)
        self.db.update_lead(lead_id, found_by=1)
        lead = self.db.lead(lead_id)

        # Ставим всем аккаунтам ok, чтобы единственным фильтром было правило команд.
        for slot in (1, 2, 3, 4):
            self.db.update_account(slot, status="ok")

        sender = SenderLoop(self.ctx)
        campaign = self.db.campaign("reviews")
        acc = sender.pick_account(campaign, lead, "opener")
        self.assertIsNotNone(acc)
        self.assertIn(acc["id"], (3, 4))

    def test_sender_skips_collector_account(self):
        cid, _ = self.db.upsert_contact(tg_id=2003, first_name="Кто")
        lead_id, _ = self.db.create_lead(cid, "tiksaves", next_at=0)
        for slot in (1, 2, 3, 4):
            self.db.update_account(slot, status="ok")
        campaign = self.db.campaign("tiksaves")
        lead = self.db.lead(lead_id)
        lead["found_by"] = 2
        sender = SenderLoop(self.ctx)
        acc = sender.pick_account(campaign, lead, "opener")
        self.assertIsNotNone(acc)
        self.assertEqual(acc["id"], 1)

    def test_followup_waits_for_same_account(self):
        cid, _ = self.db.upsert_contact(tg_id=2005, first_name="Кто")
        lead_id, _ = self.db.create_lead(cid, "reviews", next_at=0)
        self.db.update_lead(
            lead_id, state="sent", account_id=3, step=1, followups=0,
            last_msg_at=time.time(),
        )
        for slot in (1, 2, 3, 4):
            self.db.update_account(slot, status="ok")
        self.ctx.pool = SessionPool()
        sender = SenderLoop(self.ctx)
        lead = self.db.lead(lead_id)
        campaign = self.db.campaign("reviews")

        # Свой аккаунт свободен — продолжаем с него.
        acc = sender.pick_account(campaign, lead, "followup")
        self.assertIsNotNone(acc)
        self.assertEqual(acc["id"], 3)

        # Аккаунт в паузе — не перескакиваем на другой, а ждём.
        self.db.update_account(3, last_used=time.time())
        self.assertIsNone(sender.pick_account(campaign, lead, "followup"))

    def test_global_dedupe_closes_second_lead(self):
        cid, _ = self.db.upsert_contact(tg_id=2004, first_name="Кто")
        first, _ = self.db.create_lead(cid, "reviews", next_at=0)
        self.db.update_lead(first, last_msg_at=time.time())
        second, _ = self.db.create_lead(cid, "tiksaves", next_at=0)

        sender = SenderLoop(self.ctx)
        picked = sender.pick_lead(self.db.campaign("tiksaves"))
        self.assertIsNone(picked)
        self.assertEqual(self.db.lead(second)["state"], "dead")


class ScenarioTests(Base):
    def test_redeliver_reuses_live_invite(self):
        import asyncio
        from core.scenarios import Scenarios

        cid, _ = self.db.upsert_contact(tg_id=3001, first_name="Аня")
        lead_id, _ = self.db.create_lead(cid, "reviews", next_at=0)
        self.db.update_lead(lead_id, state="link", account_id=3, step=2)
        self.db.add_invite(
            lead_id, "reviews", "https://t.me/+live", "lead3001-a", time.time() + 3600
        )

        async def fake_notify(text, kb=None):
            return None

        self.ctx.notify = fake_notify
        scenarios = Scenarios(self.ctx)
        sent = []

        async def fake_send(lead, text):
            sent.append(text)

        scenarios._send = fake_send

        asyncio.run(scenarios.redeliver(self.db.lead(lead_id)))
        self.assertEqual(len(sent), 1)
        self.assertIn("https://t.me/+live", sent[0])
        self.assertEqual(self.db.lead(lead_id)["state"], "link")


class InviteJoinTests(Base):
    def test_join_wrong_user_is_not_counted(self):
        import asyncio
        from types import SimpleNamespace as NS

        from core.invites import InviteManager

        cid, _ = self.db.upsert_contact(tg_id=555, first_name="Аня")
        lead_id, _ = self.db.create_lead(cid, "reviews", next_at=0)
        self.db.update_lead(lead_id, state="link", account_id=3, step=2)
        self.db.add_invite(
            lead_id, "reviews", "https://t.me/+x", "lead555-aa", time.time() + 3600
        )

        notes = []

        async def notify(text, kb=None):
            notes.append(text)

        self.ctx.notify = notify
        manager = InviteManager(self.ctx)
        update = NS(
            invite_link=NS(name="lead555-aa"),
            new_chat_member=NS(status="member", user=NS(id=999)),
            old_chat_member=NS(status="left"),
            chat=NS(id=-100),
        )
        asyncio.run(manager.handle_member(update))

        self.assertEqual(self.db.lead(lead_id)["state"], "link")
        self.assertIsNone(self.db.unused_invite(lead_id))
        self.assertTrue(notes)

    def test_join_right_user_marks_joined(self):
        import asyncio
        from types import SimpleNamespace as NS
        from unittest.mock import patch

        from core.invites import InviteManager

        class Bot:
            def __init__(self):
                self.group = []

            async def send_message(self, chat_id, text, parse_mode=None):
                self.group.append((chat_id, text))

        cid, _ = self.db.upsert_contact(tg_id=556, first_name="Боря")
        lead_id, _ = self.db.create_lead(cid, "reviews", next_at=0)
        self.db.update_lead(lead_id, state="link", account_id=3, step=2)
        self.db.add_invite(
            lead_id, "reviews", "https://t.me/+y", "lead556-bb", time.time() + 3600
        )

        sent = []

        async def fake_send_dm(ctx, slot, user_id, text, lead_id=0, pause=True):
            sent.append((slot, user_id))
            return NS(id=1)

        async def notify(text, kb=None):
            return None

        self.ctx.notify = notify
        self.ctx.bot = Bot()
        manager = InviteManager(self.ctx)
        update = NS(
            invite_link=NS(name="lead556-bb"),
            new_chat_member=NS(status="member", user=NS(id=556)),
            old_chat_member=NS(status="left"),
            chat=NS(id=-100),
        )
        with patch("core.invites.send_dm", fake_send_dm):
            asyncio.run(manager.handle_member(update))

        self.assertEqual(self.db.lead(lead_id)["state"], "joined")
        self.assertEqual(len(self.ctx.bot.group), 1)
        self.assertEqual(sent, [(3, 556)])


class ResolveUserTests(unittest.TestCase):
    def test_username_is_tried_first(self):
        import asyncio

        from core.messaging import resolve_user

        class Clip:
            async def get_input_entity(self, key):
                return ("username", key)

        got = asyncio.run(resolve_user(Clip(), 5, username="vasya"))
        self.assertEqual(got, ("username", "@vasya"))

    def test_falls_back_to_source_chat(self):
        import asyncio
        from types import SimpleNamespace as NS

        from core.messaging import resolve_user

        class Clip:
            async def get_input_entity(self, key):
                raise ValueError("нет доступа")

            async def get_entity(self, ref):
                return NS(id=1)

            async def get_participants(self, chat, limit=2000):
                return [NS(id=4), NS(id=5)]

        got = asyncio.run(resolve_user(Clip(), 5, username="vasya", source_ref="@chat"))
        self.assertEqual(got.id, 5)

    def test_raises_when_nothing_found(self):
        import asyncio

        from core.messaging import resolve_user

        class Clip:
            async def get_input_entity(self, key):
                raise ValueError("нет")

            async def get_entity(self, ref):
                raise ValueError("нет")

        with self.assertRaises(ValueError):
            asyncio.run(resolve_user(Clip(), 5, username="vasya", source_ref="@chat"))


class SpamBotTests(unittest.TestCase):
    def test_free_russian(self):
        from core.spambot import parse_reply

        self.assertEqual(
            parse_reply("Хорошие новости, ваш аккаунт не ограничен."), "free"
        )
        self.assertEqual(parse_reply("No limits are currently applied."), "free")

    def test_limited(self):
        from core.spambot import parse_reply

        self.assertEqual(parse_reply("Ваш аккаунт ограничен до 15.01."), "limited")
        self.assertEqual(parse_reply("Your account is limited."), "limited")

    def test_unknown(self):
        from core.spambot import parse_reply

        self.assertEqual(parse_reply("что-то непонятное"), "unknown")


if __name__ == "__main__":
    unittest.main(verbosity=2)
