"""Панель: вход, главный экран, команды."""

from aiogram import F, Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from core.limits import effective_cap
from panel.common import LINE, btn, kb, main_menu_kb, show
from util import esc, fmt_num, now

WELCOME = (
    "<b>Outreach Hub</b>\n"
    "Общий бот для двух кампаний: TikSaves и отзывы.\n\n"
    "Настрой всё здесь, в панели. Ничего в .env не нужно."
)


def home_text(ctx) -> str:
    accounts = ctx.db.accounts()
    ready = sum(1 for a in accounts if a["status"] == "ok" and ctx.pool.ready(a["id"]))
    warmup = bool(ctx.setting("warmup_enabled", 1))
    today = 0
    for acc in accounts:
        cap = effective_cap(acc, warmup, now())
        today += min(int(acc["sent_today"] or 0), cap)

    campaign_lines = []
    for camp in ctx.db.campaigns():
        icon = "🟢" if camp["enabled"] else "⚪"
        campaign_lines.append(f"{icon} {esc(camp['title'])}")

    lines = [
        "<b>Outreach Hub</b>",
        LINE,
        " · ".join(campaign_lines),
        f"Аккаунты: <b>{ready}/{len(accounts)}</b> подключены",
        f"В очереди: <b>{fmt_num(ctx.db.queue_len())}</b> · сегодня отправлено: <b>{today}</b>",
        f"Контактов в базе: {fmt_num(ctx.db.contacts_count())}",
    ]

    missing = _setup_gaps(ctx)
    if missing:
        lines.append("")
        lines.append("<b>Чтобы запустить:</b>")
        for item in missing[:4]:
            lines.append("• " + item)

    lines.append("")
    lines.append("<i>Команды: /help, /id, /cancel</i>")
    return "\n".join(lines)


def _setup_gaps(ctx) -> list[str]:
    gaps = []
    if not ctx.pool.has_credentials():
        gaps.append("Настройки → API ID и API HASH")

    accounts = ctx.db.accounts()
    if not any(ctx.pool.session_exists(a["id"]) for a in accounts):
        gaps.append("Аккаунты → войти в 4 аккаунта")

    reviews = ctx.db.campaign("reviews") or {}
    if not reviews.get("group_id"):
        gaps.append("Кампании → Отзывы → Группа")
    if not (reviews.get("project_link") or "").strip():
        gaps.append("Кампании → Отзывы → Ссылка проекта")

    if not ctx.db.texts("tiksaves"):
        gaps.append("Тексты A → проверить тексты")

    if not ctx.db.chats():
        gaps.append("Чаты → добавить тематические чаты")

    if not ctx.db.campaigns_enabled_count():
        gaps.append("Кампании → включить нужную")

    return gaps


def help_text(ctx) -> str:
    return (
        "<b>Как это работает</b>\n"
        f"{LINE}\n"
        "1. Аккаунты (1–2) состоят в чатах по TikTok и контенту и собирают контакты. "
        "Эти контакты получают первое сообщение по кампании «Отзывы».\n"
        "2. Аккаунты (3–4) состоят в чатах про подработку и отзывы и собирают контакты. "
        "Эти контакты получают первое сообщение по кампании «TikSaves».\n"
        "3. Отправляет всегда не тот аккаунт, который нашёл контакт.\n"
        "4. Одному человеку — максимум одно холодное сообщение в 30 дней, "
        "плюс один догрев и ответы на его сообщения.\n"
        "5. В кампании «Отзывы» бот выдаёт личную одноразовую ссылку в группу "
        "и сам отмечает вход.\n\n"
        "<b>Команды</b>\n"
        "/start — панель\n"
        "/id — твой Telegram ID\n"
        "/cancel — отменить ввод\n"
        "/lead 123 — открыть лид\n"
        "/texts — быстрый доступ к текстам\n\n"
        "Панель работает только у админов из config.json."
    )


def register(router: Router, ctx) -> None:
    @router.message(CommandStart())
    async def start(message: Message, state: FSMContext):
        user = message.from_user
        if not ctx.admin_ids:
            ctx.add_admin(user.id)
            await message.answer(
                "Ты первый, кто написал боту — теперь ты админ.\n"
                f"Твой ID: <code>{user.id}</code>\n\n" + WELCOME
            )
            await message.answer(home_text(ctx), reply_markup=main_menu_kb())
            return

        if not ctx.is_admin(user.id):
            await message.answer(
                "Доступ закрыт.\n"
                f"Твой ID: <code>{user.id}</code>\n"
                "Передай его админу, он добавит тебя в Настройках."
            )
            return

        await state.clear()
        await message.answer(home_text(ctx), reply_markup=main_menu_kb())

    @router.message(Command("panel"))
    async def panel(message: Message, state: FSMContext):
        if not ctx.is_admin(message.from_user.id):
            return
        await state.clear()
        await message.answer(home_text(ctx), reply_markup=main_menu_kb())

    @router.callback_query(F.data == "home")
    async def home(cb: CallbackQuery):
        await show(cb, home_text(ctx), main_menu_kb())
        await cb.answer()

    @router.message(Command("help"))
    async def help_cmd(message: Message):
        if ctx.is_admin(message.from_user.id):
            await message.answer(help_text(ctx), reply_markup=kb([[btn("‹ В панель", "home")]]))

    @router.message(Command("id"))
    async def id_cmd(message: Message):
        await message.answer(
            f"Твой ID: <code>{message.from_user.id}</code>\n"
            f"Чат: <code>{message.chat.id}</code>"
        )

    @router.message(Command("cancel"))
    async def cancel(message: Message, state: FSMContext):
        current = await state.get_state()
        await state.clear()
        if ctx.is_admin(message.from_user.id):
            await message.answer(
                "Отменено." if current else "Нечего отменять.",
                reply_markup=main_menu_kb(),
            )
        else:
            await message.answer("Отменено.")

    @router.message(Command("lead"))
    async def lead_cmd(message: Message):
        if not ctx.is_admin(message.from_user.id):
            return
        parts = (message.text or "").split()
        if len(parts) < 2 or not parts[1].isdigit():
            await message.answer("Формат: /lead 123")
            return
        from panel.leads import lead_view

        lead_id = int(parts[1])
        text, markup = lead_view(ctx, lead_id, "all", 0)
        await message.answer(text, reply_markup=markup)

    @router.message(Command("texts"))
    async def texts_cmd(message: Message):
        if not ctx.is_admin(message.from_user.id):
            return
        await message.answer(
            "Тексты кампаний:",
            reply_markup=kb([
                [btn("📝 Тексты A · TikSaves", "texts:tiksaves")],
                [btn("📝 Тексты B · Отзывы", "texts:reviews")],
            ]),
        )
