"""Точка входа: запуск бота и панели.

    python main.py

Токен берётся из config.json или запрашивается в консоли при первом запуске.
Всё остальное настраивается в самом боте.
"""

import asyncio
import logging
import sys
from logging.handlers import RotatingFileHandler

from aiogram.exceptions import TelegramUnauthorizedError

from app import build
from config import BASE_DIR, load_config, resolve_token
from db import DB

log = logging.getLogger("outreach")


def setup_logging() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    logs_dir = BASE_DIR / "logs"
    logs_dir.mkdir(exist_ok=True)

    formatter = logging.Formatter(
        "%(asctime)s %(levelname)-7s %(name)s: %(message)s", "%d.%m %H:%M:%S"
    )
    root = logging.getLogger()
    root.setLevel(logging.INFO)

    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(formatter)
    root.addHandler(console)

    file_handler = RotatingFileHandler(
        logs_dir / "bot.log", maxBytes=3_000_000, backupCount=5, encoding="utf-8"
    )
    file_handler.setFormatter(formatter)
    root.addHandler(file_handler)

    logging.getLogger("aiogram").setLevel(logging.WARNING)
    logging.getLogger("telethon").setLevel(logging.WARNING)
    logging.getLogger("telethon.network").setLevel(logging.ERROR)


async def amain() -> None:
    cfg = load_config()
    token = resolve_token(cfg)

    db = DB(cfg.get("db_path") or "outreach.db")
    db.init()

    bot, dp, ctx = build(cfg, db, token)

    try:
        await dp.start_polling(
            bot, allowed_updates=dp.resolve_used_update_types()
        )
    finally:
        try:
            await bot.session.close()
        except Exception:
            pass


def main() -> None:
    setup_logging()
    try:
        asyncio.run(amain())
    except TelegramUnauthorizedError:
        print("\nTelegram отклонил токен. Проверь config.json или /id у @BotFather.")
    except KeyboardInterrupt:
        print("\nОстановлено вручную.")
    except Exception:
        log.exception("бот упал")
        raise


if __name__ == "__main__":
    main()
