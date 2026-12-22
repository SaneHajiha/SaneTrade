# تحویل وضعیت

چرخهٔ READY_NOW با فایل‌های outputs/SaneTrade-Ready-Now-Manifest.json و outputs/SaneTrade-Ready-Now-Queue-FA.csv ادامه می‌یابد. کاندید و نسخهٔ جاری Preview ممکن است Commit متفاوت داشته باشند؛ هر دو در Manifest مشخص شده‌اند. آزمون‌های PostgreSQL/Playwright این چرخه ایزوله بودند و کانفیگ Production جابه‌جا نشد.

Checkpoint چرخهٔ اجرای پیوسته در `outputs/SaneTrade-Continuous-Execution-Manifest.json` است. شناسهٔ نسخهٔ آزموده‌شده، وضعیت Preview، گزارش همهٔ معیارها و صف ۵۷ تسک در همان بسته‌اند. اجرای تفکیک کاربران و قواعد پژوهشی در کاندید و شواهد جدید در `evidence/continuous/` قرار دارند. `NEXT_ACTIONS.md` نخستین موارد مستقل را مشخص می‌کند.

مالک ورود Production از اینترنت را تأیید کرد. مدیریت کاربران روی پرچم `SANETRADE_MANAGED_ACCOUNTS`، با راهنمای `docs/runbooks/managed-users-fa.md` آمادهٔ آزمون و بازبینی است. برای جابه‌جایی اعلان از Preview ابتدا پیش‌آزمون هش داده و صف را اجرا کن. وابستگی‌های A22 و G1 بدون تغییر در دامنهٔ پذیرفته‌شده باقی‌اند.

۱۳ دسامبر ۲۰۲۶ تهران، ورود و خروج خصوصی مالک و WebSocket احرازشده روی نسخهٔ `678592cb35b49e232aae2718e3e33f6ce79fec98` تأیید شد. مسیر عمومی در Nginx با HTTPS و HSTS فعال است. پاسخ ۲۰۰ ریشه از سه کشور ثبت شد. تنظیم بازگشت Nginx و شواهد در `evidence/production-release/public-cutover.log` هستند. ورود و گردش‌های کامل از مرورگر مالک و انتقال Worker اعلان ادامه دارند. Preview و Core بدون جایگزینی حفظ شوند.

origin به مخزن عمومی SaneHajiha/SaneTrade اشاره می‌کند. `main` و نسخهٔ Core روی commit تأییدشدهٔ G0-E هستند. کار G0-D در `execution/g0-d-readiness` قرار دارد. اسناد حاکم با همان بایت‌های ورودی در `docs/master-plan/` هستند. commit آزموده‌شده را از Manifest و وضعیت تسک‌ها را از TASK_TRACKER.md بگیر.

Core با Docker و Compose پایگاه دادهٔ اختصاصی توسعه دارد. راه‌اندازی، توقف و Rollback Core در `docs/runbooks/g0e.md` ثبت شده‌اند. `docs/runbooks/preview-replication.md` استقرار Preview مستقل، تونل، تکثیر و پشتیبان‌گیری را شرح می‌دهد. شواهد قبلی در `evidence/G0-D/` و `evidence/conditional/` و شواهد جدید در `evidence/continuation/` قرار دارند. اسکریپت‌های محلی عملیاتی در `work/g0d/` هستند. A45 تکمیل شده است. ادامهٔ A22 و پذیرش هفت‌روزه در NEXT_ACTIONS.md است.

## وضعیت مستقل پژوهش، تهران ۱۲ دسامبر ۲۰۲۶

