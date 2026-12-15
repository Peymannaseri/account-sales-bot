"""
tutorial_support.py
-------------------
ماژول مستقل برای ربات تلگرام (python-telegram-bot v20+):

  1) آموزش مرحله‌به‌مرحلهٔ اتصال (اندروید / iOS / مک / ویندوز) برای OpenVPN و V2Ray
  2) دکمه‌های لینک کانکشن‌ها، پشتیبانی و کانال
  3) عضویت اجباری در یک یا چند کانال (قبل از هر کاری در ربات)

نصب: فقط همین فایل را کنار bot.py بگذارید و در main:

    import tutorial_support as ts
    ts.register(app, show_main_menu=my_menu_callback)   # قبل از بقیهٔ هندلرها

تنظیمات از ENV خوانده می‌شود (پایین فایل توضیح داده شده).
"""
from __future__ import annotations

import html
import logging
import os
import time

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ChatMemberStatus
from telegram.error import BadRequest, TelegramError
from telegram.ext import (
    ApplicationHandlerStop,
    CallbackQueryHandler,
    ContextTypes,
    TypeHandler,
)

try:  # PTB >= 20.8
    from telegram import LinkPreviewOptions

    _NO_PREVIEW = {"link_preview_options": LinkPreviewOptions(is_disabled=True)}
except ImportError:  # نسخه‌های قدیمی‌تر
    _NO_PREVIEW = {"disable_web_page_preview": True}

log = logging.getLogger("tutorial-support")

CB_RECHECK = "fj_check"
CB_TUT_HOME = "tut|home"
_CACHE_TTL = 120  # ثانیه؛ عضو بودن کاربر این مدت کش می‌شود تا به API فشار نیاید


# ───────────────────────── تنظیمات (ENV) ─────────────────────────
def _env(key: str, default: str = "") -> str:
    return (os.getenv(key) or default).strip()


_ADMIN_HOOK = None  # تابع is_admin خود ربات (برای مدیر دوم/ادمین‌های داینامیک)


def _is_admin(uid: int) -> bool:
    if _ADMIN_HOOK:
        try:
            if _ADMIN_HOOK(uid):
                return True
        except Exception:  # noqa: BLE001
            log.exception("is_admin hook failed")
    return uid in admin_ids()


def admin_ids() -> set[int]:
    out: set[int] = set()
    for k in ("ADMIN_IDS", "ADMIN_ID"):
        for p in _env(k).replace(" ", "").split(","):
            if p.lstrip("-").isdigit():
                out.add(int(p))
    return out


def force_join_channels() -> list[tuple[str, str]]:
    """
    FORCE_JOIN_CHANNELS="@mychannel,-1001234567890|https://t.me/+inviteCode"
    خروجی: [(chat_id, join_url), ...]  — اگر خالی باشد عضویت اجباری خاموش است.
    """
    out: list[tuple[str, str]] = []
    for item in _env("FORCE_JOIN_CHANNELS").split(","):
        item = item.strip()
        if not item:
            continue
        chat, _, url = item.partition("|")
        chat, url = chat.strip(), url.strip()
        if not url and chat.startswith("@"):
            url = f"https://t.me/{chat[1:]}"
        out.append((chat, url))
    return out


def _link(key: str, default: str = "") -> str:
    return _env(key, default)


def tutorial_services() -> list[str]:
    """TUTORIAL_SERVICES=ovpn,v2ray  (هر کدام را که می‌فروشید)"""
    svcs = [s.strip().lower() for s in _env("TUTORIAL_SERVICES", "ovpn,v2ray").split(",")]
    return [s for s in svcs if s in SERVICES] or ["ovpn"]


# ───────────────────────── محتوای آموزش ─────────────────────────
SERVICES = {
    "ovpn": ("🔐", "OpenVPN"),
    "v2ray": ("🚀", "V2Ray"),
}
OS_LABELS = {
    "android": ("📱", "اندروید"),
    "ios": ("🍎", "iOS"),
    "mac": ("💻", "macOS"),
    "win": ("🖥", "Windows"),
}


def _a(url: str, label: str) -> str:
    return f'<a href="{html.escape(url, quote=True)}">{html.escape(label)}</a>'


