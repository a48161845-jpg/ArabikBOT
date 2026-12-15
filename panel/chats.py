"""Панель: источники чатов."""

import re

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from panel.common import LINE, Kind, ask, btn, kb, show
from panel.states import Flow
from util import esc, fmt_time, short


def normalize_ref(raw: str) -> str | None:
    raw = (raw or "").strip()
    if not raw:
        return None
    if raw.startswith("-") and raw[1:].isdigit():
        return raw
    if raw.isdigit():
        return raw
    cleaned = re.sub(r"^https?://", "", raw)
    cleaned = cleaned.replace("t.me/", "").replace("telegram.me/", "").strip("/")
    if cleaned.startswith("+") or cleaned.startswith("joinchat"):
        return "https://t.me/" + cleaned
    cleaned = cleaned.lstrip("@")
    if not cleaned:
        return None
    return "@" + cleaned


def chats_text(ctx) -> str:
    chats = ctx.db.chats()
    lines = ["<b>💬 Чаты-источники</b>", LINE]
    if not chats:
        lines.append("Пока пусто. Добавь тематические чаты: TikTok, контент, монтаж, подработка, отзывы.")
        lines.append("")
        lines.append(
            "<i>Аккаунты должны уже состоять в этих чатах. Подойдёт @username, "
            "ссылка t.me/… или пересланное сообщение.</i>"
        )
    for chat in chats:
        icon = "🟢" if chat["enabled"] else "⚪"
        lines.append(
            f"{icon} <b>{esc(chat['title']) or esc(chat['ref'])}</b>\n"
            f"   {esc(chat['ref'])} · скан {fmt_time(chat['last_scan'])}"
            + (f"\n   ⚠️ {esc(short(chat['last_error'], 60))}" if chat["last_error"] else "")
        )
    return "\n".join(lines)


def chats_kb(ctx):
    rows = []
    for chat in ctx.db.chats():
        icon = "🟢" if chat["enabled"] else "⚪"
        title = chat["title"] or chat["ref"]
        rows.append([btn(f"{icon} {short(title, 28)}", f"chat:{chat['id']}")])
    rows.append([btn("➕ Добавить чат", "chat:add")])
    rows.append([btn("‹ Назад", "home")])
    return kb(rows)


def chat_view(ctx, chat_id: int) -> tuple[str, object]:
    chat = next((c for c in ctx.db.chats() if c["id"] == int(chat_id)), None)
    if not chat:
        return "Чат не найден", kb([[btn("‹ Назад", "chats")]])

    lines = [
        f"<b>{esc(chat['title']) or esc(chat['ref'])}</b>",
        LINE,
        f"Ссылка/юзернейм: <code>{esc(chat['ref'])}</code>",
        f"Статус: {'🟢 включён' if chat['enabled'] else '⚪ выключен'}",
        f"Последний скан: {fmt_time(chat['last_scan'])}",
    ]
    if chat["last_error"]:
        lines.append(f"Ошибка: {esc(short(chat['last_error'], 200))}")
    lines.append("")
    lines.append("<i>Контакты из чата получают лиды противоположной кампании.</i>")

    rows = [
        [btn("⏸ Выключить" if chat["enabled"] else "▶️ Включить", f"chat:toggle:{chat_id}")],
        [btn("🔄 Сканировать сейчас", f"chat:scan:{chat_id}")],
        [btn("🗑 Удалить", f"chat:del:{chat_id}"), btn("‹ Назад", "chats")],
    ]
    return "\n".join(lines), kb(rows)


def register(router: Router, ctx) -> None:
    @router.callback_query(F.data == "chats")
    async def chats(cb: CallbackQuery):
        await show(cb, chats_text(ctx), chats_kb(ctx))
        await cb.answer()

    @router.callback_query(F.data == "chat:add")
    async def add_chat(cb: CallbackQuery, state: FSMContext):
        await ask(
            cb, state,
            "Пришли чат любым способом:\n"
            "• @username\n"
            "• https://t.me/username или ссылка-приглашение\n"
            "• пересланное сообщение из чата\n\n"
            "Аккаунт, который сканирует, должен быть в этом чате.\n"
            "Отмена: /cancel",
            "chat_add",
        )

    @router.callback_query(F.data.startswith("chat:"))
    async def chat_action(cb: CallbackQuery, state: FSMContext):
        parts = cb.data.split(":")
        action = parts[1]
        if action == "add":
            return

        # Кнопка чата шлёт просто chat:<id> — открываем карточку.
        if action.isdigit():
            chat_id = int(action)
            if not any(c["id"] == chat_id for c in ctx.db.chats()):
                await cb.answer("Чат не найден", show_alert=True)
                return
            text, markup = chat_view(ctx, chat_id)
            await show(cb, text, markup)
            await cb.answer()
            return

        chat_id = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 0
        chat = next((c for c in ctx.db.chats() if c["id"] == chat_id), None)
        if not chat:
            await cb.answer("Чат не найден", show_alert=True)
            return

        if action == "toggle":
            ctx.db.update_chat(chat_id, enabled=0 if chat["enabled"] else 1)
            text, markup = chat_view(ctx, chat_id)
            await show(cb, text, markup)
            await cb.answer()

        elif action == "scan":
            await cb.answer("Сканирую…")
            added, error = await ctx.collector.scan_now(chat_id)
            if error:
                await cb.message.answer(f"Скан не удался: {esc(short(error, 250))}")
            else:
                await cb.message.answer(f"Готово. Новых контактов: {added}.")
            text, markup = chat_view(ctx, chat_id)
            await cb.message.answer(text, reply_markup=markup)

        elif action == "del":
            ctx.db.delete_chat(chat_id)
            await show(cb, chats_text(ctx), chats_kb(ctx))
            await cb.answer("Удалён")

        else:
            await cb.answer()

    @router.message(Flow.value, Kind("chat_add"))
    async def chat_value(message: Message, state: FSMContext):
        data = await state.get_data()
        if data.get("kind") != "chat_add":
            return

        forwarded = getattr(message, "forward_from_chat", None)
        title = ""
        if forwarded is not None:
            if getattr(forwarded, "username", None):
                ref = "@" + forwarded.username
            else:
                ref = str(forwarded.id)
            title = getattr(forwarded, "title", "") or ""
        else:
            ref = normalize_ref(message.text or "")
            if not ref:
                await message.answer(
                    "Не понял чат. Пришли @username, ссылку t.me/… или пересланное сообщение."
                )
                return

        if not title:
            title = ref

        chat_id = ctx.db.add_chat(ref, title)
        await state.clear()

        chat = next((c for c in ctx.db.chats() if c["id"] == chat_id), None)
        warning = ""
        if chat:
            added, error = await ctx.collector.scan_now(chat_id)
            if error:
                warning = (
                    "\n\n⚠️ Первый скан не удался:\n"
                    f"{esc(short(error, 250))}\n"
                    "Проверь, что аккаунт состоит в чате и чат доступен."
                )
            else:
                warning = f"\n\nПервый скан: +{added} контактов."

        text, markup = chat_view(ctx, chat_id)
        await message.answer("Чат добавлен." + warning + "\n\n" + text, reply_markup=markup)
