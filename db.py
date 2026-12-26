"""SQLite: схема, стартовые данные и запросы.

Один файл базы, WAL-режим. Все вызовы синхронные: объём маленький,
запросы занимают микросекунды, event loop не страдает.
"""

import json
import sqlite3
import time
from pathlib import Path

from config import BASE_DIR
from texts import DEFAULT_TEXTS

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS accounts (
    id            INTEGER PRIMARY KEY,
    phone         TEXT NOT NULL DEFAULT '',
    username      TEXT NOT NULL DEFAULT '',
    first_name    TEXT NOT NULL DEFAULT '',
    team          TEXT NOT NULL DEFAULT 'tiksaves',
    status        TEXT NOT NULL DEFAULT 'off',
    daily_cap     INTEGER NOT NULL DEFAULT 15,
    sent_today    INTEGER NOT NULL DEFAULT 0,
    day           TEXT NOT NULL DEFAULT '',
    first_sent_at REAL NOT NULL DEFAULT 0,
    spam_status   TEXT NOT NULL DEFAULT '',
    spam_checked_at REAL NOT NULL DEFAULT 0,
    last_used     REAL NOT NULL DEFAULT 0,
    error         TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS campaigns (
    slug         TEXT PRIMARY KEY,
    title        TEXT NOT NULL,
    enabled      INTEGER NOT NULL DEFAULT 0,
    group_id     INTEGER NOT NULL DEFAULT 0,
    group_title  TEXT NOT NULL DEFAULT '',
    project_link TEXT NOT NULL DEFAULT '',
    link         TEXT NOT NULL DEFAULT '',
    daily_cap    INTEGER NOT NULL DEFAULT 0,
    work_from    INTEGER NOT NULL DEFAULT 10,
    work_to      INTEGER NOT NULL DEFAULT 21,
    tz_offset    INTEGER NOT NULL DEFAULT 3
);

CREATE TABLE IF NOT EXISTS texts (
    campaign TEXT NOT NULL,
    key      TEXT NOT NULL,
    variants TEXT NOT NULL,
    PRIMARY KEY (campaign, key)
);

CREATE TABLE IF NOT EXISTS chats (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    ref        TEXT NOT NULL UNIQUE,
    title      TEXT NOT NULL DEFAULT '',
    enabled    INTEGER NOT NULL DEFAULT 1,
    last_scan  REAL NOT NULL DEFAULT 0,
    last_error TEXT NOT NULL DEFAULT '',
    last_slot  INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS contacts (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    tg_id            INTEGER NOT NULL UNIQUE,
    username         TEXT NOT NULL DEFAULT '',
    first_name       TEXT NOT NULL DEFAULT '',
    source_chat      TEXT NOT NULL DEFAULT '',
    source_ref       TEXT NOT NULL DEFAULT '',
    found_by         INTEGER NOT NULL DEFAULT 0,
    found_at         REAL NOT NULL DEFAULT 0,
    last_seen        TEXT NOT NULL DEFAULT '',
    blacklisted      INTEGER NOT NULL DEFAULT 0,
    blacklist_reason TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS leads (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    contact_id     INTEGER NOT NULL REFERENCES contacts(id) ON DELETE CASCADE,
    campaign       TEXT NOT NULL,
    account_id     INTEGER NOT NULL DEFAULT 0,
    state          TEXT NOT NULL DEFAULT 'new',
    step           INTEGER NOT NULL DEFAULT 0,
    followups      INTEGER NOT NULL DEFAULT 0,
    answers        INTEGER NOT NULL DEFAULT 0,
    attempts       INTEGER NOT NULL DEFAULT 0,
    last_msg_at    REAL NOT NULL DEFAULT 0,
    next_action_at REAL NOT NULL DEFAULT 0,
    review_status  TEXT NOT NULL DEFAULT '',
    created_at     REAL NOT NULL DEFAULT 0,
    updated_at     REAL NOT NULL DEFAULT 0,
    UNIQUE(contact_id, campaign)
);

CREATE TABLE IF NOT EXISTS messages (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    lead_id  INTEGER NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
    direction TEXT NOT NULL,
    text     TEXT NOT NULL DEFAULT '',
    tg_msg_id INTEGER NOT NULL DEFAULT 0,
    ts       REAL NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS invites (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    lead_id    INTEGER NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
    campaign   TEXT NOT NULL,
    link       TEXT NOT NULL,
    name       TEXT NOT NULL UNIQUE,
    created_at REAL NOT NULL DEFAULT 0,
    expires_at REAL NOT NULL DEFAULT 0,
    used_at    REAL NOT NULL DEFAULT 0,
    revoked    INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS events (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    lead_id INTEGER NOT NULL REFERENCES leads(id) ON DELETE CASCADE,
    type    TEXT NOT NULL,
    ts      REAL NOT NULL DEFAULT 0,
    meta    TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_leads_due ON leads(campaign, state, next_action_at);
CREATE INDEX IF NOT EXISTS idx_leads_contact ON leads(contact_id);
CREATE INDEX IF NOT EXISTS idx_leads_account ON leads(account_id, state);
CREATE INDEX IF NOT EXISTS idx_messages_lead ON messages(lead_id, ts);
CREATE INDEX IF NOT EXISTS idx_events_ts ON events(ts);
CREATE INDEX IF NOT EXISTS idx_contacts_tg ON contacts(tg_id);
CREATE INDEX IF NOT EXISTS idx_invites_name ON invites(name);
"""

DEFAULT_SETTINGS = {
    "api_id": 0,
    "api_hash": "",
    "dedupe_days": 30,
    "followup_hours": 48,
    "after_link_hours": 24,
    "invite_ttl_days": 3,
    "account_gap_min": 90,
    "account_gap_max": 300,
    "global_gap_min": 20,
    "global_gap_max": 60,
    "scan_days": 7,
    "scan_limit": 200,
    "scan_interval_min": 30,
    "warmup_enabled": 1,
    "auto_approve_join": 1,
    "typing_pause": 1,
    "throttle_until": 0,
    "throttle_factor": 1,
}

DEFAULT_CAMPAIGNS = [
    {
        "slug": "tiksaves",
        "title": "TikSaves",
        "enabled": 0,
        "link": "https://t.me/tiksavesbot",
        "work_from": 10,
        "work_to": 21,
        "tz_offset": 3,
    },
    {
        "slug": "reviews",
        "title": "Отзывы",
        "enabled": 0,
        "project_link": "",
        "work_from": 10,
        "work_to": 21,
        "tz_offset": 3,
    },
]

WARMUP_CAPS = [3, 5, 8, 10, 12, 15, 18, 20]

ACCOUNT_FIELDS = {
    "phone", "username", "first_name", "team", "status", "daily_cap",
    "sent_today", "day", "first_sent_at", "spam_status", "spam_checked_at",
    "last_used", "error",
}
CAMPAIGN_FIELDS = {
    "title", "enabled", "group_id", "group_title", "project_link", "link",
    "daily_cap", "work_from", "work_to", "tz_offset",
}
LEAD_FIELDS = {
    "account_id", "state", "step", "followups", "answers", "attempts",
    "last_msg_at", "next_action_at", "review_status", "updated_at",
}
CHAT_FIELDS = {"ref", "title", "enabled", "last_scan", "last_error", "last_slot"}


def _dicts(rows) -> list[dict]:
    return [dict(r) for r in rows]


class DB:
    def __init__(self, path: str | None = None):
        raw = Path(path or "outreach.db")
        self.path = raw if raw.is_absolute() else BASE_DIR / raw
        self.conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.execute("PRAGMA busy_timeout=5000")

    # ---------- служебное ----------

    def init(self) -> None:
        self.conn.executescript(SCHEMA)
        self._migrate()
        self._seed()
        self.conn.commit()

    def _migrate(self) -> None:
        columns = {
            row["name"]
            for row in self.conn.execute("PRAGMA table_info(contacts)")
        }
        if "source_ref" not in columns:
            self.conn.execute(
                "ALTER TABLE contacts ADD COLUMN source_ref TEXT NOT NULL DEFAULT ''"
            )

        chat_columns = {
            row["name"]
            for row in self.conn.execute("PRAGMA table_info(chats)")
        }
        if "last_slot" not in chat_columns:
            self.conn.execute(
                "ALTER TABLE chats ADD COLUMN last_slot INTEGER NOT NULL DEFAULT 0"
            )

    def _seed(self) -> None:
        for key, value in DEFAULT_SETTINGS.items():
            self.conn.execute(
                "INSERT OR IGNORE INTO settings(key, value) VALUES(?, ?)",
                (key, json.dumps(value, ensure_ascii=False)),
            )

        for camp in DEFAULT_CAMPAIGNS:
            cols = ",".join(camp.keys())
            marks = ",".join("?" for _ in camp)
            self.conn.execute(
                f"INSERT OR IGNORE INTO campaigns({cols}) VALUES({marks})",
                tuple(camp.values()),
            )

        for slug, texts in DEFAULT_TEXTS.items():
            for key, variants in texts.items():
                self.conn.execute(
                    "INSERT OR IGNORE INTO texts(campaign, key, variants) VALUES(?,?,?)",
                    (slug, key, json.dumps(variants, ensure_ascii=False)),
                )

        if self.conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0] == 0:
            for slot in (1, 2, 3, 4):
                team = "tiksaves" if slot <= 2 else "reviews"
                self.conn.execute(
                    "INSERT INTO accounts(id, team, daily_cap) VALUES(?,?,15)",
                    (slot, team),
                )

    def close(self) -> None:
        try:
            self.conn.commit()
            self.conn.close()
        except Exception:
            pass

    # ---------- настройки ----------

    def get_setting(self, key: str, default=None):
        row = self.conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        if not row:
            return default
        try:
            return json.loads(row["value"])
        except (TypeError, ValueError):
            return default

    def set_setting(self, key: str, value) -> None:
        self.conn.execute(
            "INSERT INTO settings(key, value) VALUES(?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, json.dumps(value, ensure_ascii=False)),
        )
        self.conn.commit()

    def all_settings(self) -> dict:
        return {
            r["key"]: json.loads(r["value"])
            for r in self.conn.execute("SELECT key, value FROM settings")
        }

    # ---------- аккаунты ----------

    def accounts(self) -> list[dict]:
        return _dicts(self.conn.execute("SELECT * FROM accounts ORDER BY id"))

    def account(self, slot: int) -> dict | None:
        row = self.conn.execute("SELECT * FROM accounts WHERE id=?", (int(slot),)).fetchone()
        return dict(row) if row else None

    def update_account(self, slot: int, **fields) -> None:
        self._update("accounts", "id", slot, ACCOUNT_FIELDS, fields)

    def reset_daily(self, today: str) -> None:
        self.conn.execute(
            "UPDATE accounts SET sent_today=0, day=? WHERE day<>?",
            (today, today),
        )
        self.conn.commit()

    def touch_sent(self, slot: int, today: str, ts: float) -> None:
        acc = self.account(slot)
        if not acc:
            return
        if acc["day"] != today:
            self.conn.execute(
                "UPDATE accounts SET sent_today=0, day=? WHERE id=?", (today, slot)
            )
        self.conn.execute(
            "UPDATE accounts SET sent_today=sent_today+1, day=?, last_used=?, "
            "first_sent_at=CASE WHEN first_sent_at=0 THEN ? ELSE first_sent_at END "
            "WHERE id=?",
            (today, ts, ts, slot),
        )
        self.conn.commit()

    def touch_account(self, slot: int, ts: float) -> None:
        self.conn.execute("UPDATE accounts SET last_used=? WHERE id=?", (ts, slot))
        self.conn.commit()

    # ---------- кампании и тексты ----------

    def campaigns(self) -> list[dict]:
        return _dicts(self.conn.execute("SELECT * FROM campaigns ORDER BY slug"))

    def campaign(self, slug: str) -> dict | None:
        row = self.conn.execute("SELECT * FROM campaigns WHERE slug=?", (slug,)).fetchone()
        return dict(row) if row else None

    def update_campaign(self, slug: str, **fields) -> None:
        self._update("campaigns", "slug", slug, CAMPAIGN_FIELDS, fields)

    def texts(self, campaign: str) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {}
        for row in self.conn.execute(
            "SELECT key, variants FROM texts WHERE campaign=?", (campaign,)
        ):
            try:
                out[row["key"]] = json.loads(row["variants"])
            except (TypeError, ValueError):
                out[row["key"]] = []
        return out

    def text_variants(self, campaign: str, key: str) -> list[str]:
        row = self.conn.execute(
            "SELECT variants FROM texts WHERE campaign=? AND key=?", (campaign, key)
        ).fetchone()
        if not row:
            return []
        try:
            variants = json.loads(row["variants"])
            return [str(v) for v in variants if str(v).strip()]
        except (TypeError, ValueError):
            return []

    def set_texts(self, campaign: str, key: str, variants: list[str]) -> None:
        self.conn.execute(
            "INSERT INTO texts(campaign, key, variants) VALUES(?,?,?) "
            "ON CONFLICT(campaign, key) DO UPDATE SET variants=excluded.variants",
            (campaign, key, json.dumps([v for v in variants if v.strip()], ensure_ascii=False)),
        )
        self.conn.commit()

    # ---------- чаты ----------

    def chats(self) -> list[dict]:
        return _dicts(self.conn.execute("SELECT * FROM chats ORDER BY id"))

    def add_chat(self, ref: str, title: str) -> int:
        self.conn.execute(
            "INSERT INTO chats(ref, title) VALUES(?,?) "
            "ON CONFLICT(ref) DO UPDATE SET title=excluded.title",
            (ref, title),
        )
        self.conn.commit()
        row = self.conn.execute("SELECT id FROM chats WHERE ref=?", (ref,)).fetchone()
        return int(row["id"]) if row else 0

    def update_chat(self, chat_id: int, **fields) -> None:
        self._update("chats", "id", chat_id, CHAT_FIELDS, fields)

    def delete_chat(self, chat_id: int) -> None:
        self.conn.execute("DELETE FROM chats WHERE id=?", (int(chat_id),))
        self.conn.commit()

    def next_chat_due(self, before_ts: float) -> dict | None:
        row = self.conn.execute(
            "SELECT * FROM chats WHERE enabled=1 AND last_scan<=? "
            "ORDER BY last_scan ASC, id ASC LIMIT 1",
            (before_ts,),
        ).fetchone()
        return dict(row) if row else None

    # ---------- контакты ----------

    def contact_by_tg(self, tg_id: int) -> dict | None:
        row = self.conn.execute(
            "SELECT * FROM contacts WHERE tg_id=?", (int(tg_id),)
        ).fetchone()
        return dict(row) if row else None

    def contact(self, contact_id: int) -> dict | None:
        row = self.conn.execute(
            "SELECT * FROM contacts WHERE id=?", (int(contact_id),)
        ).fetchone()
        return dict(row) if row else None

    def contact_by_username(self, username: str) -> dict | None:
        handle = str(username or "").lstrip("@").lower()
        if not handle:
            return None
        row = self.conn.execute(
            "SELECT * FROM contacts WHERE lower(username)=?", (handle,)
        ).fetchone()
        return dict(row) if row else None

    def upsert_contact(
        self, tg_id: int, username: str = "", first_name: str = "",
        source_chat: str = "", source_ref: str = "", found_by: int = 0,
        seen: str = "",
    ) -> tuple[int, bool]:
        """Вернуть (contact_id, создан_ли_сейчас)."""
        row = self.contact_by_tg(tg_id)
        if row:
            fields = []
            params = []
            if username and username != row["username"]:
                fields.append("username=?")
                params.append(username)
            if first_name and first_name != row["first_name"]:
                fields.append("first_name=?")
                params.append(first_name)
            if source_ref and source_ref != row.get("source_ref"):
                fields.append("source_ref=?")
                params.append(source_ref)
            if seen:
                fields.append("last_seen=?")
                params.append(seen)
            if fields:
                params.append(row["id"])
                self.conn.execute(
                    f"UPDATE contacts SET {', '.join(fields)} WHERE id=?", params
                )
                self.conn.commit()
            return int(row["id"]), False

        cur = self.conn.execute(
            "INSERT INTO contacts(tg_id, username, first_name, source_chat, source_ref, "
            "found_by, found_at, last_seen) VALUES(?,?,?,?,?,?,?,?)",
            (
                int(tg_id), username, first_name, source_chat, source_ref,
                int(found_by), time.time(), seen,
            ),
        )
        self.conn.commit()
        return int(cur.lastrowid), True

    def blacklist_contact(self, contact_id: int, reason: str = "") -> None:
        self.conn.execute(
            "UPDATE contacts SET blacklisted=1, blacklist_reason=? WHERE id=?",
            (reason, int(contact_id)),
        )
        self.conn.execute(
            "UPDATE leads SET state='stopped', next_action_at=0, updated_at=? "
            "WHERE contact_id=? AND state NOT IN ('joined','review')",
            (time.time(), int(contact_id)),
        )
        self.conn.commit()

    def unblacklist_contact(self, contact_id: int) -> None:
        self.conn.execute(
            "UPDATE contacts SET blacklisted=0, blacklist_reason='' WHERE id=?",
            (int(contact_id),),
        )
        self.conn.commit()

    def blacklisted(self) -> list[dict]:
        return _dicts(
            self.conn.execute(
                "SELECT * FROM contacts WHERE blacklisted=1 ORDER BY id DESC"
            )
        )

    # ---------- лиды ----------

    def create_lead(self, contact_id: int, campaign: str, next_at: float = 0) -> tuple[int, bool]:
        ts = time.time()
        cur = self.conn.execute(
            "INSERT OR IGNORE INTO leads(contact_id, campaign, state, next_action_at, created_at, updated_at) "
            "VALUES(?,?, 'new', ?, ?, ?)",
            (int(contact_id), campaign, float(next_at or ts), ts, ts),
        )
        inserted = cur.rowcount > 0
        self.conn.commit()
        row = self.conn.execute(
            "SELECT id FROM leads WHERE contact_id=? AND campaign=?",
            (int(contact_id), campaign),
        ).fetchone()
        return (int(row["id"]) if row else 0), inserted

    LEAD_SELECT = """
        SELECT l.*, c.tg_id, c.username, c.first_name, c.source_chat, c.source_ref,
               c.found_by, c.blacklisted, c.blacklist_reason
        FROM leads l JOIN contacts c ON c.id = l.contact_id
    """

    def lead(self, lead_id: int) -> dict | None:
        row = self.conn.execute(self.LEAD_SELECT + " WHERE l.id=?", (int(lead_id),)).fetchone()
        return dict(row) if row else None

    def active_lead(self, slot: int, contact_id: int) -> dict | None:
        row = self.conn.execute(
            self.LEAD_SELECT
            + " WHERE l.account_id=? AND l.contact_id=? "
              "ORDER BY l.updated_at DESC LIMIT 1",
            (int(slot), int(contact_id)),
        ).fetchone()
        if row:
            return dict(row)
        # Контакт написал первым, до холодного сообщения: лид ещё без аккаунта.
        row = self.conn.execute(
            self.LEAD_SELECT
            + " WHERE l.contact_id=? AND l.account_id=0 "
              "AND l.state IN ('new','sent') "
              "ORDER BY l.updated_at DESC LIMIT 1",
            (int(contact_id),),
        ).fetchone()
        return dict(row) if row else None

    def update_lead(self, lead_id: int, **fields) -> None:
        fields.setdefault("updated_at", time.time())
        self._update("leads", "id", lead_id, LEAD_FIELDS, fields)

    def leads_due(self, campaign: str, ts: float, limit: int = 30) -> list[dict]:
        rows = self.conn.execute(
            self.LEAD_SELECT
            + " WHERE l.campaign=? AND l.state IN ('new','sent','link') "
              "AND l.next_action_at<=? AND c.blacklisted=0 "
              "ORDER BY l.next_action_at ASC LIMIT ?",
            (campaign, ts, int(limit)),
        )
        return _dicts(rows)

    def leads_by_state(self, states: tuple[str, ...], limit: int = 50) -> list[dict]:
        marks = ",".join("?" for _ in states)
        rows = self.conn.execute(
            self.LEAD_SELECT + f" WHERE l.state IN ({marks}) ORDER BY l.updated_at DESC LIMIT ?",
            (*states, int(limit)),
        )
        return _dicts(rows)

    def leads_page(self, flt: str, offset: int = 0, limit: int = 10) -> list[dict]:
        where, params = self._lead_filter(flt)
        rows = self.conn.execute(
            self.LEAD_SELECT + f" WHERE {where} ORDER BY l.updated_at DESC LIMIT ? OFFSET ?",
            (*params, int(limit), int(offset)),
        )
        return _dicts(rows)

    def leads_count(self, flt: str) -> int:
        where, params = self._lead_filter(flt)
        row = self.conn.execute(
            "SELECT COUNT(*) FROM leads l JOIN contacts c ON c.id=l.contact_id "
            f"WHERE {where}",
            params,
        ).fetchone()
        return int(row[0]) if row else 0

    @staticmethod
    def _lead_filter(flt: str) -> tuple[str, tuple]:
        mapping = {
            "all": ("1=1", ()),
            "live": ("l.state IN ('replied','link')", ()),
            "new": ("l.state='new'", ()),
            "sent": ("l.state='sent'", ()),
            "link": ("l.state='link'", ()),
            "joined": ("l.state='joined'", ()),
            "review": ("l.state='review'", ()),
            "refused": ("l.state='refused'", ()),
            "stopped": ("l.state='stopped'", ()),
            "dead": ("l.state IN ('dead','refused','stopped','error')", ()),
        }
        return mapping.get(flt, ("1=1", ()))

    def contact_messaged_since(
        self, contact_id: int, ts: float, exclude_lead: int = 0
    ) -> bool:
        row = self.conn.execute(
            "SELECT 1 FROM leads WHERE contact_id=? AND last_msg_at>=? AND id<>? LIMIT 1",
            (int(contact_id), float(ts), int(exclude_lead)),
        ).fetchone()
        return row is not None

    def add_message(
        self, lead_id: int, direction: str, text: str, tg_msg_id: int = 0
    ) -> None:
        self.conn.execute(
            "INSERT INTO messages(lead_id, direction, text, tg_msg_id, ts) VALUES(?,?,?,?,?)",
            (int(lead_id), direction, text or "", int(tg_msg_id or 0), time.time()),
        )
        self.conn.commit()

    def messages(self, lead_id: int, limit: int = 8) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM messages WHERE lead_id=? ORDER BY id DESC LIMIT ?",
            (int(lead_id), int(limit)),
        )
        return _dicts(rows)

    # ---------- события ----------

    def add_event(self, lead_id: int, kind: str, meta: str = "") -> None:
        self.conn.execute(
            "INSERT INTO events(lead_id, type, ts, meta) VALUES(?,?,?,?)",
            (int(lead_id), kind, time.time(), meta or ""),
        )
        self.conn.commit()

    def event_counts(self, since: float) -> dict[str, dict[str, int]]:
        out: dict[str, dict[str, int]] = {}
        for row in self.conn.execute(
            "SELECT l.campaign, e.type, COUNT(*) AS n FROM events e "
            "JOIN leads l ON l.id=e.lead_id WHERE e.ts>=? GROUP BY 1,2",
            (float(since),),
        ):
            out.setdefault(row["campaign"], {})[row["type"]] = int(row["n"])
        return out

    def state_counts(self) -> dict[str, dict[str, int]]:
        out: dict[str, dict[str, int]] = {}
        for row in self.conn.execute(
            "SELECT campaign, state, COUNT(*) AS n FROM leads GROUP BY 1,2"
        ):
            out.setdefault(row["campaign"], {})[row["state"]] = int(row["n"])
        return out

    def campaign_sent_today(self, campaign: str, since_ts: float) -> int:
        row = self.conn.execute(
            "SELECT COUNT(*) FROM events e JOIN leads l ON l.id=e.lead_id "
            "WHERE l.campaign=? AND e.type='sent' AND e.ts>=?",
            (campaign, float(since_ts)),
        ).fetchone()
        return int(row[0]) if row else 0

    def campaigns_enabled_count(self) -> int:
        row = self.conn.execute("SELECT COUNT(*) FROM campaigns WHERE enabled=1").fetchone()
        return int(row[0]) if row else 0

    def queue_len(self) -> int:
        row = self.conn.execute(
            "SELECT COUNT(*) FROM leads l JOIN contacts c ON c.id=l.contact_id "
            "WHERE l.state IN ('new','sent','link') AND c.blacklisted=0"
        ).fetchone()
        return int(row[0]) if row else 0

    def contacts_count(self) -> int:
        row = self.conn.execute("SELECT COUNT(*) FROM contacts").fetchone()
        return int(row[0]) if row else 0

    # ---------- инвайты ----------

    def add_invite(
        self, lead_id: int, campaign: str, link: str, name: str, expires_at: float
    ) -> int:
        cur = self.conn.execute(
            "INSERT INTO invites(lead_id, campaign, link, name, created_at, expires_at) "
            "VALUES(?,?,?,?,?,?)",
            (int(lead_id), campaign, link, name, time.time(), float(expires_at)),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def unused_invite(self, lead_id: int) -> dict | None:
        row = self.conn.execute(
            "SELECT * FROM invites WHERE lead_id=? AND used_at=0 AND revoked=0 "
            "ORDER BY id DESC LIMIT 1",
            (int(lead_id),),
        ).fetchone()
        return dict(row) if row else None

    def invites_for_lead(self, lead_id: int) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM invites WHERE lead_id=? ORDER BY id DESC",
            (int(lead_id),),
        )
        return _dicts(rows)

    def invite_by_name(self, name: str) -> dict | None:
        row = self.conn.execute(
            "SELECT i.*, l.contact_id, l.account_id, l.state AS lead_state "
            "FROM invites i JOIN leads l ON l.id=i.lead_id WHERE i.name=?",
            (name,),
        ).fetchone()
        return dict(row) if row else None

    def mark_invite_used(self, invite_id: int, ts: float) -> None:
        self.conn.execute(
            "UPDATE invites SET used_at=? WHERE id=?", (float(ts), int(invite_id))
        )
        self.conn.commit()

    def mark_invite_revoked(self, invite_id: int) -> None:
        self.conn.execute("UPDATE invites SET revoked=1 WHERE id=?", (int(invite_id),))
        self.conn.commit()

    def expired_invites(self, ts: float) -> list[dict]:
        rows = self.conn.execute(
            "SELECT i.*, c.group_id FROM invites i "
            "JOIN leads l ON l.id=i.lead_id JOIN campaigns c ON c.slug=l.campaign "
            "WHERE i.used_at=0 AND i.revoked=0 AND i.expires_at<?",
            (float(ts),),
        )
        return _dicts(rows)

    # ---------- прочее ----------

    def _update(self, table: str, key_col: str, key_val, allowed: set, fields: dict) -> None:
        clean = {k: v for k, v in fields.items() if k in allowed}
        if not clean:
            return
        assignments = ", ".join(f"{k}=?" for k in clean)
        params = list(clean.values()) + [key_val]
        self.conn.execute(
            f"UPDATE {table} SET {assignments} WHERE {key_col}=?", params
        )
        self.conn.commit()