def _links(label_url_pairs: list[tuple[str, str]]) -> str:
    return "\n".join(f"• {_a(u, l)}" for l, u in label_url_pairs if u)


def _app_links(svc: str, os_key: str) -> str:
    """لینک دانلود نرم‌افزار؛ با ENV مثل TUT_LINK_OVPN_ANDROID قابل تغییر است."""
    defaults = {
        ("ovpn", "android"): [("گوگل‌پلی", "https://play.google.com/store/apps/details?id=net.openvpn.openvpn")],
        ("ovpn", "ios"): [("App Store", "https://apps.apple.com/app/openvpn-connect/id590379981")],
        ("ovpn", "mac"): [("سایت رسمی", "https://openvpn.net/client/client-connect-vpn-for-mac-os/")],
        ("ovpn", "win"): [("سایت رسمی", "https://openvpn.net/client/client-connect-vpn-for-windows/")],
        ("v2ray", "android"): [
            ("v2rayNG (گوگل‌پلی)", "https://play.google.com/store/apps/details?id=com.v2ray.ang"),
            ("Hiddify", "https://github.com/hiddify/hiddify-app/releases"),
        ],
        ("v2ray", "ios"): [
            ("Streisand (App Store)", "https://apps.apple.com/app/streisand/id6450534064"),
            ("V2Box (App Store)", "https://apps.apple.com/app/v2box-v2ray-client/id6446814690"),
        ],
        ("v2ray", "mac"): [
            ("V2Box (App Store)", "https://apps.apple.com/app/v2box-v2ray-client/id6446814690"),
            ("Hiddify", "https://github.com/hiddify/hiddify-app/releases"),
        ],
        ("v2ray", "win"): [
            ("v2rayN", "https://github.com/2dust/v2rayN/releases"),
            ("Hiddify", "https://github.com/hiddify/hiddify-app/releases"),
        ],
    }
    pairs = list(defaults.get((svc, os_key), []))
    direct = _link(f"TUT_LINK_{svc.upper()}_{os_key.upper()}")  # دانلود مستقیم اختیاری
    if direct:
        pairs.insert(0, ("دانلود مستقیم (بدون فیلترشکن)", direct))
    return _links([(l, u) for l, u in pairs])


# متن‌هایی که مدیر از داخل ربات ویرایش کرده است (خالی = متن پیش‌فرض)
_CONTENT = lambda key: ""  # noqa: E731


