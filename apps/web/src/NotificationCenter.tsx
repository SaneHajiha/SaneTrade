import { useEffect, useState } from "react"
import "./notifications.css"
import { RecipientManager } from "./RecipientManager"
import { notificationRequest } from "./notificationRequest"
import type { components } from "./api-schema"

const kinds = {
  mt5_disconnect: "قطعی MT5",
  recorder_stale: "توقف ضبط",
  transfer_failure: "خطای انتقال",
  disk_low: "کمبود فضای دیسک",
  security_login_anomaly: "چند تلاش ناموفق ورود به مقصد خصوصی مالک",
  security_login: "ورود موفق حساب به مقصد خصوصی مالک",
  security_password_changed: "تغییر رمز حساب به مقصد خصوصی مالک",
  core_failure: "در دسترس نبودن وضعیت Core",
} as const
const channels = { bale: "بله", telegram: "تلگرام" } as const
const incidentLabels: Record<string, string> = {
  MT5_DISCONNECTED: kinds.mt5_disconnect,
  CAPTURE_STALE: kinds.recorder_stale,
  TRANSFER_STALE: kinds.transfer_failure,
  DISK_HEADROOM_LOW: kinds.disk_low,
  CORE_STATUS_UNAVAILABLE: kinds.core_failure,
  SECURITY_LOGIN: kinds.security_login,
  SECURITY_LOGIN_ANOMALY: kinds.security_login_anomaly,
  SECURITY_PASSWORD_CHANGED: kinds.security_password_changed,
  DAILY_HEALTH: "گزارش سلامت روزانه",
  WEEKLY_HEALTH: "گزارش سلامت هفتگی",
}
type Preferences = components["schemas"]["NotificationPreferences"]
type Channel = keyof typeof channels
const weekdays = ["دوشنبه", "سه‌شنبه", "چهارشنبه", "پنج‌شنبه", "جمعه", "شنبه", "یک‌شنبه"]
const states = { queued: "در صف", sending: "در حال ارسال", sent: "پذیرفته‌شده توسط پیام‌رسان",
  expired: "منقضی", failed: "ناموفق", unknown: "نامشخص" } as const

function incidentFromHash() {
  return /^#notification\/([a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12})$/i.exec(location.hash)?.[1]
}

