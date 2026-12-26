"""Проверка аккаунта через @SpamBot."""

import asyncio
import logging
import time

log = logging.getLogger("outreach.spambot")

FREE_MARKERS = (
    "no limits",
    "good news",
    "не ограничен",
    "никаких ограничений",
    "нет ограничений",
    "ограничений нет",
)
LIMITED_MARKERS = (
    "account is limited",
    "you're limited",
    "limited until",
    "аккаунт ограничен",
    "ограничен до",
    "ограничения на",
    "отправка сообщений ограничена",
)


def parse_reply(raw: str) -> str:
    low = (raw or "").lower().replace("ё", "е")
    if any(marker in low for marker in FREE_MARKERS):
        return "free"
    if any(marker in low for marker in LIMITED_MARKERS):
        return "limited"
    return "unknown"


async def check_spam(ctx, slot: int) -> tuple[str, str]:
    """Вернуть (status, raw). status: free | limited | unknown | off."""
    client = await ctx.pool.get(slot)
    if client is None:
        return "off", ""

    try:
        await client.send_message("@SpamBot", "/start")
        await asyncio.sleep(6)
        messages = await client.get_messages("@SpamBot", limit=6)
        raw = " ".join(
            m.message for m in messages
            if getattr(m, "message", None) and not getattr(m, "out", False)
        )
        status = parse_reply(raw)
    except Exception as exc:
        log.warning("SpamBot %s: %s", slot, exc)
        return "unknown", str(exc)[:200]

    ctx.db.update_account(
        slot,
        spam_status=status,
        spam_checked_at=time.time(),
        error="" if status != "limited" else "SpamBot: ограничен",
    )
    if status == "limited":
        ctx.db.update_account(slot, status="paused")
        ctx.db.set_setting("throttle_until", time.time() + 86400)
        ctx.db.set_setting("throttle_factor", 0.5)
    return status, raw[:500]
