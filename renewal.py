"""Pure decision helpers for the 90% usage warning and wallet auto-renewal.

No Telegram, SQLite or network code here. Every rule errs on the side of *not*
charging: when the expiry date cannot be established, nothing is renewed.
"""
from __future__ import annotations

from datetime import datetime, timezone

USAGE_WARNING_PERCENT = 90

NOTICE_BEFORE_SECONDS = 3 * 86_400     # advance notice
V2RAY_RENEW_BEFORE_SECONDS = 86_400    # 3x-ui renewal is additive: renew on the last day
OPENVPN_RENEW_BEFORE_SECONDS = 0       # a new profile replaces the old one: wait for the end
MIN_NOTICE_SECONDS = 12 * 3600         # the customer always gets this long to cancel
EXPIRED_GRACE_SECONDS = 3 * 86_400     # never charge for a long-abandoned account
MAX_ATTEMPTS_PER_CYCLE = 3


def v2ray_usage_reached(status: dict, percent: int = USAGE_WARNING_PERCENT) -> bool:
    if not isinstance(status, dict) or status.get("waiting_first_use"):
        return False
    total = int(status.get("total_bytes") or 0)
    if total <= 0:
        return False
    used = total - max(int(status.get("remaining_bytes") or 0), 0)
    return used * 100 >= total * percent and used < total


def openvpn_usage_reached(info: dict, quota_bytes: int, percent: int = USAGE_WARNING_PERCENT) -> bool:
    if not isinstance(info, dict) or not info.get("found") or not info.get("usage_available"):
        return False
    total = int(quota_bytes or 0)
    if total <= 0:
        return False
    used = int(info.get("total_download") or 0) + int(info.get("total_upload") or 0)
    return used * 100 >= total * percent and used < total


def v2ray_expiry(status: dict, now: float) -> float | None:
    if not isinstance(status, dict) or status.get("waiting_first_use"):
        return None
    expiry = int(status.get("expiry_ms") or 0) / 1000
    if expiry <= 0:
        return None
    volume_left = int(status.get("total_bytes") or 0) <= 0 or int(status.get("remaining_bytes") or 0) > 0
    if not status.get("enabled", True) and expiry > now and volume_left:
        return None  # disabled by hand, not by the panel's own limits
    return expiry


def openvpn_expiry(info: dict, state_code: int | None, last_seen: float = 0) -> float | None:
    """``last_seen`` covers a finished ("used") profile that no longer reports its end."""
    if not isinstance(info, dict) or not info.get("found") or state_code == 0:
        return None  # waiting: not started yet (for example just renewed)
    expiry = info.get("expiry")
    if isinstance(expiry, datetime):
        if expiry.tzinfo is None:
            expiry = expiry.replace(tzinfo=timezone.utc)
        return expiry.timestamp()
    if state_code == 3 and last_seen:
        return float(last_seen)
    return None


def decide(service: str, expiry: float | None, now: float, state: dict, signature: str) -> str:
    """Return "none", "notice" or "renew" for one enabled account."""
    if expiry is None:
        return "none"
    left = expiry - now
    if left > NOTICE_BEFORE_SECONDS or left < -EXPIRED_GRACE_SECONDS:
        return "none"
    cycle = str(int(expiry))
    if str(state.get("done_cycle") or "") == cycle:
        return "none"
    if str(state.get("notice_cycle") or "") != cycle or state.get("notice_signature") != signature:
        return "notice"  # new period, or the package/price changed since the last notice
    before = V2RAY_RENEW_BEFORE_SECONDS if service == "v2ray" else OPENVPN_RENEW_BEFORE_SECONDS
    if left <= before and now - float(state.get("notice_at") or 0) >= MIN_NOTICE_SECONDS:
        return "renew"
    return "none"