def _templates(svc: str, os_key: str) -> list[tuple[str, str, str]]:
    """[(step id, title, default text)]; {links} and {connections} are filled in later."""
    conn_url = _link("CONNECTIONS_URL")
    steps: list[tuple[str, str, str]] = []

    steps.append(("install", "نصب نرم‌افزار", "یکی از لینک‌های زیر را باز کنید و نرم‌افزار را نصب کنید:\n{links}"))

    if svc == "ovpn":
        if conn_url:
            steps.append((
                "get", "دانلود فایل کانکشن",
                "فایل‌های کانکشن را از لینک زیر دانلود کنید و با نرم‌افزار OpenVPN باز کنید:\n"
                "🔗 {connections}",
            ))
        else:
            steps.append((
                "get", "دریافت فایل کانکشن",
                "فایل کانکشن (.ovpn) را از پشتیبانی یا کانال اطلاع‌رسانی دریافت کنید و با نرم‌افزار OpenVPN باز کنید.",
            ))
        steps.append((
            "login", "ورود و اتصال",
            "بعد از باز کردن فایل کانکشن، <b>یوزرنیم و پسورد</b> اکانتی که خریده‌اید را وارد کنید.\n"
            "برای اینکه هر بار پسورد نخواهد، گزینهٔ <i>Save password</i> را بزنید.",
        ))
    else:  # v2ray
        steps.append((
            "get", "دریافت لینک اشتراک",
            "از منوی ربات روی «اکانت‌های من» بزنید، اکانت را انتخاب کنید و دکمهٔ "
            "«📋 کپی لینک سابسکریپشن» را بزنید. برای اتصال با QR کد، مرحلهٔ بعد را ببینید.",
        ))
        qr_hint = {
            "android": "در برنامه روی ➕ بزنید و گزینهٔ <b>Scan QR code</b> (اسکن) را انتخاب کنید.",
            "ios": "در برنامه روی ➕ بزنید و گزینهٔ <b>Scan QR Code</b> را انتخاب کنید.",
            "mac": "اگر برنامهٔ شما گزینهٔ <b>Scan QR Code</b> دارد آن را بزنید؛ وگرنه لینک را کپی کنید.",
            "win": "در برنامه گزینهٔ اسکن QR از روی صفحه (<b>Scan QR code on screen</b>) را انتخاب کنید.",
        }[os_key]
        steps.append((
            "qr", "اتصال سریع با QR کد",
            "در ربات دکمهٔ «📷 دریافت QR کد» را بزنید.\n" + qr_hint + "\n\n"
            "💡 اگر QR روی همین گوشی است، عکس آن را ذخیره کنید و در برنامه انتخاب تصویر از گالری "
            "را بزنید، یا از دکمهٔ کپی لینک استفاده کنید.",
        ))
        import_hint = {
            "android": "در برنامه روی ➕ بزنید و «Import config from Clipboard» (یا «Subscription group setting» برای لینک اشتراک) را انتخاب کنید.",
            "ios": "در برنامه به بخش Configs/Subscriptions بروید، ➕ را بزنید و «Import from Clipboard» را انتخاب کنید.",
            "mac": "در برنامه روی ➕ بزنید و «Import from Clipboard» را انتخاب کنید.",
            "win": "در برنامه از منوی Servers گزینهٔ «Import bulk URLs from clipboard» (یا افزودن Subscription) را انتخاب کنید.",
        }[os_key]
        steps.append(("import", "افزودن با کپی لینک", "اگر QR را اسکن کرده‌اید، این مرحله لازم نیست.\n\n" + import_hint))
        steps.append((
            "connect", "اتصال",
            "کانفیگ اضافه‌شده را انتخاب کنید و دکمهٔ اتصال را بزنید. "
            "اگر لینک اشتراک دارید، بعد از تمدید یک بار «Update subscription» را بزنید.",
        ))
    return steps


def _render(template: str, svc: str = "", os_key: str = "") -> str:
    conn_url = _link("CONNECTIONS_URL")
    return (
        template.replace("{links}", _app_links(svc, os_key) if svc else "")
        .replace("{connections}", _a(conn_url, "دانلود کانکشن‌ها") if conn_url else "")
    )


def _steps(svc: str, os_key: str) -> list[tuple[str, str]]:
    return [
        (title, _render(_CONTENT(f"tut:{svc}:{os_key}:{step_id}") or default, svc, os_key))
        for step_id, title, default in _templates(svc, os_key)
    ]


TOPICS = {
    "renew": ("🔄 تمدید، کیف پول و کد هدیه", (
        "<b>تمدید</b>\n"
        "«اکانت‌های من» ← اکانت ← «⚡ تمدید همین بسته»، یا «♻️ تمدید اکانت» برای انتخاب بستهٔ دیگر.\n"
        "در OpenVPN بستهٔ جدید جایگزین باقیماندهٔ بستهٔ فعلی می‌شود.\n\n"
        "<b>شارژ کیف پول</b>\n"
        "«💰 کیف پول» ← «🎁 ثبت کد هدیه» و ارسال کد یا کارت هدیه. پاداش دعوت دوستان هم به کیف پول اضافه می‌شود.\n\n"
        "<b>تمدید خودکار</b>\n"
        "«اکانت‌های من» ← اکانت ← «🔁 فعال‌سازی تمدید خودکار از کیف پول». "
        "پیش از برداشت پیام می‌گیرید و هر زمان می‌توانید لغو کنید.\n\n"
        "<b>کد تخفیف</b>\n"
        "هنگام خرید یا تمدید «ثبت کد تخفیف» را بزنید. کد هدیه و کد تخفیف دو چیز جدا هستند."
    )),
    "links": ("🔗 لینک اتصال یا سابسکریپشن؟", (
        "<b>سابسکریپشن (پیشنهادی)</b>\n"
        "یک لینک که همهٔ لوکیشن‌ها را با هم اضافه می‌کند. بعد از تمدید یا تغییر سرورها "
        "«Update subscription» را بزنید. حجم و روز باقیمانده هم داخل برنامه دیده می‌شود.\n\n"
        "<b>لینک اتصال (VLESS)</b>\n"
        "فقط یک لوکیشن را اضافه می‌کند و خودکار به‌روز نمی‌شود. وقتی برنامهٔ شما سابسکریپشن "
        "را باز نمی‌کند، یا فقط یک لوکیشن می‌خواهید، از آن استفاده کنید."
    )),
}


