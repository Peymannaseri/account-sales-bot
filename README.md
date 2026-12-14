<h1 align="center">Account Sales Bot</h1>

<div dir="rtl" align="right">

یک ربات سبک تلگرام نوشته‌شده با Python که به User Manager میکروتیک و پنل ثنایی (3x-ui نسخه 3 به بالا) متصل می‌شود و ساخت، فروش و تمدید اکانت را به‌صورت خودکار انجام می‌دهد.

## قابلیت‌ها

- فروش و تمدید اکانت‌های MikroTik و ثنایی
- فروش OpenVPN، V2Ray یا هر دو سرویس به‌صورت هم‌زمان
- مدیریت بسته‌های مستقل و اکانت تست
- افزودن ریسلر و تعیین قیمت اختصاصی بر اساس هر گیگ فروش
- ثبت و مدیریت بدهی ریسلرها
- کیف پول کاربران با امکان فعال یا غیرفعال‌سازی
- سیستم Referral و بازاریابی با امکان فعال یا غیرفعال‌سازی
- کد تخفیف: ساخت و مدیریت کد با درصد، تاریخ انقضا، نوع استفاده (خرید جدید / تمدید / هر دو)، سقف استفاده کل و هر کاربر، سرویس مجاز، سقف مبلغ تخفیف و حداقل قیمت؛ ثبت کد توسط کاربر هنگام خرید و تمدید (مسیر: پنل مدیریت ← بازاریابی و کیف پول ← کدهای تخفیف)
- پرداخت کارت‌به‌کارت و زرین‌پال
- مدیریت کامل تنظیمات از پنل ادمین تلگرام
- ارسال پیام عمومی با حفظ قالب‌بندی به کاربران ربات
- بکاپ خودکار زمان‌بندی‌شده، ارسال به مدیر و بازیابی امن از داخل ربات
- اعلان خودکار نزدیک‌شدن به پایان حجم یا اعتبار اکانت
- QR کد و دکمهٔ کپی لینک برای کانفیگ‌های V2Ray
- کد هدیه و کارت هدیه برای شارژ کیف پول (مسیر: پنل مدیریت ← بازاریابی و کیف پول)
- گزارش فروش روزانه و ماهانه (شمسی) با تفکیک بسته و کد تخفیف و خروجی Excel (مسیر: پنل مدیریت ← گزارش‌ها)
- هشدار مصرف ۹۰٪ حجم با دکمهٔ تمدید
- تمدید یک‌کلیکی همان بسته
- تمدید خودکار از کیف پول (فعال‌سازی توسط کاربر، اعلام قبلی و قابل لغو). V2Ray در آخرین روز اعتبار و OpenVPN بعد از پایان اعتبار تمدید می‌شود تا باقیماندهٔ بستهٔ فعلی از بین نرود. حداقل ۱۲ ساعت بین اعلام و برداشت فاصله است و تمام‌شدن زودهنگام حجم باعث برداشت خودکار نمی‌شود

### اضافه‌شده در نسخهٔ ۱٫6

**بسته‌ها و فروش**

- **بستهٔ جفت‌شده:** بسته‌ای که برای هر دو سرویس ساخته شده، با ویرایش قیمت، حجم یا مدت روی یکی از سرویس‌ها، در دیگری هم اعمال می‌شود. بسته‌های تک‌سرویسی مستقل می‌مانند.
- **بستهٔ نامحدود OpenVPN:** هنگام ساخت بسته به‌جای حجم `0` بفرستید و تعداد کاربر همزمان را بدهید (فقط برچسب نمایشی است؛ محدودیت واقعی همان تنظیم پروفایل User Manager است). برای V2Ray و ریسلر ثبت نمی‌شود.
- **نام کاربری و رمز دلخواه هنگام خرید:** قبل از پرداخت می‌پرسد «دلخواه یا تصادفی»؛ در OpenVPN نام و رمز، در V2Ray فقط نام. تکراری‌بودن بررسی می‌شود و پیام رمز بعد از دریافت پاک می‌شود. اگر نام در فاصلهٔ پرداخت گرفته شود، نام تصادفی ساخته و به کاربر اطلاع داده می‌شود.
- **تأیید خودکار رسید کارت‌به‌کارت** (قابل خاموش‌کردن) و **پاکسازی گروهی** سفارش‌ها و تحویل‌های ناقص از پنل ادمین.

