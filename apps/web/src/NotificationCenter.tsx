import { useState } from "react"
import { RecipientManager } from "./RecipientManager"
import type { components } from "./api-schema"

const kinds = {
  mt5_disconnect: "قطعی MT5",
  recorder_stale: "توقف ضبط",
  transfer_failure: "خطای انتقال",
  disk_low: "کمبود فضای دیسک",
  core_failure: "در دسترس نبودن وضعیت Core",
} as const
const channels = { bale: "بله", telegram: "تلگرام" } as const
type Preferences = components["schemas"]["NotificationPreferences"]
type Channel = keyof typeof channels
const weekdays = ["دوشنبه", "سه‌شنبه", "چهارشنبه", "پنج‌شنبه", "جمعه", "شنبه", "یک‌شنبه"]
const states = { queued: "در صف", sending: "در حال ارسال", sent: "پذیرفته‌شده توسط پیام‌رسان",
  expired: "منقضی", failed: "ناموفق", unknown: "نامشخص" } as const

export function NotificationCenter({ token }: { token: string }) {
  const [values, setValues] = useState<Preferences | null>(null)
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState("")
  const [history, setHistory] = useState<components["schemas"]["DeliveryHistory"] | null>(null)

  async function loadHistory() {
    try {
      const response = await fetch("/v1/workspace/notifications/history", {
        headers: { Authorization: "Bearer " + token }, cache: "no-store",
        signal: AbortSignal.timeout(10000),
      })
      if (!response.ok) throw new Error()
      setHistory(await response.json() as components["schemas"]["DeliveryHistory"])
    } catch { setMessage("تاریخچهٔ تحویل در دسترس نیست.") }
  }

  async function exchange(save: boolean) {
    setBusy(true)
    setMessage("")
    try {
      const response = await fetch("/v1/workspace/notifications", {
        method: save ? "PUT" : "GET",
        headers: { Authorization: "Bearer " + token, "Content-Type": "application/json" },
        body: save ? JSON.stringify(values) : undefined,
        cache: "no-store",
        signal: AbortSignal.timeout(10000),
      })
      if (response.status === 409) {
        setMessage("تنظیمات تغییر کرده است. آخرین نسخه را بارگیری کنید.")
        return
      }
      if (!response.ok) throw new Error()
      const current = await response.json() as Preferences
      setValues(current)
      if (save) setMessage(current.dispatch === "ARMED" ? "تنظیمات ارسال عملیاتی ثبت شدند."
        : "انتخاب‌ها ثبت شدند. ارسال عملیاتی غیرفعال است.")
    } catch { setMessage("ارتباط با مرکز اعلان‌ها برقرار نشد.") }
    finally { setBusy(false) }
  }

  function change(channel: Channel, update: Partial<components["schemas"]["ChannelPreferences"]>) {
    setValues(current => current ? { ...current, [channel]: { ...current[channel], ...update } } : null)
  }

  return <section className="chart" aria-labelledby="notification-title">
    <h2 id="notification-title">مرکز اعلان‌ها</h2>
    <p>{values?.dispatch === "ARMED" ? "مالک ارسال عملیاتی را مجاز کرده است."
      : "ارسال عملیاتی غیرفعال است."} مقصد هر پیام‌رسان در نشست خصوصی Core ثبت می‌شود.</p>
    <button type="button" disabled={busy} onClick={() => void exchange(false)}>بارگیری تنظیمات اعلان</button>
    {values && <form onSubmit={event => { event.preventDefault(); void exchange(true) }}>
      {(Object.keys(channels) as Channel[]).map(channel => <fieldset disabled={busy} key={channel}>
        <legend>{channels[channel]}</legend>
        {values.activation_available && <label>
          <input type="checkbox" checked={values[channel]?.enabled ?? false} onChange={event => {
            const enabled = event.target.checked
            if (!enabled || window.confirm("ارسال اعلان عملیاتی به مقصد خصوصی این پیام‌رسان مجاز شود؟"))
              change(channel, { enabled })
          }} /> مجوز ارسال عملیاتی
        </label>}
        {(Object.keys(kinds) as (keyof typeof kinds)[]).map(kind => <label key={kind}>
          <input type="checkbox" checked={values[channel]?.[kind] ?? false}
            onChange={event => change(channel, { [kind]: event.target.checked })} />
          {kinds[kind]}
        </label>)}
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
      <button type="submit" disabled={busy}>ذخیرهٔ انتخاب‌های اعلان</button>
    </form>}
    <button type="button" onClick={() => void loadHistory()}>تاریخچهٔ تحویل</button>
    {history && (history.records.length ? <ul>
      {history.records.map((item, index) => <li key={index}>{channels[item.channel]} · <bdi>{item.incident}</bdi>
        {" · "}{states[item.state]} · {item.attempts} تلاش</li>)}
    </ul> : <p>رکورد تحویلی موجود نیست.</p>)}
    {message && <p role="status">{message}</p>}
    <RecipientManager token={token} live={values?.activation_available ?? false} />
  </section>
}
