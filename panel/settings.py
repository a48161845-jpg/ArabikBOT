"""Панель: настройки, API, лимиты, админы."""

import time

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from config import save_config
from panel.common import LINE, Kind, ask, btn, kb, show
from panel.states import Flow
from util import esc, short

INT_RULES = {
    "dedupe_days": (1, 365, "Сколько дней человек не получает повторное сообщение"),
    "followup_hours": (1, 720, "Через сколько часов догрев, если молчит"),
    "after_link_hours": (1, 720, "Через сколько часов спросить «получилось?»"),
    "invite_ttl_days": (1, 30, "Сколько дней живёт личная ссылка в группу"),
    "scan_days": (1, 90, "За сколько дней читать историю чата"),
    "scan_limit": (10, 1000, "Сколько последних сообщений смотреть"),
    "scan_interval_min": (5, 1440, "Минут между сканами одного чата"),
}

TOGGLES = {
    "warmup_enabled": "Прогрев аккаунтов (3→20 в день)",
    "auto_approve_join": "Автопринятие заявок в группу",
    "typing_pause": "Пауза «печатает…» перед отправкой",
}

TITLES = {
    "api_id": "API ID",
    "api_hash": "API HASH",
    "bot_token": "Токен бота",
    "dedupe_days": "Антиспам-пауза, дней",
    "followup_hours": "Догрев, часов",
    "after_link_hours": "Вопрос после ссылки, часов",
    "invite_ttl_days": "Срок инвайта, дней",
    "scan_days": "Глубина скана, дней",
    "scan_limit": "Сообщений на скан",
    "scan_interval_min": "Интервал скана, минут",
}


def _mask(value: str) -> str:
    value = str(value or "")
    if not value:
        return "не задано"
    if len(value) <= 8:
        return value[:2] + "…"
    return value[:6] + "…" + value[-4:]


def _gap(settings: dict, key: str) -> str:
    lo = settings.get(f"{key}_min", "")
    hi = settings.get(f"{key}_max", "")
    return f"{lo}–{hi} сек"


def settings_text(ctx) -> str:
    settings = ctx.db.all_settings()
    accounts = ctx.db.accounts()
    ready = sum(1 for a in accounts if a["status"] == "ok")
    env_api = not (settings.get("api_id") and settings.get("api_hash"))
    api_ok = ctx.pool.has_credentials()
    if api_ok:
        api_note = "✅ заданы (.env)" if env_api else "✅ заданы"
    else:
        api_note = "⚠️ не заданы"

    group = ctx.db.campaign("reviews") or {}
    lines = [
        "<b>⚙️ Настройки</b>",
        LINE,
        f"API: {api_note}",
        f"Токен: {'✅ есть' if ctx.cfg.get('bot_token') else '⚠️ нет'}",
        f"Аккаунты: {ready}/4 подключены",
        f"Gap между сообщениями аккаунта: {_gap(settings, 'account_gap')}",
        f"Gap между любыми отправками: {_gap(settings, 'global_gap')}",
        f"Антиспам-пауза: {settings.get('dedupe_days')} дн.",
        f"Догрев: {settings.get('followup_hours')} ч · после ссылки: {settings.get('after_link_hours')} ч",
        f"Инвайт живёт: {settings.get('invite_ttl_days')} дн.",
        f"Скан: {settings.get('scan_days')} дн. · {settings.get('scan_limit')} сообщ. · "
        f"каждые {settings.get('scan_interval_min')} мин.",
        f"Группа: {'✅ ' + esc(group.get('group_title') or '') if group.get('group_id') else '⚠️ не задана'}",
    ]

    until = float(settings.get("throttle_until") or 0)
    if until > time.time():
        factor = float(settings.get("throttle_factor") or 0.5)
        left = int((until - time.time()) / 3600) + 1
        lines.append(
            f"🚧 Тормоз после ограничения: лимиты ×{factor:g}, ещё ~{left} ч"
        )

    lines += [
        "",
        f"Админы: {', '.join(str(x) for x in ctx.admin_ids) or '—'}",
    ]
    return "\n".join(lines)


