"""Пул Telethon-клиентов: подключение, вход, обработка входящих."""

import asyncio
import logging
import os
from pathlib import Path

from telethon import TelegramClient, events

from config import BASE_DIR

log = logging.getLogger("outreach.accounts")

SESSIONS_DIR = BASE_DIR / "sessions"


class MissingCredentials(RuntimeError):
    pass


class AccountPool:
    def __init__(self, ctx, on_message):
        self.ctx = ctx
        self.on_message = on_message
        self.clients: dict[int, TelegramClient] = {}
        self._lock = asyncio.Lock()

    # ---------- пути и креды ----------

    @staticmethod
    def session_path(slot: int) -> Path:
        return SESSIONS_DIR / f"acc{int(slot)}"

    def session_exists(self, slot: int) -> bool:
        return Path(str(self.session_path(slot)) + ".session").exists()

    def has_credentials(self) -> bool:
        """API ID/HASH заданы в панели или в .env.

        Панель должна показывать одно и то же состояние, что и пул,
        иначе настройки из .env выглядят как «не заданы».
        """
        try:
            self.credentials()
            return True
        except MissingCredentials:
            return False

    def credentials(self) -> tuple[int, str]:
        api_id = self.ctx.setting("api_id", 0) or os.getenv("API_ID", 0)
        api_hash = self.ctx.setting("api_hash", "") or os.getenv("API_HASH", "")
        try:
            api_id = int(api_id or 0)
        except (TypeError, ValueError):
            api_id = 0
        api_hash = str(api_hash or "").strip()
        if not api_id or not api_hash:
            raise MissingCredentials(
                "Не заданы API ID и API HASH. Настройки -> API ID / API HASH "
                "(получить на my.telegram.org)"
            )
        return api_id, api_hash

    def make_client(self, slot: int) -> TelegramClient:
        api_id, api_hash = self.credentials()
        SESSIONS_DIR.mkdir(parents=True, exist_ok=True)
        return TelegramClient(str(self.session_path(slot)), api_id, api_hash)

    # ---------- запуск ----------

    async def start(self) -> None:
        for acc in self.ctx.db.accounts():
            if not self.session_exists(acc["id"]):
                continue
            try:
                await self.connect(acc["id"])
            except Exception as exc:
                log.warning("аккаунт %s не подключился: %s", acc["id"], exc)
                self.ctx.db.update_account(
                    acc["id"], status="off", error=str(exc)[:200]
                )

    async def stop(self) -> None:
        for slot in list(self.clients):
            try:
                await self.clients[slot].disconnect()
            except Exception:
                pass
        self.clients.clear()

    # ---------- подключение ----------

    async def connect(self, slot: int) -> bool:
        async with self._lock:
            return await self._connect_unlocked(slot)

    async def _connect_unlocked(self, slot: int) -> bool:
        client = self.clients.get(slot)
        if client is not None and client.is_connected():
            return True

        client = self.make_client(slot)
        try:
            await client.connect()
            if not await client.is_user_authorized():
                await client.disconnect()
                self.ctx.db.update_account(slot, status="off", error="нет авторизации")
                return False
            me = await client.get_me()
        except Exception as exc:
            try:
                await client.disconnect()
            except Exception:
                pass
            self.ctx.db.update_account(slot, status="off", error=str(exc)[:200])
            raise

        self._install_handler(client, slot)
        self.clients[slot] = client
        self.ctx.db.update_account(
            slot,
            status="ok",
            phone=getattr(me, "phone", "") or "",
            username=getattr(me, "username", "") or "",
            first_name=getattr(me, "first_name", "") or "",
            error="",
        )
        log.info("аккаунт %s подключён как @%s", slot, getattr(me, "username", "?"))
        return True

    async def adopt(self, slot: int, client: TelegramClient) -> None:
        """Принять уже авторизованный клиент после входа через панель."""
        old = self.clients.pop(slot, None)
        if old is not None and old is not client:
            try:
                await old.disconnect()
            except Exception:
                pass
        me = await client.get_me()
        self._install_handler(client, slot)
        self.clients[slot] = client
        self.ctx.db.update_account(
            slot,
            status="ok",
            phone=getattr(me, "phone", "") or "",
            username=getattr(me, "username", "") or "",
            first_name=getattr(me, "first_name", "") or "",
            error="",
        )

    def _install_handler(self, client: TelegramClient, slot: int) -> None:
        async def handler(event):
            if not event.is_private or event.out:
                return
            try:
                await self.on_message(slot, event)
            except Exception:
                log.exception("ошибка обработки входящего на аккаунте %s", slot)

        client.add_event_handler(handler, events.NewMessage(incoming=True))

    async def get(self, slot: int) -> TelegramClient | None:
        client = self.clients.get(slot)
        if client is not None and client.is_connected():
            return client
        try:
            ok = await self.connect(slot)
        except MissingCredentials:
            raise
        except Exception:
            return None
        return self.clients.get(slot) if ok else None

    def ready(self, slot: int) -> bool:
        client = self.clients.get(slot)
        return bool(client is not None and client.is_connected())

    def any_ready(self) -> int | None:
        for slot, client in self.clients.items():
            if client.is_connected():
                return slot
        return None

    async def drop(self, slot: int) -> None:
        client = self.clients.pop(slot, None)
        if client is not None:
            try:
                await client.disconnect()
            except Exception:
                pass
        self.ctx.db.update_account(slot, status="off", error="")

    async def me(self, slot: int):
        client = await self.get(slot)
        if client is None:
            return None
        try:
            return await client.get_me()
        except Exception:
            return None
