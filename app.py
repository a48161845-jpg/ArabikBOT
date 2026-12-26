"""Сборка приложения: бот, диспетчер, фоновые задачи."""

import asyncio
import logging

from aiogram import Bot, Dispatcher, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BotCommand

from core.accounts import AccountPool, MissingCredentials
from core.collector import CollectorLoop
from core.context import Ctx
from core.invites import InviteManager
from core.queue import SenderLoop
from core.scenarios import Scenarios
from core.watchdog import Watchdog
from panel import accounts as panel_accounts
from panel import campaigns as panel_campaigns
from panel import chats as panel_chats
from panel import leads as panel_leads
from panel import settings as panel_settings
from panel import start as panel_start
from panel import stats as panel_stats
from panel import texts as panel_texts
from panel.common import AdminMiddleware

log = logging.getLogger("outreach.app")

COMMANDS = [
    BotCommand(command="start", description="Панель"),
    BotCommand(command="help", description="Как это работает"),
    BotCommand(command="id", description="Мой Telegram ID"),
    BotCommand(command="cancel", description="Отменить ввод"),
    BotCommand(command="lead", description="Открыть лид по номеру"),
    BotCommand(command="texts", description="Тексты кампаний"),
]


def build(cfg: dict, db, token: str) -> tuple[Bot, Dispatcher, Ctx]:
    bot = Bot(
        token=token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    ctx = Ctx(cfg=cfg, db=db, bot=bot, admin_ids=list(cfg.get("admin_ids") or []))

    scenarios = Scenarios(ctx)
    ctx.pool = AccountPool(ctx, scenarios.on_message)
    ctx.invites = InviteManager(ctx)
    ctx.sender = SenderLoop(ctx)
    ctx.collector = CollectorLoop(ctx)
    ctx.watchdog = Watchdog(ctx)
    ctx.scenarios = scenarios

    dp = Dispatcher(storage=MemoryStorage())

    group_router = Router(name="group")
    _register_group(group_router, ctx)

    panel_router = Router(name="panel")
    panel_router.message.middleware(AdminMiddleware(ctx))
    panel_router.callback_query.middleware(AdminMiddleware(ctx))

    panel_start.register(panel_router, ctx)
    panel_campaigns.register(panel_router, ctx)
    panel_accounts.register(panel_router, ctx)
    panel_texts.register(panel_router, ctx)
    panel_chats.register(panel_router, ctx)
    panel_leads.register(panel_router, ctx)
    panel_settings.register(panel_router, ctx)
    panel_stats.register(panel_router, ctx)

    dp.include_router(group_router)
    dp.include_router(panel_router)

    dp.startup.register(_make_startup(ctx))
    dp.shutdown.register(_make_shutdown(ctx))
    return bot, dp, ctx


def _register_group(router: Router, ctx) -> None:
    from aiogram import F

    @router.chat_member(F.chat.type.in_({"group", "supergroup"}))
    async def on_member(update):
        try:
            await ctx.invites.handle_member(update)
        except Exception:
            log.exception("не обработал вход в группу")

    @router.chat_join_request(F.chat.type.in_({"group", "supergroup"}))
    async def on_join_request(update):
        try:
            await ctx.invites.handle_join_request(update)
        except Exception:
            log.exception("не обработал заявку в группу")


def _make_startup(ctx: Ctx):
    async def startup(bot: Bot) -> None:
        try:
            await bot.set_my_commands(COMMANDS)
        except Exception as exc:
            log.warning("не удалось задать команды: %s", exc)

        try:
            await ctx.pool.start()
        except MissingCredentials as exc:
            log.warning("аккаунты не подключены: %s", exc)
        except Exception:
            log.exception("ошибка запуска пула аккаунтов")

        ctx.tasks = [
            asyncio.create_task(ctx.sender.run(), name="sender"),
            asyncio.create_task(ctx.collector.run(), name="collector"),
            asyncio.create_task(ctx.watchdog.run(), name="watchdog"),
        ]

        ready = sum(1 for a in ctx.db.accounts() if ctx.pool.ready(a["id"]))
        if ctx.admin_ids:
            await ctx.notify(
                "<b>Бот запущен</b>\n"
                f"Аккаунтов на связи: {ready}/4\n"
                f"Очередь: {ctx.db.queue_len()}"
            )
        log.info("бот запущен, аккаунтов на связи: %s", ready)

    return startup


def _make_shutdown(ctx: Ctx):
    async def shutdown(bot: Bot) -> None:
        for loop in (ctx.sender, ctx.collector, ctx.watchdog):
            try:
                loop.stop()
            except Exception:
                pass
        for task in ctx.tasks:
            task.cancel()
        for task in ctx.tasks:
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass
        ctx.tasks.clear()

        for session in list(ctx.login_sessions.values()):
            client = session.get("client")
            if client is not None:
                try:
                    await client.disconnect()
                except Exception:
                    pass
        ctx.login_sessions.clear()

        try:
            await ctx.pool.stop()
        except Exception:
            pass
        ctx.db.close()
        log.info("бот остановлен")

    return shutdown
