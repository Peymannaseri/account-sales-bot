"""Pure decision helpers for removing local accounts that no longer exist on the servers.

No Telegram, SQLite or network code here: the bot gathers the remote facts and this
module decides which local rows are safe to drop. Every rule errs on the side of
*keeping* an account, because deleting a customer's record by mistake is far worse
than leaving a stale one for the next scan.
"""
from datetime import datetime, timedelta, timezone

# Accounts touched this recently are never removed: a purchase or renewal may still be
# writing to the server and to the local table at this very moment.
RECENT_GRACE_SECONDS = 15 * 60

# If a scan would remove more than this share of one service's accounts (and at least
# MIN_ACCOUNTS_FOR_RATIO_GUARD of them), the remote answer is probably wrong (wrong
# router, wrong inbound, partial reply) and nothing is removed for that service.
MAX_MISSING_RATIO = 0.5
MIN_ACCOUNTS_FOR_RATIO_GUARD = 10


def _without_realm(name: str) -> str:
    return (name or "").split("@", 1)[0]


def _parse_ts(value: str):
    try:
        dt = datetime.fromisoformat(str(value or "").replace("Z", "+00:00"))
    except Exception:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def is_recent(updated_at: str, now: datetime | None = None,
              grace_seconds: int = RECENT_GRACE_SECONDS) -> bool:
    """True when the row changed within the grace window (or its timestamp is unreadable)."""
    ts = _parse_ts(updated_at)
    if ts is None:
        return True
    current = now or datetime.now(timezone.utc)
    return current - ts < timedelta(seconds=int(grace_seconds))


def openvpn_name_index(names) -> tuple[set, set]:
    """(exact casefolded names, realm-less casefolded names) of the users on User Manager."""
    exact = {str(n).strip().casefold() for n in names if str(n or "").strip()}
    base = {_without_realm(n) for n in exact}
    return exact, base


def openvpn_exists(identifier: str, index: tuple[set, set]) -> bool:
    exact, base = index
    key = str(identifier or "").strip().casefold()
    if not key:
        return True  # nothing to look up, keep the row
    # Same leniency as the bot's user lookup: a match with or without the @realm counts.
    return key in exact or _without_realm(key) in base


def guard_ratio(total: int, missing: int) -> bool:
    """False when the number of missing accounts is implausibly large for this service."""
    if total >= MIN_ACCOUNTS_FOR_RATIO_GUARD and missing / max(total, 1) > MAX_MISSING_RATIO:
        return False
    return True


def split_recent(rows: list[dict], now: datetime | None = None) -> tuple[list[dict], list[dict]]:
    """(candidates, skipped_recent) from rows carrying an ``updated_at`` field."""
    candidates, recent = [], []
    for row in rows:
        (recent if is_recent(row.get("updated_at", ""), now) else candidates).append(row)
    return candidates, recent
