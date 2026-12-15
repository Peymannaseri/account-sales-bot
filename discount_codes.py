"""Discount codes (coupons) created by the admin and redeemed by customers.

A code carries a percentage, an optional expiry, a scope (new purchases, renewals or both),
an optional service filter and optional usage limits. Everything here is blocking; the bot
calls it through ``run_blocking``.

Money rules (kept deliberately simple and safe):
* the discount is a percentage of the price that is still payable *after* the referral
  discount, optionally capped by ``max_discount_toman``;
* the discounted price never drops below zero;
* a code is only *counted as used* when the order is really paid and delivered
  (``redeem`` is called from the order finalizer) and the use is given back when the
  admin cancels that order (``release``).
"""
import re
import sqlite3
from datetime import datetime, timedelta, timezone

import storage
from storage import _connect, _tx, now_iso

SCOPES = ("buy", "renew", "both")
SCOPE_LABELS = {"buy": "فقط خرید جدید", "renew": "فقط تمدید", "both": "خرید و تمدید"}
SERVICE_LABELS = {"": "همه سرویس‌ها", "openvpn": "فقط OpenVPN", "v2ray": "فقط V2Ray"}

CODE_RE = re.compile(r"^[A-Z0-9_-]{3,32}$")
_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
MAX_EXPIRY_DAYS = 3650


class DiscountError(ValueError):
    """User-facing (Persian) validation error."""


# ----------------------------------------------------------------- pure helpers

def to_ascii_digits(text: str) -> str:
    return str(text or "").translate(_DIGITS)


def normalize_code(raw: str) -> str:
    """Upper-cased code, or '' when it is not a valid code string."""
    code = to_ascii_digits(raw).strip().upper()
    return code if CODE_RE.match(code) else ""


def parse_int(raw: str, *, minimum: int, maximum: int) -> int:
    text = to_ascii_digits(raw).replace(",", "").replace("٬", "").strip()
    if not re.fullmatch(r"\d{1,12}", text):
        raise DiscountError("یک عدد صحیح ارسال کنید.")
    value = int(text)
    if value < minimum or value > maximum:
        raise DiscountError(f"عدد باید بین {minimum:,} و {maximum:,} باشد.")
    return value


def parse_expiry(raw: str, now: datetime | None = None) -> str:
    """'' (never) or an ISO UTC timestamp.

    Accepts: ``0`` / ``-`` (no expiry), a number of days from now (``7``) or a
    Gregorian date ``YYYY-MM-DD`` (valid until the end of that day, UTC).
    """
    now = now or datetime.now(timezone.utc)
    text = to_ascii_digits(raw).strip()
    if text in {"0", "-", "", "بدون", "نامحدود"}:
        return ""
    if re.fullmatch(r"\d{1,5}", text):
        days = int(text)
        if days < 1 or days > MAX_EXPIRY_DAYS:
            raise DiscountError(f"تعداد روز باید بین 1 و {MAX_EXPIRY_DAYS} باشد.")
        return (now + timedelta(days=days)).isoformat()
    m = re.fullmatch(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})", text)
    if m:
        try:
            end = datetime(int(m[1]), int(m[2]), int(m[3]), 23, 59, 59, tzinfo=timezone.utc)
        except ValueError:
            raise DiscountError("تاریخ معتبر نیست.")
        if end <= now:
            raise DiscountError("تاریخ انقضا باید در آینده باشد.")
        if end - now > timedelta(days=MAX_EXPIRY_DAYS):
            raise DiscountError("تاریخ انقضا بیش از حد دور است.")
        return end.isoformat()
    raise DiscountError("فرمت درست نیست. تعداد روز (مثلاً 30)، تاریخ میلادی مثل 2026-12-31 یا 0 برای بدون انقضا.")


def is_expired(expires_at: str, now: datetime | None = None) -> bool:
    if not expires_at:
        return False
    try:
        dt = datetime.fromisoformat(str(expires_at).replace("Z", "+00:00"))
    except Exception:
        return True  # unreadable expiry: fail closed
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return (now or datetime.now(timezone.utc)) >= dt


