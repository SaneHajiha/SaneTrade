import { useEffect, useState, type FormEvent } from "react"
import { accountCall, useAccountAction, type Session } from "./accountClient"
import { codeDigits } from "./codeDigits"
import type { components } from "./api-schema"

type Flow = "sign_in" | "recover_password"
type Options = Record<Flow, boolean>

export function MemberSmsAccess({ setSession }: { setSession: (session: Session) => void }) {
  const [options, setOptions] = useState<Options>()
  const [flow, setFlow] = useState<Flow>()
  const [pending, setPending] = useState<{ login: string; challenge: string }>()
  const [notice, setNotice] = useState("")
  const { busy, error, perform } = useAccountAction()

  useEffect(() => {
    let active = true
    void accountCall<Options>("/v1/auth/sms/options").then(result => {
      if (active) setOptions(result)
    }).catch(() => undefined)
    return () => { active = false }
  }, [])
  if (!options?.sign_in && !options?.recover_password) return null

  function choose(mode?: Flow) {
    setPending(undefined)
    setNotice("")
    setFlow(mode)
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!flow || busy) return
    const form = event.currentTarget
    const data = new FormData(form)
    const login = pending?.login ?? String(data.get("login")).trim()
    const value = String(data.get("proof"))
    const proof = flow === "recover_password" ? codeDigits(value) : value
    const url = "/v1/auth/sms/" + flow
    setNotice("")
    void perform(async () => {
      if (!pending) {
        const result = await accountCall<{ challenge: string; expires_in: number }>(url + "/start", "POST", { login, proof })
        setPending({ login, challenge: result.challenge })
        setNotice("کد پیامکی را وارد کنید. اعتبار کد دو دقیقه است.")
        return
      }
      const code = codeDigits(String(data.get("code")))
      if (flow === "sign_in") {
        const signed = await accountCall<Session>(url + "/finish", "POST", { ...pending, proof, code })
        const current = await accountCall<components["schemas"]["SessionStatus"]>(
          "/v1/auth/session", "GET", undefined, signed.access_token,
        )
        setSession({ ...signed, permissions: current.permissions })
      } else {
        await accountCall(url + "/finish", "POST", { ...pending, proof, code, new_password: String(data.get("new_password")) })
        choose()
        setNotice("رمز عبور تغییر کرد. با رمز تازه وارد شوید.")
      }
    })
  }

  return <section aria-label="دسترسی حساب با پیامک">
    {notice && <p role="status">{notice}</p>}
    {options.sign_in && <button type="button" className="theme" disabled={busy} onClick={() => choose("sign_in")}>ورود با کد پیامکی</button>}
    {options.recover_password && <button type="button" className="theme" disabled={busy} onClick={() => choose("recover_password")}>بازیابی رمز با پیامک</button>}
    {flow && <form className="chart-fields" key={flow + String(Boolean(pending))} onSubmit={submit}>
      {pending ? <p>حساب <bdi>{pending.login}</bdi></p> : <label>نام کاربری حساب
        <input name="login" dir="ltr" autoComplete="username" required maxLength={48} />
      </label>}
      {flow === "sign_in" ? <label>رمز حساب
        <input type="password" dir="ltr" name="proof" autoComplete="current-password" required />
      </label> : <label>کد Authenticator
        <input name="proof" dir="ltr" inputMode="numeric" autoComplete="one-time-code" minLength={6} maxLength={6} required />
      </label>}
      {pending && <label>کد پیامکی
        <input name="code" dir="ltr" inputMode="numeric" autoComplete="one-time-code" minLength={6} maxLength={6} required />
      </label>}
      {pending && flow === "recover_password" && <label>رمز تازه
        <input type="password" dir="ltr" name="new_password" autoComplete="new-password" minLength={15} maxLength={128} required />
      </label>}
      {error && <p role="alert">{error}</p>}
      <button disabled={busy}>{pending ? "تأیید کد" : "درخواست کد"}</button>
      <button type="button" className="theme" disabled={busy} onClick={() => choose()}>بستن</button>
    </form>}
  </section>
}
