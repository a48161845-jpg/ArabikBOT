"""Панель: лиды, переписка, ручные действия."""

import time

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from core.messaging import send_dm
from panel.common import LINE, STATE_ICON, STATE_LABELS, Kind, ask, btn, kb, show
from panel.states import Flow
from texts import campaign_title
from util import esc, fmt_time, short

PAGE = 8

FILTERS = {
    "live": "💬 Живые",
    "new": "🕓 Очередь",
    "sent": "📤 Написали",
    "link": "🔗 Ссылка",
    "joined": "👥 В группе",
    "review": "⭐ Отзывы",
    "dead": "⚫ Закрытые",
    "all": "📋 Все",
}


def _filter_label(flt: str) -> str:
    return FILTERS.get(flt, FILTERS["all"])


def _contact_name(lead: dict) -> str:
    return (
        lead.get("first_name")
        or (f"@{lead['username']}" if lead.get("username") else "")
        or str(lead["tg_id"])
    )


def leads_text(ctx, flt: str, page: int) -> str:
    total = ctx.db.leads_count(flt)
    rows = ctx.db.leads_page(flt, offset=page * PAGE, limit=PAGE)
    lines = [f"<b>{_filter_label(flt)}</b> · {total}", LINE]
    if not rows:
        lines.append("Пусто.")
    for lead in rows:
        icon = STATE_ICON.get(lead["state"], "•")
        camp = campaign_title(lead["campaign"])
        lines.append(
            f"<code>{lead['id']}</code> {icon} {esc(_contact_name(lead))} · {esc(camp)}\n"
            f"   {esc(STATE_LABELS.get(lead['state'], lead['state']))} · "
            f"{fmt_time(lead['updated_at'])}"
        )
    return "\n".join(lines)


def leads_kb(ctx, flt: str, page: int):
    rows = []
    total = ctx.db.leads_count(flt)
    for lead in ctx.db.leads_page(flt, offset=page * PAGE, limit=PAGE):
        icon = STATE_ICON.get(lead["state"], "•")
        rows.append([btn(f"{icon} {lead['id']} · {short(_contact_name(lead), 24)}", f"lead:{lead['id']}:{flt}:{page}")])

    filters = list(FILTERS.items())
    line = []
    for key, label in filters:
        line.append(btn(label.split(" ")[0], f"leads:{key}:0"))
        if len(line) == 4:
            rows.append(line)
            line = []
    if line:
        rows.append(line)

    nav = []
    if page > 0:
        nav.append(btn("‹", f"leads:{flt}:{page - 1}"))
    nav.append(btn(f"{page + 1}/{(total - 1) // PAGE + 1 if total else 1}", "noop"))
    if (page + 1) * PAGE < total:
        nav.append(btn("›", f"leads:{flt}:{page + 1}"))
    rows.append(nav)
    rows.append([btn("🚫 Чёрный список", "bl"), btn("‹ Назад", "home")])
    return kb(rows)