def topic_keys() -> list[str]:
    """The link explanation only matters when V2Ray is offered."""
    return [k for k in TOPICS if k != "links" or "v2ray" in tutorial_services()]


def _topic_rows() -> list[list[InlineKeyboardButton]]:
    return [[InlineKeyboardButton(TOPICS[k][0], callback_data=f"tut|t|{k}")] for k in topic_keys()]


def editable_items(svc: str, os_key: str) -> list[tuple[str, str, str]]:
    """[(content key, title, default)] of one tutorial, for the admin editor."""
    return [(f"tut:{svc}:{os_key}:{sid}", title, text) for sid, title, text in _templates(svc, os_key)]


def topic_item(key: str) -> tuple[str, str, str]:
    title, text = TOPICS[key]
    return f"tut:topic:{key}", title, text


def preview(template: str, key: str) -> str:
    """Render an admin's text the way customers will see it."""
    _tut, svc, rest = key.split(":", 2)
    return _render(template) if svc == "topic" else _render(template, svc, rest.split(":")[0])


# ───────────────────────── کیبوردها و متن‌ها ─────────────────────────
def _footer_rows(extra: list[list[InlineKeyboardButton]] | None = None):
    rows = list(extra or [])
    rows.append([InlineKeyboardButton("🔙 منوی اصلی", callback_data="home")])
    return rows


def _service_keyboard() -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(f"{SERVICES[s][0]} {SERVICES[s][1]}", callback_data=f"tut|s|{s}")]
        for s in tutorial_services()
    ]
    return InlineKeyboardMarkup(_footer_rows(rows + _topic_rows()))


def _os_keyboard(svc: str) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(f"{ico} {name}", callback_data=f"tut|{svc}|{k}|1")]
        for k, (ico, name) in OS_LABELS.items()
    ]
    if len(tutorial_services()) > 1:
        rows.append([InlineKeyboardButton("↩️ انتخاب سرویس", callback_data=CB_TUT_HOME)])
    else:
        rows.extend(_topic_rows())
    return InlineKeyboardMarkup(_footer_rows(rows))


def _step_view(svc: str, os_key: str, step: int) -> tuple[str, InlineKeyboardMarkup]:
    steps = _steps(svc, os_key)
    total = len(steps)
    step = max(1, min(step, total))
    title, body = steps[step - 1]
    s_ico, s_name = SERVICES[svc]
    o_ico, o_name = OS_LABELS[os_key]
    text = f"{o_ico} <b>{o_name} — {s_name}</b>\n<b>مرحله {step} از {total}: {title}</b>\n\n{body}"

    nav: list[InlineKeyboardButton] = []
    if step > 1:
        nav.append(InlineKeyboardButton("◀️ قبلی", callback_data=f"tut|{svc}|{os_key}|{step - 1}"))
    if step < total:
        nav.append(InlineKeyboardButton("بعدی ▶️", callback_data=f"tut|{svc}|{os_key}|{step + 1}"))
    rows = [nav] if nav else []
    rows.append([InlineKeyboardButton("🔙 انتخاب سیستم‌عامل", callback_data=f"tut|s|{svc}")])
    if step == total:
        support = _link("SUPPORT_URL")
        if support:
            rows.append([InlineKeyboardButton("🆘 مشکل داشتید؟ پشتیبانی", url=support)])
    return text, InlineKeyboardMarkup(_footer_rows(rows))


