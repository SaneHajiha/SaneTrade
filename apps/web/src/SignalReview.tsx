import { useState } from "react"
import type { FormEvent } from "react"
import { accountCall } from "./accountClient"
import type { components } from "./api-schema"

type Signal = components["schemas"]["SignalRecord"]
type Proof = components["schemas"]["IssuedResearchProof"]
const date = new Intl.DateTimeFormat("fa-IR", { dateStyle: "short", timeStyle: "short", timeZone: "Asia/Tehran" })
const decimal = new Intl.NumberFormat("fa-IR", { maximumFractionDigits: 2 })

export function SignalReview({ signal, owner, token }: { signal: Signal; owner: boolean; token: string }) {
  const [proof, setProof] = useState<Proof | null>(null)
  const [working, setWorking] = useState(false)
  const [message, setMessage] = useState("")
  const [error, setError] = useState(false)
  const active = signal.status === "ACTIVE" && Date.parse(signal.expires_at) > Date.now()
  const state = active ? "فعال" : signal.status === "SUPERSEDED" ? "جایگزین‌شده" : "منقضی"
  const reward = Math.abs(signal.target_ticks - signal.entry_ticks)
  const risk = Math.abs(signal.entry_ticks - signal.stop_ticks)
  const ratio = risk ? decimal.format(reward / risk) : "—"

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = event.currentTarget
    const data = Object.fromEntries(new FormData(form))
    form.reset()
    setWorking(true)
    setError(false)
    setMessage("")
    const base = "/v1/auth/research-proofs/"
    try {
      if (proof) {
        await accountCall(base + "consume", "POST", {
          token: proof.token, signal_id: signal.id, observed_ticks: Number(data.observed),
        }, token)
        setProof(null)
        setMessage("تأیید پژوهشی در تاریخچه ثبت شد.")
      } else {
        const result = await accountCall<Proof>(base + "issue", "POST", {
          signal_id: signal.id, owner_password: data.password, owner_code: data.code,
          ttl_seconds: Number(data.ttl), max_deviation_ticks: Number(data.deviation),
        }, token)
        setProof(result)
        setMessage("مجوز یک‌بارمصرف آماده است.")
      }
    } catch (reason) {
      setError(true)
      setMessage(reason instanceof Error ? reason.message : "تأیید پژوهشی انجام نشد.")
    } finally { setWorking(false) }
  }

  return <details>
    <summary>{signal.side === "LONG" ? "خرید پژوهشی" : "فروش پژوهشی"} · {state} · {date.format(new Date(signal.expires_at))}</summary>
    <dl className="facts">
      <div><dt>ورود / حد ضرر / حد سود، Tick</dt><dd><bdi>{signal.entry_ticks} / {signal.stop_ticks} / {signal.target_ticks}</bdi></dd></div>
      <div><dt>نسبت پاداش به ریسک پیش از هزینه</dt><dd>{ratio}</dd></div>
      <div><dt>زمان مشاهده</dt><dd>{date.format(new Date(signal.available_at))}</dd></div>
      <div><dt>شناسهٔ شاهد</dt><dd><bdi>{signal.id}</bdi> · <bdi>{signal.provenance}</bdi></dd></div>
    </dl>
    <p>{active ? "ورود در قیمت مرجع برای این سناریو ثبت شده است. امکان انتظار برای قیمت تازه یا صرف‌نظر از ورود هم وجود دارد."
      : "برای بررسی دوباره، مشاهدهٔ تازه ثبت کنید."}</p>
    {owner && active && <form className="chart-fields" onSubmit={event => void submit(event)}>
      {proof ? <>
        <p>مهلت مجوز {date.format(new Date(proof.expires_at))}</p>
        <label>قیمت مشاهده‌شدهٔ مصنوعی، Tick<input name="observed" type="number" min={1} max={1000000000} required /></label>
        <button disabled={working}>ثبت تأیید پژوهشی</button>
        <button type="button" disabled={working} onClick={() => { setProof(null); setMessage("") }}>لغو این فرم</button>
      </> : <>
        <label>انحراف مجاز، Tick<input name="deviation" type="number" min={0} max={1000000} required /></label>
        <label>مهلت مجوز، ثانیه<input name="ttl" type="number" min={1} max={300} required /></label>
        <label>رمز مالک<input name="password" type="password" autoComplete="current-password" required /></label>
        <label>کد تازه Authenticator<input name="code" inputMode="numeric" pattern="[0-9]{6}" maxLength={6} required /></label>
        <button disabled={working}>درخواست تأیید پژوهشی</button>
      </>}
    </form>}
    {message && <p role={error ? "alert" : "status"}>{message}</p>}
  </details>
}
