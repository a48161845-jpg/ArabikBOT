"""Панель: статистика и самодиагностика."""

import time

from aiogram import F, Router
from aiogram.types import CallbackQuery

from core.limits import settings_cap
from panel.common import LINE, btn, kb, show
from texts import campaign_title
from util import esc, fmt_num, now


def stats_text(ctx) -> str:
    settings = ctx.db.all_settings()
    events = ctx.db.event_counts(time.time() - 7 * 86400)
    accounts = ctx.db.accounts()

    lines = ["<b>📊 Статистика</b>", LINE, "<b>За 7 дней</b>"]

    total_sent = total_replied = total_links = total_joined = total_reviews = 0
    for slug in ("tiksaves", "reviews"):
        ev = events.get(slug, {})
        sent = ev.get("sent", 0)
        replied = ev.get("replied", 0)
        links = ev.get("link_sent", 0)
        joined = ev.get("joined", 0)
        reviews = ev.get("review", 0)
        total_sent += sent
        total_replied += replied
        total_links += links
        total_joined += joined
        total_reviews += reviews

        lines.append(f"\n<b>{esc(campaign_title(slug))}</b>")
        lines.append(f"первых сообщений: {fmt_num(sent)}")
        lines.append(f"ответов: {fmt_num(replied)}" + _pct(replied, sent))
        lines.append(f"ссылок выдано: {fmt_num(links)}")
        if slug == "reviews":
            lines.append(f"вступили в группу: {fmt_num(joined)}" + _pct(joined, links))
            lines.append(f"отзывов отмечено: {fmt_num(reviews)}")
        lines.append(
            f"отказов: {fmt_num(ev.get('refused', 0))} · "
            f"стоп: {fmt_num(ev.get('stopped', 0))} · "
            f"блок: {fmt_num(ev.get('blocked', 0))}"
        )

    lines.append("")
    lines.append(
        f"<b>Итого:</b> {fmt_num(total_sent)} сообщений · "
        f"{fmt_num(total_replied)} ответов · {fmt_num(total_links)} ссылок"
        + (f" · {fmt_num(total_joined)} в группе" if total_joined else "")
    )

    lines.append("")
    lines.append("<b>Аккаунты</b>")
    for acc in accounts:
        cap = settings_cap(acc, settings, now())
        who = f"@{acc['username']}" if acc["username"] else acc["phone"] or "нет входа"
        icon = {"ok": "✅", "paused": "⏸", "off": "⚪"}.get(acc["status"], "•")
        lines.append(
            f"{icon} {acc['id']} {esc(who)} · {acc['team']} · "
            f"{acc['sent_today']}/{cap}"
        )

    lines.append("")
    lines.append(f"В очереди: <b>{fmt_num(ctx.db.queue_len())}</b> лидов")
    lines.append(f"Контактов в базе: {fmt_num(ctx.db.contacts_count())}")
    lines.append("Проверка SpamBot: 1 аккаунт каждые 12 ч")

    problems = health_problems(ctx)
    lines.append("")
    if problems:
        lines.append("<b>⚠️ Что проверить</b>")
        for problem in problems:
            lines.append("• " + problem)
    else:
        lines.append("✅ Всё настроено, критичных проблем нет.")
    return "\n".join(lines)


def _pct(part: int, whole: int) -> str:
    if not whole:
        return ""
    return f" ({part * 100 // whole}%)"


def health_problems(ctx) -> list[str]:
    problems = []

    if not ctx.pool.has_credentials():
        problems.append("не заданы API ID / API HASH (Настройки)")

    accounts = ctx.db.accounts()
    ready = [a for a in accounts if a["status"] == "ok" and ctx.pool.ready(a["id"])]
    logged = [a for a in accounts if ctx.pool.session_exists(a["id"])]
    if not logged:
        problems.append("ни один аккаунт не авторизован (Аккаунты → Войти)")
    elif len(ready) < len(accounts):
        problems.append(f"подключено {len(ready)} из {len(accounts)} аккаунтов")

    paused = [a["id"] for a in accounts if a["status"] == "paused"]
    if paused:
        problems.append(f"на паузе аккаунты: {', '.join(map(str, paused))}")

    reviews = ctx.db.campaign("reviews") or {}
    if not reviews.get("group_id"):
        problems.append("не задана группа для отзывов (Кампании → Отзывы → Группа)")
    if not (reviews.get("project_link") or "").strip():
        problems.append("не задана ссылка проекта в кампании «Отзывы»")

    for camp in ctx.db.campaigns():
        if not camp["enabled"]:
            continue
        if not ctx.db.text_variants(camp["slug"], "opener"):
            problems.append(f"нет текста «Первое сообщение» в кампании {camp['title']}")
        if camp["slug"] == "reviews" and not (
            ctx.db.text_variants("reviews", "invite")
            and ctx.db.text_variants("reviews", "project")
        ):
            problems.append("в кампании «Отзывы» пустые шаги со ссылками")

    chats = ctx.db.chats()
    if not chats:
        problems.append("нет ни одного чата-источника (Чаты)")
    elif not any(c["enabled"] for c in chats):
        problems.append("все чаты-источники выключены")

    if not ctx.db.campaigns_enabled_count():
        problems.append("обе кампании выключены")

    return problems


def register(router: Router, ctx) -> None:
    @router.callback_query(F.data == "stats")
    async def stats(cb: CallbackQuery):
        await show(
            cb, stats_text(ctx),
            kb([[btn("🔄 Обновить", "stats")], [btn("‹ Назад", "home")]]),
        )
        await cb.answer()