def lead_view(ctx, lead_id: int, flt: str, page: int) -> tuple[str, object]:
    lead = ctx.db.lead(lead_id)
    if not lead:
        return "Лид не найден", kb([[btn("‹ Назад", f"leads:{flt}:{page}")]])

    camp = campaign_title(lead["campaign"])
    account = ctx.db.account(int(lead["account_id"])) if lead["account_id"] else None
    acc_line = "—"
    if account:
        acc_line = f"{account['id']} · @{account['username']}" if account["username"] else str(account["id"])

    lines = [
        f"<b>Лид {lead['id']}</b> · {esc(camp)}",
        LINE,
        f"Имя: {esc(lead['first_name']) or '—'}",
        f"Юзернейм: @{esc(lead['username'])}" if lead["username"] else "Юзернейм: —",
        f"Telegram ID: <code>{lead['tg_id']}</code>",
        f"Источник: {esc(lead['source_chat']) or '—'}"
        + (f" · <code>{esc(lead['source_ref'])}</code>" if lead.get("source_ref") else ""),
        f"Нашёл аккаунт: {lead['found_by'] or '—'}",
        f"Статус: {STATE_ICON.get(lead['state'], '•')} "
        f"{esc(STATE_LABELS.get(lead['state'], lead['state']))}",
        f"Пишет аккаунт: {esc(acc_line)}",
        f"Создан: {fmt_time(lead['created_at'])} · обновлён: {fmt_time(lead['updated_at'])}",
        f"Ответов: {lead['answers']} · догревов: {lead['followups']} · попыток: {lead['attempts']}",
    ]
    if lead["review_status"]:
        lines.append(f"Отзыв: {esc(lead['review_status'])}")
    if lead["state"] == "sent" and lead["next_action_at"]:
        lines.append(f"Следующее действие: {fmt_time(lead['next_action_at'])}")

    invites = ctx.db.invites_for_lead(lead_id)
    if invites:
        lines.append("")
        lines.append("<b>Инвайты:</b>")
        for invite in invites[:3]:
            mark = "✅" if invite["used_at"] else ("♻️" if invite["revoked"] else "🔗")
            lines.append(
                f"{mark} {esc(invite['name'])} · {fmt_time(invite['created_at'])}"
            )
            lines.append(f"   {esc(invite['link'])}")

    messages = ctx.db.messages(lead_id, limit=6)
    if messages:
        lines.append("")
        lines.append("<b>Переписка</b> (последние):")
        for msg in reversed(messages):
            arrow = "←" if msg["direction"] == "in" else "→"
            lines.append(f"{fmt_time(msg['ts'])} {arrow} {esc(short(msg['text'], 300))}")

    rows = []
    if lead["state"] in ("joined", "review"):
        rows.append([btn("⭐ Отзыв получен", f"lead:review:{lead_id}:{flt}:{page}")])
    else:
        rows.append([btn("⭐ Отметить отзыв", f"lead:review:{lead_id}:{flt}:{page}")])
    rows.append([btn("✉️ Написать вручную", f"lead:msg:{lead_id}:{flt}:{page}")])
    rows.append([btn("↩️ Вернуть в очередь", f"lead:req:{lead_id}:{flt}:{page}")])
    rows.append([btn("🙅 Закрыть", f"lead:close:{lead_id}:{flt}:{page}"),
                 btn("🚫 В ЧС", f"lead:bl:{lead_id}:{flt}:{page}")])
    if lead["username"]:
        rows.append([btn("Открыть диалог", "", url=f"https://t.me/{lead['username']}")])
    rows.append([btn("‹ Назад", f"leads:{flt}:{page}")])
    return "\n".join(lines), kb(rows)


def _parse(cb) -> tuple[str, int, str, int]:
    parts = cb.data.split(":")
    action = parts[1]
    lead_id = int(parts[2])
    flt = parts[3] if len(parts) > 3 else "all"
    page = int(parts[4]) if len(parts) > 4 and parts[4].isdigit() else 0
    return action, lead_id, flt, page


def blacklist_view(ctx) -> tuple[str, object]:
    rows = ctx.db.blacklisted()
    lines = [f"<b>🚫 Чёрный список</b> · {len(rows)}", LINE]
    if not rows:
        lines.append("Пусто.")
    for contact in rows[:20]:
        name = contact["first_name"] or (
            f"@{contact['username']}" if contact["username"] else str(contact["tg_id"])
        )
        lines.append(
            f"<code>{contact['id']}</code> {esc(name)} · {esc(contact['blacklist_reason']) or '—'}"
        )

    markup_rows = []
    for contact in rows[:20]:
        markup_rows.append([
            btn(
                f"↩️ {short(contact['first_name'] or contact['username'] or contact['tg_id'], 24)}",
                f"unbl:{contact['id']}",
            )
        ])
    markup_rows.append([btn("‹ Назад", "home")])
    return "\n".join(lines), kb(markup_rows)


