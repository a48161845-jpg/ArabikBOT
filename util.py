"""Мелкие утилиты: время, рабочие часы, спинтакс, форматирование."""

import asyncio
import html
import random
import re
import time
from datetime import datetime, timedelta, timezone

MSK_OFFSET = 3


def now() -> float:
    return time.time()


def tz(offset_hours: int = MSK_OFFSET) -> timezone:
    return timezone(timedelta(hours=int(offset_hours or 0)))


def dt(ts: float | None = None, offset_hours: int = MSK_OFFSET) -> datetime:
    return datetime.fromtimestamp(ts or time.time(), tz(offset_hours))


def today_str(offset_hours: int = MSK_OFFSET) -> str:
    return dt(offset_hours=offset_hours).strftime("%Y-%m-%d")


def fmt_time(ts: float | None, offset_hours: int = MSK_OFFSET) -> str:
    if not ts:
        return "—"
    return dt(ts, offset_hours).strftime("%d.%m %H:%M")


def fmt_day(ts: float | None, offset_hours: int = MSK_OFFSET) -> str:
    if not ts:
        return "—"
    return dt(ts, offset_hours).strftime("%d.%m")


def in_work_hours(work_from: int, work_to: int, tz_offset: int, at: float | None = None) -> bool:
    h = dt(at, tz_offset).hour
    work_from, work_to = int(work_from), int(work_to)
    if work_from == work_to:
        return True
    if work_from < work_to:
        return work_from <= h < work_to
    return h >= work_from or h < work_to


SPIN_RE = re.compile(r"\{([^{}]*\|[^{}]*)\}")


def spintax(text: str) -> str:
    """{привет|здравствуй|добрый день} -> один из вариантов."""
    text = str(text or "")
    for _ in range(6):
        m = SPIN_RE.search(text)
        if not m:
            break
        variants = m.group(1).split("|")
        text = text[: m.start()] + random.choice(variants) + text[m.end():]
    return text


def render(text: str, **values) -> str:
    out = spintax(text)
    for key, value in values.items():
        out = out.replace("{" + key + "}", str(value))
    return out.strip()


def esc(value) -> str:
    return html.escape(str(value or ""))


def short(value, limit: int = 45) -> str:
    value = " ".join(str(value or "").split())
    return value if len(value) <= limit else value[: limit - 1] + "…"


def fmt_num(value) -> str:
    try:
        return f"{int(value):,}".replace(",", " ")
    except (TypeError, ValueError):
        return str(value)


async def human_pause(client=None, chat_id=None, lo: float = 1.5, hi: float = 4.0) -> None:
    """Пауза с «печатает…», чтобы не выглядеть роботом."""
    delay = random.uniform(lo, hi)
    if client is not None and chat_id is not None:
        try:
            async with client.action(chat_id, "typing"):
                await asyncio.sleep(delay)
            return
        except Exception:
            pass
    await asyncio.sleep(delay)


def jitter(lo: float, hi: float) -> float:
    lo, hi = float(lo), float(hi)
    if hi <= lo:
        return max(lo, 1.0)
    return random.uniform(lo, hi)


def split_variants(text: str) -> list[str]:
    """Несколько вариантов текста разделяются строкой --- """
    parts = re.split(r"\n\s*-{3,}\s*\n", str(text or ""))
    return [p.strip() for p in parts if p.strip()]


def parse_hours(text: str) -> tuple[int, int] | None:
    m = re.fullmatch(r"\s*(\d{1,2})\s*[-—–:]\s*(\d{1,2})\s*", str(text or ""))
    if not m:
        return None
    a, b = int(m.group(1)), int(m.group(2))
    if not (0 <= a <= 24 and 0 <= b <= 24):
        return None
    return a, b