**مدیریت**

- **مدیر دوم:** مدیر اصلی با `/admin2 123456789` (حذف: `/admin2 off`) یا از «تنظیمات ربات ← مدیر دوم» یک مدیر دوم تعیین می‌کند. اعلان‌ها و بکاپ‌ها به هر دو می‌رسد و خرید هر دو رایگان ثبت می‌شود.

**حجم و مصرف OpenVPN (دقیق)**

- صفحهٔ وضعیت: حجم کل، مصرف‌شده، باقی‌مانده، نوار پیشرفت و زمان باقی‌مانده به‌صورت روز و ساعت.
- **فقط مصرف دورهٔ جاری:** شمارنده‌های `total-download` و `total-upload` در User Manager تا آخر عمر کاربر جمع می‌شوند و با تمدید صفر نمی‌شوند. ربات مصرف را از Sessionهای همان دوره می‌خواند، برای نمایش و برای اعلان‌های پایان حجم.
- **حجم واقعی بسته:** از `transfer-limit` محدودیت پروفایل، بعد `name-for-users` و در آخر اسم پروفایل خوانده می‌شود.

**بکاپ روزانه به مدیرها (ساعت از «تنظیمات بکاپ»)**

- ساعت بکاپ دیتابیس (پیش‌فرض ۰۶:۰۰)، **بکاپ User Manager** نیم‌ساعت بعد، **بکاپ پنل ثنایی** (`x-ui.db`) یک ساعت بعد. دکمهٔ دستی هر دو هم در «بکاپ و بازیابی» هست.
- بکاپ User Manager روی سرور اوبونتو با SFTP (کتابخانهٔ `paramiko` که همراه نصب می‌شود؛ سرویس ssh روتر) و در صورت نشدن با FTP روتر دریافت می‌شود. خطای هر بکاپ به مدیرها گزارش می‌شود.

تنظیمات اختیاری بکاپ User Manager را در فایل `/etc/account-sales-bot/account-sales-bot.env` بگذارید و سرویس را ری‌استارت کنید:

<div dir="ltr" align="left">

```bash
UM_BACKUP_TRANSPORT=auto   # auto | sftp | ftp | mount
UM_BACKUP_KEEP=3           # تعداد بکاپ‌هایی که روی روتر می‌مانند؛ 0 = بعد از ارسال پاک شود
UM_BACKUP_SFTP_PORT=22
UM_BACKUP_FTP_PORT=21
# فقط وقتی ربات داخل کانتینر خود RouterOS اجرا می‌شود:
UM_BACKUP_ROUTER_DIR=bot-patch
UM_BACKUP_CONTAINER_DIR=/patch
```

</div>

## نصب روی Ubuntu 22.04 یا جدیدتر

ابتدا پیش‌نیازهای نصب را آماده کنید:

<div dir="ltr" align="left">

```bash
sudo apt update
sudo apt install -y curl ca-certificates
```

</div>

سپس نصب‌کننده را اجرا کنید:

<div dir="ltr" align="left">

```bash
curl -fsSL https://raw.githubusercontent.com/Peymannaseri/account-sales-bot/main/install.sh | sudo bash
```

</div>

نصب‌کننده توکن ربات و Telegram ID عددی مدیر اصلی را دریافت می‌کند و سرویس را با systemd راه‌اندازی می‌کند. بعد از نصب، در تلگرام `/start` را بزنید و اتصال سرویس‌ها، درگاه‌های پرداخت و بسته‌ها را از پنل ادمین تنظیم کنید.

## به‌روزرسانی

<div dir="ltr" align="left">

```bash
sudo bash /opt/account-sales-bot/update.sh
```

</div>

هیچ‌وقت توکن، رمزها، فایل ENV یا دیتابیس واقعی خود را در GitHub منتشر نکنید.

## توقف و اجرای مجدد ربات

<div dir="ltr" align="left">

