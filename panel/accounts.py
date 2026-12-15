"""Панель: аккаунты и вход по номеру/QR."""

import asyncio
import io
import logging
import re

from aiogram import Router, F
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from core.accounts import MissingCredentials
from core.limits import settings_cap
from core.spambot import check_spam
from panel.common import LINE, STATUS_ICON, back_kb, btn, kb, show
from panel.states import Flow
from util import esc, fmt_time, now, short

log = logging.getLogger("outreach.panel.accounts")

TEAM_TITLE = {"tiksaves": "TikSaves", "reviews": "Отзывы"}


def _warmup_day(acc: dict) -> int:
    first = float(acc.get("first_sent_at") or 0)
    return int((now() - first) / 86400) if first else 0


def _team_note(team: str) -> str:
    if team == "tiksaves":
        return "в TikTok-чатах · сам пишет по кампании «Отзывы»"
    return "в чатах про подработку · сам пишет по кампании «TikSaves»"


def accounts_text(ctx) -> str:
    settings = ctx.db.all_settings()
    rows = []
    for acc in ctx.db.accounts():
        cap = settings_cap(acc, settings, now())
        icon = STATUS_ICON.get(acc["status"], "⚪")
        who = " ".join(
            x for x in (
                f"@{esc(acc['username'])}" if acc["username"] else "",
                esc(acc["phone"]),
            ) if x
        ) or "не авторизован"
        rows.append(
            f"{icon} <b>{acc['id']}</b> · {who}\n"
            f"   {TEAM_TITLE.get(acc['team'], acc['team'])} · {acc['sent_today']}/{cap}"
            + (f" · {esc(short(acc['error'], 40))}" if acc["error"] else "")
        )
    if not rows:
        rows.append("Нет аккаунтов. Добавь в базе или перезапусти бота.")
    return "<b>👤 Аккаунты</b>\n" + LINE + "\n" + "\n".join(rows)


def accounts_kb(ctx):
    rows = []
    line = []
    for acc in ctx.db.accounts():
        icon = STATUS_ICON.get(acc["status"], "⚪")
        line.append(btn(f"{icon} {acc['id']}", f"acc:{acc['id']}"))
        if len(line) == 4:
            rows.append(line)
            line = []
    if line:
        rows.append(line)
    rows.append([btn("‹ Назад", "home")])
    return kb(rows)


def account_view(ctx, slot: int) -> tuple[str, object]:
    acc = ctx.db.account(slot)
    if not acc:
        return "Аккаунт не найден", back_kb("acc")
    cap = settings_cap(acc, ctx.db.all_settings(), now())
    status = STATUS_ICON.get(acc["status"], "⚪") + " " + acc["status"]
    lines = [
        f"<b>Аккаунт {slot}</b>",
        LINE,
        f"Статус: {status}",
        f"Телефон: {esc(acc['phone']) or '—'}",
        f"Юзернейм: @{esc(acc['username'])}" if acc["username"] else "Юзернейм: —",
        f"Имя: {esc(acc['first_name']) or '—'}",
        f"Команда: <b>{TEAM_TITLE.get(acc['team'], acc['team'])}</b>",
        f"<i>{_team_note(acc['team'])}</i>",
        f"Сегодня: <b>{acc['sent_today']}/{cap}</b>",
        f"Лимит: {acc['daily_cap']} · прогрев: {_warmup_day(acc)} дн.",
        f"SpamBot: {esc(acc['spam_status']) or 'не проверялся'} "
        f"({fmt_time(acc['spam_checked_at'])})",
    ]
    if acc["error"]:
        lines.append(f"Ошибка: {esc(short(acc['error'], 120))}")

    rows = [
        [btn("🔑 Войти по номеру", f"acc:login:{slot}"), btn("📱 QR", f"acc:qr:{slot}")],
        [btn("🔄 Переподключить", f"acc:resume:{slot}"), btn("🚪 Выйти", f"acc:logout:{slot}")],
        [btn(f"👥 {TEAM_TITLE.get(acc['team'], acc['team'])}", f"acc:team:{slot}")],
        [btn("➖", f"acc:cap-:{slot}"), btn(f"Лимит {acc['daily_cap']}", "noop"),
         btn("➕", f"acc:cap+:{slot}")],
        [btn("🔍 Проверить SpamBot", f"acc:spam:{slot}"), btn("♻️ Сброс прогрева", f"acc:warm:{slot}")],
        [btn("🗑 Удалить сессию", f"acc:del:{slot}"), btn("‹ Назад", "acc")],
    ]
    return "\n".join(lines), kb(rows)


