"""Панель: кампании, часы, лимиты, группа и ссылки."""

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from panel.common import LINE, Kind, ask, back_kb, btn, kb, show
from panel.states import Flow
from util import dt, esc, fmt_num, in_work_hours, parse_hours

STATE_ORDER = ("new", "sent", "replied", "link", "joined", "review", "refused", "stopped", "dead")


def _day_start(tz_offset: int) -> float:
    return dt(offset_hours=tz_offset).replace(
        hour=0, minute=0, second=0, microsecond=0
    ).timestamp()


def _hour_note(camp: dict) -> str:
    active = in_work_hours(camp["work_from"], camp["work_to"], camp["tz_offset"])
    local = dt(offset_hours=camp["tz_offset"]).strftime("%H:%M")
    return ("сейчас в окне" if active else "сейчас вне окна") + f", местное {local}"


def campaigns_text(ctx) -> str:
    counters = ctx.db.state_counts()
    lines = ["<b>📣 Кампании</b>", LINE]
    for camp in ctx.db.campaigns():
        icon = "🟢" if camp["enabled"] else "⚪"
        states = counters.get(camp["slug"], {})
        total = sum(states.values())
        silent = states.get("new", 0) + states.get("sent", 0) + states.get("dead", 0)
        answered = max(0, total - silent)
        joined = states.get("joined", 0) + states.get("review", 0)
        if camp["slug"] == "reviews":
            funnel = f"лиды {fmt_num(total)} · ответили {fmt_num(answered)} · в группе {fmt_num(joined)}"
        else:
            funnel = f"лиды {fmt_num(total)} · ответили {fmt_num(answered)}"
        lines.append(
            f"{icon} <b>{esc(camp['title'])}</b>\n"
            f"   {funnel}\n"
            f"   {camp['work_from']:02d}–{camp['work_to']:02d} · "
            f"лимит {camp['daily_cap'] or '∞'}"
        )
    lines.append("")
    lines.append("<i>Выключенная кампания не отправляет, но сбор контактов идёт.</i>")
    return "\n".join(lines)


def campaigns_kb(ctx):
    rows = []
    for camp in ctx.db.campaigns():
        icon = "🟢" if camp["enabled"] else "⚪"
        rows.append([btn(f"{icon} {camp['title']}", f"camp:{camp['slug']}")])
    rows.append([btn("‹ Назад", "home")])
    return kb(rows)


def campaign_view(ctx, slug: str) -> tuple[str, object]:
    camp = ctx.db.campaign(slug)
    if not camp:
        return "Кампания не найдена", back_kb("camp")

    sent_today = ctx.db.campaign_sent_today(slug, _day_start(camp["tz_offset"]))
    cap = camp["daily_cap"] or 0
    cap_line = f"{sent_today}/{cap}" if cap else f"{sent_today}/∞"
    lines = [
        f"<b>{esc(camp['title'])}</b>",
        LINE,
        f"Статус: {'🟢 включена' if camp['enabled'] else '⚪ выключена'}",
        f"Сегодня отправлено: <b>{cap_line}</b>",
        f"Часы: <b>{camp['work_from']:02d}:00 – {camp['work_to']:02d}:00</b> "
        f"(UTC+{camp['tz_offset']}, {esc(_hour_note(camp))})",
        "",
    ]

    if slug == "tiksaves":
        lines.append(f"Ссылка на бота: {esc(camp['link']) or '—'}")
    else:
        lines.append(f"Ссылка проекта: {esc(camp['project_link']) or '—'}")
        group = camp["group_title"] or ""
        if camp["group_id"]:
            lines.append(f"Группа: <b>{esc(group) or 'без названия'}</b> · <code>{camp['group_id']}</code>")
        else:
            lines.append("Группа: <b>не задана</b> — инвайты не создаются")

    lines.append("")
    lines.append(
        "<i>Тексты правятся отдельно. Несколько вариантов одного шага "
        "разделяй строкой из трёх дефисов.</i>"
    )

    rows = [
        [btn("⏸ Выключить" if camp["enabled"] else "▶️ Включить", f"camp:toggle:{slug}")],
        [btn("📝 Тексты", f"texts:{slug}")],
    ]
    if slug == "tiksaves":
        rows.append([btn("✏️ Ссылка на бота", f"camp:link:{slug}")])
    else:
        rows.append([btn("🔗 Ссылка проекта", f"camp:project:{slug}"),
                     btn("👥 Группа", f"camp:group:{slug}")])
    rows.append([btn("🕓 Часы", f"camp:hours:{slug}"), btn("🎯 Лимит", f"camp:cap:{slug}")])
    rows.append([btn("‹ Назад", "camp")])
    return "\n".join(lines), kb(rows)


