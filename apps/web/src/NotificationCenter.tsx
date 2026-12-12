import { useState } from "react"
import type { components } from "./api-schema"

const kinds = {
  mt5_disconnect: "قطعی MT5",
  recorder_stale: "توقف ضبط",
  transfer_failure: "خطای انتقال",
  disk_low: "کمبود فضای دیسک",
} as const
const channels = { bale: "بله", telegram: "تلگرام" } as const
type Preferences = components["schemas"]["NotificationPreferences"]
type Channel = keyof typeof channels

export function NotificationCenter({ token }: { token: string }) {
  const [values, setValues] = useState<Preferences | null>(null)
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState("")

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
      setValues(await response.json() as Preferences)
      if (save) setMessage("انتخاب‌ها ثبت شدند. ارسال عملیاتی غیرفعال است.")
    } catch { setMessage("ارتباط با مرکز اعلان‌ها برقرار نشد.") }
    finally { setBusy(false) }
  }

  function change(channel: Channel, update: Partial<components["schemas"]["ChannelPreferences"]>) {
    setValues(current => current ? { ...current, [channel]: { ...current[channel], ...update } } : null)
  }

  return <section className="chart" aria-labelledby="notification-title">
    <h2 id="notification-title">مرکز اعلان‌ها</h2>
    <p>ارسال عملیاتی غیرفعال است. مقصد هر پیام‌رسان در نشست خصوصی Core ثبت می‌شود.</p>
    <button type="button" disabled={busy} onClick={() => void exchange(false)}>بارگیری تنظیمات اعلان</button>
    {values && <form onSubmit={event => { event.preventDefault(); void exchange(true) }}>
      {(Object.keys(channels) as Channel[]).map(channel => <fieldset disabled={busy} key={channel}>
        <legend>{channels[channel]}</legend>
        {(Object.keys(kinds) as (keyof typeof kinds)[]).map(kind => <label key={kind}>
          <input type="checkbox" checked={values[channel]?.[kind] ?? false}
            onChange={event => change(channel, { [kind]: event.target.checked })} />
          {kinds[kind]}
        </label>)}
        <label>ساعت گزارش روزانه (تهران)
          <input type="time" value={values[channel]?.daily_health_tehran ?? ""}
            onChange={event => change(channel, { daily_health_tehran: event.target.value || null })} />
        </label>
      </fieldset>)}
      <button type="submit" disabled={busy}>ذخیرهٔ انتخاب‌های اعلان</button>
    </form>}
    {message && <p role="status">{message}</p>}
  </section>
}
