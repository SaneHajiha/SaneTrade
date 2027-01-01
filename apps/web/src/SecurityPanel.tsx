import { useState } from "react"
import { codeDigits } from "./codeDigits"
import { Icon } from "./Visuals"
import type { FormEvent } from "react"
import { accountCall, type Session } from "./accountClient"
import { MemberPassword } from "./MemberEnrollment"
import { MemberMobile } from "./MemberMobile"
import { MemberSmsAccess } from "./MemberSmsAccess"
import type { components } from "./api-schema"

export function SecurityPanel({ session, setSession, managed }: {
  session: Session | null; setSession: (session: Session | null) => void; managed: boolean
}) {
  const [notice, setNotice] = useState("")
  const [working, setWorking] = useState(false)

  const [visible, reveal] = useState(false)
  const [recovery, setRecovery] = useState(false)

  async function signIn(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = event.currentTarget
    if (working) return
    const fields = new FormData(form)
    fields.set("login", String(fields.get("login")).trim())
    fields.set("code", codeDigits(String(fields.get("code"))))
    setWorking(true)
    setNotice("")
    try {
      const response = await fetch("/v1/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(Object.fromEntries(fields.entries())),
        signal: AbortSignal.timeout(10000),
      })
      if (!response.ok) {
        const code = form.elements.namedItem("code") as HTMLInputElement
        code.value = ""
        code.focus()
      }
      if (response.status === 503) setNotice("ورود دومرحله‌ای برای این محیط هنوز فعال نشده است.")
      else if (response.status === 429) setNotice("تعداد تلاش‌ها زیاد است. کمی صبر کنید و دوباره وارد شوید.")
      else if (!response.ok) setNotice("ورود تأیید نشد. نام کاربری و رمز را بررسی کنید و یک کد تازه وارد کنید.")
      else {
        const signed: Session = await response.json()
        // A fast login may finish before the anonymous session probe. Always read
        // permissions with the new cookie or bearer token before routing the user.
        const current = await accountCall<components["schemas"]["SessionStatus"]>(
          "/v1/auth/session", "GET", undefined, signed.access_token,
        )
        if (current.production && current.role !== signed.role) {
          setNotice("نشست جدید تأیید نشد. دوباره وارد شوید.")
          return
        }
        setSession({ ...signed, permissions: current.permissions })
        form.reset()
      }
    } catch {
      setNotice("ارتباط با سرویس ورود برقرار نشد.")
    } finally {
      reveal(false)
      setWorking(false)
    }
  }

  return (
    <section className="chart" aria-labelledby="security-title">
      <h2 id="security-title">امنیت و ورود دومرحله‌ای</h2>
      {session ? (
        <div className="chart-fields">
          <p>نقش نشست <bdi>{session.role}</bdi></p>
          <p>کدهای بازیابی را آفلاین نگه دارید. برای پایان نشست از دکمهٔ خروج بالای صفحه استفاده کنید.</p>
        </div>
      ) : (
        <form className="chart-fields login-fields" onSubmit={event => void signIn(event)}>
          <div className="login-row">
            <label htmlFor="login-id">نام کاربری</label>
            <div className="control"><Icon name="user"/>
              <input id="login-id" name="login" autoComplete="username" required maxLength={48}
                dir="ltr" autoCapitalize="none" spellCheck={false} />
            </div>
          </div>
          <div className="login-row">
            <label htmlFor="login-secret">رمز ورود</label>
            <div className="control"><Icon name="lock"/>
              <input id="login-secret" name="password" type={visible?"text":"password"}
                autoComplete="current-password" autoCapitalize="none" required maxLength={128} dir="ltr" spellCheck={false} />
            </div>
          </div>
          <div className="login-row">
            <label htmlFor="login-code">{recovery?"کد بازیابی":"کد یک‌بارمصرف"}</label>
            <div className="control"><Icon name="shield"/>
              <input id="login-code" name="code" key={String(recovery)} autoComplete="one-time-code" spellCheck={false}
                inputMode={recovery?"text":"numeric"} aria-describedby="otp-guide"
                pattern={recovery?"[a-f0-9]{32}":"[0-9]{6}|[a-f0-9]{32}"} maxLength={64}
                onInput={e=>{e.currentTarget.value=codeDigits(e.currentTarget.value)}}
                required dir="ltr" placeholder={recovery?"":"• • • • • •"} />
            </div>
            <div className="login-hints"><small id="otp-guide">{recovery?"کد ۳۲ کاراکتری ذخیره‌شده":"۶ رقم از برنامهٔ Authenticator"}</small>
              <button type="button" disabled={working} onClick={()=>{setRecovery(!recovery);setNotice("")}}>
                {recovery?"استفاده از کد یک‌بارمصرف":"استفاده از کد بازیابی"}
              </button>
            </div>
          </div>
          <button type="button" className="peek" aria-label={visible?"پنهان کردن رمز":"نمایش رمز"}
            aria-pressed={visible} onClick={()=>reveal(!visible)}><Icon name={visible?"hide":"eye"}/></button>
          {notice && <p role="alert">{notice}</p>}
          <button type="submit" className="signin" disabled={working}>{working?"در حال ورود…":"ورود"}<Icon name="left"/></button>
        </form>
      )}
      {managed && !session && <MemberSmsAccess setSession={setSession} />}
      {session && (session.permissions || (managed && session.role==="owner")) && <MemberMobile session={session} />}
      {session?.permissions && <MemberPassword session={session} signedOut={() => {
        setSession(null)
        setNotice("رمز تغییر کرد. با رمز تازه وارد شوید.")
      }} />}
    </section>
  )
}


export function Logout({session,setSession}:{session:Session;setSession:(v:null)=>void}){
  const [notice,setNotice]=useState("")
  const [busy,setBusy]=useState(false)
  async function signOut() {
    if (busy) return
    setBusy(true)
    try {
      const reply = await fetch("/v1/auth/logout", {
        method: "POST", headers: { "Authorization": "Bearer " + session.access_token },
        signal: AbortSignal.timeout(6000),
      })
      if (!reply.ok) throw new Error("logout")
      setSession(null)
      setNotice("")
    } catch {
      setNotice("خروج در سرور تأیید نشد. دوباره تلاش کنید.")
    } finally {setBusy(false)}
  }


  return <><button disabled={busy} className="exit" aria-label="خروج" onClick={()=>void signOut()}><Icon name="logout"/><span>خروج</span></button>{notice && <p role="alert">{notice}</p>}</>
}
