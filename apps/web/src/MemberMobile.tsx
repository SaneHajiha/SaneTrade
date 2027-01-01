import { codeDigits } from "./codeDigits"
import { useEffect, useRef, useState, type FormEvent } from "react"
import { accountCall, useAccountAction, type Session } from "./accountClient"

export function MemberMobile({ session }: { session: Session }) {
  const [verified, setVerified] = useState<boolean>()
  const [pending, setPending] = useState<{ challenge: string; mobile: string; expiresAt: number }>()
  const { busy, error, perform } = useAccountAction()
  const token = session.access_token
  const [seconds, setSeconds] = useState(0)
  const codeInput = useRef<HTMLInputElement>(null)
  const activeSend = useRef(false)
  useEffect(() => {
    if (!pending) return
    const clock = () => setSeconds(Math.max(0, Math.ceil((pending.expiresAt-Date.now())/1000)))
    const timer = setInterval(clock,1000)
    const controller = new AbortController()
    const expiry = setTimeout(()=>controller.abort(),Math.max(0,pending.expiresAt-Date.now()))
    codeInput.current?.focus()
    if (window.isSecureContext && "OTPCredential" in window && navigator.credentials) {
      const options: CredentialRequestOptions & {otp: {transport:["sms"]}} = {
        otp:{transport:["sms"]},signal:controller.signal,
      }
      void navigator.credentials.get(options).then(received=>{
        const code = codeDigits((received as (Credential & {code?:string})|null)?.code ?? "")
        const field=codeInput.current
        if (!controller.signal.aborted && field && !field.value && /^[0-9]{6}$/.test(code)){
          field.value=code
          field.form?.requestSubmit()
        }
      }).catch(()=>undefined)
    }
    return ()=>{clearInterval(timer);clearTimeout(expiry);controller.abort()}
  },[pending])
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
    if (busy || activeSend.current || (pending && Date.now() >= pending.expiresAt)) return
    activeSend.current=true
    const form = event.currentTarget
    const input = new FormData(form)
    if (pending) {
      void perform(async () => {
        await accountCall("/v1/auth/mobile/confirm", "POST", {
          mobile:pending.mobile, challenge:pending.challenge, code:codeDigits(String(input.get("code"))),
        }, token)
        setPending(undefined)
        setVerified(true)
      }).finally(()=>{activeSend.current=false})
    } else {
      const mobile = String(input.get("mobile"))
      const body = {
        mobile, password: String(input.get("password")), authenticator: codeDigits(String(input.get("authenticator"))),
      }
      form.reset()
      void perform(async () => {
        const result = await accountCall<{ challenge: string; expires_in:number }>("/v1/auth/mobile/start", "POST", body, token)
        setSeconds(result.expires_in)
        setPending({ challenge: result.challenge, mobile, expiresAt:Date.now()+result.expires_in*1000 })
      }).finally(()=>{activeSend.current=false})
    }
  }

  return <section aria-label="تأیید تلفن همراه">
    <h3>تأیید تلفن همراه</h3>
    <p role="status">{verified ? "شمارهٔ همراه تأیید شده است." : "شمارهٔ همراه هنوز تأیید نشده است."}</p>
    {error && <p role="alert">{error}</p>}
    <form className="chart-fields" onSubmit={submit} key={pending ? "confirm" : "start"}>
      {pending
        ? <><label>کد پیامکی<input ref={codeInput} name="code" dir="ltr" inputMode="numeric" autoComplete="one-time-code"
          pattern="[0-9]{6}" disabled={seconds<=0} maxLength={16} required onInput={event=>{
            const field=event.currentTarget
            field.value=codeDigits(field.value)
            if (/^[0-9]{6}$/.test(field.value)) field.form?.requestSubmit()
          }}/></label>
          <p>{seconds>0 ? "اعتبار کد برای شمارهٔ منتهی به "+pending.mobile.slice(-4)+" · "+seconds.toLocaleString("fa-IR")+" ثانیه" : "اعتبار کد به پایان رسیده است. درخواست تازه را انتخاب کنید."}</p></>
        : <>
          <label>شمارهٔ همراه<input name="mobile" dir="ltr" type="tel" autoComplete="tel" required /></label>
          <label>رمز فعلی<input name="password" type="password" autoComplete="current-password" required /></label>
          <label>کد Authenticator<input name="authenticator" dir="ltr" inputMode="numeric" pattern="[0-9]{6}" onInput={e=>{e.currentTarget.value=codeDigits(e.currentTarget.value)}} required /></label>
        </>}
      <button disabled={busy || (!!pending && seconds<=0)}>{pending ? "تأیید کد" : "درخواست کد تأیید"}</button>
      {pending && <button type="button" className="theme" disabled={busy || seconds>0} onClick={() => setPending(undefined)}>درخواست تازه</button>}
    </form>
  </section>
}
