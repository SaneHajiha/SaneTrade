import { useEffect, useState, type FormEvent } from "react"
import { accountCall, useAccountAction, type Session } from "./accountClient"

export function MemberMobile({ session }: { session: Session }) {
  const [verified, setVerified] = useState<boolean>()
  const [pending, setPending] = useState<{ challenge: string; mobile: string }>()
  const { busy, error, perform } = useAccountAction()
  const token = session.access_token
  useEffect(() => {
    let active = true
    void accountCall<{ verified: boolean }>("/v1/auth/mobile", "GET", undefined, token)
      .then(result => { if (active) setVerified(result.verified) })
      .catch(() => { if (active) setVerified(undefined) })
    return () => { active = false }
  }, [token])
  if (verified === undefined) return null

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = event.currentTarget
    const input = new FormData(form)
    if (pending) {
      void perform(async () => {
        await accountCall("/v1/auth/mobile/confirm", "POST", {
          ...pending, code: String(input.get("code")),
        }, token)
        setPending(undefined)
        setVerified(true)
      })
    } else {
      const mobile = String(input.get("mobile"))
      const body = {
        mobile, password: String(input.get("password")), authenticator: String(input.get("authenticator")),
      }
      form.reset()
      void perform(async () => {
        const result = await accountCall<{ challenge: string }>("/v1/auth/mobile/start", "POST", body, token)
        setPending({ challenge: result.challenge, mobile })
      })
    }
  }

  return <section aria-label="تأیید تلفن همراه">
    <h3>تأیید تلفن همراه</h3>
    <p role="status">{verified ? "شمارهٔ همراه تأیید شده است." : "شمارهٔ همراه هنوز تأیید نشده است."}</p>
    {error && <p role="alert">{error}</p>}
    <form className="chart-fields" onSubmit={submit} key={pending ? "confirm" : "start"}>
      {pending
        ? <label>کد پیامکی<input name="code" dir="ltr" inputMode="numeric" autoComplete="one-time-code" pattern="[0-9]{6}" required /></label>
        : <>
          <label>شمارهٔ همراه<input name="mobile" dir="ltr" type="tel" autoComplete="tel" required /></label>
          <label>رمز فعلی<input name="password" type="password" autoComplete="current-password" required /></label>
          <label>کد Authenticator<input name="authenticator" dir="ltr" inputMode="numeric" pattern="[0-9]{6}" required /></label>
        </>}
      <button disabled={busy}>{pending ? "تأیید کد" : "درخواست کد تأیید"}</button>
      {pending && <button type="button" className="theme" disabled={busy} onClick={() => setPending(undefined)}>درخواست تازه</button>}
    </form>
  </section>
}