export function NotificationCenter({ token }: { token: string }) {
  const [page, setPage] = useState<"people" | "send" | "settings">("people")
  const [values, setValues] = useState<Preferences | null>(null)
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState("")
  const [history, setHistory] = useState<components["schemas"]["DeliveryHistory"] | null>(null)
  const [confirm, setConfirm] = useState(false)
  const [detailId, setDetailId] = useState(incidentFromHash)
  const [detail, setDetail] = useState<components["schemas"]["PrivateDetail"] | null>(null)
  const [detailMessage, setDetailMessage] = useState("")

  useEffect(() => {
    const changed = () => setDetailId(incidentFromHash())
    window.addEventListener("hashchange", changed)
    return () => window.removeEventListener("hashchange", changed)
  }, [])

  useEffect(() => {
    if (!detailId) return
    let active = true
    let expiry: number | undefined
    const expired = () => {
      setDetail(null)
      setDetailMessage("این پیوند منقضی شده یا در دسترس نیست.")
    }
    setDetail(null)
    setDetailMessage("در حال دریافت جزئیات اعلان…")
    notificationRequest<components["schemas"]["PrivateDetail"]>(
      token, "/v1/workspace/notifications/history/" + detailId,
    ).then(result => {
      if (!active) return
      const remaining = Date.parse(result.expires_at) - Date.now()
      if (remaining <= 0) { expired(); return }
      setDetail(result)
      setDetailMessage("")
      expiry = window.setTimeout(expired, remaining)
    }).catch(() => { if (active) expired() })
    return () => {
      active = false
      window.clearTimeout(expiry)
    }
  }, [detailId, token])

  useEffect(() => {
    let active = true
    notificationRequest<Preferences>(token, "/v1/workspace/notifications").then(result => {
      if (active) setValues(result)
    }).catch(error => { if (active) setMessage(error.message) })
    return () => { active = false }
  }, [token])

  function switchPage(next: typeof page) {
    setPage(next)
    setConfirm(false)
    document.getElementById("notification-title")?.scrollIntoView({block:"start"})
  }

  async function loadHistory() {
    setBusy(true)
    try {
      setHistory(await notificationRequest(token, "/v1/workspace/notifications/history"))
    } catch (error) { setMessage(error instanceof Error ? error.message : "تاریخچه در دسترس نیست.") }
    finally { setBusy(false) }
  }

  async function exchange(save: boolean) {
    setBusy(true)
    setMessage("")
    try {
      const current = await notificationRequest<Preferences>(
        token, "/v1/workspace/notifications", save ? "PUT" : "GET", save ? values : undefined,
      )
      setValues(current)
      if (save) setMessage(current.dispatch === "ARMED" ? "تنظیمات ارسال عملیاتی ثبت شدند."
        : "انتخاب‌ها ثبت شدند. ارسال عملیاتی غیرفعال است.")
    } catch (error) { setMessage(error instanceof Error ? error.message : "درخواست انجام نشد.") }
    finally { setBusy(false) }
  }

  function change(channel: Channel, update: Partial<components["schemas"]["ChannelPreferences"]>) {
    setValues(current => current ? { ...current, [channel]: { ...current[channel], ...update } } : null)
  }

  return <section className="notice-center" aria-labelledby="notification-title">
    <div className="nc-head">
      <h2 id="notification-title">مرکز اعلان‌ها</h2>
      <span className="nc-pill" data-ok={values?.dispatch === "ARMED"}>
        {!values ? "وضعیت نامشخص" : values.dispatch === "ARMED" ? "ارسال خودکار روشن" : "ارسال خودکار خاموش"}
      </span>
    </div>
    {detailId && <aside className="nc-panel" aria-live="polite">
      <h3>جزئیات اعلان خصوصی</h3>
      {detail?.detail_id === detailId
        ? <p>{incidentLabels[detail.incident] ?? "هشدار عملیاتی"}
          {" · "}{channels[detail.channel]}{" · "}{states[detail.state]}</p>
        : <p>{detailMessage}</p>}
    </aside>}
    <div className="nc-tabs" role="group" aria-label="بخش‌های اعلان">
      {([["people","دریافت‌کنندگان"],["send","ارسال پیام"],["settings","تنظیمات من"]] as const).map(([id,title]) =>
        <button key={id} type="button" aria-pressed={page === id} onClick={() => switchPage(id)}>{title}</button>)}
    </div>
    {!values && message && <p role="alert">{message} <button onClick={()=>void exchange(false)} disabled={busy}>تلاش مجدد</button></p>}
    <div hidden={page === "settings"}>
      <RecipientManager token={token} live={values?.activation_available ?? false} compose={page==="send"} setPage={switchPage} />
    </div>
    <div hidden={page !== "settings"} className="nc-panel">
    <h3>هشدارهای شخصی مالک</h3>
    <p>مقصدهای خصوصی مالک در Core ثبت می‌شوند. تنظیمات زیر فقط برای حساب شماست.</p>
        <button type="button" disabled={busy} onClick={() => void exchange(false)} className="nc-sub">بارگیری تنظیمات اعلان</button>
    {values && <form onSubmit={event => {
      event.preventDefault()
      if (values.bale?.enabled || values.telegram?.enabled) setConfirm(true)
      else void exchange(true)
    }}>
      <div className="nc-two">
      {(Object.keys(channels) as Channel[]).map(channel => <fieldset disabled={busy || confirm} key={channel}>
        <legend>{channels[channel]}</legend>
        {values.activation_available && <label>
          <input type="checkbox" checked={values[channel]?.enabled ?? false} onChange={event => {
            change(channel, { enabled: event.target.checked, fallback_to_other:false })
          }} /> مجوز ارسال عملیاتی
        </label>}
        {values.activation_available && values[channel]?.enabled && <label>
          <input type="checkbox" checked={values[channel]?.fallback_to_other??false}
            disabled={values[channel==="telegram"?"bale":"telegram"]?.enabled}
            onChange={event=>change(channel,{fallback_to_other:event.target.checked})}/>
          پس از رد قطعی، هشدار مالک را به مقصد خصوصی پیام‌رسان دیگر بفرست. ارسال مستقل آن باید غیرفعال باشد.
        </label>}
        {(Object.keys(kinds) as (keyof typeof kinds)[]).map(kind => <label key={kind}>
          <input type="checkbox" checked={values[channel]?.[kind] ?? false}
            onChange={event => change(channel, { [kind]: event.target.checked })} />
          {kinds[kind]}
        </label>)}
        <label><input type="checkbox" checked={!!values[channel]?.quiet_hours}
          onChange={event => change(channel, { quiet_hours: event.target.checked
            ? { starts: "23:00", ends: "07:00" } : null })} /> ساعت سکوت مقصد مالک</label>
        {values[channel]?.quiet_hours && <div className="nc-two">
          <label>شروع سکوت (تهران)<input type="time" required value={values[channel]?.quiet_hours?.starts}
            onChange={event => {
              const quiet = values[channel]?.quiet_hours
              if (quiet) change(channel, { quiet_hours: { ...quiet, starts: event.target.value } })
            }}/></label>
          <label>پایان سکوت (تهران)<input type="time" required value={values[channel]?.quiet_hours?.ends}
            onChange={event => {
              const quiet = values[channel]?.quiet_hours
              if (quiet) change(channel, { quiet_hours: { ...quiet, ends: event.target.value } })
            }}/></label>
        </div>}
        <label>ساعت گزارش روزانه (تهران)
          <input type="time" value={values[channel]?.daily_health_tehran ?? ""}
            onChange={event => change(channel, { daily_health_tehran: event.target.value || null })} />
        </label>
        <label>روز گزارش هفتگی
          <select value={values[channel]?.weekly_health?.weekday ?? ""} onChange={event => {
            const day = event.target.value
            change(channel, { weekly_health: day === "" ? null
              : { weekday: Number(day), tehran_time: values[channel]?.weekly_health?.tehran_time ?? "09:00" } })
          }}>
            <option value="">غیرفعال</option>
            {weekdays.map((day, index) => <option value={index} key={day}>{day}</option>)}
          </select>
        </label>
        {values[channel]?.weekly_health && <label>ساعت گزارش هفتگی (تهران)
          <input type="time" required value={values[channel]?.weekly_health?.tehran_time}
            onChange={event => {
              const prior = values[channel]?.weekly_health
              if (prior) change(channel, { weekly_health: { ...prior, tehran_time: event.target.value } })
            }} />
        </label>}
      </fieldset>)}
      </div>
      <button type="submit" disabled={busy}>ذخیرهٔ انتخاب‌های اعلان</button>
    </form>}
    {confirm && <div role="group" aria-label="تأیید تنظیمات اعلان">
      <p>تنظیمات عملیاتی برای مقصدهای مالک ذخیره شود؟</p>
      <button type="button" onClick={() => { setConfirm(false); void exchange(true) }}>تأیید تنظیمات</button>{" "}
      <button type="button" onClick={() => setConfirm(false)}>لغو</button>
    </div>}
    <button type="button" disabled={busy} onClick={() => void loadHistory()} className="nc-sub">تاریخچهٔ تحویل</button>
    {history && (history.records.length ? <ul>
      {history.records.map((item, index) => <li key={index}>{channels[item.channel]} · <bdi>{item.incident}</bdi>
        {" · "}{states[item.state]} · {item.attempts} تلاش</li>)}
    </ul> : <p>رکورد تحویلی موجود نیست.</p>)}
    {values && message && <p role="status">{message}</p>}
    </div>
  </section>
}
