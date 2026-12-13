# راهنمای مالک برای Preview، پیام‌رسان‌ها و انتشار HTTPS

## ثبت خصوصی هویت Preview

در SSH مدیریتی Core، متغیر REV را روی Commit گزارش‌شده بگذارید. این فرمان‌ها روی مسیر جدید مالک اجرا می‌شوند. مجوزهای فایل و overlay را قبل از راه‌اندازی بررسی کنید. رمز در prompt غیرنمایشی وارد می‌شود.

```bash
REV='<Commit گزارش‌شده>'
REL="/opt/sanetrade-preview/releases/$REV"
PRIVATE=/opt/sanetrade-preview/owner-private
install -d -m 0700 "$PRIVATE"
docker run --rm -it --network none --user 0:0 --mount "type=bind,src=$REL/infra,dst=/app/infra,readonly" --mount "type=bind,src=$PRIVATE,dst=/private" "sanetrade-preview:$REV" /app/.venv/bin/python -m infra.provision_preview_auth --login owner --config /private/owner.json --enrollment /private/totp.uri --recovery /private/recovery.txt
```

فایل totp.uri را فقط به دستگاه خصوصی ثبت‌کننده منتقل کنید. اگر qrencode در همان محیط خصوصی موجود است، دستور زیر QR را بدون چاپ URI می‌سازد. در Google Authenticator یا Microsoft Authenticator گزینهٔ افزودن حساب TOTP یا «Other account» را انتخاب کنید. روش ورود دستی از seed موجود در URI خصوصی نیز قابل انجام است. پیش از فعال‌سازی، کدها را با ساعت درست دستگاه بررسی کنید. recovery.txt شامل هشت کد یک‌بارمصرف است و باید در محل خصوصی آفلاین نگهداری شود.

```bash
umask 077
qrencode -t PNG -o "$PRIVATE/totp.png" < "$PRIVATE/totp.uri"
```

فقط owner.json برای سمت سرویس لازم است. state احراز هویت باید پوشهٔ اختصاصی با UID 10001 باشد. زیرپوشهٔ اصلی را خصوصی نگه دارید. برای فعال‌سازی overlay پس از تأیید مالک:

```bash
install -d -m 0700 -o 10001 -g 10001 "$PRIVATE/state"
chgrp 10001 "$PRIVATE/owner.json"
chmod 0440 "$PRIVATE/owner.json"
cd "$REL"
export SANETRADE_REVISION="$REV"
export SANETRADE_PREVIEW_PASSWORD_FILE=/opt/sanetrade-preview/secrets/preview-postgres
export SANETRADE_PREVIEW_AUTH_FILE="$PRIVATE/owner.json"
export SANETRADE_PREVIEW_AUTH_STATE="$PRIVATE/state"
export SANETRADE_PREVIEW_ENABLE_AUTH=1
bash infra/preview.sh up
bash infra/preview.sh verify
```

از تونل مدیریتی پورت ۱۸۰۰۱ وارد شوید. ابتدا دسترسی ناشناس به فضای پژوهش را بررسی کنید. سپس با TOTP یک ورود، ذخیرهٔ نسخهٔ پژوهشی و خروج را آزمایش کنید. از اسکن QR و کد بازیابی تصویر گزارش نگیرید.

## Provision بله و تلگرام

همان REV و REL و PRIVATE را در نشست خصوصی Core نگه دارید. دو فرمان جدا را اجرا کنید. هر بار توکن را تنها در prompt غیرنمایشی وارد کنید. سپس چالش نمایش‌داده‌شده را در گفت‌وگوی خصوصی با همان ربات وارد کنید و مقصد کشف‌شده را تأیید کنید. این فرمان فقط کشف و ثبت مقصد انجام می‌دهد.

```bash
for provider in bale telegram; do
  docker run --rm -it --network host --user 0:0 --mount "type=bind,src=$REL/infra,dst=/app/infra,readonly" --mount "type=bind,src=$PRIVATE,dst=/private" "sanetrade-preview:$REV" /app/.venv/bin/python -m infra.provision_bots "$provider" --config "/private/$provider.json" || break
done
```

