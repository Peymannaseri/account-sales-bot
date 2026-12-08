"""Admin user management: panel-side account operations + local ledger cancellation.

Pure helpers (no Telegram). Every function is blocking; the bot calls them through run_blocking.
"""
import secrets
from urllib.parse import quote

import discount_codes
import storage
from storage import _connect, _json_loads, _tx, now_iso


class UserAdminError(RuntimeError):
    pass


# ----------------------------------------------------------------- 3x-ui (V2Ray)

def v2ray_set_enabled(email: str, enabled: bool) -> None:
    from services.xui import XUIClient
    xui = XUIClient()
    client = xui.get_client(email)["client"]
    payload = xui._update_payload(
        client,
        total_bytes=int(client.get("totalGB") or 0),
        expiry_ms=int(client.get("expiryTime") or 0),
        enable=bool(enabled),
    )
    xui.post(f"/panel/api/clients/update/{quote(email, safe='')}", payload)
    after = xui.get_client(email)["client"]
    if bool(after.get("enable", True)) != bool(enabled):
        raise UserAdminError("3x-ui تغییر وضعیت را اعمال نکرد.")


def v2ray_delete(email: str) -> None:
    from services.xui import XUIClient
    xui = XUIClient()
    if xui.get_client_optional(email) is None:
        return  # already gone on the panel
    xui.post(f"/panel/api/clients/del/{quote(email, safe='')}")
    if xui.get_client_optional(email) is not None:
        raise UserAdminError("3x-ui حذف را انجام نداد؛ اکانت هنوز روی پنل وجود دارد.")


# ------------------------------------------------------- MikroTik User Manager

def _um_user(api, username: str):
    res = api.get_resource("/user-manager/user")
    rows = res.get(name=username)
    rows = rows if isinstance(rows, list) else ([rows] if rows else [])
    return res, (rows[0] if rows else None)


def openvpn_set_enabled(username: str, enabled: bool) -> None:
    from services import mikrotik
    pool, api = mikrotik.connect_mikrotik(mikrotik.settings_snapshot())
    try:
        res, rec = _um_user(api, username)
        if not rec:
            raise UserAdminError("کاربر در User Manager پیدا نشد.")
        res.set(id=mikrotik._rec_id(rec), disabled="no" if enabled else "yes")
        _, after = _um_user(api, username)
        disabled = str((after or {}).get("disabled", "")).lower() in {"true", "yes"}
        if disabled == bool(enabled):
            raise UserAdminError("User Manager تغییر وضعیت را اعمال نکرد.")
    finally:
        pool.disconnect()


def openvpn_delete(username: str) -> None:
    from services import mikrotik
    pool, api = mikrotik.connect_mikrotik(mikrotik.settings_snapshot())
    try:
        res, rec = _um_user(api, username)
        if not rec:
            return
        user_profile = api.get_resource("/user-manager/user-profile")
        assigned = user_profile.get(user=username)
        for ap in (assigned if isinstance(assigned, list) else ([assigned] if assigned else [])):
            if isinstance(ap, dict):
                mikrotik._safe_remove_user_profile(user_profile, ap)
        res.remove(id=mikrotik._rec_id(rec))
        _, after = _um_user(api, username)
        if after:
            raise UserAdminError("User Manager کاربر را حذف نکرد.")
    finally:
        pool.disconnect()


def set_enabled(service: str, identifier: str, enabled: bool) -> None:
    if service == "v2ray":
        v2ray_set_enabled(identifier, enabled)
    elif service == "openvpn":
        openvpn_set_enabled(identifier, enabled)
    else:
        raise UserAdminError("سرویس نامعتبر است.")


def delete_remote(service: str, identifier: str) -> None:
    if service == "v2ray":
        v2ray_delete(identifier)
    elif service == "openvpn":
        openvpn_delete(identifier)
    else:
        raise UserAdminError("سرویس نامعتبر است.")


# ------------------------------------------------------------------ local state

def mark_account_disabled(tg_id: int, service: str, identifier: str, disabled: bool) -> None:
    storage.upsert_account(int(tg_id), service, identifier, admin_disabled=bool(disabled))


def delete_account_local(tg_id: int, service: str, identifier: str) -> bool:
    with _tx(immediate=True) as conn:
        cur = conn.execute(
            "DELETE FROM accounts WHERE tg_id=? AND service=? AND identifier=?",
            (int(tg_id), str(service), str(identifier)),
        )
        return cur.rowcount > 0


def new_grant_order_id(tg_id: int) -> str:
    return f"grant-{int(tg_id)}-{secrets.token_hex(8)}"