def settings_kb(ctx):
    settings = ctx.db.all_settings()
    have_api = ctx.pool.has_credentials()
    api_id_label = settings.get("api_id") or ("из .env" if have_api else "—")
    raw_hash = settings.get("api_hash") or ""
    api_hash_label = _mask(raw_hash) if raw_hash else ("из .env" if have_api else "—")
    rows = [
        [btn(f"🔑 API ID · {api_id_label}", "set:edit:api_id")],
        [btn(f"🔐 API HASH · {api_hash_label}", "set:edit:api_hash")],
        [btn(f"🤖 Токен · {_mask(ctx.cfg.get('bot_token'))}", "set:edit:bot_token")],
        [btn(f"🛡 Антиспам · {settings.get('dedupe_days')} дн.", "set:edit:dedupe_days"),
         btn(f"⏱ Догрев · {settings.get('followup_hours')} ч", "set:edit:followup_hours")],
        [btn(f"🔗 После ссылки · {settings.get('after_link_hours')} ч", "set:edit:after_link_hours")],
        [btn(f"🎟 Инвайт · {settings.get('invite_ttl_days')} дн.", "set:edit:invite_ttl_days")],
        [btn(f"📥 Скан · {settings.get('scan_days')} дн.", "set:edit:scan_days"),
         btn(f"· {settings.get('scan_limit')} сообщ.", "set:edit:scan_limit")],
        [btn(f"⏳ Интервал · {settings.get('scan_interval_min')} мин.", "set:edit:scan_interval_min")],
        [btn(f"🕳 Gap аккаунта · {_gap(settings, 'account_gap')}", "set:gap:account_gap"),
         btn(f"🌐 Gap общий · {_gap(settings, 'global_gap')}", "set:gap:global_gap")],
    ]
    toggle_rows = []
    for key, title in TOGGLES.items():
        mark = "✅" if settings.get(key) else "⚪"
        tglk = key
        toggle_rows.append(btn(f"{mark} {short(title, 30)}", f"set:toggle:{tglk}"))
    rows += [[row] for row in toggle_rows]
    rows.append([btn("👤 Добавить админа", "set:admin")])
    rows.append([btn("♻️ Снять тормоз", "set:unthrottle"), btn("‹ Назад", "home")])
    return kb(rows)


