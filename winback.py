"""Win-back campaign: two messages after a customer's service has ended.

Decisions and storage only; no Telegram or server calls. Every rule errs on the
side of *not* messaging: an account that cannot be verified counts as active.
"""
import secrets
from datetime import datetime, timedelta, timezone

from storage import _connect, _json_loads, _tx, get_content, now_iso

DAY = 86_400
CODE_VALID_DAYS = 7
STAGE_WINDOW_DAYS = 7          # the second message is never sent later than days2 + this
CODE_PREFIX = "WB-"
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"

NUMBERS = {  # key: (default, minimum, maximum)
    "days1": (3, 1, 60), "days2": (10, 2, 90),
    "percent1": (10, 0, 90), "percent2": (15, 0, 90),
}
TEXTS = {
    "text1": "👋 {name} عزیز، سرویس شما چند روز پیش تمام شد.\nهر وقت خواستید دوباره وصل شوید، ما همین‌جا هستیم.",
    "text2": "💙 {name} عزیز، دلمان برایتان تنگ شده!\nاین آخرین یادآوری ماست؛ با چند لمس دوباره وصل شوید.",
}


def config() -> dict:
    result = {"enabled": get_content("winback:enabled") == "1"}
    for key, (default, _low, _high) in NUMBERS.items():
        raw = get_content(f"winback:{key}")
        result[key] = int(raw) if raw.isdigit() else default
    for key, default in TEXTS.items():
        result[key] = get_content(f"winback:{key}") or default
    return result


def new_code() -> str:
    return CODE_PREFIX + "".join(secrets.choice(ALPHABET) for _ in range(8))


def v2ray_end(status: dict, now: float) -> tuple[bool, float | None]:
    """(ended, end timestamp if the server knows it)."""
    if status.get("waiting_first_use"):
        return False, None
    expiry = int(status.get("expiry_ms") or 0) / 1000
    if 0 < expiry <= now:
        return True, expiry
    total = int(status.get("total_bytes") or 0)
    if total > 0 and int(status.get("remaining_bytes") or 0) <= 0:
        return True, None
    return False, None  # includes accounts disabled by hand


def openvpn_end(info: dict, state_code: int | None, quota_bytes: int, now: float) -> tuple[bool, float | None]:
    if not info.get("found") or state_code == 0:
        return False, None
    expiry = info.get("expiry")
    if isinstance(expiry, datetime):
        if expiry.tzinfo is None:
            expiry = expiry.replace(tzinfo=timezone.utc)
        if expiry.timestamp() <= now:
            return True, expiry.timestamp()
    used = int(info.get("total_download") or 0) + int(info.get("total_upload") or 0)
    if quota_bytes > 0 and info.get("usage_available") and used >= quota_bytes:
        return True, None
    return state_code == 3, None


def due_stage(ended_at: float, now: float, cfg: dict) -> int:
    days = (now - ended_at) / DAY
    if cfg["days1"] <= days < cfg["days2"]:
        return 1
    if cfg["days2"] <= days < cfg["days2"] + STAGE_WINDOW_DAYS:
        return 2
    return 0


# --------------------------------------------------------------------- database

def candidates() -> dict:
    """{tg_id: [account, ...]} (trials included) for customers who bought or tried."""
    conn = _connect()
    try:
        buyers = {int(r[0]) for r in conn.execute(
            "SELECT tg_id FROM transactions WHERE payment_kind!='owner' "
            "AND order_id NOT IN (SELECT order_id FROM cancelled_orders) "
            "UNION SELECT tg_id FROM users WHERE legacy_purchase_qualified=1"
        )}
        rows = conn.execute(
            "SELECT id,tg_id,service,identifier,data_json,updated_at FROM accounts "
            "WHERE service IN ('openvpn','v2ray')"
        ).fetchall()
    finally:
        conn.close()
    users: dict = {}
    for row in rows:
        data = _json_loads(row["data_json"], {})
        item = dict(data) if isinstance(data, dict) else {}
        item.update(account_id=int(row["id"]), tg_id=int(row["tg_id"]), service=row["service"],
                    identifier=row["identifier"], updated_at=row["updated_at"])
        users.setdefault(item["tg_id"], []).append(item)
    return {
        tg_id: items for tg_id, items in users.items()
        if tg_id in buyers or any(a.get("is_test") for a in items)
    }


