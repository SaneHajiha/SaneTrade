import { useEffect, useRef, useState, type FormEvent } from "react"
import { accountCall, useAccountAction, type Session } from "./accountClient"
import { codeDigits } from "./codeDigits"
import type { components } from "./api-schema"

type Flow = "sign_in" | "recover_password"
type Options = Record<Flow, boolean>
type Pending = { byMobile: boolean; login: string; challenge: string; expiresAt: number }
type SmsCredential = Credential & { code?: string }

export function MemberSmsAccess({ setSession }: { setSession: (session: Session) => void }) {
  const [options, setOptions] = useState<Options>()
  const [flow, setFlow] = useState<Flow>()
  const [pending, setPending] = useState<Pending>()
  const [byMobile, setByMobile] = useState(false)
  const [seconds, setSeconds] = useState(0)
  const codeInput = useRef<HTMLInputElement>(null)
  const inFlight = useRef(false)
  const [notice, setNotice] = useState("")
  const { busy, error, perform } = useAccountAction()

  useEffect(() => {
    let active = true
    void accountCall<Options>("/v1/auth/sms/options").then(result => {
      if (active) setOptions(result)
    }).catch(() => undefined)
    return () => { active = false }
  }, [])
  useEffect(() => {
    if (!pending) return
    const renderClock = () => setSeconds(Math.max(0, Math.ceil((pending.expiresAt - Date.now()) / 1000)))
    renderClock()
    const timer = window.setInterval(renderClock, 1000)
    codeInput.current?.focus()
    const controller = new AbortController()
    const expiry = window.setTimeout(() => controller.abort(), Math.max(0, pending.expiresAt - Date.now()))
    if ("OTPCredential" in window && window.isSecureContext && navigator.credentials) {
      const request: CredentialRequestOptions & { otp: { transport: ["sms"] } } = {
        otp: { transport: ["sms"] }, signal: controller.signal,
      }
      void navigator.credentials.get(request).then(result => {
        const input = codeInput.current
        const code = codeDigits((result as SmsCredential | null)?.code ?? "")
        if (!controller.signal.aborted && input && /^[0-9]{6}$/.test(code)) {
          input.value = code
          if (input.form?.checkValidity()) input.form.requestSubmit()
        }
      }).catch(() => undefined)
    }
    return () => {
      controller.abort()
      window.clearTimeout(expiry)
      window.clearInterval(timer)
    }
  }, [pending])
  if (!options?.sign_in && !options?.recover_password) return null

  function choose(mode?: Flow) {
    setPending(undefined)
    setNotice("")
    setFlow(mode)
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!flow || busy || inFlight.current) return
    const resend = (event.nativeEvent as SubmitEvent).submitter?.getAttribute("value") === "resend"
    if (pending && (resend ? seconds > 0 : seconds <= 0)) return
    const form = event.currentTarget
    const data = new FormData(form)
    const input = String(data.get("login")).trim()
    const useMobile = pending?.byMobile ?? byMobile
    const login = pending?.login ?? (useMobile ? codeDigits(input).replace(/^(?:\+98|0098)/, "0") : input)
    const identity = useMobile ? { login, by_mobile: true } : { login }
    const value = String(data.get("proof"))
    const proof = flow === "recover_password" ? codeDigits(value) : value
    const url = "/v1/auth/sms/" + flow
    setNotice("")
    inFlight.current = true
    void perform(async () => {
      if (!pending || resend) {
        const result = await accountCall<{ challenge: string; expires_in: number }>(url + "/start", "POST", { ...identity, proof })
        setSeconds(result.expires_in)
        setPending({ login, byMobile: useMobile, challenge: result.challenge, expiresAt: Date.now() + result.expires_in * 1000 })
        form.reset()
        setNotice("کد پیامکی را وارد کنید.")
        return
      }
      const code = codeDigits(String(data.get("code")))
      if (flow === "sign_in") {
        const signed = await accountCall<Session>(url + "/finish", "POST", {
          ...identity, challenge: pending.challenge, proof, code,
        })
        const current = await accountCall<components["schemas"]["SessionStatus"]>(
          "/v1/auth/session", "GET", undefined, signed.access_token,
        )
        setSession({ ...signed, permissions: current.permissions })
      } else {
        await accountCall(url + "/finish", "POST", {
          ...identity, challenge: pending.challenge, proof, code, new_password: String(data.get("new_password")),
        })
        choose()
        setNotice("رمز عبور تغییر کرد. با رمز تازه وارد شوید.")
      }
    }).finally(() => { inFlight.current = false })
  }

  return <section aria-label="دسترسی حساب با پیامک">
    {notice && <p role="status">{notice}</p>}
    {options.sign_in && <button type="button" className="theme" disabled={busy} onClick={() => choose("sign_in")}>ورود با کد پیامکی</button>}
    {options.recover_password && <button type="button" className="theme" disabled={busy} onClick={() => choose("recover_password")}>بازیابی رمز با پیامک</button>}
    {flow && <form className="chart-fields" key={flow + String(Boolean(pending))} onSubmit={submit}>
      {pending ? <p>حساب <bdi>{pending.byMobile ? "•••• " + pending.login.slice(-4) : pending.login}</bdi></p> : <>
        <label>شناسهٔ حساب
          <select value={byMobile ? "mobile" : "login"} disabled={busy}
            onChange={event => setByMobile(event.target.value === "mobile")}>
            <option value="login">نام کاربری</option>
            <option value="mobile">شمارهٔ موبایل تأییدشده</option>
          </select>
        </label>
        {byMobile ? <label>موبایل تأییدشده
          <input key="mobile" name="login" type="tel" dir="ltr" autoComplete="tel" required maxLength={24} />
        </label> : <label>نام کاربری حساب
          <input key="login" name="login" dir="ltr" autoComplete="username" required maxLength={48} />
        </label>}
      </>}
      {flow === "sign_in" ? <label>رمز حساب
        <input type="password" dir="ltr" name="proof" autoComplete="current-password" required />
      </label> : <label>کد Authenticator
        <input name="proof" dir="ltr" inputMode="numeric" autoComplete="one-time-code" minLength={6} maxLength={6} required />
      </label>}
      {pending && <>
        <label>کد پیامکی
          <input ref={codeInput} name="code" dir="ltr" inputMode="numeric" autoComplete="one-time-code"
            pattern="[0-9]{6}" maxLength={16} required disabled={seconds <= 0}
            onInput={event => {
              const input = event.currentTarget
              input.value = codeDigits(input.value)
              if (/^[0-9]{6}$/.test(input.value) && input.form?.checkValidity()) input.form.requestSubmit()
            }} />
        </label>
        <p>{seconds > 0 ? new Intl.NumberFormat("fa-IR").format(seconds) + " ثانیه تا انقضا"
          : "مهلت این کد تمام شد. برای دریافت کد تازه، دوباره درخواست کنید."}</p>
      </>}
      {pending && flow === "recover_password" && <label>رمز تازه
        <input type="password" dir="ltr" name="new_password" autoComplete="new-password" minLength={15} maxLength={128}
          required disabled={seconds <= 0} />
      </label>}
      {error && <p role="alert">{error}</p>}
      <button disabled={busy || (pending !== undefined && seconds <= 0)}>{pending ? "تأیید کد" : "درخواست کد"}</button>
      {pending && <button type="submit" className="theme" value="resend" disabled={busy || seconds > 0}>درخواست دوباره</button>}
      <button type="button" className="theme" disabled={busy} onClick={() => choose()}>بستن</button>
    </form>}
  </section>
}