def compute_discount(percent: int, amount_toman: int, max_discount_toman: int = 0) -> int:
    amount = max(int(amount_toman or 0), 0)
    percent = max(0, min(int(percent or 0), 100))
    discount = (amount * percent) // 100
    cap = int(max_discount_toman or 0)
    if cap > 0:
        discount = min(discount, cap)
    return max(min(discount, amount), 0)


def format_expiry(expires_at: str) -> str:
    if not expires_at:
        return "بدون انقضا"
    try:
        dt = datetime.fromisoformat(str(expires_at).replace("Z", "+00:00"))
        return dt.strftime("%Y-%m-%d %H:%M UTC") + (" (منقضی‌شده)" if is_expired(expires_at) else "")
    except Exception:
        return str(expires_at)


# --------------------------------------------------------------------- database

def _item(row) -> dict:
    d = dict(row)
    d["active"] = bool(d.get("active"))
    return d


def create_code(*, code: str, percent: int, scope: str, expires_at: str = "", service: str = "",
                max_uses: int = 0, per_user_limit: int = 1, max_discount_toman: int = 0,
                min_price_toman: int = 0, note: str = "", created_by: int = 0,
                owner_tg_id: int = 0) -> dict:
    code = normalize_code(code)
    if not code:
        raise DiscountError("کد باید ۳ تا ۳۲ کاراکتر و فقط شامل حروف انگلیسی، عدد، - و _ باشد.")
    if not 1 <= int(percent) <= 100:
        raise DiscountError("درصد تخفیف باید بین 1 تا 100 باشد.")
    if scope not in SCOPES:
        raise DiscountError("نوع استفاده نامعتبر است.")
    if service not in SERVICE_LABELS:
        raise DiscountError("سرویس نامعتبر است.")
    ts = now_iso()
    try:
        with _tx(immediate=True) as conn:
            cur = conn.execute(
                """INSERT INTO discount_codes(code,percent,scope,service,expires_at,max_uses,
                       per_user_limit,max_discount_toman,min_price_toman,note,active,used_count,
                       created_by,created_at,updated_at,owner_tg_id)
                   VALUES(?,?,?,?,?,?,?,?,?,?,1,0,?,?,?,?)""",
                (code, int(percent), scope, service, str(expires_at or ""), max(int(max_uses), 0),
                 max(int(per_user_limit), 0), max(int(max_discount_toman), 0),
                 max(int(min_price_toman), 0), str(note or "")[:200], int(created_by), ts, ts, int(owner_tg_id)),
            )
            row = conn.execute("SELECT * FROM discount_codes WHERE id=?", (cur.lastrowid,)).fetchone()
    except sqlite3.IntegrityError:
        raise DiscountError("این کد قبلاً ثبت شده است.")
    return _item(row)


def get_code(code_id: int) -> dict | None:
    conn = _connect()
    try:
        row = conn.execute("SELECT * FROM discount_codes WHERE id=?", (int(code_id),)).fetchone()
        return _item(row) if row else None
    finally:
        conn.close()


def find_code(code: str) -> dict | None:
    code = normalize_code(code)
    if not code:
        return None
    conn = _connect()
    try:
        row = conn.execute("SELECT * FROM discount_codes WHERE code=?", (code,)).fetchone()
        return _item(row) if row else None
    finally:
        conn.close()


def list_codes(offset: int = 0, limit: int = 6) -> tuple[list[dict], int]:
    conn = _connect()
    try:
        total = int(conn.execute("SELECT COUNT(*) FROM discount_codes WHERE owner_tg_id=0").fetchone()[0])
        rows = conn.execute(
            "SELECT * FROM discount_codes WHERE owner_tg_id=0 ORDER BY id DESC LIMIT ? OFFSET ?",
            (max(int(limit), 1), max(int(offset), 0)),
        ).fetchall()
        return [_item(r) for r in rows], total
    finally:
        conn.close()