def remembered_end(account: dict) -> float | None:
    """The end seen earlier for this unchanged account row, if any."""
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT ended_at FROM winback_accounts WHERE account_id=? AND updated_at=?",
            (account["account_id"], account["updated_at"]),
        ).fetchone()
        return float(row[0]) if row else None
    finally:
        conn.close()


def remember_end(account: dict, ended_at: float | None, now: float) -> float:
    """Store and return the end time. Without a server date, use the earliest evidence."""
    known = remembered_end(account)
    with _tx(immediate=True) as conn:
        if ended_at is None:
            ended_at = known
        if ended_at is None:
            row = conn.execute(
                "SELECT expired_sent_at FROM account_expiry_notifications "
                "WHERE account_id=? AND expired_cycle_key=?",
                (account["account_id"], account["updated_at"]),
            ).fetchone()
            ended_at = datetime.fromisoformat(row[0]).timestamp() if row and row[0] else now
        conn.execute(
            "INSERT OR REPLACE INTO winback_accounts(account_id,updated_at,ended_at) VALUES(?,?,?)",
            (account["account_id"], account["updated_at"], float(ended_at)),
        )
    return float(ended_at)


def bought_since(tg_id: int, ended_at: float) -> bool:
    since = datetime.fromtimestamp(ended_at, timezone.utc).isoformat()
    conn = _connect()
    try:
        return conn.execute(
            "SELECT 1 FROM transactions WHERE tg_id=? AND created_at>? "
            "AND order_id NOT IN (SELECT order_id FROM cancelled_orders)",
            (int(tg_id), since),
        ).fetchone() is not None
    finally:
        conn.close()


def claim(tg_id: int, stage: int, ended_at: float, percent: int) -> int:
    """Reserve one message per user, stage and expiry period. Returns a row id or 0."""
    with _tx(immediate=True) as conn:
        if conn.execute(
            "SELECT 1 FROM winback_messages WHERE tg_id=? AND stage=? AND claimed_at>=?",
            (int(tg_id), int(stage), float(ended_at)),
        ).fetchone():
            return 0
        return conn.execute(
            "INSERT INTO winback_messages(tg_id,stage,percent,claimed_at) VALUES(?,?,?,?)",
            (int(tg_id), int(stage), int(percent), datetime.now(timezone.utc).timestamp()),
        ).lastrowid


def attach_code(message_id: int, code: str):
    with _tx(immediate=True) as conn:
        conn.execute("UPDATE winback_messages SET code=? WHERE id=?", (code, message_id))


def mark_sent(message_id: int):
    with _tx(immediate=True) as conn:
        conn.execute("UPDATE winback_messages SET sent_at=? WHERE id=?", (now_iso(), message_id))


def report() -> dict:
    conn = _connect()
    try:
        sent = {int(r[0]): int(r[1]) for r in conn.execute(
            "SELECT stage,COUNT(*) FROM winback_messages WHERE sent_at!='' GROUP BY stage"
        )}
        codes = int(conn.execute("SELECT COUNT(*) FROM winback_messages WHERE code!=''").fetchone()[0])
        used = conn.execute(
            "SELECT COUNT(*),COALESCE(SUM(t.gateway_toman+t.wallet_used_toman),0),"
            "COALESCE(SUM(t.coupon_discount_toman),0) FROM transactions t "
            "WHERE t.coupon_code IN (SELECT code FROM winback_messages WHERE code!='') "
            "AND t.order_id NOT IN (SELECT order_id FROM cancelled_orders)"
        ).fetchone()
    finally:
        conn.close()
    return {"sent1": sent.get(1, 0), "sent2": sent.get(2, 0), "codes": codes,
            "used": int(used[0]), "revenue": int(used[1]), "discount": int(used[2])}
