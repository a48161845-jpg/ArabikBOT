"""Общий контекст приложения: база, бот, пул аккаунтов, уведомления."""

import html
import logging
from dataclasses import dataclass, field

from config import save_config
from db import DB

log = logging.getLogger("outreach.ctx")


@dataclass
class Ctx:
    cfg: dict
    db: DB
    bot: object = None
    pool: object = None
    invites: object = None
    sender: object = None
    collector: object = None
    admin_ids: list[int] = field(default_factory=list)
    login_sessions: dict = field(default_factory=dict)
    tasks: list = field(default_factory=list)

    def is_admin(self, user_id: int) -> bool:
        return int(user_id) in self.admin_ids

    def add_admin(self, user_id: int) -> None:
        if int(user_id) not in self.admin_ids:
            self.admin_ids.append(int(user_id))
            self.cfg["admin_ids"] = sorted(set(self.admin_ids))
            save_config(self.cfg)

    def setting(self, key: str, default=None):
        value = self.db.get_setting(key, None)
        return default if value is None else value

    async def notify(self, text: str, kb=None) -> None:
        """Сообщение всем админам. Ошибки не валят вызывающий код."""
        if not self.admin_ids or self.bot is None:
            return
        for admin_id in list(self.admin_ids):
            try:
                await self.bot.send_message(admin_id, text, reply_markup=kb)
            except Exception:
                try:
                    plain = html.unescape(text)
                    await self.bot.send_message(admin_id, plain, reply_markup=kb)
                except Exception as exc:
                    log.warning("не удалось уведомить %s: %s", admin_id, exc)
