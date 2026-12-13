# Preview امن و تکثیر خصوصی Tick

پنل تأییدشدهٔ Core و Preview پروژه و پورت‌های مستقل دارند. Preview از Core فقط روی 127.0.0.1:8001 و از ماشین مدیریت فقط از تونل SSH در http://127.0.0.1:18001/ باز می‌شود. هیچ‌یک از پایگاه‌های PostgreSQL روی میزبان منتشر نمی‌شوند. نسخهٔ Preview با infra/preview.sh up، شناسهٔ کامل Commit و فایل اعتبارنامهٔ خصوصی خودش مستقر می‌شود. برای توقف فقط Preview از infra/preview.sh stop استفاده کنید.

```powershell
& .\infra\start-panel-tunnel.ps1 -Identity <کلید-مدیریتی-موجود> -LocalPort 18001 -RemotePort 8001
```

استقرار پیش‌فرض Preview از تونل استفاده می‌کند و اطلاعات واقعی ورود در برنامه provision نشده‌اند. برای فعال‌کردن TOTP، مالک در نشست مدیریت از python -m infra.provision_preview_auth استفاده می‌کند. مسیرهای config و enrollment باید در پوشه‌ای خصوصی و تازه باشند. فایل enrollment در پیام یا Git قرار نگیرد. فایل config با گروه UID/GID سرویس و دسترسی خواندن محدود، و پوشهٔ state با دسترسی نوشتن فقط UID سرویس به Preview داده می‌شوند. سپس overlay compose.preview-auth.yaml با SANETRADE_PREVIEW_ENABLE_AUTH=1 فعال می‌شود. [RFC 6238](https://datatracker.ietf.org/doc/html/rfc6238) · [راهنمای ذخیرهٔ گذرواژه OWASP](https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html)

ارسال‌کنندهٔ Windows هر دقیقه از SQLite ضبط با دسترسی فقط‌خواندنی، آخرین شمارهٔ پذیرفته‌شدهٔ Core را می‌گیرد و با هش نسخهٔ محلی تطبیق می‌دهد. هر batch با شمارهٔ پیوسته، manifest اصلی، بایت‌های اصلی و SHA-256 منتقل می‌شود. گیرنده batch تکراری با همان هش را می‌پذیرد و یک رکورد نگه می‌دارد. شکاف شماره، هش متفاوت و وضعیت DST تأییدشده رد می‌شوند. مقدار ردیف خام شامل همپوشانی است. حذف همپوشانی تحلیلی در pipeline جدا و تنها با محور زمان مجاز انجام می‌شود.

گیرنده از HTTPS با CA اختصاصی، گواهی مشتری و pin آن استفاده می‌کند. سرویس فقط برای IP خصوصی Windows در نظر گرفته شده و پورت جدید فقط 8443 خصوصی است. سرویس Core با DynamicUser و فضای 0700 اجرا می‌شود. پروفایل نمایش در /run/sanetrade-raw-replica فقط فرادادهٔ تجمیعی و برچسب خام آخرین Tick را دارد. بایت‌های بازار و کلیدها به Preview mount نشده‌اند.

روی Core، sanetrade-raw-backup.timer نسخهٔ پشتیبان روزانه با SQLite online backup می‌سازد و sanetrade-raw-monitor.timer تغییر سلامت را در journal ثبت می‌کند. داشبورد وضعیت تازه‌نبودن Heartbeat و انتقال را نمایش می‌دهد. این مسیر هنوز به اعلان خارجی بله وصل نشده است. ظرفیت پیش از نوشتن کنترل می‌شود و نسخه‌های پشتیبان به‌طور خودکار حذف نمی‌شوند. [راهنمای SQLite backup](https://docs.python.org/3.12/library/sqlite3.html#sqlite3.Connection.backup)

قطع Core یا شبکه، ثبت روی VM را متوقف نمی‌کند. پس از بازگشت Core، checkpoint موجود مبنای ادامه است. اگر VM به فایل قدیمی بازگردد و checkpoint همخوان نباشد، انتقال fail-closed است. پس از راه‌اندازی دوبارهٔ Windows و MT5، بازبودن نشست تعاملی investor برای شروع مجدد ضبط و انتقال لازم است. تمدید گواهی‌ها باید پیش از انقضای ۱۸۰روزه، با جایگزینی کنترل‌شدهٔ دو سوی ارتباط انجام شود.