def register(router: Router, ctx) -> None:
    @router.callback_query(F.data == "set")
    async def settings(cb: CallbackQuery):
        await show(cb, settings_text(ctx), settings_kb(ctx))
        await cb.answer()

    @router.callback_query(F.data.startswith("set:"))
    async def setting_action(cb: CallbackQuery, state: FSMContext):
        parts = cb.data.split(":")
        action = parts[1]
        key = parts[2] if len(parts) > 2 else ""

        if action == "edit":
            if key == "bot_token":
                await ask(
                    cb, state,
                    "Пришли новый токен от @BotFather.\n"
                    "Он сохранится в config.json, бот попросит перезапуск.\n"
                    "Отмена: /cancel",
                    "setting", key=key,
                )
            elif key in ("api_id", "api_hash"):
                hint = (
                    "Пришли API ID (число с my.telegram.org)."
                    if key == "api_id"
                    else "Пришли API HASH (32 символа с my.telegram.org)."
                )
                await ask(
                    cb, state,
                    f"{hint}\nПосле изменения аккаунты нужно переподключить.\nОтмена: /cancel",
                    "setting", key=key,
                )
            else:
                title = TITLES.get(key, key)
                hint = INT_RULES.get(key, (0, 0, ""))[2]
                await ask(
                    cb, state,
                    f"{title}\n{hint}.\nПришли число.\nОтмена: /cancel",
                    "setting", key=key,
                )

        elif action == "gap":
            hint = (
                "Пришли диапазон паузы между сообщениями одного аккаунта, "
                "в секундах: 90-300"
                if key == "account_gap"
                else "Пришли диапазон паузы между любыми двумя отправками, "
                     "в секундах: 20-60"
            )
            await ask(cb, state, f"{hint}\nОтмена: /cancel", "gap", key=key)

        elif action == "toggle":
            current = bool(ctx.db.get_setting(key, 1))
            ctx.db.set_setting(key, 0 if current else 1)
            await show(cb, settings_text(ctx), settings_kb(ctx))
            await cb.answer("Включено" if not current else "Выключено")

        elif action == "admin":
            await ask(
                cb, state,
                "Пришли числовой Telegram ID нового админа.\n"
                "Свой ID можно узнать командой /id.\nОтмена: /cancel",
                "admin_add",
            )

        elif action == "unthrottle":
            ctx.db.set_setting("throttle_until", 0)
            ctx.db.set_setting("throttle_factor", 1)
            await show(cb, settings_text(ctx), settings_kb(ctx))
            await cb.answer("Тормоз снят")

        else:
            await cb.answer()

    @router.message(Flow.value, Kind("setting", "gap", "admin_add"))
    async def setting_value(message: Message, state: FSMContext):
        data = await state.get_data()
        kind = data.get("kind")
        if kind not in ("setting", "gap", "admin_add"):
            return

        raw = (message.text or "").strip()

        if kind == "admin_add":
            if not raw.isdigit():
                await message.answer("Нужен числовой ID, например 123456789.")
                return
            ctx.add_admin(int(raw))
            await state.clear()
            await message.answer(
                "Админ добавлен.\n\n" + settings_text(ctx), reply_markup=settings_kb(ctx)
            )
            return

        key = data.get("key", "")

        if kind == "gap":
            parsed = _parse_gap(raw)
            if not parsed:
                await message.answer("Не понял. Пример: 90-300")
                return
            lo, hi = parsed
            ctx.db.set_setting(f"{key}_min", lo)
            ctx.db.set_setting(f"{key}_max", hi)
            await state.clear()
            await message.answer(
                "Пауза обновлена.\n\n" + settings_text(ctx), reply_markup=settings_kb(ctx)
            )
            return

        if key == "api_id":
            if not raw.isdigit() or len(raw) < 5:
                await message.answer("API ID — это число, обычно 7–9 цифр.")
                return
            ctx.db.set_setting("api_id", int(raw))
            note = "API ID сохранён. Переподключи аккаунты."

        elif key == "api_hash":
            if len(raw) < 20:
                await message.answer("API HASH — 32 символа. Проверь значение.")
                return
            ctx.db.set_setting("api_hash", raw)
            note = "API HASH сохранён. Переподключи аккаунты."

        elif key == "bot_token":
            if ":" not in raw or len(raw) < 20:
                await message.answer("Это не похоже на токен. Он выглядит как 123456:AA…")
                return
            ctx.cfg["bot_token"] = raw
            save_config(ctx.cfg)
            note = "Токен сохранён в config.json. Перезапусти бота, чтобы он применился."

        elif key in INT_RULES:
            digits = "".join(ch for ch in raw if ch.isdigit())
            lo, hi, _ = INT_RULES[key]
            if not digits:
                await message.answer("Нужно число.")
                return
            value = int(digits)
            if not (lo <= value <= hi):
                await message.answer(f"Допустимо от {lo} до {hi}.")
                return
            ctx.db.set_setting(key, value)
            note = f"{TITLES.get(key, key)}: {value}."

        else:
            await state.clear()
            return

        await state.clear()
        await message.answer(note + "\n\n" + settings_text(ctx), reply_markup=settings_kb(ctx))


def _parse_gap(raw: str) -> tuple[int, int] | None:
    cleaned = raw.replace("—", "-").replace("–", "-").replace(" ", "")
    if "-" not in cleaned:
        if cleaned.isdigit():
            value = max(5, int(cleaned))
            return value, value
        return None
    a, _, b = cleaned.partition("-")
    if not a.isdigit() or not b.isdigit():
        return None
    lo, hi = int(a), int(b)
    if hi < lo:
        lo, hi = hi, lo
    if lo < 5:
        lo = 5
    if hi < lo:
        hi = lo
    return lo, hi