```bash
sudo systemctl stop account-sales-bot
sudo systemctl start account-sales-bot
sudo systemctl restart account-sales-bot
sudo systemctl status account-sales-bot --no-pager
sudo journalctl -u account-sales-bot -f
```

</div>

## حذف کامل ربات از سرور

هشدار: دستورهای زیر سرویس، سورس، تنظیمات، دیتابیس و تمام بکاپ‌های ربات را برای همیشه حذف می‌کنند. قبل از اجرا، در صورت نیاز از مسیر `/var/lib/account-sales-bot` بکاپ بگیرید.

<div dir="ltr" align="left">

```bash
sudo systemctl disable --now account-sales-bot
sudo rm -f /etc/systemd/system/account-sales-bot.service
sudo systemctl daemon-reload
sudo systemctl reset-failed
sudo userdel accountbot 2>/dev/null || true
sudo rm -rf /opt/account-sales-bot
sudo rm -rf /etc/account-sales-bot
sudo rm -rf /var/lib/account-sales-bot
```

</div>

## نصب روی کانتینر MikroTik (RouterOS)

ربات روی کانتینر RouterOS هم اجرا می‌شود. ایمیج را GitHub می‌سازد و روتر آن را مستقیم می‌گیرد:

1. در همین ریپو به **Actions ← Docker image ← Run workflow** بروید تا ایمیج ساخته شود (چند دقیقه). بعد از اولین ساخت، در صفحهٔ پروفایل GitHub از **Packages** بستهٔ `account-sales-bot` را باز کنید و در Package settings گزینهٔ **Change visibility** را روی Public بگذارید تا روتر بدون رمز بتواند آن را بگیرد.
2. روی روتر (مقدار توکن و آیدی مدیر را جایگزین کنید؛ نام‌ها و آدرس‌های شبکه را با تنظیمات خودتان هماهنگ کنید):

<div dir="ltr" align="left">

```
/file add name=bot-data type=directory
/container/config set registry-url=https://ghcr.io tmpdir=disk1/pull
/container/envs add list=bot_envs key=BOT_TOKEN value="123456:ABC..."
/container/envs add list=bot_envs key=ADMIN_IDS value="123456789"
/container/mounts add list=bot-data src=/bot-data dst=/var/lib/account-sales-bot
/container/add remote-image=ghcr.io/peymannaseri/account-sales-bot:latest interface=veth-bot envlist=bot_envs \
    mountlists=bot-data root-dir=/account-bot logging=yes start-on-boot=yes
```

</div>

اگر در نسخهٔ RouterOS شما `list=` در `envs` یا `mounts` پذیرفته نشد، به‌جایش `name=` بنویسید، و آدرس ایمیج را همان‌طور وارد کنید که برای 3x-ui وارد کرده‌اید.

پوشهٔ `bot-data` دیتابیس و بکاپ‌ها را نگه می‌دارد؛ پس با پاک‌کردن یا ساخت دوبارهٔ کانتینر اطلاعات نمی‌رود. برای به‌روزرسانی، دوباره Run workflow بزنید، کانتینر را متوقف و remove کنید و دوباره با همان دستور `add` بسازید. اطلاعات قبلی را از فایل بکاپ دیتابیس داخل تلگرام و با دکمهٔ بازیابی ربات برگردانید.

بکاپ User Manager در حالت کانتینر از پوشهٔ مشترک روتر استفاده می‌کند: اگر پوشهٔ `bot-patch` روتر را با `dst=/patch` به کانتینر وصل کنید، فایل بکاپ از همان‌جا می‌آید (بدون SFTP).

## درباره پروژه

صفر تا صد این ربات، از طراحی و کدنویسی تا تست و مستندسازی، با Codex در ChatGPT ساخته شده است. پروژهٔ اصلی: [peyley95/account-sales-bot](https://github.com/peyley95/account-sales-bot).

این مخزن نسخهٔ توسعه‌یافتهٔ همان پروژه است و قابلیت‌های نسخهٔ ۱٫۵ با کمک Claude (Anthropic) روی نسخهٔ ۱٫۴٫۰ اضافه شده‌اند.

این پروژه با مجوز [MIT](LICENSE) منتشر می‌شود.

</div>