def menu_rows() -> list[list[InlineKeyboardButton]]:
    """ردیف‌های آمادهٔ دکمه برای اضافه کردن به منوی اصلی ربات."""
    rows = [[InlineKeyboardButton("🎓 آموزش اتصال و دانلود نرم‌افزار", callback_data=CB_TUT_HOME)]]
    if _link("SUPPORT_URL"):
        rows.append([InlineKeyboardButton("🆘 پشتیبانی", url=_link("SUPPORT_URL"))])
    return rows


async def _safe_edit(q, text: str, kb: InlineKeyboardMarkup):
    try:
        await q.message.edit_text(text, parse_mode="HTML", reply_markup=kb, **_NO_PREVIEW)
    except BadRequest as e:
        if "not modified" not in str(e).lower():
            raise


# ───────────────────────── هندلرهای آموزش ─────────────────────────
async def tutorial_router(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    # start_tutorial = دکمهٔ قدیمی آموزش در ربات؛ با همین هندلر جایگزین می‌شود
    parts = ["tut", "home"] if q.data == "start_tutorial" else (q.data or "").split("|")
    # فرمت‌ها: tut|home  |  tut|s|<svc>  |  tut|<svc>|<os>|<n>

    if len(parts) >= 2 and parts[1] == "home":
        svcs = tutorial_services()
        if len(svcs) == 1:
            await _safe_edit(q, _os_prompt(svcs[0]), _os_keyboard(svcs[0]))
        else:
            await _safe_edit(q, "🎓 <b>آموزش اتصال</b>\nسرویس خود را انتخاب کنید:", _service_keyboard())
        return

    if len(parts) == 3 and parts[1] == "t" and parts[2] in TOPICS:
        key, title, default = topic_item(parts[2])
        await _safe_edit(
            q, f"<b>{title}</b>\n\n{_render(_CONTENT(key) or default)}",
            InlineKeyboardMarkup(_footer_rows(
                [[InlineKeyboardButton("🔙 آموزش‌ها", callback_data=CB_TUT_HOME)]]
            )),
        )
        return

    if len(parts) == 3 and parts[1] == "s" and parts[2] in SERVICES:
        await _safe_edit(q, _os_prompt(parts[2]), _os_keyboard(parts[2]))
        return

    if len(parts) == 4 and parts[1] in SERVICES and parts[2] in OS_LABELS:
        try:
            step = int(parts[3])
        except ValueError:
            step = 1
        text, kb = _step_view(parts[1], parts[2], step)
        await _safe_edit(q, text, kb)
        return

    await _safe_edit(q, "❌ دستور نامعتبر.", InlineKeyboardMarkup(_footer_rows()))


def _os_prompt(svc: str) -> str:
    return f"🎓 <b>آموزش اتصال {SERVICES[svc][1]}</b>\nسیستم‌عامل خود را انتخاب کنید:"


# ───────────────────────── عضویت اجباری ─────────────────────────
_OK = {ChatMemberStatus.MEMBER, ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER}


async def _is_member_of(bot, chat: str, user_id: int) -> bool:
    try:
        m = await bot.get_chat_member(chat_id=chat, user_id=user_id)
    except TelegramError as e:
        # ربات ادمین کانال نیست / آیدی کانال اشتباه است => کاربر را قفل نمی‌کنیم، ولی لاگ می‌گیریم
        log.error("membership check failed for %s in %s: %s", user_id, chat, e)
        return True
    if m.status in _OK:
        return True
    return m.status == ChatMemberStatus.RESTRICTED and bool(getattr(m, "is_member", False))


async def missing_channels(context: ContextTypes.DEFAULT_TYPE, user_id: int, *, use_cache: bool = True):
    """لیست کانال‌هایی که کاربر هنوز عضو آن‌ها نیست (خالی = همه‌چیز اوکی)."""
    channels = force_join_channels()
    if not channels or _is_admin(user_id):
        return []
    cache: dict = context.application.bot_data.setdefault("fj_cache", {})
    if use_cache and cache.get(user_id, 0) > time.time():
        return []
    missing = [(c, u) for c, u in channels if not await _is_member_of(context.bot, c, user_id)]
    if not missing:
        cache[user_id] = time.time() + _CACHE_TTL
    else:
        cache.pop(user_id, None)
    return missing


def _join_prompt(missing: list[tuple[str, str]]) -> tuple[str, InlineKeyboardMarkup]:
    text = (
        "⚠️ <b>عضویت در کانال الزامی است</b>\n\n"
        "برای استفاده از ربات ابتدا در کانال(های) زیر عضو شوید، سپس روی «عضو شدم» بزنید."
    )
    rows = [
        [InlineKeyboardButton(f"📢 عضویت در کانال {i}" if len(missing) > 1 else "📢 عضویت در کانال", url=u)]
        for i, (_, u) in enumerate(missing, 1)
        if u
    ]
    rows.append([InlineKeyboardButton("✅ عضو شدم (بررسی مجدد)", callback_data=CB_RECHECK)])
    return text, InlineKeyboardMarkup(rows)


async def membership_gate(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """قبل از همهٔ هندلرها اجرا می‌شود و کاربر غیرعضو را متوقف می‌کند."""
    user, chat = update.effective_user, update.effective_chat
    if not user or not chat or chat.type != "private" or not force_join_channels():
        return
    q = update.callback_query
    if q and q.data == CB_RECHECK:
        return  # هندلر مخصوص خودش بررسی می‌کند
    if not (update.message or q):
        return

    missing = await missing_channels(context, user.id)
    if not missing:
        return

    # پارامتر /start (مثلاً کد رفرال) را نگه می‌داریم تا بعد از عضویت از دست نرود
    if update.message and (update.message.text or "").startswith("/start"):
        args = (update.message.text or "").split(maxsplit=1)
        if len(args) == 2:
            context.user_data["fj_pending_start"] = args[1]

    text, kb = _join_prompt(missing)
    if q:
        await q.answer("ابتدا در کانال عضو شوید.", show_alert=False)
        try:
            await q.message.edit_text(text, parse_mode="HTML", reply_markup=kb)
        except BadRequest:
            await context.bot.send_message(chat.id, text, parse_mode="HTML", reply_markup=kb)
    else:
        await update.message.reply_text(text, parse_mode="HTML", reply_markup=kb)
    raise ApplicationHandlerStop


def _make_recheck_handler(show_main_menu):
    async def recheck(update: Update, context: ContextTypes.DEFAULT_TYPE):
        q = update.callback_query
        missing = await missing_channels(context, q.from_user.id, use_cache=False)
        if missing:
            await q.answer("هنوز عضو همهٔ کانال‌ها نشده‌اید ❌", show_alert=True)
            text, kb = _join_prompt(missing)
            try:
                await q.message.edit_text(text, parse_mode="HTML", reply_markup=kb)
            except BadRequest:
                pass
            return
        await q.answer("✅ عضویت تأیید شد")
        if show_main_menu:
            await show_main_menu(update, context)
        else:
            await q.message.edit_text("✅ عضویت تأیید شد.\nبرای ادامه /start را بزنید.")

    return recheck


async def verify_channels(app) -> None:
    """اختیاری: در post_init صدا بزنید تا اگر ربات ادمین کانال نیست، به ادمین‌ها خبر بدهد."""
    me = await app.bot.get_me()
    for chat, _ in force_join_channels():
        try:
            m = await app.bot.get_chat_member(chat_id=chat, user_id=me.id)
            ok = m.status in (ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER)
            err = None if ok else "ربات در این کانال ادمین نیست"
        except TelegramError as e:
            err = str(e)
        if err:
            log.error("force-join channel %s misconfigured: %s", chat, err)
            for aid in admin_ids():
                try:
                    await app.bot.send_message(aid, f"⚠️ عضویت اجباری: کانال {chat} درست تنظیم نشده.\n{err}")
                except TelegramError:
                    pass


# ───────────────────────── اتصال به منوی ربات (حالت پچ) ─────────────────────────
def _augment_menu(markup: InlineKeyboardMarkup) -> InlineKeyboardMarkup:
    rows = [list(r) for r in markup.inline_keyboard]
    have_cb = {b.callback_data for r in rows for b in r if b.callback_data}
    have_url = {b.url for r in rows for b in r if b.url}
    new_rows = []
    for row in menu_rows():
        b = row[0]
        if b.callback_data and (b.callback_data in have_cb or (b.callback_data == CB_TUT_HOME and "start_tutorial" in have_cb)):
            continue
        if b.url and b.url in have_url:
            continue
        new_rows.append(row)
    if not new_rows:
        return markup
    idx = next((i for i, r in enumerate(rows) if any(b.callback_data == "admin_tools" for b in r)), len(rows))
    rows[idx:idx] = new_rows
    return InlineKeyboardMarkup(rows)


def _patch_menu(g: dict) -> None:
    orig = g.get("main_menu_keyboard")
    if not callable(orig) or getattr(orig, "_ts_patched", False):
        log.info("main_menu_keyboard not found; add ts.menu_rows() to your menu manually")
        return

    async def wrapped(*a, **kw):
        markup = await orig(*a, **kw)  # main_menu_keyboard ربات async است
        try:
            return _augment_menu(markup)
        except Exception:  # noqa: BLE001
            log.exception("menu augment failed")
            return markup

    wrapped._ts_patched = True  # type: ignore[attr-defined]
    g["main_menu_keyboard"] = wrapped


def _adapter_for_menu(g: dict):
    """show_main_menu خود ربات را (با هر دو امضای رایج) به (update, context) تبدیل می‌کند."""
    import inspect

    fn = g.get("show_main_menu")
    if not callable(fn):
        return None
    try:
        n = len(inspect.signature(fn).parameters)
    except (TypeError, ValueError):
        return None

    async def adapter(update: Update, context: ContextTypes.DEFAULT_TYPE):
        chat, uid = update.effective_chat, update.effective_user.id
        if n >= 3:  # (chat, context, is_admin)
            adm = g.get("is_admin")
            await fn(chat, context, bool(adm(uid)) if callable(adm) else False)
        else:  # (update, context)
            await fn(update, context)

    return adapter


# ───────────────────────── ثبت در اپلیکیشن ─────────────────────────
def register(app, *, show_main_menu=None, menu_globals: dict | None = None, content=None) -> None:
    """
    show_main_menu : تابع async (update, context) برای نمایش منو بعد از تأیید عضویت (اختیاری)
    menu_globals   : globals() ماژول bot.py — در حالت پچ، خودکار این‌ها را وصل می‌کند:
                     main_menu_keyboard (افزودن دکمه‌ها)، show_main_menu و is_admin (ادمین‌های داینامیک)
    """
    global _ADMIN_HOOK, _CONTENT
    if content is not None:
        _CONTENT = content
    if menu_globals is not None:
        if callable(menu_globals.get("is_admin")):
            _ADMIN_HOOK = menu_globals["is_admin"]
        _patch_menu(menu_globals)
        if show_main_menu is None:
            show_main_menu = _adapter_for_menu(menu_globals)

    # group=-1 یعنی قبل از همهٔ هندلرهای دیگر
    app.add_handler(TypeHandler(Update, membership_gate), group=-1)
    app.add_handler(CallbackQueryHandler(_make_recheck_handler(show_main_menu), pattern=rf"^{CB_RECHECK}$"))
    app.add_handler(CallbackQueryHandler(tutorial_router, pattern=r"^(tut\||start_tutorial$)"))


# ───────────────────────── ENV های مورد نیاز ─────────────────────────
# FORCE_JOIN_CHANNELS=@mychannel                      # خالی = عضویت اجباری خاموش
#   (کانال خصوصی)   =-1001234567890|https://t.me/+AbCdEf
#   (چند کانال)     =@ch1,@ch2
# CHANNEL_URL=https://t.me/mychannel                  # دکمهٔ کانال در منو
# SUPPORT_URL=https://t.me/my_support_id              # دکمهٔ پشتیبانی
# CONNECTIONS_URL=https://t.me/mychannel/151          # لینک فایل‌های کانکشن OpenVPN
# TUTORIAL_SERVICES=ovpn,v2ray                        # سرویس‌هایی که آموزش دارند
# TUT_LINK_OVPN_ANDROID=https://.../openvpn.apk       # (اختیاری) دانلود مستقیم
# TUT_LINK_OVPN_WIN / _MAC / TUT_LINK_V2RAY_ANDROID ...