def register(router: Router, ctx) -> None:
    @router.callback_query(F.data == "camp")
    async def campaigns(cb: CallbackQuery):
        await show(cb, campaigns_text(ctx), campaigns_kb(ctx))
        await cb.answer()

    @router.callback_query(F.data.startswith("camp:"))
    async def campaign_action(cb: CallbackQuery, state: FSMContext):
        parts = cb.data.split(":")
        action = parts[1]
        slug = parts[2] if len(parts) > 2 else ""

        # Кнопка кампании и «Назад» из текстов шлют просто camp:<slug> — открываем карточку.
        if len(parts) == 2:
            if not ctx.db.campaign(action):
                await cb.answer("Кампания не найдена", show_alert=True)
                return
            text, markup = campaign_view(ctx, action)
            await show(cb, text, markup)
            await cb.answer()
            return

        camp = ctx.db.campaign(slug)
        if not camp:
            await cb.answer("Кампания не найдена", show_alert=True)
            return

        if action == "toggle":
            ctx.db.update_campaign(slug, enabled=0 if camp["enabled"] else 1)
            text, markup = campaign_view(ctx, slug)
            await show(cb, text, markup)
            await cb.answer("Включена" if not camp["enabled"] else "Выключена")

        elif action == "link":
            await ask(
                cb, state,
                "Пришли ссылку на бота, которую отдаём людям.\n"
                "Например: https://t.me/tiksavesbot\n"
                "Без реферальных параметров.",
                "campaign_link", slug=slug,
            )

        elif action == "project":
            await ask(
                cb, state,
                "Пришли реферальную ссылку проекта (третья сторона).\n"
                "Именно её увидят люди в кампании «Отзывы».",
                "campaign_project", slug=slug,
            )

        elif action == "group":
            await show(
                cb,
                "<b>Группа для отзывов</b>\n"
                f"{LINE}\n"
                "Чтобы бот выдавал личные одноразовые ссылки, он должен быть "
                "админом группы с правом «Приглашать пользователей».\n\n"
                "Пришли любое из:\n"
                "• @username группы\n"
                "• числовой id вида -1001234567890\n"
                "• пересланное сообщение из группы\n\n"
                "Отмена: /cancel",
                kb([[btn("‹ Назад", f"camp:{slug}")]]),
            )
            await state.set_state(Flow.value)
            await state.set_data({"kind": "campaign_group", "slug": slug})
            await cb.answer()

        elif action == "hours":
            await ask(
                cb, state,
                "Пришли рабочие часы в формате 10-21.\n"
                "Можно через ночь: 22-6.\n"
                "Отмена: /cancel",
                "campaign_hours", slug=slug,
            )

        elif action == "cap":
            await ask(
                cb, state,
                f"Сколько первых сообщений в день по кампании «{camp['title']}»?\n"
                "0 — без общего ограничения (останутся лимиты аккаунтов).\n"
                "Отмена: /cancel",
                "campaign_cap", slug=slug,
            )

        else:
            await cb.answer()

    # ---------- ввод значений ----------

    @router.message(
        Flow.value,
        Kind("campaign_link", "campaign_project", "campaign_group", "campaign_hours", "campaign_cap"),
    )
    async def campaign_value(message: Message, state: FSMContext):
        data = await state.get_data()
        kind = data.get("kind")
        if not kind or not str(kind).startswith("campaign_"):
            return
        slug = data.get("slug", "")
        camp = ctx.db.campaign(slug)
        if not camp:
            await message.answer("Кампания не найдена.")
            await state.clear()
            return

        raw = (message.text or "").strip()

        if kind == "campaign_link":
            link = _bot_link(raw)
            if not link:
                await message.answer(
                    "Нужна ссылка вида https://t.me/username (или @username).\n"
                    "Реферальные параметры вроде ?start=… не нужны."
                )
                return
            ctx.db.update_campaign(slug, link=link)
            await state.clear()
            text, markup = campaign_view(ctx, slug)
            await message.answer("Ссылка сохранена.\n\n" + text, reply_markup=markup)

        elif kind == "campaign_project":
            if not raw.startswith("http"):
                await message.answer("Нужна ссылка, начинающаяся с http.")
                return
            ctx.db.update_campaign(slug, project_link=raw)
            await state.clear()
            text, markup = campaign_view(ctx, slug)
            await message.answer("Ссылка проекта сохранена.\n\n" + text, reply_markup=markup)

        elif kind == "campaign_group":
            await _save_group(ctx, message, state, slug)

        elif kind == "campaign_hours":
            parsed = parse_hours(raw)
            if not parsed:
                await message.answer("Не понял. Пример: 10-21 или 22-6")
                return
            a, b = parsed
            ctx.db.update_campaign(slug, work_from=a, work_to=b)
            await state.clear()
            text, markup = campaign_view(ctx, slug)
            await message.answer("Часы обновлены.\n\n" + text, reply_markup=markup)

        elif kind == "campaign_cap":
            digits = "".join(ch for ch in raw if ch.isdigit())
            if not digits:
                await message.answer("Нужно число. 0 — без ограничения.")
                return
            ctx.db.update_campaign(slug, daily_cap=int(digits))
            await state.clear()
            text, markup = campaign_view(ctx, slug)
            await message.answer("Лимит обновлён.\n\n" + text, reply_markup=markup)

        else:
            await state.clear()


