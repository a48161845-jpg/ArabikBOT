"""Общие элементы панели: доступ, меню, редактирование сообщений."""

from aiogram import BaseMiddleware
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import BaseFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from panel.states import Flow

LINE = "────────────"

STATUS_ICON = {
    "ok": "✅",
    "paused": "⏸",
    "off": "⚪",
    "login": "🔑",
    "limited": "⚠️",
}

STATE_LABELS = {
    "new": "в очереди",
    "sent": "написали",
    "replied": "ответил",
    "link": "ссылка выдана",
    "joined": "в группе",
    "review": "отзыв получен",
    "refused": "отказ",
    "stopped": "стоп-слово",
    "dead": "закрыт",
    "error": "ошибка",
}

STATE_ICON = {
    "new": "🕓",
    "sent": "📤",
    "replied": "💬",
    "link": "🔗",
    "joined": "👥",
    "review": "⭐",
    "refused": "🙅",
    "stopped": "🛑",
    "dead": "⚫",
    "error": "⚠️",
}


class AdminMiddleware(BaseMiddleware):
    def __init__(self, ctx):
        self.ctx = ctx

    async def __call__(self, handler, event, data):
        user = getattr(event, "from_user", None)
        if user and self.ctx.is_admin(user.id):
            return await handler(event, data)

        # Пока админа нет, /start должен сработать — иначе бота некому забрать.
        # /id и /cancel безопасны для всех.
        text = (getattr(event, "text", "") or "").strip()
        command = text.split(maxsplit=1)[0].split("@")[0] if text.startswith("/") else ""
        if command in ("/start", "/id", "/cancel"):
            return await handler(event, data)

        if isinstance(event, CallbackQuery):
            await event.answer("Нет доступа", show_alert=True)
        return


class Kind(BaseFilter):
    """Пропускает сообщение, только если FSM-ввод ждёт один из этих видов."""

    def __init__(self, *kinds: str):
        self.kinds = set(kinds)

    async def __call__(self, message, state: FSMContext) -> bool:
        if state is None:
            return False
        try:
            data = await state.get_data()
        except Exception:
            return False
        return str(data.get("kind") or "") in self.kinds


def btn(text: str, data: str, url: str | None = None):
    if url:
        return InlineKeyboardButton(text=text, url=url)
    return InlineKeyboardButton(text=text, callback_data=data)


def kb(rows: list[list]) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for row in rows:
        builder.row(*row)
    return builder.as_markup()


def back_kb(target: str = "home") -> InlineKeyboardMarkup:
    return kb([[btn("‹ Назад", target)]])


def main_menu_kb() -> InlineKeyboardMarkup:
    return kb([
        [btn("📣 Кампании", "camp"), btn("👤 Аккаунты", "acc")],
        [btn("📝 Тексты A", "texts:tiksaves"), btn("📝 Тексты B", "texts:reviews")],
        [btn("💬 Чаты", "chats"), btn("👥 Лиды", "leads:new:0")],
        [btn("📊 Статистика", "stats"), btn("🚫 Чёрный список", "bl")],
        [btn("⚙️ Настройки", "set")],
    ])


async def show(cb: CallbackQuery, text: str, markup=None) -> None:
    try:
        await cb.message.edit_text(text, reply_markup=markup)
    except TelegramBadRequest as exc:
        if "message is not modified" not in str(exc):
            raise


async def ask(event, state: FSMContext, prompt: str, kind: str, **meta) -> None:
    await state.set_state(Flow.value)
    await state.set_data({"kind": kind, **meta})
    if isinstance(event, CallbackQuery):
        await event.message.answer(prompt)
        await event.answer()
    else:
        await event.answer(prompt)