def has_usable_code(action: str, now: datetime | None = None, tg_id: int = 0) -> bool:
    """True when at least one active, unexpired, not exhausted code applies to ``action``.

    Used to decide whether to show the "have a discount code?" step at all.
    """
    conn = _connect()
    try:
        rows = conn.execute(
            """SELECT expires_at,max_uses,used_count FROM discount_codes
               WHERE active=1 AND scope IN (?, 'both') AND owner_tg_id IN (0, ?)""",
            (str(action), int(tg_id)),
        ).fetchall()
    finally:
        conn.close()
    for r in rows:
        if is_expired(r["expires_at"], now):
            continue
        if int(r["max_uses"] or 0) > 0 and int(r["used_count"] or 0) >= int(r["max_uses"]):
            continue
        return True
    return False


def set_active(code_id: int, active: bool) -> bool:
    with _tx(immediate=True) as conn:
        cur = conn.execute(
            "UPDATE discount_codes SET active=?,updated_at=? WHERE id=?",
            (1 if active else 0, now_iso(), int(code_id)),
        )
        return cur.rowcount > 0


def delete_code(code_id: int) -> bool:
    """Remove the code. Past redemptions stay in the ledger (they reference the id only)."""
    with _tx(immediate=True) as conn:
        cur = conn.execute("DELETE FROM discount_codes WHERE id=?", (int(code_id),))
        return cur.rowcount > 0


_EDITABLE = {
    "percent": ("percent", 1, 100),
    "max_uses": ("max_uses", 0, 10_000_000),
    "per_user": ("per_user_limit", 0, 10_000),
    "max_discount": ("max_discount_toman", 0, 9_000_000_000),
    "min_price": ("min_price_toman", 0, 9_000_000_000),
}


def update_number(code_id: int, field: str, value: int) -> bool:
    if field not in _EDITABLE:
        raise DiscountError("فیلد نامعتبر است.")
    column, lo, hi = _EDITABLE[field]
    value = int(value)
    if value < lo or value > hi:
        raise DiscountError(f"عدد باید بین {lo:,} و {hi:,} باشد.")
    with _tx(immediate=True) as conn:
        cur = conn.execute(
            f"UPDATE discount_codes SET {column}=?,updated_at=? WHERE id=?",
            (value, now_iso(), int(code_id)),
        )
        return cur.rowcount > 0


def update_expiry(code_id: int, expires_at: str) -> bool:
    with _tx(immediate=True) as conn:
        cur = conn.execute(
            "UPDATE discount_codes SET expires_at=?,updated_at=? WHERE id=?",
            (str(expires_at or ""), now_iso(), int(code_id)),
        )
        return cur.rowcount > 0


def update_choice(code_id: int, field: str, value: str) -> bool:
    if field == "scope" and value in SCOPES:
        column = "scope"
    elif field == "service" and value in SERVICE_LABELS:
        column = "service"
    else:
        raise DiscountError("مقدار نامعتبر است.")
    with _tx(immediate=True) as conn:
        cur = conn.execute(
            f"UPDATE discount_codes SET {column}=?,updated_at=? WHERE id=?",
            (value, now_iso(), int(code_id)),
        )
        return cur.rowcount > 0


def user_use_count(code_id: int, tg_id: int) -> int:
    conn = _connect()
    try:
        return int(conn.execute(
            "SELECT COUNT(*) FROM discount_redemptions WHERE code_id=? AND tg_id=?",
            (int(code_id), int(tg_id)),
        ).fetchone()[0])
    finally:
        conn.close()


