"""Конфигурация запуска: токен бота, админы, путь к базе.

Всё остальное (API ID/HASH, лимиты, тексты, кампании) хранится в базе
и правится прямо в боте.
"""

import json
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.json"

DEFAULTS = {
    "bot_token": "",
    "admin_ids": [],
    "db_path": "outreach.db",
}


def load_env_file(path: Path = BASE_DIR / ".env") -> None:
    """Простой .env без зависимостей: KEY=VALUE, строки с # игнорируются."""
    if not path.exists():
        return
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except Exception:
        return
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        if key.startswith("export "):
            key = key[len("export "):].strip()
        value = value.strip().strip('"').strip("'")
        if key and value and not os.getenv(key):
            os.environ[key] = value


def load_config() -> dict:
    load_env_file()
    cfg = dict(DEFAULTS)
    cfg["admin_ids"] = []
    if CONFIG_PATH.exists():
        try:
            data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                cfg.update(data)
        except Exception:
            pass

    env_token = os.getenv("BOT_TOKEN", "").strip()
    if env_token:
        cfg["bot_token"] = env_token

    env_admins = os.getenv("ADMIN_IDS", "").strip()
    if env_admins:
        ids = set(int(x) for x in cfg.get("admin_ids", []) if str(x).isdigit())
        for chunk in env_admins.replace(";", ",").split(","):
            chunk = chunk.strip()
            if chunk.isdigit():
                ids.add(int(chunk))
        cfg["admin_ids"] = sorted(ids)

    cfg["admin_ids"] = sorted(set(int(x) for x in cfg.get("admin_ids", []) if str(x).isdigit()))
    return cfg


def save_config(cfg: dict) -> None:
    clean = {
        "bot_token": cfg.get("bot_token", ""),
        "admin_ids": sorted(set(int(x) for x in cfg.get("admin_ids", []))),
        "db_path": cfg.get("db_path", "outreach.db"),
    }
    CONFIG_PATH.write_text(json.dumps(clean, ensure_ascii=False, indent=2), encoding="utf-8")


def resolve_token(cfg: dict) -> str:
    token = (cfg.get("bot_token") or "").strip()
    if token:
        return token

    print("\nТокен бота не задан.")
    print("Получи его у @BotFather и вставь сюда. Он сохранится в config.json.")
    try:
        token = input("BOT_TOKEN: ").strip()
    except (EOFError, KeyboardInterrupt):
        raise SystemExit("Без токена бот не запустится.")

    if not token:
        raise SystemExit("Пустой токен. Бот не запустится.")
    cfg["bot_token"] = token
    save_config(cfg)
    print("Токен сохранён.\n")
    return token