def _norm_phone(text: str) -> str:
    digits = re.sub(r"[^\d+]", "", text or "")
    if not digits:
        return ""
    if digits.startswith("+"):
        body = digits[1:]
        return "+" + body if body.isdigit() and body else ""
    if digits.startswith("00") and len(digits) > 8:
        return "+" + digits[2:]
    if len(digits) == 11 and digits.startswith("8"):
        return "+7" + digits[1:]
    if len(digits) == 10:
        return "+7" + digits
    return "+" + digits


async def _finish_login(ctx, message: Message, state: FSMContext, slot: int) -> None:
    session = ctx.login_sessions.pop(slot, None)
    client = session.get("client") if session else None
    if client is None:
        await message.answer("Сессия входа потерялась, начни заново: Аккаунты → Войти.")
        await state.clear()
        return
    try:
        await ctx.pool.adopt(slot, client)
    except Exception as exc:
        await message.answer(f"Не удалось подключить аккаунт: {esc(str(exc))}")
        await state.clear()
        return
    await state.clear()
    text, markup = account_view(ctx, slot)
    await message.answer("✅ Аккаунт подключён.\n\n" + text, reply_markup=markup)
    await ctx.notify(f"✅ Аккаунт {slot} подключён")


def register(router: Router, ctx) -> None:
    @router.callback_query(F.data == "acc")
    async def list_accounts(cb: CallbackQuery):
        await show(cb, accounts_text(ctx), accounts_kb(ctx))
        await cb.answer()

    @router.callback_query(F.data.startswith("acc:") & ~F.data.startswith("acc:qr"))
    async def account_action(cb: CallbackQuery, state: FSMContext):
        parts = cb.data.split(":")

        # Кнопка слота и «Отмена» шлют просто acc:<номер> — открываем карточку.
        if len(parts) == 2 and parts[1].isdigit():
            opened = int(parts[1])
            if not ctx.db.account(opened):
                await cb.answer("Нет такого слота", show_alert=True)
                return
            text, markup = account_view(ctx, opened)
            await show(cb, text, markup)
            await cb.answer()
            return

        action = parts[1]
        slot = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 0

        if action == "team" and slot:
            acc = ctx.db.account(slot)
            if acc:
                new_team = "reviews" if acc["team"] == "tiksaves" else "tiksaves"
                ctx.db.update_account(slot, team=new_team)
            text, markup = account_view(ctx, slot)
            await show(cb, text, markup)
            await cb.answer("Команда изменена")

        elif action in ("cap+", "cap-") and slot:
            acc = ctx.db.account(slot)
            if acc:
                delta = 5 if action == "cap+" else -5
                cap = max(0, min(100, int(acc["daily_cap"]) + delta))
                ctx.db.update_account(slot, daily_cap=cap)
            text, markup = account_view(ctx, slot)
            await show(cb, text, markup)
            await cb.answer()

        elif action == "warm" and slot:
            ctx.db.update_account(slot, first_sent_at=0, sent_today=0)
            text, markup = account_view(ctx, slot)
            await show(cb, text, markup)
            await cb.answer("Прогрев сброшен")

        elif action == "spam" and slot:
            await cb.answer("Проверяю…")
            try:
                status, raw = await check_spam(ctx, slot)
            except MissingCredentials as exc:
                await cb.message.answer(esc(str(exc)))
                return
            except Exception as exc:
                await cb.message.answer(f"SpamBot не ответил: {esc(str(exc)[:200])}")
                return
            text, markup = account_view(ctx, slot)
            label = {"free": "свободен", "limited": "ограничен", "unknown": "непонятно", "off": "нет связи"}
            await show(cb, text + f"\n\nSpamBot: <b>{label.get(status, status)}</b>", markup)

        elif action == "logout" and slot:
            await ctx.pool.drop(slot)
            text, markup = account_view(ctx, slot)
            await show(cb, text, markup)
            await cb.answer("Отключён")

        elif action == "resume" and slot:
            await cb.answer("Подключаю…")
            ctx.db.update_account(slot, status="off", error="")
            try:
                ok = await ctx.pool.connect(slot)
            except MissingCredentials as exc:
                await cb.message.answer(esc(str(exc)))
                return
            except Exception as exc:
                await cb.message.answer(f"Не подключился: {esc(str(exc)[:200])}")
                return
            text, markup = account_view(ctx, slot)
            await show(cb, text, markup)
            await cb.answer("Подключён" if ok else "Не авторизован")

        elif action == "del" and slot:
            await show(
                cb,
                f"Удалить файл сессии аккаунта {slot}?\n"
                "Придётся входить по номеру заново. Telegram-сессия на сервере останется.",
                kb([[btn("Да, удалить", f"acc:del2:{slot}"), btn("Отмена", f"acc:{slot}")]]),
            )
            await cb.answer()

        elif action == "del2" and slot:
            await ctx.pool.drop(slot)
            path = ctx.pool.session_path(slot)
            for suffix in (".session", ".session-journal"):
                from pathlib import Path
                p = Path(str(path) + suffix)
                if p.exists():
                    try:
                        p.unlink()
                    except Exception:
                        pass
            ctx.db.update_account(slot, phone="", username="", first_name="", status="off", error="")
            text, markup = account_view(ctx, slot)
            await show(cb, text, markup)
            await cb.answer("Сессия удалена")

        elif action == "login" and slot:
            await cb.answer()
            if ctx.pool.ready(slot):
                await cb.message.answer("Аккаунт уже подключён. Сначала «Выйти», если нужен другой вход.")
                return
            try:
                client = ctx.pool.make_client(slot)
            except MissingCredentials as exc:
                await cb.message.answer(esc(str(exc)))
                return
            await ctx.pool.drop(slot)
            try:
                await client.connect()
            except Exception as exc:
                await cb.message.answer(f"Не удалось подключиться: {esc(str(exc)[:200])}")
                return
            old = ctx.login_sessions.pop(slot, None)
            if old and old.get("client"):
                try:
                    await old["client"].disconnect()
                except Exception:
                    pass
            ctx.login_sessions[slot] = {"client": client}
            await state.set_state(Flow.acc_phone)
            await state.set_data({"slot": slot})
            await cb.message.answer(
                f"Вход в аккаунт {slot}.\nПришли номер телефона в формате +79991234567\n"
                "Отмена: /cancel"
            )

        else:
            await cb.answer()

    @router.message(Flow.acc_phone)
    async def login_phone(message: Message, state: FSMContext):
        data = await state.get_data()
        slot = int(data.get("slot") or 0)
        session = ctx.login_sessions.get(slot)
        if not session:
            await message.answer("Сессия входа потерялась, начни заново.")
            await state.clear()
            return
        phone = _norm_phone(message.text or "")
        if len(phone) < 8:
            await message.answer("Похоже на неверный номер. Пришли в формате +79991234567")
            return
        try:
            sent = await session["client"].send_code_request(phone)
        except Exception as exc:
            await message.answer(f"Не удалось отправить код: {esc(type(exc).__name__)}: {esc(str(exc)[:200])}")
            return
        session["phone"] = phone
        session["hash"] = sent.phone_code_hash
        await state.set_state(Flow.acc_code)
        await message.answer("Код пришёл в Telegram. Пришли его сюда.\nОтмена: /cancel")

    @router.message(Flow.acc_code)
    async def login_code(message: Message, state: FSMContext):
        data = await state.get_data()
        slot = int(data.get("slot") or 0)
        session = ctx.login_sessions.get(slot)
        if not session:
            await message.answer("Сессия входа потерялась, начни заново.")
            await state.clear()
            return
        code = re.sub(r"\D", "", message.text or "")
        try:
            await session["client"].sign_in(
                phone=session["phone"], code=code, phone_code_hash=session["hash"]
            )
        except Exception as exc:
            name = type(exc).__name__
            if "SessionPasswordNeeded" in name:
                await state.set_state(Flow.acc_password)
                await message.answer("Включён пароль 2FA. Пришли пароль.\nОтмена: /cancel")
            elif "PhoneCodeInvalid" in name:
                await message.answer("Код неверный. Попробуй ещё раз.")
            elif "PhoneCodeExpired" in name:
                await message.answer("Код истёк. Начни вход заново: Аккаунты → Войти.")
                await state.clear()
            else:
                await message.answer(f"Ошибка входа: {esc(name)}: {esc(str(exc)[:200])}")
            return
        await _finish_login(ctx, message, state, slot)

    @router.message(Flow.acc_password)
    async def login_password(message: Message, state: FSMContext):
        data = await state.get_data()
        slot = int(data.get("slot") or 0)
        session = ctx.login_sessions.get(slot)
        if not session:
            await message.answer("Сессия входа потерялась, начни заново.")
            await state.clear()
            return
        try:
            await session["client"].sign_in(password=message.text or "")
        except Exception as exc:
            await message.answer(f"Пароль не подошёл: {esc(type(exc).__name__)}")
            return
        await _finish_login(ctx, message, state, slot)

    @router.callback_query(F.data.startswith("acc:qr:"))
    async def qr_start(cb: CallbackQuery):
        slot = int(cb.data.split(":")[2])
        await cb.answer()
        if ctx.pool.ready(slot):
            await cb.message.answer("Аккаунт уже подключён.")
            return
        try:
            client = ctx.pool.make_client(slot)
            await client.connect()
            qr = await client.qr_login()
        except MissingCredentials as exc:
            await cb.message.answer(esc(str(exc)))
            return
        except Exception as exc:
            await cb.message.answer(f"QR не получился: {esc(str(exc)[:200])}")
            return

        await ctx.notify(
            f"<b>QR для аккаунта {slot}</b>\n"
            f"{esc(qr.url)}\n\n"
            "Открой ссылку на телефоне с нужным аккаунтом или отсканируй QR. "
            "Живёт около 2 минут."
        )
        try:
            import qrcode
            img = qrcode.make(qr.url)
            buf = io.BytesIO()
            img.save(buf, format="PNG")
            buf.seek(0)
            from aiogram.types import BufferedInputFile
            for admin_id in ctx.admin_ids:
                try:
                    await ctx.bot.send_photo(admin_id, BufferedInputFile(buf.getvalue(), filename="qr.png"))
                except Exception:
                    pass
        except Exception:
            pass

        asyncio.create_task(_qr_wait(ctx, slot, client, qr))

    @router.callback_query(F.data == "noop")
    async def noop(cb: CallbackQuery):
        await cb.answer()


async def _qr_wait(ctx, slot: int, client, qr) -> None:
    try:
        await qr.wait(timeout=120)
        await ctx.pool.adopt(slot, client)
        await ctx.notify(f"✅ Аккаунт {slot} подключён по QR")
    except asyncio.TimeoutError:
        await ctx.notify(f"QR для аккаунта {slot} истёк. Начни заново.")
        try:
            await client.disconnect()
        except Exception:
            pass
    except Exception as exc:
        name = type(exc).__name__
        if "SessionPasswordNeeded" in name:
            await ctx.notify(
                f"Аккаунт {slot}: нужен пароль 2FA. Войди по номеру: Аккаунты → {slot} → Войти."
            )
        else:
            await ctx.notify(f"QR для аккаунта {slot} не сработал: {esc(name)}")
        try:
            await client.disconnect()
        except Exception:
            pass
