"""Wallet gift codes and gift cards created by the admin and redeemed by customers.

A gift *card* is a random single-use code; a *promo* code is one code that several
different customers may redeem, once each. Everything here is blocking; the bot
calls it through ``run_blocking``.
"""
import secrets
from datetime import datetime, timedelta, timezone

import discount_codes
from storage import MAX_WALLET_BALANCE_TOMAN, _connect, _ensure_user, _tx, now_iso

MIN_AMOUNT = 1_000
MAX_AMOUNT = 100_000_000
MAX_CARDS_PER_BATCH = 100
# No 0/O/1/I: cards are often typed by hand.
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


class GiftError(ValueError):
    """User-facing (Persian) validation error."""


def random_code() -> str:
    return "GIFT-" + "".join(secrets.choice(ALPHABET) for _ in range(10))


def create_codes(amount_toman: int, *, count: int = 1, max_uses: int = 1,
                 expiry_days: int = 0, code: str = "", admin_tg_id: int = 0) -> list[str]:
    amount, count, max_uses = int(amount_toman), int(count), int(max_uses)
    days = int(expiry_days)
    if not MIN_AMOUNT <= amount <= MAX_AMOUNT:
        raise GiftError(f"مبلغ باید بین {MIN_AMOUNT:,} و {MAX_AMOUNT:,} تومان باشد.")
    if not 1 <= count <= MAX_CARDS_PER_BATCH:
        raise GiftError(f"تعداد کارت باید بین ۱ و {MAX_CARDS_PER_BATCH} باشد.")
    if not 1 <= max_uses <= 100_000:
        raise GiftError("تعداد استفاده باید بین ۱ و ۱۰۰٬۰۰۰ باشد.")
    if not 0 <= days <= 3650:
        raise GiftError("اعتبار باید بین ۰ و ۳۶۵۰ روز باشد.")
    custom = ""
    if code:
        custom = discount_codes.normalize_code(code)
        if not custom or count != 1:
            raise GiftError("کد باید ۳ تا ۳۲ حرف انگلیسی، عدد، - یا _ باشد.")
    expires = (datetime.now(timezone.utc) + timedelta(days=days)).isoformat() if days else ""
    created = []
    with _tx(immediate=True) as conn:
        for _ in range(count):
            value = custom or random_code()
            if conn.execute("SELECT 1 FROM gift_codes WHERE code=?", (value,)).fetchone():
                raise GiftError("این کد قبلاً ساخته شده است.")
            conn.execute(
                "INSERT INTO gift_codes(code,amount_toman,max_uses,expires_at,created_by,created_at) "
                "VALUES(?,?,?,?,?,?)",
                (value, amount, max_uses, expires, int(admin_tg_id), now_iso()),
            )
            created.append(value)
    return created


def redeem(raw_code: str, tg_id: int) -> tuple[int, int]:
    """Credit the wallet exactly once per (code, user). Returns (amount, new balance)."""
    code = discount_codes.normalize_code(raw_code)
    if not code:
        raise GiftError("کد واردشده معتبر نیست.")
    tg_id = int(tg_id)
    # One write transaction: the checks, the use counter and the money move together.
    with _tx(immediate=True) as conn:
        row = conn.execute("SELECT * FROM gift_codes WHERE code=?", (code,)).fetchone()
        if not row or not row["active"]:
            raise GiftError("کد واردشده معتبر نیست.")
        if row["expires_at"] and datetime.fromisoformat(row["expires_at"]) <= datetime.now(timezone.utc):
            raise GiftError("مهلت این کد تمام شده است.")
        if conn.execute(
            "SELECT 1 FROM gift_redemptions WHERE code_id=? AND tg_id=?", (row["id"], tg_id)
        ).fetchone():
            raise GiftError("شما قبلاً از این کد استفاده کرده‌اید.")
        if row["used_count"] >= row["max_uses"]:
            raise GiftError("ظرفیت استفاده از این کد تمام شده است.")
        amount = int(row["amount_toman"])
        _ensure_user(conn, tg_id)
        wallet = conn.execute("SELECT balance_toman FROM wallets WHERE tg_id=?", (tg_id,)).fetchone()
        balance = int(wallet[0] if wallet else 0) + amount
        if balance > MAX_WALLET_BALANCE_TOMAN:
            raise GiftError("موجودی کیف پول از سقف مجاز بیشتر می‌شود.")
        conn.execute("UPDATE wallets SET balance_toman=? WHERE tg_id=?", (balance, tg_id))
        conn.execute(
            "INSERT INTO wallet_transactions(tx_id,tg_id,kind,delta_toman,balance_after_toman,note,meta_json,created_at) "
            "VALUES(?,?,?,?,?,?,'{}',?)",
            (f"gift:{row['id']}:{tg_id}", tg_id, "gift_code", amount, balance, f"کد هدیه {code}", now_iso()),
        )
        conn.execute(
            "INSERT INTO gift_redemptions(code_id,tg_id,amount_toman,created_at) VALUES(?,?,?,?)",
            (row["id"], tg_id, amount, now_iso()),
        )
        conn.execute("UPDATE gift_codes SET used_count=used_count+1 WHERE id=?", (row["id"],))
    return amount, balance


def list_codes(offset: int = 0, limit: int = 8) -> tuple[list[dict], int]:
    conn = _connect()
    try:
        total = int(conn.execute("SELECT COUNT(*) FROM gift_codes").fetchone()[0])
        rows = conn.execute(
            "SELECT * FROM gift_codes ORDER BY id DESC LIMIT ? OFFSET ?", (limit, offset)
        ).fetchall()
        return [dict(r) for r in rows], total
    finally:
        conn.close()


def get_code(code_id: int) -> dict:
    conn = _connect()
    try:
        row = conn.execute("SELECT * FROM gift_codes WHERE id=?", (int(code_id),)).fetchone()
        return dict(row) if row else {}
    finally:
        conn.close()


def toggle(code_id: int):
    with _tx(immediate=True) as conn:
        conn.execute("UPDATE gift_codes SET active=1-active WHERE id=?", (int(code_id),))
