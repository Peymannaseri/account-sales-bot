"""Sales report: aggregation over the transaction ledger and Excel export."""
import io
import json
from datetime import date, datetime, timedelta, timezone

from plans import volume_text
from storage import _connect

PERIODS = {
    "today": "امروز", "yesterday": "دیروز", "week": "۷ روز اخیر",
    "month": "این ماه", "prevmonth": "ماه قبل", "all": "کل دوره",
}
SERVICES = {"openvpn": "OpenVPN", "v2ray": "V2Ray"}
ACTIONS = {"buy": "خرید", "renew": "تمدید"}


def jalali(day: date) -> tuple[int, int, int]:
    """Gregorian date -> (year, month, day) in the Persian calendar."""
    offsets = (0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334)
    gy, gm, gd = day.year, day.month, day.day
    gy2 = gy + 1 if gm > 2 else gy
    days = 355666 + 365 * gy + (gy2 + 3) // 4 - (gy2 + 99) // 100 + (gy2 + 399) // 400 + gd + offsets[gm - 1]
    jy = -1595 + 33 * (days // 12053)
    days %= 12053
    jy += 4 * (days // 1461)
    days %= 1461
    if days > 365:
        jy += (days - 1) // 365
        days = (days - 1) % 365
    if days < 186:
        return jy, 1 + days // 31, 1 + days % 31
    return jy, 7 + (days - 186) // 30, 1 + (days - 186) % 30


def jalali_text(day: date) -> str:
    return "%04d/%02d/%02d" % jalali(day)


def period_bounds(key: str, now_local: datetime) -> tuple[str, str]:
    """UTC ISO [start, end) for a period; months are Persian calendar months."""
    today = now_local.replace(hour=0, minute=0, second=0, microsecond=0)
    month_start = today - timedelta(days=jalali(today.date())[2] - 1)
    start, end = None, today + timedelta(days=1)
    if key == "today":
        start = today
    elif key == "yesterday":
        start, end = today - timedelta(days=1), today
    elif key == "week":
        start = today - timedelta(days=6)
    elif key == "month":
        start = month_start
    elif key == "prevmonth":
        last = month_start - timedelta(days=1)
        start, end = last - timedelta(days=jalali(last.date())[2] - 1), month_start
    elif key != "all":
        raise ValueError("بازه گزارش معتبر نیست")

    def utc(value):
        return value.astimezone(timezone.utc).isoformat()

    return (utc(start) if start else ""), utc(end)


def _bucket() -> dict:
    return {"count": 0, "buys": 0, "renews": 0, "cash": 0, "wallet": 0, "discount": 0, "reseller": 0}


def _add(bucket: dict, row: dict):
    bucket["count"] += 1
    bucket["buys" if row["action"] == "buy" else "renews"] += 1
    for key in ("cash", "wallet", "discount", "reseller"):
        bucket[key] += row[key]


def build(start: str, end: str, tz, plans: dict | None = None) -> dict:
    """``plans`` ({service: {plan_key: plan}}) only labels orders that carry no snapshot."""
    conn = _connect()
    try:
        raw = conn.execute(
            """SELECT t.*, f.meta_json FROM transactions t
               LEFT JOIN fulfillments f ON f.order_id=t.order_id
               WHERE t.created_at>=? AND t.created_at<?
                 AND t.order_id NOT IN (SELECT order_id FROM cancelled_orders)
               ORDER BY t.created_at""",
            (start, end),
        ).fetchall()
        gifts = conn.execute(
            "SELECT COUNT(*), COALESCE(SUM(amount_toman),0) FROM gift_redemptions "
            "WHERE created_at>=? AND created_at<?", (start, end),
        ).fetchone()
    finally:
        conn.close()

    report = {
        "total": _bucket(), "plans": {}, "codes": {}, "days": {}, "services": {}, "rows": [],
        "owner_count": 0, "gift_count": int(gifts[0]), "gift_toman": int(gifts[1]),
    }
    for item in raw:
        item = dict(item)
        if item["payment_kind"] == "owner":
            report["owner_count"] += 1  # free admin orders are not sales
            continue
        try:
            plan = json.loads(item.get("meta_json") or "{}").get("plan") or {}
        except (ValueError, AttributeError):
            plan = {}
        plan = plan or (plans or {}).get(item["service"], {}).get(item["plan_key"]) or {}
        price = int(item["base_price_toman"] or 0)
        if plan:
            gb = float(plan.get("gb") or 0)
            label = f"{volume_text(gb) if gb else 'نامحدود'} / {int(plan.get('days') or 0)} روز"
        else:
            label = item["plan_key"] or "نامشخص"
        local = datetime.fromisoformat(item["created_at"]).astimezone(tz)
        row = {
            "order_id": item["order_id"], "tg_id": item["tg_id"],
            "date": local.date(), "time": local.strftime("%H:%M"),
            "service": SERVICES.get(item["service"], item["service"]),
            "action": item["action"], "package": label, "price": price,
            "code": ("WINBACK" if str(item.get("coupon_code") or "").startswith("WB-")
                     else item.get("coupon_code") or ""),
            "coupon_discount": int(item.get("coupon_discount_toman") or 0),
            "discount": int(item.get("coupon_discount_toman") or 0) + int(item["referral_discount_toman"] or 0),
            "cash": int(item["gateway_toman"] or 0), "wallet": int(item["wallet_used_toman"] or 0),
            "reseller": int(item["reseller_charge_toman"] or 0),
            "method": item["payment_method"] or item["payment_kind"],
        }
        report["rows"].append(row)
        _add(report["total"], row)
        # A price change shows up as its own line, so both prices can be compared.
        _add(report["plans"].setdefault((row["service"], label, price), _bucket()), row)
        _add(report["days"].setdefault(row["date"], _bucket()), row)
        _add(report["services"].setdefault(row["service"], _bucket()), row)
        if row["code"]:
            bucket = report["codes"].setdefault(row["code"], _bucket())
            _add(bucket, {**row, "discount": row["coupon_discount"]})
    return report


def _sorted_plans(report: dict) -> list:
    return sorted(report["plans"].items(), key=lambda kv: (-kv[1]["count"], kv[0]))


def summary_text(report: dict, title: str) -> str:
    """HTML for Telegram. Discount codes are limited to [A-Z0-9_-], so need no escaping."""
    total = report["total"]
    lines = [
        f"📈 <b>گزارش فروش: {title}</b>\n",
        f"تعداد فروش: <b>{total['count']:,}</b> (خرید {total['buys']:,} | تمدید {total['renews']:,})",
        f"💳 دریافت نقدی: <b>{total['cash']:,}</b> تومان",
        f"👛 مصرف از کیف پول: <b>{total['wallet']:,}</b> تومان",
        f"🏷 تخفیف داده‌شده: <b>{total['discount']:,}</b> تومان",
    ]
    if total["reseller"]:
        lines.append(f"📒 فروش ریسلر (بدهی): <b>{total['reseller']:,}</b> تومان")
    if report["gift_count"]:
        lines.append(f"🎁 شارژ با کد هدیه: <b>{report['gift_toman']:,}</b> تومان ({report['gift_count']:,} بار)")
    if report["plans"]:
        lines.append("\n📦 <b>بسته‌ها</b>")
        for (service, label, price), b in _sorted_plans(report)[:10]:
            lines.append(f"• {service} {label} ({price:,}): {b['count']:,} فروش | {b['cash'] + b['wallet']:,}")
    if report["codes"]:
        lines.append("\n🏷 <b>کدهای تخفیف</b>")
        for code, b in sorted(report["codes"].items(), key=lambda kv: -kv[1]["count"])[:10]:
            lines.append(f"• <code>{code}</code>: {b['count']:,} بار | تخفیف {b['discount']:,}")
    return "\n".join(lines)


def to_xlsx(report: dict, title: str) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    book = Workbook()
    book.remove(book.active)

    def sheet(name, header, rows):
        ws = book.create_sheet(name)
        ws.sheet_view.rightToLeft = True
        ws.freeze_panes = "A2"
        ws.append(header)
        for values in rows:
            ws.append(values)
        for line in ws.iter_rows():
            for cell in line:
                if isinstance(cell.value, str):
                    cell.data_type = "s"  # never let stored text run as a formula
                elif isinstance(cell.value, int):
                    cell.number_format = "#,##0"
                cell.alignment = Alignment(horizontal="right")
        for cell in ws[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="1F4E78")
        for column in ws.columns:
            width = max(len(str(c.value or "")) for c in column)
            ws.column_dimensions[column[0].column_letter].width = min(max(width + 4, 12), 45)
        ws.auto_filter.ref = ws.dimensions

    money = ["تعداد", "خرید", "تمدید", "دریافت نقدی", "کیف پول", "تخفیف", "فروش ریسلر"]

    def values(b):
        return [b[k] for k in ("count", "buys", "renews", "cash", "wallet", "discount", "reseller")]

    total = report["total"]
    sheet("خلاصه", ["شاخص", "مقدار"], [
        ["بازه", title], *[[n, v] for n, v in zip(money, values(total))],
        ["شارژ با کد هدیه (تومان)", report["gift_toman"]],
        ["سفارش رایگان مدیر (خارج از فروش)", report["owner_count"]],
    ] + [[f"تعداد فروش {name}", b["count"]] for name, b in report["services"].items()])
    sheet("بسته‌ها", ["سرویس", "بسته", "قیمت"] + money,
          [[s, label, price] + values(b) for (s, label, price), b in _sorted_plans(report)])
    sheet("کد تخفیف", ["کد"] + money,
          [[code] + values(b) for code, b in sorted(report["codes"].items())])
    sheet("روزانه", ["تاریخ شمسی", "تاریخ میلادی"] + money,
          [[jalali_text(d), d.isoformat()] + values(b) for d, b in sorted(report["days"].items())])
    sheet("تراکنش‌ها", [
        "تاریخ شمسی", "تاریخ میلادی", "ساعت", "سفارش", "آیدی کاربر", "سرویس", "نوع", "بسته",
        "قیمت", "کد تخفیف", "تخفیف", "نقدی", "کیف پول", "فروش ریسلر", "روش پرداخت",
    ], [[
        jalali_text(r["date"]), r["date"].isoformat(), r["time"], r["order_id"], str(r["tg_id"]),
        r["service"], ACTIONS.get(r["action"], r["action"]), r["package"], r["price"], r["code"],
        r["discount"], r["cash"], r["wallet"], r["reseller"], r["method"],
    ] for r in report["rows"]])
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()