def register(router: Router, ctx) -> None:
    @router.callback_query(F.data.startswith("leads:"))
    async def leads(cb: CallbackQuery):
        parts = cb.data.split(":")
        flt = parts[1] if len(parts) > 1 else "live"
        page = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 0
        await show(cb, leads_text(ctx, flt, page), leads_kb(ctx, flt, page))
        await cb.answer()

    @router.callback_query(F.data.startswith("lead:"))
    async def lead_action(cb: CallbackQuery, state: FSMContext):
        action, lead_id, flt, page = _parse(cb)
        lead = ctx.db.lead(lead_id)
        if not lead:
            await cb.answer("Лид не найден", show_alert=True)
            return

        if action == "review":
            ctx.db.update_lead(
                lead_id, state="review", review_status="получен",
                next_action_at=0,
            )
            ctx.db.add_event(lead_id, "review")
            text, markup = lead_view(ctx, lead_id, flt, page)
            await show(cb, text, markup)
            await cb.answer("Отзыв отмечен")
            await ctx.notify(
                f"<b>⭐ Отзыв отмечен</b>\n"
                f"{esc(_contact_name(lead))} · <code>{lead['tg_id']}</code>"
            )

        elif action == "msg":
            await ask(
                cb, state,
                f"Что отправить лиду {lead_id} ({esc(_contact_name(lead))})?\n"
                "Уйдёт с аккаунта, который с ним переписывается.\n"
                "Отмена: /cancel",
                "lead_msg", lead=lead_id, flt=flt, page=page,
            )

        elif action == "req":
            ctx.db.update_lead(
                lead_id, state="new", account_id=0, step=0, followups=0,
                attempts=0, next_action_at=0,
            )
            ctx.db.add_event(lead_id, "requeued")
            text, markup = lead_view(ctx, lead_id, flt, page)
            await show(cb, text, markup)
            await cb.answer("В очереди")

        elif action == "close":
            ctx.db.update_lead(lead_id, state="dead", next_action_at=0)
            ctx.db.add_event(lead_id, "closed_manual")
            text, markup = lead_view(ctx, lead_id, flt, page)
            await show(cb, text, markup)
            await cb.answer("Закрыт")

        elif action == "bl":
            ctx.db.blacklist_contact(lead["contact_id"], "вручную")
            ctx.db.update_lead(lead_id, state="stopped", next_action_at=0)
            ctx.db.add_event(lead_id, "blacklisted")
            text, markup = lead_view(ctx, lead_id, flt, page)
            await show(cb, text, markup)
            await cb.answer("В чёрном списке")

        else:
            text, markup = lead_view(ctx, lead_id, flt, page)
            await show(cb, text, markup)
            await cb.answer()

    # ---------- чёрный список ----------

    @router.callback_query(F.data == "bl")
    async def blacklist(cb: CallbackQuery):
        text, markup = blacklist_view(ctx)
        await show(cb, text, markup)
        await cb.answer()

    @router.callback_query(F.data.startswith("unbl:"))
    async def unblock(cb: CallbackQuery):
        contact_id = int(cb.data.split(":")[1])
        ctx.db.unblacklist_contact(contact_id)
        text, markup = blacklist_view(ctx)
        await show(cb, text, markup)
        await cb.answer("Убран из ЧС")

    # ---------- ручное сообщение ----------

    @router.message(Flow.value, Kind("lead_msg"))
    async def lead_message(message: Message, state: FSMContext):
        data = await state.get_data()
        if data.get("kind") != "lead_msg":
            return
        lead_id = int(data.get("lead") or 0)
        lead = ctx.db.lead(lead_id)
        if not lead:
            await message.answer("Лид не найден.")
            await state.clear()
            return

        text = (message.text or "").strip()
        if not text:
            await message.answer("Пустое сообщение. Напиши текст или /cancel.")
            return

        slot = int(lead["account_id"] or 0)
        if not slot:
            accounts = ctx.db.accounts()
            candidates = [
                a for a in accounts
                if a["team"] == lead["campaign"]
                and int(a["id"]) != int(lead["found_by"] or 0)
            ] or [a for a in accounts if a["team"] == lead["campaign"]]
            slot = int(candidates[0]["id"]) if candidates else 0
        if not slot:
            await message.answer("Нет аккаунта для этой кампании.")
            await state.clear()
            return

        try:
            await send_dm(ctx, slot, lead["tg_id"], text, lead_id=lead_id)
        except Exception as exc:
            await message.answer(f"Не ушло: {esc(type(exc).__name__)}: {esc(str(exc)[:200])}")
            return

        ctx.db.update_lead(lead_id, last_msg_at=time.time())
        if lead["state"] in ("new", "dead"):
            hours = float(ctx.setting("followup_hours", 48) or 0)
            ctx.db.update_lead(
                lead_id, state="sent", account_id=slot,
                next_action_at=time.time() + hours * 3600,
            )
        ctx.db.add_event(lead_id, "manual_message")
        await state.clear()

        flt = data.get("flt", "all")
        page = int(data.get("page") or 0)
        text_view, markup = lead_view(ctx, lead_id, flt, page)
        await message.answer("Отправлено.\n\n" + text_view, reply_markup=markup)