def check_code(row: dict | None, *, tg_id: int, action: str, service: str, price_toman: int,
               now: datetime | None = None) -> dict:
    """Validate ``row`` for this purchase.

    Returns ``{"ok": True, "code": row, "discount_toman": n}`` or
    ``{"ok": False, "error": "<Persian message>"}``. Never raises for bad codes.
    """
    def fail(msg: str) -> dict:
        return {"ok": False, "error": msg}

    if not row:
        return fail("کد تخفیف معتبر نیست.")
    owner = int(row.get("owner_tg_id") or 0)
    if owner and owner != int(tg_id):
        return fail("کد تخفیف معتبر نیست.")
    if not row.get("active"):
        return fail("این کد تخفیف غیرفعال است.")
    if is_expired(row.get("expires_at", ""), now):
        return fail("مهلت استفاده از این کد تخفیف تمام شده است.")
    scope = row.get("scope")
    if scope != "both" and scope != action:
        return fail(
            "این کد فقط برای خرید جدید قابل استفاده است." if scope == "buy"
            else "این کد فقط برای تمدید قابل استفاده است."
        )
    if row.get("service") and row["service"] != service:
        return fail(f"این کد فقط برای {SERVICE_LABELS.get(row['service'], '')} معتبر است.")
    if int(row.get("max_uses") or 0) > 0 and int(row.get("used_count") or 0) >= int(row["max_uses"]):
        return fail("ظرفیت استفاده از این کد تخفیف تمام شده است.")
    limit = int(row.get("per_user_limit") or 0)
    if limit > 0 and user_use_count(int(row["id"]), tg_id) >= limit:
        return fail("شما قبلاً از این کد تخفیف استفاده کرده‌اید.")
    if int(row.get("min_price_toman") or 0) > int(price_toman or 0):
        return fail(f"این کد برای بسته‌های حداقل {int(row['min_price_toman']):,} تومان قابل استفاده است.")
    discount = compute_discount(int(row["percent"]), int(price_toman), int(row.get("max_discount_toman") or 0))
    if discount <= 0:
        return fail("این کد تخفیف روی این بسته اعمال نمی‌شود.")
    return {"ok": True, "code": row, "discount_toman": discount}


def validate(code: str, *, tg_id: int, action: str, service: str, price_toman: int,
             now: datetime | None = None) -> dict:
    return check_code(find_code(code), tg_id=tg_id, action=action, service=service,
                      price_toman=price_toman, now=now)


def redeem(order_id: str, *, code_id: int, tg_id: int, discount_toman: int, action: str) -> bool:
    """Count one use for a paid order. Idempotent per ``order_id``; True only the first time."""
    order_id = str(order_id or "").strip()
    if not order_id or not int(code_id or 0):
        return False
    with _tx(immediate=True) as conn:
        cur = conn.execute(
            """INSERT OR IGNORE INTO discount_redemptions(order_id,code_id,tg_id,discount_toman,action,created_at)
               VALUES(?,?,?,?,?,?)""",
            (order_id, int(code_id), int(tg_id), max(int(discount_toman), 0), str(action), now_iso()),
        )
        if cur.rowcount <= 0:
            return False
        conn.execute(
            "UPDATE discount_codes SET used_count=used_count+1,updated_at=? WHERE id=?",
            (now_iso(), int(code_id)),
        )
        return True


def release(order_id: str) -> bool:
    """Give the use back when an order is cancelled. Idempotent."""
    order_id = str(order_id or "").strip()
    if not order_id:
        return False
    with _tx(immediate=True) as conn:
        row = conn.execute(
            "SELECT code_id FROM discount_redemptions WHERE order_id=?", (order_id,)
        ).fetchone()
        if not row:
            return False
        conn.execute("DELETE FROM discount_redemptions WHERE order_id=?", (order_id,))
        conn.execute(
            "UPDATE discount_codes SET used_count=MAX(used_count-1,0),updated_at=? WHERE id=?",
            (now_iso(), int(row["code_id"])),
        )
        return True


def usage_summary(code_id: int) -> dict:
    conn = _connect()
    try:
        row = conn.execute(
            """SELECT COUNT(*) AS uses, COALESCE(SUM(discount_toman),0) AS total,
                      COUNT(DISTINCT tg_id) AS users
               FROM discount_redemptions WHERE code_id=?""",
            (int(code_id),),
        ).fetchone()
        return {"uses": int(row["uses"]), "total_discount_toman": int(row["total"]),
                "users": int(row["users"])}
    finally:
        conn.close()


def describe(row: dict) -> str:
    """Plain (non-HTML) one-line summary used in lists."""
    state = "✅" if row.get("active") and not is_expired(row.get("expires_at", "")) else "⛔"
    uses = int(row.get("used_count") or 0)
    cap = int(row.get("max_uses") or 0)
    return f"{state} {row['code']} — {int(row['percent'])}٪ — {SCOPE_LABELS.get(row['scope'], row['scope'])} — {uses}/{cap if cap else '∞'}"