- پایان آخرین برش با ۶۵ PASS شمارشی. جزئیات تک‌تک تسک‌ها و ۵۹ معیار در پوشهٔ خصوصی `outputs` است. G0-D/A22 هنوز BLOCKED و G1 هنوز باز است.
- برای اجرای اختیاری پژوهش از ADR-017 و Python مجزا استفاده کنید. اجرای validator به PostgreSQL آزمایشی loopback نیاز دارد، schema موقت می‌سازد و پس از پایان حذف می‌کند. هیچ benchmark سنگین یا پردازش خام در کانتینر Preview اجرا نمی‌شود.
- گزیده شواهد عملیاتی، کالیبراسیون، CI و Preview در `evidence/research-next` است. وضعیت DST خام UNVERIFIED_DST و ردیف‌های خام در ویندوز و Core خصوصی باقی می‌مانند.
- یافتهٔ ظرفیت: حدود ۴۹ GiB آزاد در Volume Group و ۳۴ GiB آزاد در فایل‌سیستم ریشه. بزر‌گ‌کردن LV تنها با تأیید مالک. آزمون restore پشتیبان فقط در فایل موقت انجام شد.
- نسخهٔ عملیاتی جدید از مهاجرت برگشت‌پذیر 0007 در پایگاه مستقل Preview استفاده می‌کند. آزمون مرورگری یکپارچه با اجرای `tools.verify_workspace_browser` روی پایگاه آزمایشی loopback و احراز هویت ساختگی یک‌بارمصرف انجام می‌شود. گزارش عملیاتی جدید در `docs/runbooks/operational-preview-fa.md` است.
- مهاجرت 0008 دفتر خصوصی نمونه‌های امضاشده است. دستور provision، مسیر اتصال ربات‌ها و الزامات انتشار در `docs/runbooks/owner-production-fa.md` قرار دارند.
شواهد این نوبت در `evidence/history-research` است. در Preview خصوصی، overlay نمودار با مسیر ریشهٔ فقط‌خواندنی `/opt/sanetrade-preview/research-charts-r2` فعال است. مجموعهٔ R1 برای ممیزی حفظ شده است. مهاجرت 0009 فقط انتخاب‌های اعلان مالک را ذخیره می‌کند. Worker از پایگاه Preview و مراحل دسته‌ای محدود استفاده می‌کند. اتصال پنل به هماهنگ‌کنندهٔ Optuna، Worker اعلان و تطبیق نمونه‌ها با baseline در انتظار توسعه یا وابستگی‌های ثبت‌شده هستند.
راهنمای پذیرش گیرنده و گردش دعوت در `docs/runbooks/notification-recipients-fa.md` است. ارسال خودکار موضوع‌های معاملاتی در مسیر فعلی وجود ندارد. تست مخزن روی PostgreSQL آزمایشی و حمل‌ونقل ساختگی انجام می‌شود.

### ایستگاه توسعهٔ ترمینال

آثار محلی در evidence/terminal و outputs/SaneTrade-Terminal-* قرار دارند. برای تکرار آزمون مرورگر از پایگاه دورریختنی loopback و tools.verify_workspace_browser استفاده شود. اجرای Optuna فقط با SANETRADE_RESEARCH_PYTHON در محیط پژوهشی محصور است. بستهٔ تحویل، شواهد هر نسخه را جدا می‌کند. نسخهٔ آزمایش‌شده در Manifest ثبت می‌شود. هیچ تغییر Production یا انتقال Worker انجام نشد.

کنترل دسترسی اسکنر در کاندید، نمایش به حساب مدیریت‌شده را به مجوز scanner و اشتراک صریح همان نمونه توسط مالک وابسته می‌کند. نسخه‌های قبل از پشتیبانی از share_scanner سند جدید را نمی‌خوانند. پیش از بازگشت، خوانندهٔ سازگار و snapshot را بررسی کنید. آزمایشگران نباید دادهٔ تولید را وارد کنند.

شاخهٔ codex/paper-forward بر مبنای PR شمارهٔ ۵ است. تست‌های مجزا در evidence/rescue قرار دارند. مهاجرت 0012 فقط در پایگاه آزمایشی اجرا شده است. در صورت وجود رکورد، downgrade عمداً متوقف می‌شود. پنل باید به نسخهٔ سازگار برگردد و دفتر حفظ شود. کارهای عملیاتی به مسیر شبکه نیاز دارند. پیش از هر ادامه به docs/runbooks/rescue-window.md رجوع کن.

۲۰۲۶-۱۲-۲۲ • وضعیت معتبر در PROJECT_STATE و docs/runbooks/rescue-window.md به‌روز شد. PRهای ۳ تا ۶ زنجیره‌ای و باز هستند. گزارش پیوستگی بعد از نسخهٔ مستقر به‌صورت ابزار آفلاین اضافه شده است. در پوشهٔ خصوصی میزبان از اسکریپت بازگشت Preview، نسخهٔ قبلی گیرنده و XML دو Task نگهداری می‌شود. از کپی پشتیبان برای عقب‌بردن دادهٔ زنده استفاده نشود. نام فایل‌ها و دستور ادامه در outputs/SaneTrade-Rescue-Checkpoint-FA.md است.