برای اتصال اولیه هر ربات یک مصرف‌کنندهٔ polling داشته باشد. فایل‌های پیکربندی مستقیماً در پوشهٔ خصوصی می‌مانند. دسترسی HTTPS روی هر دو دامنه بررسی شد. ثبت مقصد، آزمون API با توکن و اجازهٔ ارسال آزمایشی مراحل جدا هستند. [مستندات بله](https://docs.bale.ai/) · [Telegram Bot API](https://core.telegram.org/bots/api)

برای تعویض توکن بله، توکن قبلی را در ابزار مدیریت ربات بله لغو کنید. در همان SSH خصوصی این فرمان را اجرا کنید. پس از ارسال چالش در گفت‌وگوی خصوصی، Enter بزنید و مقصد را با `YES` تأیید کنید. فقط پس از موفقیت، فایل فعال اتمی جایگزین می‌شود. در صورت شکست، پس از رفع خطا با فایل تازه همین مرحله را تکرار کنید.

```bash
set -e
umask 077
ROTATE=$(mktemp -d "$PRIVATE/rotate-bale.XXXXXXXX")
docker run --rm -it --network host --user 0:0 --mount "type=bind,src=$REL/infra,dst=/app/infra,readonly" --mount "type=bind,src=$ROTATE,dst=/private" "sanetrade-preview:$REV" /app/.venv/bin/python -m infra.provision_bots bale --config /private/bale.json
test -s "$ROTATE/bale.json"
mv -T -- "$ROTATE/bale.json" "$PRIVATE/bale.json"
rmdir -- "$ROTATE"
```

پس از تأیید ارسال آزمایشی، provider را روی bale یا telegram بگذارید و فرمان زیر را اجرا کنید. در تکرار همان درخواست، EVENT را حفظ کنید تا رکورد صف دوباره ارسال نشود. وضعیت unknown به بررسی رسید در گفت‌وگوی خصوصی نیاز دارد.

```bash
provider='bale'
EVENT=$(cat /proc/sys/kernel/random/uuid)
docker run --rm -it --network host --user 0:0 --mount "type=bind,src=$REL/infra,dst=/app/infra,readonly" --mount "type=bind,src=$PRIVATE,dst=/private" "sanetrade-preview:$REV" /app/.venv/bin/python -m infra.send_bot_test --config "/private/$provider.json" --queue /private/bot-test.sqlite3 --event "$EVENT"
```

## Production و TLS

- Production در آغاز، تنظیم مستقل دارای هشت کد بازیابی می‌خواهد. فرمان ثبت هویت ابتدای راهنما را با تصویر Production، پوشهٔ خصوصی مجزا و پارامتر `--production-password-file /private/owner-password.txt` اجرا کنید. رمز تصادفی ۱۹۲ بیتی فقط در فایل ثبت می‌شود. آن را به مدیر رمز مالک منتقل کنید و فایل تولید رمز، URI و QR را از مسیر عملیاتی خارج کنید. سرویس فقط فایل verifier و state را دریافت می‌کند. ابتدا ورود با TOTP، بازیابی یک‌بارمصرف و خروج را در محیط بسته آزمایش کنید. [راهنمای NIST برای گذرواژه و بازیابی](https://pages.nist.gov/800-63-4/sp800-63b.html)

- DNS از میزبان مدیریتی برای A به 91.92.189.126 پاسخ داد. AAAA در همان آزمون پاسخ رکورد نداد. اتصال TCP هر دو پورت ۸۰ و ۴۴۳ برقرار نشد. مالک در پنل شبکه باید تطابق IP عمومی WAN با A، وجود CGNAT، فایروال ورودی و مسیر واقعی NAT را بررسی کند. یک آزمون WAN دوم خارج از شبکهٔ محلی بعد از تغییر لازم است.
- اگر MikroTik مرز WAN است، ابتدا با فرمان‌های فقط‌خواندنی `/ip address print`، `/ip firewall nat print`، `/ip firewall filter print` و `/interface list member print` مسیر موجود را تعیین کنید. تنظیم نهایی فقط ۸۰ و ۴۴۳ به Reverse Proxy و فقط پس از تأیید انجام شود. SSH، PostgreSQL، MT5 Bridge، Ollama و Preview از WAN در دسترس نباشند. نوع WAN و نام زنجیرهٔ موجود برای تولید دستور تغییردهنده هنوز لازم‌اند.
- فایل infra/nginx/trade.sanehajiha.ir.conf پیش‌نویس مستند است. پیکربندی اولیهٔ ACME فقط location مربوط به webroot را روی پورت ۸۰ لازم دارد. وقتی آدرس و پورت از بیرون بررسی شد، از `certbot certonly --webroot -w /var/www/sanetrade-acme -d trade.sanehajiha.ir` استفاده کنید. اگر HTTP-01 ممکن نیست و مالک به DNS API مجاز دسترسی دارد، DNS-01 را بررسی کنید.
- نسخهٔ Production مستقل باید روی loopback در پورت ۸۰۰۲، با پایگاه داده و secret مستقل و `SANETRADE_PRODUCTION_SESSIONS=true` اجرا شود. Nginx نهایی بعد از وجود گواهی و `nginx -t` بارگذاری شود. سپس تمدید staging یا `certbot renew --dry-run`، redirect، cookie، TOTP، CSRF، Rate Limit، ورود مالک و نبود پورت‌های خصوصی را بسنجید. HSTS پس از راستی‌آزمایی بیرونی HTTPS فعال شود.
- برای بازگشت، میزبان مجازی Production را غیرفعال و Nginx را reload کنید. سرویس‌های خصوصی Preview، Core و ضبط را در همین پروژهٔ Production تغییر ندهید. [چالش‌های Let's Encrypt](https://letsencrypt.org/docs/challenge-types/) · [راهنمای Certbot](https://eff-certbot.readthedocs.io/en/stable/using.html)

## ثبت نمونهٔ واقعی

در Preview وارد حساب مالک شوید. در نمودار کندلی مجموعهٔ H4 بومی یا M1 بازسازی‌شده و تاریخ به ساعت بروکر را انتخاب کنید. برای شروع، ۲ یا ۱۶ مارس ۲۰۲۶ را امتحان کنید. وضعیت کیفیت و هش نسخه زیر نمودار نمایش داده می‌شود. Replay را شروع کنید. روی کندل و سطح قیمت کلیک کرده و از بخش حاشیه‌نویسی حدود بازه، A، B، سقف و کف و دلیل تصمیم را ثبت کنید. BOS/CHoCH، Mitigation، Discount، کندل معتبر/نامعتبر و Entry/SL/TP نیز برچسب جدا دارند. نسخهٔ نمونه در DB خصوصی به هش مجموعه پیوند می‌خورد. نسخهٔ بعدی از نمونهٔ قبلی ساخته می‌شود. زمان هر دو مجموعه در وضعیت UNVERIFIED_DST است. برای تطبیق موتور، تصویب baseline و شاهد زمان معتبر لازم است.
## Dispatcher خصوصی

- overlay اعلان فقط با `SANETRADE_PREVIEW_ENABLE_NOTIFICATIONS=1` و Auth فعال به Preview اضافه می‌شود. نصب در حالت عادی آن را فعال نمی‌کند. استقرار قبلی که اعلان فعال دارد با حذف این متغیر، سرویس ارسال را متوقف می‌کند.
- پوشهٔ اختصاصی notifier را با مالک سرویس UID 10001 و مجوز 0700 آماده کنید. کلیدهای خصوصی provision‌شده را با مجوز 0600 برای همان کاربر در فایل‌های `bale.json` و `telegram.json` قرار دهید. مسیر پوشه را با `SANETRADE_NOTIFICATION_PRIVATE_DIR` معرفی کنید. فایل‌ها نباید وارد image یا Git شوند.
- `SANETRADE_NOTIFICATION_HISTORY_DIR` پوشهٔ مجزای خروجی پاک‌سازی‌شده است. سرویس ارسال در این پوشه می‌نویسد و پنل آن را فقط‌خواندنی می‌بیند. هر کانال در پنل به تأیید جدا و تنظیم خود نیاز دارد. وضعیت «پذیرفته‌شده توسط پیام‌رسان» رسید API است.
- زمان برنامه تهران است و برای فاصلهٔ حداکثر پنج دقیقه از موعد بررسی می‌شود. رخدادهای فعال کلید پایدار دارند و با بازیابی قطع می‌شوند. پاسخ 429 زمان تلاش بعد را برای همان کانال عقب می‌اندازد. خطای مبهم به وضعیت نامشخص می‌رود تا ارسال دوگانه رخ ندهد.
## توپولوژی ثبت‌شدهٔ لبه

مالک دامنهٔ `trade.sanehajiha.ir`، IP عمومی `91.92.189.126`، WAN از نوع FTTH، آدرس Core برابر `192.168.190.100/24` و Gateway برابر `192.168.190.254` را تأیید کرد. MikroTik طبق گزارش مالک TCP 80 و 443 را به همان پورت‌ها روی Core می‌فرستد.

در Windows، `infra/reconnect-preview-tunnel.ps1 -Identity <کلید موجود>` پورت محلی ۱۸۰۰۱ را به Preview روی پورت ۸۰۰۱ می‌رساند. اسکریپت میزبان SSH را با کلید شناخته‌شده بررسی می‌کند و پس از قطع با فاصلهٔ افزایشی دوباره وصل می‌شود. `-Once` برای اجرای یک‌باره است.

فایل‌های `trade-bootstrap-http.conf` و `trade-bootstrap-tls.conf` تنها سلامت ثابت و مسیر ACME روی HTTP را ارائه می‌کنند. کانفیگ Reverse Proxy نهایی فایل جداست و فعال‌سازی آن به پذیرش امنیت و مجوز انتشار مالک وابسته است.
## آماده‌سازی پایگاه Production در شبکهٔ خصوصی

اسکریپت `infra/stage-production-db.sh` با شناسهٔ نسخهٔ آزموده‌شده، پایگاه جدا را می‌سازد و snapshot تراکنشی Preview را در پوشهٔ محدود Production نگه می‌دارد. مسیر Production و پورت ۸۰۰۲ ناشر عمومی نیستند. بازیابی روی پایگاه بدون schema انجام می‌شود و اجرای دوباره، دادهٔ موجود را بازنویسی نمی‌کند. اتصال‌های تأییدشده و تاریخچه در snapshot حفظ می‌شوند. اعلان‌های در حال ارسال در نسخهٔ بازیابی‌شده به وضعیت نامشخص می‌روند و اعلان‌های در صف منقضی می‌شوند تا پیام تکراری تولید نشود.

1. در ترمینال SSH خصوصی مالک `bash infra/private_production_owner.sh` را با `SANETRADE_REVISION` تصویر آزموده‌شده اجرا کنید. QR «SaneTrade Production» را اسکن کنید. کد شش‌رقمی همان ورودی Authenticator را در ترمینال بزنید. رمز تولیدشده و هشت کد بازیابی را در محل خصوصی آفلاین ذخیره کنید و `SAVED` بنویسید. `PRODUCTION_OWNER_ENROLLED` پایان این مرحله است. کد بازیابی فقط یک بار و به‌جای TOTP همراه با رمز قابل استفاده است.
2. `infra/stage-production-panel.sh` فقط سرویس پنل Production را روی `127.0.0.1:8002` راه می‌اندازد. `infra/verify-private-production-edge.sh` یک Nginx مجزا با گواهی واقعی فقط روی loopback اجرا می‌کند و کانفیگ عمومی را تغییر نمی‌دهد.
3. مالک در همان SSH خصوصی، `infra/verify_private_production_login.py` را با Python تصویر مرحلهٔ قبل و شبکهٔ میزبان اجرا می‌کند. رمز و کد تازه پنهان وارد می‌شوند. فقط خط `PRODUCTION_PRIVATE_LOGIN_VERIFIED` در گزارش ثبت می‌شود. استفادهٔ واقعی از کد بازیابی در حساب مالک لازم نیست. یک‌بارمصرف بودن با fixture ایزوله آزموده می‌شود. [راهنمای ذخیرهٔ کدهای بازیابی](https://pages.nist.gov/800-63-4/sp800-63b.html#saved-recovery-codes)
4. پیش از انتقال اعلان‌ها، اختلاف دادهٔ Preview و Production با مقایسهٔ شمارنده‌ها و وضعیت‌ها بررسی شود. فقط یک Worker برای توکن‌های فعلی مصرف‌کنندهٔ تحویل باشد. صف و وضعیت زمان‌بندی منتقل و از اجرای دوبارهٔ تحویل‌های قدیمی جلوگیری شود. آزمون انتشار با بررسی تاریخچه و دریافت دیرکرد انجام شود. ارسال واقعی جدید به مجوز مقصد نیاز دارد.
5. مسیر عمومی بعد از تأیید امنیت، آزمون کنترل نرخ و آزمون پذیرش نسخه باز شود. برای بازگشت، کانفیگ فعال سلامت و ACME بازگردد و فقط Nginx reload شود. بازگشت نباید DB، ضبط Tick، Core یا کاربران Preview را تغییر دهد.