def _bot_link(raw: str) -> str | None:
    """Привести ввод к обычной ссылке t.me/username без ?start= и хвостов."""
    raw = (raw or "").strip()
    if not raw:
        return None
    if raw.startswith("@"):
        name = raw[1:].strip()
    elif raw.startswith("http"):
        cleaned = raw.split("?")[0].split("#")[0].strip().rstrip("/")
        if "t.me/" not in cleaned and "telegram.me/" not in cleaned:
            return None
        name = cleaned.split("/")[-1]
    elif raw.startswith("t.me/"):
        name = raw.split("?")[0].split("#")[0].strip("/").split("/")[-1]
    else:
        name = raw.strip().lstrip("@")
    name = name.strip()
    if not name or "/" in name or " " in name or name.startswith("+"):
        return None
    return "https://t.me/" + name


async def _save_group(ctx, message: Message, state: FSMContext, slug: str) -> None:
    chat_ref = None
    title = ""

    forwarded = getattr(message, "forward_from_chat", None)
    if forwarded is not None:
        chat_ref = forwarded.id
        title = getattr(forwarded, "title", "") or ""
    else:
        raw = (message.text or "").strip()
        if not raw:
            await message.answer("Пришли @username, id или пересланное сообщение из группы.")
            return
        if raw.startswith("-") and raw[1:].isdigit():
            chat_ref = int(raw)
        elif raw.isdigit():
            # Полный id супергруппы уже начинается с 100; короткий — дополняем.
            if raw.startswith("100") and len(raw) >= 12:
                chat_ref = int("-" + raw)
            else:
                chat_ref = int("-100" + raw)
        elif "t.me/" in raw:
            part = raw.split("t.me/")[1].split("?")[0].strip("/")
            if part.startswith("+") or part.startswith("joinchat"):
                await message.answer(
                    "По приватной ссылке группу не определить.\n"
                    "Перешли любое сообщение из группы или пришли её числовой id."
                )
                return
            chat_ref = "@" + part.lstrip("@")
        else:
            chat_ref = raw.lstrip("@")
            chat_ref = "@" + chat_ref

    try:
        chat = await ctx.bot.get_chat(chat_ref)
    except Exception as exc:
        await message.answer(
            "Не удалось получить группу.\n"
            f"{esc(type(exc).__name__)}: {esc(str(exc)[:200])}\n\n"
            "Проверь, что бот добавлен в группу."
        )
        return

    if getattr(chat, "type", "") not in ("group", "supergroup"):
        await message.answer("Это не группа. Нужна обычная группа или супергруппа.")
        return

    ctx.db.update_campaign(slug, group_id=int(chat.id), group_title=chat.title or title)
    await state.clear()

    note = ""
    try:
        me = await ctx.bot.get_me()
        member = await ctx.bot.get_chat_member(chat.id, me.id)
        rights = getattr(member, "can_invite_users", False)
        if member.status not in ("administrator", "creator"):
            note = "\n\n⚠️ Бот не админ группы. Выдай права или инвайты не создадутся."
        elif not rights:
            note = "\n\n⚠️ У бота нет права «Приглашать пользователей»."
    except Exception as exc:
        note = f"\n\nНе смог проверить права: {esc(str(exc)[:120])}"

    text, markup = campaign_view(ctx, slug)
    await message.answer("Группа сохранена." + note + "\n\n" + text, reply_markup=markup)
