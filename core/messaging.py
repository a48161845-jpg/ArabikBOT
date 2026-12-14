"""Отправка личных сообщений через Telethon."""

import asyncio
import logging
import random

from util import human_pause

log = logging.getLogger("outreach.messaging")


async def resolve_user(client, user_id: int, username: str = "", source_ref: str = ""):
    """Найти собеседника так, чтобы у этого аккаунта был его access_hash.

    Сначала юзернейм (работает у любого аккаунта), потом id из кэша сессии,
    в конце — участники исходного чата.
    """
    if username:
        try:
            return await client.get_input_entity("@" + str(username).lstrip("@"))
        except Exception:
            pass

    try:
        return await client.get_input_entity(int(user_id))
    except Exception:
        pass

    if source_ref:
        try:
            chat = await client.get_entity(source_ref)
            users = await client.get_participants(chat, limit=2000)
            for user in users:
                if int(getattr(user, "id", 0)) == int(user_id):
                    return user
        except Exception as exc:
            log.debug("не нашёл %s в %s: %s", user_id, source_ref, exc)

    raise ValueError(
        f"аккаунт не может открыть диалог с {user_id}: нет доступа к контакту"
    )


async def send_dm(
    ctx, slot: int, user_id: int, text: str, lead_id: int = 0, pause: bool = True
):
    """Отправить ЛС с аккаунта slot. Вернуть объект сообщения Telethon."""
    client = await ctx.pool.get(slot)
    if client is None:
        raise RuntimeError(f"аккаунт {slot} не подключён")

    contact = ctx.db.contact_by_tg(int(user_id)) if hasattr(ctx.db, "contact_by_tg") else None
    username = (contact or {}).get("username") or ""
    source_ref = (contact or {}).get("source_ref") or ""

    entity = await resolve_user(client, int(user_id), username, source_ref)

    if pause:
        if bool(ctx.setting("typing_pause", 1)):
            await human_pause(client, entity, 1.5, 4.0)
        else:
            await asyncio.sleep(random.uniform(0.5, 1.5))

    msg = await client.send_message(entity, text)
    if lead_id:
        ctx.db.add_message(lead_id, "out", text, getattr(msg, "id", 0))
    return msg
