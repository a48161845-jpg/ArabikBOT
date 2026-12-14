"""Панель: редактор текстов кампаний."""

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from panel.common import LINE, Kind, ask, back_kb, btn, kb, show
from panel.states import Flow
from texts import KEY_TITLES, campaign_title
from util import esc, short, split_variants


def _ordered_keys(available: dict[str, list[str]]) -> list[str]:
    order = [k for k in KEY_TITLES if k in available]
    order += [k for k in available if k not in KEY_TITLES]
    return order


def texts_view(ctx, slug: str) -> tuple[str, object]:
    available = ctx.db.texts(slug)
    if not available:
        return "Для этой кампании нет текстов.", back_kb("camp")

    keys = _ordered_keys(available)
    lines = [f"<b>📝 Тексты · {esc(campaign_title(slug))}</b>", LINE]
    rows = []
    for key in keys:
        variants = available.get(key) or []
        title = KEY_TITLES.get(key, (key, ""))[0]
        mark = "⚠️" if not variants else f"{len(variants)}"
        lines.append(f"{mark} · {esc(title)}")
        rows.append([btn(f"{title} · {len(variants)}", f"text:view:{slug}:{key}")])

    lines.append("")
    lines.append(
        "<i>Варианты одного шага разделяются строкой из трёх дефисов. "
        "Подстановки: {name}, {chat}, {link}, {project}, {invite}. "
        "Спинтакс: {привет|здравствуй}.</i>"
    )
    rows.append([btn("♻️ Сбросить к заводским", f"text:reset:{slug}"), btn("‹ Назад", f"camp:{slug}")])
    return "\n".join(lines), kb(rows)


def key_view(ctx, slug: str, key: str) -> tuple[str, object]:
    variants = ctx.db.text_variants(slug, key)
    title = KEY_TITLES.get(key, (key, ""))[0]
    hint = KEY_TITLES.get(key, ("", ""))[1]

    lines = [f"<b>{esc(title)}</b> · {esc(campaign_title(slug))}", LINE]
    if hint:
        lines.append(f"<i>{esc(hint)}</i>")
        lines.append("")
    if not variants:
        lines.append("⚠️ Вариантов нет — шаг не отправится.")
    else:
        for i, variant in enumerate(variants, start=1):
            lines.append(f"<b>{i}.</b> {esc(variant)}")
            lines.append("")

    rows = [
        [btn("✏️ Заменить всё", f"text:set:{slug}:{key}")],
        [btn("➕ Добавить вариант", f"text:add:{slug}:{key}")],
    ]
    if len(variants) > 1:
        chunk: list = []
        for i in range(1, len(variants) + 1):
            chunk.append(btn(f"🗑 {i}", f"text:del:{slug}:{key}:{i - 1}"))
            if len(chunk) == 5:
                rows.append(chunk)
                chunk = []
        if chunk:
            rows.append(chunk)
    rows.append([btn("‹ Назад", f"texts:{slug}")])

    text = "\n".join(lines)
    if len(text) > 3900:
        text = text[:3900] + "\n…"
    return text, kb(rows)


def _split(raw: str) -> list[str]:
    parts = split_variants(raw)
    return [p for p in parts if p.strip()]


def register(router: Router, ctx) -> None:
    @router.callback_query(F.data.startswith("texts:"))
    async def texts_list(cb: CallbackQuery):
        slug = cb.data.split(":")[1]
        text, markup = texts_view(ctx, slug)
        await show(cb, text, markup)
        await cb.answer()

    @router.callback_query(F.data.startswith("text:"))
    async def text_action(cb: CallbackQuery, state: FSMContext):
        parts = cb.data.split(":")
        action = parts[1]

        if action == "reset":
            slug = parts[2]
            from texts import DEFAULT_TEXTS

            for key, variants in (DEFAULT_TEXTS.get(slug) or {}).items():
                ctx.db.set_texts(slug, key, variants)
            text, markup = texts_view(ctx, slug)
            await show(cb, text, markup)
            await cb.answer("Тексты сброшены")
            return

        if len(parts) < 4:
            await cb.answer()
            return

        slug, key = parts[2], parts[3]

        if action == "set":
            current = ctx.db.text_variants(slug, key)
            sample = "\n---\n".join(current) if current else ""
            prompt = (
                f"Пришли новый текст для шага «{KEY_TITLES.get(key, (key, ''))[0]}».\n\n"
                "Несколько вариантов разделяй строкой из трёх дефисов:\n"
                "вариант 1\n---\nвариант 2\n\n"
                "Отмена: /cancel"
            )
            if sample:
                prompt += f"\n\nСейчас:\n{esc(sample[:2500])}"
            await ask(cb, state, prompt, "text_replace", slug=slug, key=key)

        elif action == "add":
            await ask(
                cb, state,
                f"Пришли ещё один вариант для «{KEY_TITLES.get(key, (key, ''))[0]}».\n"
                "Отмена: /cancel",
                "text_append", slug=slug, key=key,
            )

        elif action == "del":
            if len(parts) < 5 or not parts[4].isdigit():
                await cb.answer()
                return
            index = int(parts[4])
            variants = ctx.db.text_variants(slug, key)
            if 0 <= index < len(variants):
                variants.pop(index)
                ctx.db.set_texts(slug, key, variants)
            text, markup = key_view(ctx, slug, key)
            await show(cb, text, markup)
            await cb.answer("Удалено")

        else:
            text, markup = key_view(ctx, slug, key)
            await show(cb, text, markup)
            await cb.answer()

    @router.message(Flow.value, Kind("text_replace", "text_append"))
    async def text_value(message: Message, state: FSMContext):
        data = await state.get_data()
        kind = data.get("kind")
        if not kind or not str(kind).startswith("text_"):
            return

        slug = data.get("slug", "")
        key = data.get("key", "")
        raw = (message.text or "").strip()
        if not raw:
            await message.answer("Пустой текст. Пришли вариант или /cancel.")
            return

        variants = _split(raw)
        if not variants:
            await message.answer("Не вижу текста. Пришли вариант или /cancel.")
            return

        if kind == "text_replace":
            ctx.db.set_texts(slug, key, variants)
            saved = f"Заменено вариантов: {len(variants)}."
        elif kind == "text_append":
            current = ctx.db.text_variants(slug, key)
            current.extend(variants)
            ctx.db.set_texts(slug, key, current)
            saved = f"Добавлено. Всего вариантов: {len(current)}."
        else:
            await state.clear()
            return

        await state.clear()
        text, markup = key_view(ctx, slug, key)
        await message.answer(
            f"{saved}\n\n<b>Предпросмотр:</b>\n{esc(short(variants[0], 500))}\n\n{text}",
            reply_markup=markup,
        )
