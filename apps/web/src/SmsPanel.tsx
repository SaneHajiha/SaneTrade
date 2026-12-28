import { useEffect, useState } from "react"
import type { components } from "./api-schema"

type Settings = components["schemas"]["SmsStatus"]
type Probe = components["schemas"]["SmsAccountProbe"]

export function SmsPanel({ token }: { token: string }) {
  const [settings, setSettings] = useState<Settings>()
  const [probe, setProbe] = useState<Probe>()
  const [busy, setBusy] = useState(false)
  const [statusError, setStatusError] = useState(false)
  const [checkError, setCheckError] = useState("")

  useEffect(() => {
    const request = new AbortController()
    setSettings(undefined)
    setStatusError(false)
    fetch("/v1/sms/status", {
      headers: token ? { Authorization: "Bearer " + token } : {},
      cache: "no-store",
      signal: AbortSignal.any([request.signal, AbortSignal.timeout(6000)]),
    }).then(async reply => {
      if (!reply.ok) throw new Error("sms status")
      const state: Settings = await reply.json()
      if (!request.signal.aborted) setSettings(state)
    }).catch(() => {
      if (!request.signal.aborted) setStatusError(true)
    })
    return () => request.abort()
  }, [token])

  async function checkConnection() {
    setBusy(true)
    setCheckError("")
    setProbe(undefined)
    try {
      const reply = await fetch("/v1/sms/probe", {
        method: "POST",
        headers: token ? { Authorization: "Bearer " + token } : {},
        cache: "no-store",
        signal: AbortSignal.timeout(12000),
      })
      if (!reply.ok) {
        setCheckError(reply.status === 409
          ? "بررسی اتصال در تنظیمات خصوصی سرور فعال نیست."
          : "ملی پیامک به بررسی اتصال پاسخ معتبر نداد.")
        return
      }
      setProbe(await reply.json() as Probe)
    } catch (error) {
      const timedOut = error instanceof DOMException && error.name === "TimeoutError"
      setCheckError(timedOut ? "مهلت بررسی اتصال تمام شد." : "بررسی اتصال انجام نشد.")
    } finally {
      setBusy(false)
    }
  }

  if (statusError) return <p role="alert">خواندن وضعیت پیامک ناموفق بود. صفحه را دوباره بارگیری کنید.</p>
  if (!settings) return <p role="status">در حال خواندن وضعیت پیامک…</p>

  return <section className="chart" aria-labelledby="sms-provider">
    <h2 id="sms-provider">ملی پیامک</h2>
    <dl className="reading-list">
      <div><dt>اعتبارنامهٔ سرور</dt><dd>{settings.configured ? "ثبت شده" : "ثبت نشده"}</dd></div>
      <div><dt>خط تنظیم‌شده</dt><dd><bdi>{settings.sender ?? "—"}</bdi></dd></div>
      <div><dt>شناسهٔ الگوی ورود</dt><dd><bdi>{settings.otp_body_id ?? "—"}</bdi></dd></div>
      <div><dt>ارسال پیامک</dt><dd>{settings.sending_enabled ? "فعال" : "غیرفعال"}</dd></div>
      <div><dt>ورود دومرحله‌ای پیامکی</dt><dd>{settings.sms_mfa_enabled ? "فعال" : "غیرفعال"}</dd></div>
    </dl>
    {!settings.configured && <p>اعتبارنامه در محیط خصوصی سرور ثبت می‌شود.</p>}
    <button className="theme" type="button" disabled={busy || !settings.diagnostics_enabled || !settings.configured}
      onClick={() => void checkConnection()}>{busy ? "در حال بررسی…" : "بررسی اتصال و اعتبار"}</button>
    {checkError && <p role="alert">{checkError}</p>}
    {probe && <div role="status">
      <p>اعتبار گزارش‌شده <bdi>{probe.credits}</bdi></p>
      {probe.sender_lines_status !== "available"
        ? <p>فهرست خطوط از سرویس دریافت نشد.</p>
        : <p>خطوط اختصاصی <bdi>{probe.sender_lines?.join("، ") || "—"}</bdi></p>}
    </div>}
  </section>
}
