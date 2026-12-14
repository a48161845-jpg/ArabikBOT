"""Очередь отправки: выбор лида и аккаунта, пейсинг, обработка ошибок."""

import asyncio
import logging
import random
import time

from telethon import errors as tl_errors

from core.limits import effective_cap, gap_range, global_gap, throttle_factor
from core.messaging import send_dm
from util import dt, esc, in_work_hours, jitter, render, today_str

log = logging.getLogger("outreach.queue")


class SenderLoop:
    def __init__(self, ctx):
        self.ctx = ctx
        self._stop = asyncio.Event()
        self._warned: dict[str, float] = {}

    def stop(self) -> None:
        self._stop.set()

    async def _warn(self, key: str, text: str, ttl: float = 3600) -> None:
        now = time.time()
        if now - self._warned.get(key, 0) < ttl:
            return
        self._warned[key] = now
        await self.ctx.notify(text)

    async def run(self) -> None:
        while not self._stop.is_set():
            try:
                sent = await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("очередь упала, продолжаю через 15 секунд")
                sent = False
                await asyncio.sleep(15)
                continue

            if sent:
                settings = self.ctx.db.all_settings()
                await asyncio.sleep(jitter(*global_gap(settings)))
            else:
                await asyncio.sleep(10)

    # ---------- шаг ----------

    async def tick(self) -> bool:
        campaigns = [c for c in self.ctx.db.campaigns() if c["enabled"]]
        if not campaigns:
            return False

        random.shuffle(campaigns)
        for campaign in campaigns:
            if not in_work_hours(
                campaign["work_from"], campaign["work_to"], campaign["tz_offset"]
            ):
                continue

            if self._campaign_cap_reached(campaign):
                continue

            picked = self.pick_lead(campaign)
            if not picked:
                continue
            lead, action = picked

            account = self.pick_account(campaign, lead, action)
            if not account:
                continue

            if await self._act(campaign, lead, account, action):
                return True
        return False

    def _campaign_cap_reached(self, campaign: dict) -> bool:
        cap = int(campaign.get("daily_cap") or 0)
        if cap <= 0:
            return False
        start = self._day_start(campaign["tz_offset"])
        return self.ctx.db.campaign_sent_today(campaign["slug"], start) >= cap

    @staticmethod
    def _day_start(tz_offset: int) -> float:
        local = dt(offset_hours=tz_offset)
        return local.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()

    # ---------- выбор лида ----------

    def pick_lead(self, campaign: dict) -> tuple[dict, str] | None:
        now = time.time()
        dedupe_days = float(self.ctx.setting("dedupe_days", 30) or 0)

        for lead in self.ctx.db.leads_due(campaign["slug"], now):
            state = lead["state"]

            if state == "new":
                if dedupe_days > 0 and self.ctx.db.contact_messaged_since(
                    lead["contact_id"], now - dedupe_days * 86400, lead["id"]
                ):
                    self.ctx.db.update_lead(lead["id"], state="dead", next_action_at=0)
                    self.ctx.db.add_event(lead["id"], "dedupe")
                    continue
                return lead, "opener"

            if state == "sent":
                if int(lead["followups"] or 0) == 0:
                    return lead, "followup"
                self.ctx.db.update_lead(lead["id"], state="dead", next_action_at=0)
                self.ctx.db.add_event(lead["id"], "no_answer")
                continue

            if state == "link" and int(lead["step"] or 0) == 2:
                if campaign["slug"] == "tiksaves":
                    return lead, "after_link"
                invite = self.ctx.db.unused_invite(lead["id"])
                if invite and float(invite["expires_at"]) > now:
                    return lead, "reminder"
                self.ctx.db.update_lead(
                    lead["id"], state="dead", step=3, next_action_at=0
                )
                self.ctx.db.add_event(lead["id"], "invite_expired")
                continue

        return None

    # ---------- выбор аккаунта ----------

    def pick_account(self, campaign: dict, lead: dict, action: str) -> dict | None:
        now = time.time()
        settings = self.ctx.db.all_settings()
        warmup = bool(settings.get("warmup_enabled", 1))
        factor = throttle_factor(settings, now)
        lo, hi = gap_range(settings)
        today = today_str(campaign["tz_offset"])
        self.ctx.db.reset_daily(today)

        def fits(acc: dict) -> bool:
            if acc["status"] != "ok" or not self.ctx.pool.ready(acc["id"]):
                return False
            if int(acc["sent_today"] or 0) >= effective_cap(acc, warmup, now, factor):
                return False
            if now - float(acc["last_used"] or 0) < jitter(lo, hi):
                return False
            return True

        # Догрев и напоминание идёт только с того же аккаунта, что и первое
        # сообщение: человек не должен получать продолжение с другого профиля.
        # Если аккаунт временно занят/на паузе — ждём его. Если сессии больше
        # нет — пишем с другого аккаунта команды.
        if action != "opener" and int(lead.get("account_id") or 0):
            acc = self.ctx.db.account(int(lead["account_id"]))
            if acc and fits(acc):
                return acc
            if acc and self.ctx.pool.session_exists(acc["id"]):
                return None

        candidates = []
        for acc in self.ctx.db.accounts():
            if acc["team"] != campaign["slug"]:
                continue
            if int(acc["id"]) == int(lead.get("found_by") or 0):
                continue
            if fits(acc):
                candidates.append(acc)

        if not candidates:
            return None
        return min(candidates, key=lambda a: float(a["last_used"] or 0))

    # ---------- отправка ----------

    async def _act(self, campaign: dict, lead: dict, account: dict, action: str) -> bool:
        """True — сообщение реально ушло, False — ничего не отправили."""
        slot = int(account["id"])
        try:
            if action == "opener":
                return await self._opener(campaign, lead, slot)
            if action == "followup":
                return await self._followup(campaign, lead, slot)
            if action == "after_link":
                return await self._after_link(campaign, lead, slot)
            if action == "reminder":
                return await self._reminder(campaign, lead, slot)
            return True
        except Exception as exc:
            await self._on_error(lead, slot, exc)
            return False

    async def _opener(self, campaign: dict, lead: dict, slot: int) -> bool:
        variants = self.ctx.db.text_variants(campaign["slug"], "opener")
        if not variants:
            await self._warn(
                f"noopener:{campaign['slug']}",
                f"Нет текста «Первое сообщение» в кампании {esc(campaign['title'])}.\n"
                "Кампания включена, но отправлять нечего.",
            )
            return False

        text = render(
            random.choice(variants),
            name=lead.get("first_name") or "",
            chat=lead.get("source_chat") or "",
        )
        await send_dm(self.ctx, slot, lead["tg_id"], text, lead_id=lead["id"])

        now = time.time()
        hours = float(self.ctx.setting("followup_hours", 48) or 0)
        self.ctx.db.update_lead(
            lead["id"],
            account_id=slot,
            state="sent",
            step=1,
            followups=0,
            last_msg_at=now,
            next_action_at=now + hours * 3600,
        )
        self.ctx.db.touch_sent(slot, today_str(campaign["tz_offset"]), now)
        self.ctx.db.add_event(lead["id"], "sent")
        log.info("опенер ушёл: лид %s, аккаунт %s", lead["id"], slot)
        return True

    async def _followup(self, campaign: dict, lead: dict, slot: int) -> bool:
        variants = self.ctx.db.text_variants(campaign["slug"], "followup")
        if not variants:
            await self._warn(
                f"nofollowup:{campaign['slug']}",
                f"Нет текста «Догрев» в кампании {esc(campaign['title'])}. "
                "Лиды без ответа будут закрываться.",
            )
            self.ctx.db.update_lead(lead["id"], state="dead", next_action_at=0)
            return False
        text = render(
            random.choice(variants),
            name=lead.get("first_name") or "",
            chat=lead.get("source_chat") or "",
        )
        await send_dm(self.ctx, slot, lead["tg_id"], text, lead_id=lead["id"])

        now = time.time()
        self.ctx.db.update_lead(
            lead["id"],
            followups=int(lead["followups"] or 0) + 1,
            last_msg_at=now,
            next_action_at=now + 3 * 86400,
        )
        self.ctx.db.touch_sent(slot, today_str(campaign["tz_offset"]), now)
        self.ctx.db.add_event(lead["id"], "followup")
        return True

    async def _after_link(self, campaign: dict, lead: dict, slot: int) -> bool:
        variants = self.ctx.db.text_variants("tiksaves", "after_link")
        if not variants:
            self.ctx.db.update_lead(lead["id"], step=3, next_action_at=0)
            return False
        text = render(
            random.choice(variants), name=lead.get("first_name") or ""
        )
        await send_dm(self.ctx, slot, lead["tg_id"], text, lead_id=lead["id"])
        now = time.time()
        self.ctx.db.update_lead(
            lead["id"], step=3,
            next_action_at=now + 365 * 86400,
            last_msg_at=now,
        )
        self.ctx.db.touch_sent(slot, today_str(campaign["tz_offset"]), now)
        self.ctx.db.add_event(lead["id"], "after_link")
        return True

    async def _reminder(self, campaign: dict, lead: dict, slot: int) -> bool:
        invite = self.ctx.db.unused_invite(lead["id"])
        variants = self.ctx.db.text_variants("reviews", "reminder")
        if not invite or not variants:
            self.ctx.db.update_lead(lead["id"], state="dead", step=3, next_action_at=0)
            self.ctx.db.add_event(lead["id"], "invite_expired")
            return False
        text = render(
            random.choice(variants),
            invite=invite["link"],
            name=lead.get("first_name") or "",
        )
        await send_dm(self.ctx, slot, lead["tg_id"], text, lead_id=lead["id"])
        now = time.time()
        self.ctx.db.update_lead(
            lead["id"], step=3,
            next_action_at=now + 365 * 86400,
            last_msg_at=now,
        )
        self.ctx.db.touch_sent(slot, today_str(campaign["tz_offset"]), now)
        self.ctx.db.add_event(lead["id"], "reminder")
        return True

    # ---------- ошибки ----------

    async def _on_error(self, lead: dict, slot: int, exc: Exception) -> None:
        now = time.time()

        if isinstance(exc, tl_errors.FloodWaitError):
            wait = int(getattr(exc, "seconds", 60) or 60)
            self.ctx.db.update_account(
                slot,
                last_used=now + wait,
                error=f"FloodWait {wait}с",
            )
            if wait > 300:
                self.ctx.db.update_account(slot, status="paused")
                await self.ctx.notify(
                    f"<b>⏳ FloodWait</b>\nАккаунт {slot}: ждать {wait} секунд.\n"
                    "Поставил на паузу."
                )
            return

        if isinstance(exc, tl_errors.PeerFloodError):
            self.ctx.db.update_account(slot, status="paused", error="PeerFlood")
            self.ctx.db.set_setting("throttle_until", now + 86400)
            self.ctx.db.set_setting("throttle_factor", 0.5)
            await self.ctx.notify(
                f"<b>🚫 PeerFlood</b>\nАккаунт {slot} ограничен Telegram.\n"
                "Поставил на паузу, остальным лимиты урезаны вдвое на сутки."
            )
            return

        if isinstance(exc, tl_errors.UserIsBlockedError):
            self.ctx.db.blacklist_contact(lead["contact_id"], "заблокировал")
            self.ctx.db.add_event(lead["id"], "blocked")
            return

        if isinstance(exc, tl_errors.UserPrivacyRestrictedError):
            self.ctx.db.update_lead(lead["id"], state="dead", next_action_at=0)
            self.ctx.db.add_event(lead["id"], "privacy")
            return

        if isinstance(exc, (tl_errors.InputUserDeactivatedError, tl_errors.UserDeactivatedError)):
            self.ctx.db.blacklist_contact(lead["contact_id"], "аккаунт удалён")
            self.ctx.db.add_event(lead["id"], "deactivated")
            return

        if isinstance(exc, (ValueError, tl_errors.RPCError)):
            attempts = int(lead["attempts"] or 0) + 1
            state = "dead" if attempts >= 3 else lead["state"]
            self.ctx.db.update_lead(
                lead["id"],
                attempts=attempts,
                state=state,
                next_action_at=0 if state == "dead" else now + 7200,
            )
            self.ctx.db.add_event(lead["id"], "error")
            if attempts >= 3:
                await self.ctx.notify(
                    f"<b>Лид закрыт по ошибкам</b>\nЛид {lead['id']}\n"
                    f"{esc(type(exc).__name__)}: {esc(str(exc)[:200])}"
                )
            return

        self.ctx.db.update_lead(lead["id"], attempts=int(lead["attempts"] or 0) + 1,
                                next_action_at=now + 3600)
        raise exc
