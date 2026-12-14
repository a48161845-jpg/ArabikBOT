"""Лимиты и прогревание аккаунтов."""

from db import WARMUP_CAPS


def throttle_factor(settings: dict, now_ts: float) -> float:
    """Общий тормоз после PeerFlood/SpamBot: режем лимиты всем на сутки."""
    raw_until = float(settings.get("throttle_until") or 0)
    if raw_until and now_ts < raw_until:
        try:
            factor = float(settings.get("throttle_factor") or 0.5)
        except (TypeError, ValueError):
            factor = 0.5
        return max(0.1, min(1.0, factor))
    return 1.0


def effective_cap(
    acc: dict, warmup_enabled: bool, now_ts: float = 0, factor: float = 1.0
) -> int:
    """Сколько сообщений аккаунт может отправить сегодня."""
    base = max(0, int(acc.get("daily_cap") or 0))
    if not warmup_enabled:
        cap = base
    else:
        first = float(acc.get("first_sent_at") or 0)
        if not first:
            days = 0
        else:
            days = max(0, int((float(now_ts or 0) - first) / 86400)) if now_ts else 0
        cap = min(base, WARMUP_CAPS[min(days, len(WARMUP_CAPS) - 1)])

    if factor < 1:
        cap = max(1, int(cap * factor))
    return cap


def settings_cap(acc: dict, settings: dict, now_ts: float) -> int:
    return effective_cap(
        acc,
        bool(settings.get("warmup_enabled", 1)),
        now_ts,
        throttle_factor(settings, now_ts),
    )


def gap_range(settings: dict) -> tuple[float, float]:
    lo = float(settings.get("account_gap_min", 90) or 90)
    hi = float(settings.get("account_gap_max", 300) or 300)
    if hi < lo:
        hi = lo
    return lo, hi


def global_gap(settings: dict) -> tuple[float, float]:
    lo = float(settings.get("global_gap_min", 20) or 20)
    hi = float(settings.get("global_gap_max", 60) or 60)
    if hi < lo:
        hi = lo
    return lo, hi
