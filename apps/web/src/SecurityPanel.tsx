import { useState } from "react"
import type { FormEvent } from "react"
import { accountCall, type Session } from "./accountClient"
import { MemberEnrollment, MemberPassword } from "./MemberEnrollment"
import type { components } from "./api-schema"

export function SecurityPanel({ session, setSession, managed }: {
  session: Session | null; setSession: (session: Session | null) => void; managed: boolean
}) {
  const [notice, setNotice] = useState("")
  const [working, setWorking] = useState(false)

  async function signIn(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = event.currentTarget
    const fields = new FormData(form)
    setWorking(true)
    setNotice("")
    try {
      const response = await fetch("/v1/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(Object.fromEntries(fields.entries())),
        signal: AbortSignal.timeout(10000),
      })
      if (response.status === 503) setNotice("ورود دومرحله‌ای برای این محیط هنوز فعال نشده است.")
      else if (!response.ok) setNotice("ورود تأیید نشد.")
      else {
        const signed: Session = await response.json()
        if (managed) {
          const current = await accountCall<components["schemas"]["SessionStatus"]>(
            "/v1/auth/session", "GET", undefined, signed.access_token,
          )
          setSession({ ...signed, permissions: current.permissions })
        } else setSession(signed)
        form.reset()
      }
    } catch {
      setNotice("ارتباط با سرویس ورود برقرار نشد.")
    } finally {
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
        <form className="chart-fields" onSubmit={event => void signIn(event)}>
          <label>نام کاربری<input name="login" autoComplete="username" required maxLength={48} dir="ltr" /></label>
          <label>رمز ورود<input name="password" type="password" autoComplete="current-password" required maxLength={128} dir="ltr" /></label>
          <label>کد یک‌بارمصرف<input name="code" autoComplete="one-time-code" pattern="[0-9]{6}|[a-f0-9]{32}" maxLength={32} required dir="ltr" /></label>
          <button type="submit" disabled={working}>ورود</button>
        </form>
      )}
      {managed && !session && <MemberEnrollment />}
      {session?.permissions && <MemberPassword session={session} signedOut={() => {
        setSession(null)
        setNotice("رمز تغییر کرد. با رمز تازه وارد شوید.")
      }} />}
      {notice && <p role="alert">{notice}</p>}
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


  return <><button disabled={busy} onClick={()=>void signOut()}>خروج</button>{notice && <p role="alert">{notice}</p>}</>
}
