import { useEffect, useRef, useState } from "react"
import type { FormEvent } from "react"
import { PasswordField, TOTPField } from "./accountClient"
import type { components } from "./api-schema"
import "./sms-console.css"

type Schema = components["schemas"]
type Settings = Schema["ConsoleSettings"]
type Proof = Schema["OwnerProof"]
type Change = Omit<Schema["SmsSave"], keyof Proof>
type Attempt = Schema["SmsAttempt"]
type Probe = Schema["SmsAccountProbe"]
type Action = { label: string; detail?: string; execute: (proof: Proof) => Promise<void> }

const fields = [
  ["sign_in", "ورود دومرحله‌ای"],
  ["verify_mobile", "تأیید شمارهٔ موبایل"],
  ["recover_password", "بازیابی رمز"],
] as const satisfies readonly (readonly [keyof Schema["Templates"], string])[]

const errors: Record<string, string> = {
  owner_reauth_failed: "رمز حساب مالک یا کد تازهٔ Authenticator پذیرفته نشد.",
  sms_settings_changed: "تنظیمات در نشست دیگری تغییر کردند. وضعیت را دوباره بخوانید.",
  sms_api_key_required: "برای نام کاربری جدید کلید API را وارد کنید.",
  sms_api_key_invalid: "قالب کلید API معتبر نیست.",
  sms_template_or_sender_required: "خط ارسال یا شناسهٔ الگوی مربوط به این گزینه را وارد کنید.",
  sms_mobile_invalid: "شمارهٔ موبایل ایران معتبر نیست.",
  sms_unapproved_template_or_use: "شناسهٔ الگو باید با کاربرد تأییدشدهٔ آن یکسان باشد.",
  sms_test_disabled: "ارسال آزمایشی را فعال و تنظیمات را ذخیره کنید.",
  sms_external_writes_disabled: "ارسال بیرونی در این محیط غیرفعال است.",
  sms_test_limit: "سقف پنج تلاش در ۲۴ ساعت یا فاصلهٔ یک دقیقه‌ای بین ارسال‌ها رعایت نشده است.",
  sms_delivery_limit: "برای استعلام مجدد ۳۰ ثانیه صبر کنید.",
  sms_delivery_unavailable: "برای این رسید شناسهٔ قابل استعلام با تنظیمات فعلی وجود ندارد.",
  sms_delivery_provider_unavailable: "ملی‌پیامک گزارش تحویل ارائه نکرد.",
  sms_provider_rejected: "ملی‌پیامک درخواست یا اعتبارنامه را نپذیرفت.",
  sms_provider_unavailable: "ملی‌پیامک موقتاً در دسترس نیست.",
  sms_store_unavailable: "ذخیره‌گاه خصوصی پیامک در دسترس نیست.",
  invalid_input: "مقادیر فرم معتبر نیستند.",
}

const states: Record<Attempt["state"], string> = {
  sending: "در حال ارسال",
  accepted: "پذیرفته‌شده توسط پیام‌رسان",
  delivered: "تحویل به گوشی",
  failed: "ناموفق",
  unknown: "نامشخص",
}

const timeFormat = new Intl.DateTimeFormat("fa-IR", { dateStyle: "short", timeStyle: "short" })

async function smsCall<T>(token: string, route: string, method = "GET", data?: object, signal?: AbortSignal): Promise<T> {
  const headers: Record<string, string> = {}
  if (token) headers.Authorization = "Bearer " + token
  if (data) headers["Content-Type"] = "application/json"
  const timeout = AbortSignal.timeout(14000)
  const reply = await fetch("/v1/sms" + route, {
    method, headers, body: data ? JSON.stringify(data) : undefined, cache: "no-store",
    signal: signal ? AbortSignal.any([signal, timeout]) : timeout,
  })
  if (!reply.ok) {
    const problem = await reply.json().catch(() => ({})) as { detail?: string; code?: string }
    const error = errors[problem.detail || problem.code || ""]
    throw new Error(error ?? (reply.status === 403 ? "نشست یا مجوز مالک معتبر نیست." : "درخواست پیامک انجام نشد."))
  }
  return await reply.json() as T
}

