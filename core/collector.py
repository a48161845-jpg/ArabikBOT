"""Сбор контактов из тематических чатов."""

import asyncio
import logging
import random
import time

from telethon.tl.types import User

log = logging.getLogger("outreach.collector")


class CollectorLoop:
    def __init__(self, ctx):
        self.ctx = ctx
        self._stop = asyncio.Event()
        self._turn = 0

    def stop(self) -> None:
        self._stop.set()

    async def run(self) -> None:
        while not self._stop.is_set():
            try:
                chat = await self._next_chat()
                if not chat:
                    await asyncio.sleep(30)
                    continue
                added, error = await self.scan_chat(chat)
                if error:
                    log.warning("чат %s: %s", chat["ref"], error)
                elif added:
                    log.info("чат %s: +%s контактов", chat["ref"], added)
                await asyncio.sleep(random.uniform(10, 30))
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("сборщик упал, продолжаю")
                await asyncio.sleep(30)

    async def _next_chat(self) -> dict | None:
        interval = float(self.ctx.setting("scan_interval_min", 30) or 30) * 60
        return self.ctx.db.next_chat_due(time.time() - interval)

    def _ready_slots(self) -> list[int]:
        """Подключённые аккаунты в порядке ротации."""
        ready = [int(a["id"]) for a in self.ctx.db.accounts() if self.ctx.pool.ready(a["id"])]
        if not ready:
            return []
        self._turn = (self._turn + 1) % len(ready)
        return ready[self._turn:] + ready[:self._turn]

    async def scan_now(self, chat_id: int) -> tuple[int, str | None]:
        chat = next((c for c in self.ctx.db.chats() if c["id"] == int(chat_id)), None)
        if not chat:
            return 0, "чат не найден"
        return await self.scan_chat(chat)

    async def scan_chat(self, chat: dict, slot: int = 0) -> tuple[int, str | None]:
        """Прочитать чат. Пробуем аккаунты, пока один не сможет открыть его."""
        candidates = []
        if slot:
            candidates.append(int(slot))
        elif int(chat.get("last_slot") or 0):
            candidates.append(int(chat["last_slot"]))
        for s in self._ready_slots():
            if s not in candidates:
                candidates.append(s)
        if not candidates:
            return 0, "нет подключённых аккаунтов"

        limit = int(self.ctx.setting("scan_limit", 200) or 200)
        days = float(self.ctx.setting("scan_days", 7) or 7)
        last_error = "аккаунт не подключён"

        for s in candidates:
            try:
                client = await self.ctx.pool.get(s)
            except Exception as exc:
                last_error = f"аккаунт {s}: {type(exc).__name__}: {exc}"
                continue
            if client is None:
                last_error = f"аккаунт {s} не подключён"
                continue
            try:
                entity = await client.get_entity(chat["ref"])
                messages = await client.get_messages(entity, limit=limit)
            except Exception as exc:
                last_error = f"аккаунт {s}: {type(exc).__name__}: {exc}"
                continue

            self.ctx.db.update_chat(chat["id"], last_slot=s)
            return await self._store(chat, s, client, messages, days)

        self.ctx.db.update_chat(
            chat["id"], last_scan=time.time(), last_error=last_error[:200]
        )
        return 0, last_error

    async def _store(self, chat: dict, slot: int, client, messages, days: float) -> tuple[int, str | None]:
        me = await client.get_me()
        cutoff = time.time() - days * 86400
        title = chat.get("title") or chat["ref"]
        added = 0

        for message in reversed(messages):
            when = getattr(message, "date", None)
            if when is None or when.timestamp() < cutoff:
                continue
            try:
                sender = await message.get_sender()
            except Exception:
                continue
            if not isinstance(sender, User):
                continue
            if getattr(sender, "bot", False) or getattr(sender, "deleted", False):
                continue
            if sender.id == me.id:
                continue

            contact_id, created = self.ctx.db.upsert_contact(
                tg_id=sender.id,
                username=getattr(sender, "username", "") or "",
                first_name=getattr(sender, "first_name", "") or "",
                source_chat=title,
                source_ref=chat["ref"],
                found_by=slot,
                seen=when.strftime("%Y-%m-%d %H:%M"),
            )
            if not created:
                continue

            contact = self.ctx.db.contact(contact_id)
            if contact and contact["blacklisted"]:
                continue

            account = self.ctx.db.account(slot) or {}
            team = account.get("team") or "tiksaves"
            campaign = "reviews" if team == "tiksaves" else "tiksaves"
            if not self.ctx.db.campaign(campaign):
                continue
            self.ctx.db.create_lead(
                contact_id, campaign, next_at=time.time() + random.randint(120, 3600)
            )
            added += 1

        self.ctx.db.update_chat(chat["id"], last_scan=time.time(), last_error="")
        return added, None
