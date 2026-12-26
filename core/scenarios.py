"""Сценарий диалога: входящий ответ, ветки, выдача ссылок."""

import asyncio
import logging
import random
import time

from core.messaging import send_dm
from intent import LABELS, classify
from util import esc, render

log = logging.getLogger("outreach.scenarios")


class Scenarios:
    def __init__(self, ctx):
        self.ctx = ctx

    # ---------- входящее ----------

    async def on_message(self, slot: int, event) -> None:
        text = (event.raw_text or "").strip()
        sender = await event.get_sender()
        if sender is None or getattr(sender, "bot", False):
            return

        contact = self.ctx.db.contact_by_tg(sender.id)
        lead = self.ctx.db.active_lead(slot, contact["id"]) if contact else None
        if not contact or not lead:
            name = " ".join(
                x for x in (
                    getattr(sender, "first_name", "") or "",
                    f"@{sender.username}" if getattr(sender, "username", None) else "",
                ) if x
            ) or str(sender.id)
            await self.ctx.notify(
                f"<b>Написал человек вне базы</b>\n{esc(name)} · <code>{sender.id}</code>\n"
                f"Аккаунт: {slot}\n\n{esc(text or '(без текста)')}"
            )
            return

        if text:
            self.ctx.db.add_message(lead["id"], "in", text, getattr(event, "id", 0))

        state = lead["state"]
        if state in ("new", "sent"):
            self.ctx.db.add_event(lead["id"], "replied")

        intent = classify(text) if text else "unclear"

        if not int(lead.get("account_id") or 0):
            self.ctx.db.update_lead(lead["id"], account_id=slot)
            lead["account_id"] = slot

        try:
            await self._route(lead, state, intent, text, sender)
        except Exception as exc:
            log.exception("диалог с лидом %s упал", lead["id"])
            self.ctx.db.update_lead(lead["id"], attempts=int(lead["attempts"]) + 1)
            await self.ctx.notify(
                f"<b>Ошибка в диалоге</b>\nЛид {lead['id']} · {esc(text[:80])}\n"
                f"{esc(type(exc).__name__)}: {esc(str(exc)[:200])}"
            )

    async def _route(self, lead: dict, state: str, intent: str, text: str, sender) -> None:
        if state == "stopped":
            return

        if state in ("joined", "review"):
            name = lead.get("first_name") or lead.get("username") or lead["tg_id"]
            await self.ctx.notify(
                f"<b>Сообщение из команды</b>\n{esc(name)} · <code>{lead['tg_id']}</code>\n"
                f"Кампания: {esc(lead['campaign'])}\n\n{esc(text or '(без текста)')}"
            )
            return

        if state == "dead":
            # Лид уже закрыт (нет ответа, дубль, ошибки) — сами не пишем,
            # иначе можно нарушить антиспам-паузу и «не писать дважды».
            name = lead.get("first_name") or lead.get("username") or lead["tg_id"]
            await self.ctx.notify(
                f"<b>Ответил закрытый лид</b>\n{esc(name)} · <code>{lead['tg_id']}</code>\n"
                f"Кампания: {esc(lead['campaign'])}\n\n{esc(text or '(без текста)')}\n\n"
                f"Ответить вручную: /lead {lead['id']}"
            )
            return

        if intent == "stop":
            await self._stop(lead)
            return

        if intent == "refusal":
            await self._refusal(lead)
            return

        if intent == "agree":
            if state == "link":
                await self.redeliver(lead)
                return
            await self.deliver_link(lead)
            return

        if intent in ("question", "source", "greeting", "later"):
            await self._answer(lead, intent, keep_state=(state == "link"))
            return

        if state == "link":
            await self.ctx.notify(
                f"<b>Ответил после ссылки</b>\nЛид {lead['id']}\n\n{esc(text or '(без текста)')}"
            )
            return

        await self._unclear(lead, text)

    # ---------- ветки ----------

    async def _stop(self, lead: dict) -> None:
        variants = self.ctx.db.text_variants(lead["campaign"], "stop")
        if variants:
            await self._send(lead, random.choice(variants))
        self.ctx.db.blacklist_contact(lead["contact_id"], "stop-слово")
        self.ctx.db.update_lead(lead["id"], state="stopped", next_action_at=0)
        self.ctx.db.add_event(lead["id"], "stopped")
        name = lead.get("first_name") or lead.get("username") or lead["tg_id"]
        await self.ctx.notify(
            f"<b>🛑 Стоп-слово</b>\n{esc(name)} · <code>{lead['tg_id']}</code>\n"
            "Контакт в чёрном списке, больше писать не будем."
        )

    async def _refusal(self, lead: dict) -> None:
        if lead["state"] != "refused":
            variants = self.ctx.db.text_variants(lead["campaign"], "refusal")
            if variants:
                await self._send(lead, random.choice(variants))
            self.ctx.db.add_event(lead["id"], "refused")
        self.ctx.db.update_lead(lead["id"], state="refused", next_action_at=0)

    async def _answer(self, lead: dict, intent: str, keep_state: bool = False) -> None:
        variants = self.ctx.db.text_variants(lead["campaign"], intent)
        if not variants:
            variants = self.ctx.db.text_variants(lead["campaign"], "question")
        if not variants:
            await self._unclear(lead, "")
            return

        idx = int(lead.get("answers") or 0)
        text = variants[min(idx, len(variants) - 1)]
        await self._send(lead, render(text, name=lead.get("first_name") or ""))

        fields = {"answers": idx + 1}
        if not keep_state:
            fields.update(state="replied", next_action_at=0)
        self.ctx.db.update_lead(lead["id"], **fields)
        self.ctx.db.add_event(lead["id"], f"answer_{intent}")

    async def _unclear(self, lead: dict, text: str) -> None:
        self.ctx.db.update_lead(lead["id"], state="replied", next_action_at=0)
        name = lead.get("first_name") or lead.get("username") or lead["tg_id"]
        await self.ctx.notify(
            f"<b>Непонятный ответ</b>\n{esc(name)} · <code>{lead['tg_id']}</code>\n"
            f"Кампания: {esc(lead['campaign'])}\n"
            f"Метка: {LABELS.get(classify(text), 'непонятно')}\n\n{esc(text or '(без текста)')}\n\n"
            f"Разобрать: /lead {lead['id']}"
        )

    # ---------- ссылки ----------

    async def deliver_link(self, lead: dict, force: bool = False) -> None:
        if not force and lead["state"] in ("link", "joined", "review"):
            return
        campaign = self.ctx.db.campaign(lead["campaign"])
        if not campaign:
            return

        if lead["campaign"] == "tiksaves":
            await self._deliver_tiksaves(lead, campaign)
        else:
            await self._deliver_reviews(lead, campaign)

    async def redeliver(self, lead: dict) -> None:
        """Человек снова просит ссылку. Переиспользуем инвайт, если живой."""
        if lead["campaign"] == "reviews":
            invite = self.ctx.db.unused_invite(lead["id"])
            if invite and float(invite["expires_at"]) > time.time():
                variants = self.ctx.db.text_variants("reviews", "invite")
                if variants:
                    await self._send(
                        lead, render(random.choice(variants), invite=invite["link"])
                    )
                    self.ctx.db.update_lead(
                        lead["id"], state="link", step=2,
                        next_action_at=time.time() + 24 * 3600,
                        last_msg_at=time.time(),
                    )
                    self.ctx.db.add_event(lead["id"], "invite_resent")
                    await self.ctx.notify(
                        f"<b>Просит ссылку повторно</b>\nЛид {lead['id']}, инвайт живой — отправил снова."
                    )
                    return
        await self.deliver_link(lead, force=True)

    async def _deliver_tiksaves(self, lead: dict, campaign: dict) -> None:
        variants = self.ctx.db.text_variants("tiksaves", "agree")
        if not variants:
            await self.ctx.notify("Нет текста «Согласие — ссылка» в кампании TikSaves (/text)")
            return
        link = (campaign.get("link") or "https://t.me/tiksavesbot").strip()
        text = render(random.choice(variants), link=link, name=lead.get("first_name") or "")
        await self._send(lead, text)

        hours = float(self.ctx.setting("after_link_hours", 24) or 0)
        self.ctx.db.update_lead(
            lead["id"], state="link", step=2,
            next_action_at=time.time() + hours * 3600,
            last_msg_at=time.time(),
        )
        self.ctx.db.add_event(lead["id"], "link_sent")
        await self._notify_link(lead, link, "TikSaves")

    async def _deliver_reviews(self, lead: dict, campaign: dict) -> None:
        project = (campaign.get("project_link") or "").strip()
        if not project:
            await self.ctx.notify(
                "Не задана ссылка проекта для отзывов (Кампании -> Отзывы -> ссылка проекта)."
            )
            return

        invite, error = await self.ctx.invites.create(lead, campaign)
        if error or not invite:
            variants = self.ctx.db.text_variants("reviews", "no_invite")
            if variants:
                await self._send(lead, random.choice(variants))
            await self.ctx.notify(
                f"<b>Не удалось выдать инвайт</b>\nЛид {lead['id']}\n{esc(error or '')}\n"
                "Проверь, что бот админ группы с правом приглашать."
            )
            return

        intro = self.ctx.db.text_variants("reviews", "agree_intro")
        if intro:
            await self._send(lead, render(random.choice(intro), name=lead.get("first_name") or ""))
            await asyncio.sleep(random.uniform(1.2, 2.5))

        project_texts = self.ctx.db.text_variants("reviews", "project")
        if project_texts:
            await self._send(lead, render(random.choice(project_texts), project=project))
            await asyncio.sleep(random.uniform(1.2, 2.5))

        invite_texts = self.ctx.db.text_variants("reviews", "invite")
        if invite_texts:
            await self._send(lead, render(random.choice(invite_texts), invite=invite))

        self.ctx.db.update_lead(
            lead["id"], state="link", step=2,
            next_action_at=time.time() + 24 * 3600,
            last_msg_at=time.time(),
        )
        self.ctx.db.add_event(lead["id"], "link_sent")
        await self._notify_link(lead, invite, "Отзывы")

    async def _notify_link(self, lead: dict, link: str, title: str) -> None:
        name = lead.get("first_name") or lead.get("username") or lead["tg_id"]
        await self.ctx.notify(
            f"<b>🔗 Ссылка выдана</b>\n{esc(name)} · <code>{lead['tg_id']}</code>\n"
            f"Кампания: {title}\n"
            f"Аккаунт: {lead['account_id']}\n"
            f"{esc(link)}"
        )

    # ---------- сервис ----------

    async def _send(self, lead: dict, text: str) -> None:
        await send_dm(
            self.ctx, lead["account_id"], lead["tg_id"], text, lead_id=lead["id"]
        )
        self.ctx.db.update_lead(lead["id"], last_msg_at=time.time())
