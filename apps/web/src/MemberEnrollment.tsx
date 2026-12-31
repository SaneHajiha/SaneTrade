import { useState } from "react"
import {
  accountCall, formData, PasswordField, TOTPField, useAccountAction, type Session,
} from "./accountClient"
import type { components } from "./api-schema"

type Enrollment = components["schemas"]["Enrollment"]
type Recovery = components["schemas"]["Recovery"]

export function MemberEnrollment({ invitation }: {
  invitation?: { login: string, code: string }
}) {
  const [pending, setPending] = useState<(Enrollment & { login: string }) | null>(null)
  const [codes, setCodes] = useState<string[] | null>(null)
  const { busy, error, perform } = useAccountAction()

  if (codes) return <section className="chart" aria-label="کدهای بازیابی حساب">
    <h3>کدهای بازیابی یک‌بارمصرف</h3>
    <p>کدها را خصوصی ذخیره کنید و سپس با رمز تازه و یک کد جدید Authenticator وارد شوید.</p>
    <ul>{codes.map(code => <li key={code}><bdi>{code}</bdi></li>)}</ul>
    <button type="button" onClick={() => setCodes(null)}>کدها را ذخیره کردم</button>
  </section>

  return <details open>
    <summary>فعال‌سازی حساب تازه یا بازنشانی‌شده</summary>
    {pending ? <>
      <p>QR را با Authenticator ثبت کنید.</p>
      <img width="220" height="220" alt="QR اتصال Authenticator" src={"data:image/png;base64," + pending.qr_png} />
      <details><summary>تنظیم دستی Authenticator</summary><p dir="ltr" style={{ overflowWrap: "anywhere" }}>{pending.manual_setup}</p></details>
      <form className="chart-fields" onSubmit={event => {
        const { data, form } = formData(event)
        void perform(async () => {
          form.reset()
          const result = await accountCall<Recovery>("/v1/auth/enrollment/confirm", "POST", {
            login: pending.login, challenge: pending.challenge, code: data.code,
          })
          setPending(null)
          setCodes(result.codes)
        })
      }}>
        <TOTPField />
        <button disabled={busy}>تأیید و دریافت کد بازیابی</button>
        <button type="button" disabled={busy} onClick={() => setPending(null)}>بازگشت</button>
      </form>
    </> : <form className="chart-fields" onSubmit={event => {
      const { data, form } = formData(event)
      void perform(async () => {
        form.reset()
        const result = await accountCall<Enrollment>("/v1/auth/enrollment/start", "POST", data)
        setPending({ ...result, login: String(data.login) })
      })
    }}>
      <label>نام کاربری حساب تازه<input name="login" defaultValue={invitation?.login} autoComplete="username" required maxLength={48} dir="ltr" /></label>
      <PasswordField label="رمز اولیه" />
      <PasswordField label="رمز تازهٔ شخصی" name="new_password" initial />
      <label>کد فعال‌سازی خصوصی<input name="activation" defaultValue={invitation?.code} required minLength={32} maxLength={32}
        type="password" autoComplete="off" dir="ltr" /></label>
      <button disabled={busy}>دریافت QR</button>
    </form>}
    {error && <p role="alert">{error}</p>}
  </details>
}

export function MemberPassword({ session, signedOut }: { session: Session; signedOut: () => void }) {
  const { busy, error, perform } = useAccountAction()
  return <details>
    <summary>تغییر رمز شخصی</summary>
    <form className="chart-fields" onSubmit={event => {
      const { form, data } = formData(event)
      void perform(async () => {
        form.reset()
        await accountCall("/v1/auth/change-password", "POST", data, session.access_token)
        signedOut()
      })
    }}>
      <PasswordField label="رمز فعلی" />
      <PasswordField label="رمز تازه" name="new_password" initial />
      <TOTPField />
      <button disabled={busy}>تغییر رمز و خروج از نشست‌ها</button>
    </form>
    {error && <p role="alert">{error}</p>}
  </details>
}
