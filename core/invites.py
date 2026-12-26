"""Персональные одноразовые ссылки в группу и учёт входов."""

import logging
import random
import secrets
import time
from datetime import datetime, timedelta, timezone

from core.messaging import send_dm
from util import esc, render

log = logging.getLogger("outreach.invites")


class InviteManager:
    def __init__(self, ctx):
        self.ctx = ctx

    # ---------- создание ----------

    async def create(self, lead: dict, campaign: dict) -> tuple[str | None, str | None]:
        group_id = int(campaign.get("group_id") or 0)
        if not group_id:
            return None, "не задана группа (Кампании -> группа)"

        old = self.ctx.db.unused_invite(lead["id"])
        if old:
            await self._revoke(old, group_id)

        ttl_days = max(1, int(self.ctx.setting("invite_ttl_days", 3) or 3))
        name = f"lead{lead['id']}-{secrets.token_hex(2)}"
        try:
            invite = await self.ctx.bot.create_chat_invite_link(
                chat_id=group_id,
                name=name,
                member_limit=1,
                expire_date=datetime.now(timezone.utc) + timedelta(days=ttl_days),
            )
        except Exception as exc:
            log.warning("не удалось создать инвайт для лида %s: %s", lead["id"], exc)
            return None, f"{type(exc).__name__}: {exc}"

        self.ctx.db.add_invite(
            lead_id=lead["id"],
            campaign=lead["campaign"],
            link=invite.invite_link,
            name=name,
            expires_at=time.time() + ttl_days * 86400,
        )
        return invite.invite_link, None

    async def _revoke(self, invite: dict, group_id: int) -> None:
        try:
            await self.ctx.bot.revoke_chat_invite_link(
                chat_id=int(group_id), invite_link=invite["link"]
            )
        except Exception as exc:
            log.debug("инвайт %s не отозвался: %s", invite["id"], exc)
        self.ctx.db.mark_invite_revoked(invite["id"])

    # ---------- входы ----------

    async def handle_member(self, update) -> None:
        link = getattr(update, "invite_link", None)
        if not link or not getattr(link, "name", None):
            return
        new_status = getattr(update.new_chat_member, "status", "")
        old_status = getattr(update.old_chat_member, "status", "")
        if new_status not in ("member", "administrator", "creator"):
            return
        if old_status in ("member", "administrator", "creator"):
            return

        invite = self.ctx.db.invite_by_name(link.name)
        if not invite or invite["used_at"]:
            return
        member = getattr(update.new_chat_member, "user", None)
        user_id = int(getattr(member, "id", 0) or 0)
        self.ctx.db.mark_invite_used(invite["id"], time.time())
        if not await self._matches_lead(invite, user_id):
            return
        await self._mark_joined(invite, update.chat.id)

    async def handle_join_request(self, update) -> None:
        link = getattr(update, "invite_link", None)
        if not link or not getattr(link, "name", None):
            return
        invite = self.ctx.db.invite_by_name(link.name)
        if not invite:
            return

        user_id = int(getattr(update.from_user, "id", 0) or 0)
        if not await self._matches_lead(invite, user_id):
            self.ctx.db.mark_invite_used(invite["id"], time.time())
            return

        if not self.ctx.setting("auto_approve_join", 1):
            lead = self.ctx.db.lead(invite["lead_id"]) or {}
            await self.ctx.notify(
                f"<b>Заявка в группу</b>\n"
                f"{esc(lead.get('first_name') or lead.get('username') or '')} · "
                f"<code>{lead.get('tg_id') or update.from_user.id}</code>\n"
                "Автопринятие выключено — одобри вручную."
            )
            return

        try:
            await self.ctx.bot.approve_chat_join_request(
                chat_id=update.chat.id, user_id=update.from_user.id
            )
        except Exception as exc:
            log.warning("заявка не одобрилась: %s", exc)
            return

        self.ctx.db.mark_invite_used(invite["id"], time.time())
        await self._mark_joined(invite, update.chat.id)

    async def _matches_lead(self, invite: dict, user_id: int) -> bool:
        """Личная ссылка должна использоваться именно тем человеком."""
        lead = self.ctx.db.lead(invite["lead_id"]) or {}
        expected = int(lead.get("tg_id") or 0)
        if not user_id or not expected or user_id == expected:
            return True
        log.warning(
            "инвайт %s использован чужим пользователем %s (ожидался %s)",
            invite["name"], user_id, expected,
        )
        name = lead.get("first_name") or lead.get("username") or expected
        await self.ctx.notify(
            f"<b>⚠️ Чужая ссылка</b>\n"
            f"Личный инвайт лида {esc(name)} использовал другой человек "
            f"(<code>{user_id}</code>). Лид не отмечен как вступивший."
        )
        return False

    async def _mark_joined(self, invite: dict, chat_id: int) -> None:
        lead = self.ctx.db.lead(invite["lead_id"])
        if not lead:
            return
        self.ctx.db.update_lead(lead["id"], state="joined", next_action_at=0)
        self.ctx.db.add_event(lead["id"], "joined")

        campaign = self.ctx.db.campaign(lead["campaign"]) or {}
        group_texts = self.ctx.db.text_variants(lead["campaign"], "joined")
        if group_texts:
            text = render(random.choice(group_texts), name=lead.get("first_name") or "")
            try:
                await self.ctx.bot.send_message(int(chat_id), text, parse_mode=None)
            except Exception as exc:
                log.debug("приветствие в группе не ушло: %s", exc)

        dm_texts = self.ctx.db.text_variants(lead["campaign"], "joined_dm")
        if dm_texts:
            text = render(random.choice(dm_texts), name=lead.get("first_name") or "")
            try:
                await send_dm(
                    self.ctx, lead["account_id"], lead["tg_id"], text,
                    lead_id=lead["id"], pause=False,
                )
            except Exception as exc:
                log.debug("ЛС после входа не ушло: %s", exc)

        name = lead.get("first_name") or lead.get("username") or lead["tg_id"]
        await self.ctx.notify(
            f"<b>✅ Человек в группе</b>\n"
            f"{esc(name)} · <code>{lead['tg_id']}</code>\n"
            f"Кампания: {esc(campaign.get('title') or lead['campaign'])}\n"
            f"Личный инвайт: {esc(invite.get('name'))}"
        )

    # ---------- уборка ----------

    async def revoke_expired(self) -> int:
        expired = self.ctx.db.expired_invites(time.time())
        for invite in expired:
            group_id = int(invite.get("group_id") or 0)
            if group_id:
                await self._revoke(invite, group_id)
            else:
                self.ctx.db.mark_invite_revoked(invite["id"])
        return len(expired)
