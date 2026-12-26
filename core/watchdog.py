"""Фоновый присмотр: сброс суточных счётчиков, SpamBot, отзыв инвайтов."""

import asyncio
import logging
import time

from util import today_str

log = logging.getLogger("outreach.watchdog")


class Watchdog:
    def __init__(self, ctx):
        self.ctx = ctx
        self._stop = asyncio.Event()
        self._last_revoke = 0.0
        self._last_reconnect = 0.0

    def stop(self) -> None:
        self._stop.set()

    async def run(self) -> None:
        while not self._stop.is_set():
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("watchdog упал")
            await asyncio.sleep(300)

    async def tick(self) -> None:
        now = time.time()
        self.ctx.db.reset_daily(today_str())

        if now - self._last_revoke > 900:
            self._last_revoke = now
            try:
                removed = await self.ctx.invites.revoke_expired()
                if removed:
                    log.info("отозвано просроченных инвайтов: %s", removed)
            except Exception as exc:
                log.warning("не удалось отозвать инвайты: %s", exc)

        if now - self._last_reconnect > 600:
            self._last_reconnect = now
            await self._reconnect_one()

        await self._spam_check_one()

    async def _reconnect_one(self) -> None:
        for acc in self.ctx.db.accounts():
            if acc["status"] in ("ok", "paused") or not self.ctx.pool.session_exists(acc["id"]):
                continue
            try:
                await self.ctx.pool.connect(acc["id"])
            except Exception as exc:
                log.debug("переподключение %s: %s", acc["id"], exc)
            return

    async def _spam_check_one(self) -> None:
        now = time.time()
        accounts = [
            a for a in self.ctx.db.accounts()
            if a["status"] == "ok"
            and self.ctx.pool.ready(a["id"])
            and now - float(a["spam_checked_at"] or 0) > 12 * 3600
        ]
        if not accounts:
            return
        acc = accounts[0]
        slot = int(acc["id"])
        try:
            from core.spambot import check_spam

            status, raw = await check_spam(self.ctx, slot)
            if status == "limited":
                await self.ctx.notify(
                    f"<b>⚠️ SpamBot: аккаунт {slot} ограничен</b>\n"
                    "Поставил на паузу. Проверь @SpamBot вручную."
                )
        except Exception as exc:
            log.debug("SpamBot %s: %s", slot, exc)
            self.ctx.db.update_account(slot, spam_checked_at=now)