def order_delivery(order_id: str) -> dict:
    """tg_id/service/identifier delivered for an order ({} when unknown)."""
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT tg_id,service,action,delivery_identifier FROM fulfillments WHERE order_id=?",
            (str(order_id),),
        ).fetchone()
        if not row:
            return {}
        return {
            "tg_id": int(row["tg_id"]), "service": str(row["service"]),
            "action": str(row["action"]), "identifier": str(row["delivery_identifier"] or ""),
        }
    finally:
        conn.close()


def order_for_account(tg_id: int, service: str, identifier: str) -> str:
    """Latest BUY order that created this account ('' when none, e.g. free grants)."""
    conn = _connect()
    try:
        row = conn.execute(
            """SELECT f.order_id FROM fulfillments f JOIN transactions t ON t.order_id=f.order_id
               WHERE f.tg_id=? AND f.service=? AND f.delivery_identifier=? AND f.action='buy'
               ORDER BY t.created_at DESC LIMIT 1""",
            (int(tg_id), str(service), str(identifier)),
        ).fetchone()
        return str(row[0]) if row else ""
    finally:
        conn.close()


def is_order_cancelled(order_id: str) -> bool:
    conn = _connect()
    try:
        return conn.execute(
            "SELECT 1 FROM cancelled_orders WHERE order_id=?", (str(order_id),)
        ).fetchone() is not None
    finally:
        conn.close()


def cancel_order(order_id: str, *, admin_tg_id: int, reason: str = "") -> dict:
    """Mark a transaction 'لغوشده'. Never deletes it; idempotent.

    * excluded from sales statistics (queries skip cancelled_orders)
    * wallet portion paid for the order is returned to the buyer
    * referral reward paid for this order is taken back from the referrer (up to their balance)
    * the order's row in purchases is removed so it no longer counts as a successful purchase
    """
    order_id = str(order_id or "").strip()
    if not order_id:
        raise UserAdminError("شناسه سفارش خالی است.")
    ts = now_iso()
    with _tx(immediate=True) as conn:
        tx = conn.execute("SELECT * FROM transactions WHERE order_id=?", (order_id,)).fetchone()
        if not tx:
            raise UserAdminError("تراکنشی برای این سفارش ثبت نشده است.")
        cur = conn.execute(
            "INSERT OR IGNORE INTO cancelled_orders(order_id,cancelled_at,cancelled_by,reason) VALUES(?,?,?,?)",
            (order_id, ts, int(admin_tg_id), str(reason or "")),
        )
        first_time = cur.rowcount > 0
        buyer = int(tx["tg_id"])
        wallet_used = int(tx["wallet_used_toman"] or 0)
        reward_row = conn.execute(
            "SELECT tg_id,delta_toman FROM wallet_transactions WHERE tx_id=?",
            (f"referral:{order_id}:reward",),
        ).fetchone()
        if first_time:
            conn.execute("DELETE FROM purchases WHERE order_id=?", (order_id,))
    result = {"order_id": order_id, "already_cancelled": not first_time,
              "wallet_refunded": 0, "referral_reversed": 0, "coupon_released": False}
    if first_time:
        # A cancelled order must not keep using up the discount code's capacity.
        result["coupon_released"] = discount_codes.release(order_id)
    if wallet_used > 0:
        before = storage.wallet_balance(buyer)
        storage.refund_wallet(buyer, wallet_used, order_id=order_id)
        if storage.wallet_balance(buyer) != before:
            result["wallet_refunded"] = wallet_used
    if reward_row and int(reward_row["delta_toman"]) > 0:
        referrer = int(reward_row["tg_id"])
        amount = min(int(reward_row["delta_toman"]), storage.wallet_balance(referrer))
        if amount > 0:
            before = storage.wallet_balance(referrer)
            storage._wallet_tx(
                referrer, -amount, tx_id=f"referral:{order_id}:reward-reversal",
                kind="referral_reversal", note="بازگشت پاداش معرفی (سفارش لغوشده)",
                meta={"order_id": order_id},
            )
            if storage.wallet_balance(referrer) != before:
                result["referral_reversed"] = amount
    storage.record_admin_audit(
        admin_tg_id=int(admin_tg_id), target_tg_id=buyer, action="order_cancelled",
        after={"order_id": order_id}, meta={"reason": str(reason or ""), **result},
    )
    return result


def mark_card_request_rejected(request_id: int, *, admin_tg_id: int, reason: str) -> None:
    ts = now_iso()
    with _tx(immediate=True) as conn:
        conn.execute(
            "UPDATE card_transfer_requests SET status='rejected',rejection_reason=?,decided_by=?,"
            "decided_at=?,updated_at=? WHERE id=? AND status='approved'",
            (str(reason or ""), int(admin_tg_id), ts, ts, int(request_id)),
        )