export function SmsPanel({ token }: { token: string }) {
  const [settings, setSettings] = useState<Settings>()
  const [history, setHistory] = useState<Attempt[]>([])
  const [probe, setProbe] = useState<Probe>()
  const [error, setError] = useState("")
  const [message, setMessage] = useState("")
  const [loading, setLoading] = useState(true)
  const [generation, setGeneration] = useState(0)
  const [action, setAction] = useState<Action | null>(null)
  const [busy, setBusy] = useState(false)
  const dialog = useRef<HTMLDialogElement>(null)

  useEffect(() => {
    const request = new AbortController()
    setLoading(true)
    setError("")
    Promise.all([
      smsCall<Settings>(token, "/settings", "GET", undefined, request.signal),
      smsCall<Attempt[]>(token, "/history", "GET", undefined, request.signal),
    ]).then(([data, receipts]) => {
      if (!request.signal.aborted) {
        setSettings(data)
        setHistory(receipts)
      }
    }).catch(() => {
      if (!request.signal.aborted) setError("خواندن تنظیمات و تاریخچه ممکن نبود.")
    }).finally(() => {
      if (!request.signal.aborted) setLoading(false)
    })
    return () => request.abort()
  }, [token, generation])

  useEffect(() => {
    const element = dialog.current
    if (action && element && !element.open) element.showModal()
    if (!action && element?.open) element.close()
  }, [action])

  function record(receipt: Attempt) {
    setHistory(items => [receipt, ...items.filter(item => item.id !== receipt.id)].slice(0, 50))
  }

  function begin(next: Action) {
    setError("")
    setMessage("")
    setAction(next)
  }

  async function confirm(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!action || busy) return
    const values = new FormData(event.currentTarget)
    const proof = { owner_password: String(values.get("owner_password")), owner_code: String(values.get("owner_code")) }
    event.currentTarget.reset()
    setBusy(true)
    try {
      await action.execute(proof)
    } catch (failure) {
      setError(failure instanceof DOMException && failure.name === "TimeoutError"
        ? "مهلت پاسخ تمام شد. پیش از ارسال مجدد، تاریخچه را بررسی کنید."
        : failure instanceof Error ? failure.message : "درخواست انجام نشد.")
    } finally {
      setBusy(false)
      setAction(null)
    }
  }

  function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!settings) return
    const form = event.currentTarget
    const values = new FormData(form)
    const read = (key: string) => String(values.get(key) ?? "").trim()
    const templates: Schema["Templates"] = {}
    for (const [key] of fields) templates[key] = read(key) ? Number(read(key)) : null
    const data: Change = {
      revision: settings.revision ?? 0,
      username: read("username"),
      api_key: read("api_key") || null,
      sender: read("sender") || null,
      templates,
      requested: {
        sign_in: values.has("use_sign_in"),
        recover_password: values.has("use_recovery"),
        notifications: false,
      },
      test_enabled: false,
    }
    const keyField = form.elements.namedItem("api_key")
    if (keyField instanceof HTMLInputElement) keyField.value = ""
    begin({
      label: "ذخیرهٔ تنظیمات",
      async execute(proof) {
        setSettings(await smsCall<Settings>(token, "/settings", "PUT", { ...data, ...proof }))
        setProbe(undefined)
        setMessage("تنظیمات ذخیره شد.")
      },
    })
  }

  return <section className="sms-console" aria-labelledby="sms-provider" aria-busy={loading || busy}>
    <header className="sms-intro">
      <div><h2 id="sms-provider">ملی پیامک</h2><p>اتصال پیامک ورود، تأیید موبایل و بازیابی رمز</p></div>
      {settings && <span className="sms-status">{settings.key_stored ? "اعتبارنامه ثبت شده" : "در انتظار تنظیم اتصال"}</span>}
    </header>
    {loading && <p role="status">در حال خواندن تنظیمات و تاریخچه…</p>}
    {error && <div role="alert" className="sms-feedback sms-error">{error}</div>}
    {message && <div role="status" className="sms-feedback">{message}</div>}
    <button className="theme" type="button" disabled={loading || busy} onClick={() => setGeneration(value => value + 1)}>
      بازخوانی تنظیمات و تاریخچه
    </button>
    {settings && <div className="sms-layout">
      <section className="sms-card" aria-labelledby="sms-account-title">
        <h3 id="sms-account-title">اتصال و الگوهای خدماتی</h3>
        {!settings.available && <p>ذخیره‌گاه خصوصی در این محیط فعال نیست.</p>}
        <form key={settings.revision} className="sms-form" onSubmit={save} autoComplete="off">
          <div className="sms-fields">
            <label>نام کاربری ملی‌پیامک<input name="username" required maxLength={128} dir="ltr"
              autoComplete="off" defaultValue={settings.username ?? ""}/></label>
            <label>کلید API<input name="api_key" type="password" dir="ltr" autoComplete="new-password"
              required={!settings.key_stored} minLength={8} maxLength={512}
              placeholder={settings.key_stored ? "برای حفظ کلید فعلی خالی بگذارید" : undefined}/></label>
            <label>خط فرستنده<input name="sender" dir="ltr" inputMode="numeric" pattern="[0-9]{4,24}"
              maxLength={24} defaultValue={settings.sender ?? ""}/></label>
          </div>
          <fieldset>
            <legend>شناسهٔ الگوهای خدماتی</legend>
            <div className="sms-fields">
              {fields.map(([id, label]) => {
                const approved = settings.approved_templates?.[id]
                const configured = settings.templates?.[id]
                const enabled = settings.enabled_uses?.[id]
                return <label key={id}>{label}
                  <input type="number" dir="ltr" inputMode="numeric" min={approved} max={approved}
                    step={1} name={id} defaultValue={configured === approved ? configured ?? "" : ""}/>
                  <small>الگوی تأییدشده: <bdi>{approved ?? "—"}</bdi> · {configured === approved && approved
                    ? "ثبت‌شده" : "ثبت نشده"} · {enabled ? "فعال" : "غیرفعال"}</small>
                </label>
              })}
            </div>
          </fieldset>
          <fieldset aria-describedby="sms-policy-note">
            <legend>کاربردهای درخواستی</legend>
            <p id="sms-policy-note">انتخاب‌ها به‌عنوان تنظیمات آماده‌سازی ذخیره می‌شوند. فعال‌سازی ورود و بازیابی پیامکی به تأیید شماره و آزمون گردش مربوط نیاز دارد. Authenticator فعال می‌ماند.</p>
            <label className="sms-check"><input name="use_sign_in" type="checkbox" defaultChecked={settings.requested?.sign_in}/> ورود دومرحله‌ای پیامکی</label>
            <label className="sms-check"><input name="use_recovery" type="checkbox" defaultChecked={settings.requested?.recover_password}/> استفاده از پیامک در بازیابی رمز</label>
          </fieldset>
          <button type="submit" className="theme" disabled={!settings.available || busy || loading}>ذخیرهٔ تنظیمات</button>
        </form>
      </section>

      <div className="sms-side">
        <section className="sms-card" aria-labelledby="sms-credit-title">
          <h3 id="sms-credit-title">اعتبار و اتصال</h3>
          <button type="button" className="theme" disabled={!settings.key_stored || busy || loading} onClick={() =>
            begin({
              label: "بررسی اتصال و اعتبار",
              async execute(proof) {
                setProbe(undefined)
                setProbe(await smsCall<Probe>(token, "/probe", "POST", proof))
                setMessage("بررسی اتصال انجام شد.")
              },
            })
          }>بررسی اتصال و اعتبار</button>
          {probe && <dl className="reading-list">
            <div><dt>اعتبار گزارش‌شده</dt><dd><bdi>{probe.credits}</bdi></dd></div>
            <div><dt>خطوط اختصاصی</dt><dd><bdi>{probe.sender_lines?.join("، ") || "در دسترس نیست"}</bdi></dd></div>
          </dl>}
        </section>
        <section className="sms-card" aria-labelledby="sms-policy-title">
          <h3 id="sms-policy-title">وضعیت ارسال</h3>
          <p>{settings.external_writes ? "مجوز ارسال بیرونی روشن است." : "ارسال بیرونی در این محیط غیرفعال است."}</p>
          <p>رسید تحویل برای اثبات ارسال لازم است. بررسی اعتبار فقط اتصال را می‌سنجد.</p>
          <p>آزمون عمومی و اعلان‌ها از تلگرام و بله مدیریت می‌شوند.</p>
        </section>
      </div>

      <section className="sms-card sms-history" aria-labelledby="sms-history-title">
        <h3 id="sms-history-title">تاریخچهٔ ارسال</h3>
        {!history.length ? <p>رسید ارسالی ثبت نشده است.</p> : <div className="scroll-table"><table aria-label="رسید پیامک‌ها" role="table">
          <thead role="rowgroup"><tr role="row"><th scope="col">زمان</th><th scope="col">مقصد</th><th scope="col">روش</th><th scope="col">وضعیت</th><th scope="col">تحویل</th></tr></thead>
          <tbody role="rowgroup">{history.map(row => <tr role="row" key={row.id}>
            <td role="cell" data-label="زمان">{timeFormat.format(new Date(row.at))}</td>
            <td role="cell" data-label="مقصد"><bdi>{row.masked_mobile}</bdi></td>
            <td role="cell" data-label="روش">{row.purpose ? fields.find(([key])=>key===row.purpose)?.[1] : row.mode === "sender" ? "خط ارسال" : "الگو"}</td>
            <td role="cell" data-label="وضعیت">{states[row.state]}{row.provider_code != null && <> · <bdi>{row.provider_code}</bdi></>}</td>
            <td role="cell" data-label="تحویل">{row.can_check_delivery && <button className="theme" type="button" disabled={busy || loading}
              onClick={() => begin({
                label: "استعلام تحویل",
                async execute(proof) {
                  const receipt = await smsCall<Attempt>(token, "/history/" + row.id + "/delivery", "POST", proof)
                  record(receipt)
                  setMessage(states[receipt.state])
                },
              })}>استعلام</button>}</td>
          </tr>)}</tbody>
        </table></div>}
      </section>
    </div>}
    <dialog ref={dialog} className="sms-dialog" aria-labelledby="sms-confirm-title"
      onCancel={event => { if (busy) event.preventDefault(); else setAction(null) }}>
      {action && <form className="sms-form" onSubmit={confirm}>
        <h3 id="sms-confirm-title">{action.label}</h3>
        {action.detail && <p>{action.detail}</p>}
        <p>رمز حساب مالک و کد تازهٔ Authenticator را وارد کنید.</p>
        <PasswordField name="owner_password" label="رمز حساب مالک"/>
        <TOTPField name="owner_code"/>
        <div className="sms-actions">
          <button type="submit" className="theme" disabled={busy}>{busy ? "در حال انجام…" : "تأیید و ادامه"}</button>
          <button type="button" className="theme" disabled={busy} onClick={() => setAction(null)}>انصراف</button>
        </div>
      </form>}
    </dialog>
  </section>
}