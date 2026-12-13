import { useState } from "react"
import {
  accessLabels, accountCall, formData, PasswordField, TOTPField, useAccountAction,
} from "./accountClient"
import type { components } from "./api-schema"

type Schema = components["schemas"]
type Account = Schema["Account"]
type Roles = Record<string, Schema["RoleAccess"]["permissions"]>
const label: Record<string, string> = { admin: "مدیر", analyst: "تحلیل‌گر", viewer: "بیننده" }
const events: Record<string, string> = {
  created: "ساخت حساب", updated: "به‌روزرسانی حساب", deleted: "حذف منطقی", enrolled: "ثبت TOTP",
  login: "ورود", login_failed: "ورود ناموفق", logout: "خروج", recovery_login: "ورود با کد بازیابی",
  credentials_reset: "بازنشانی دسترسی", session_revoked: "قطع نشست", password_changed: "تغییر رمز",
}
const date = new Intl.DateTimeFormat("fa-IR", { dateStyle: "short", timeStyle: "medium", timeZone: "Asia/Tehran" })

export function UserManagement({ token }: { token: string }) {
  const [accounts, setAccounts] = useState<Account[] | null>(null)
  const [roles, setRoles] = useState<Roles>({})
  const [recipients, setRecipients] = useState<Schema["RecipientOption"][]>([])
  const [target, setTarget] = useState("")
  const [sessions, setSessions] = useState<Schema["MemberSession"][]>([])
  const [activity, setActivity] = useState<Schema["SecurityEvent"][]>([])
  const [activation, setActivation] = useState("")
  const [roleDraft, setRoleDraft] = useState("")
  const { busy, error, perform } = useAccountAction()
  const selected = accounts?.find(account => account.login === target)
  const base = "/v1/auth/users"
  const path = base + "/" + encodeURIComponent(target)

  async function load() {
    const [people, access, contacts] = await Promise.all([
      accountCall<Account[]>(base, "GET", undefined, token),
      accountCall<Roles>("/v1/auth/roles", "GET", undefined, token),
      accountCall<Schema["RecipientOption"][]>("/v1/auth/recipient-options", "GET", undefined, token),
    ])
    setAccounts(people)
    setRoles(access)
    setRecipients(contacts)
  }

  async function inspect(login: string) {
    const url = base + "/" + encodeURIComponent(login)
    const [active, journal] = await Promise.all([
      accountCall<Schema["MemberSession"][]>(url + "/sessions", "GET", undefined, token),
      accountCall<Schema["SecurityEvent"][]>(url + "/events", "GET", undefined, token),
    ])
    setSessions(active)
    setActivity(journal)
  }

  const roleOptions = Object.keys(roles).map(role => <option key={role} value={role}>{label[role] ?? role}</option>)

  return <section className="chart" aria-labelledby="accounts-title">
    <h2 id="accounts-title">مدیریت کاربران و سطح دسترسی</h2>
    <details>
      <summary>راهنمای ساخت حساب و مجوز اجرا</summary>
      <ol>
        <li>برای کاربر رمز اولیهٔ قوی تعیین کنید و کد فعال‌سازی را خصوصی به خود او بدهید.</li>
        <li>کاربر در بخش فعال‌سازی رمز تازه تعیین می‌کند، QR را اسکن می‌کند و کد بازیابی دریافت می‌کند.</li>
        <li>برای اعطای اجرا، یک نقش سفارشی با مجوز ماژول انتخابی بسازید و به همان حساب اختصاص دهید.</li>
        <li>برای ساخت پیش‌نویس از داخل پنل، مجوز «ساخت و بازیابی نسخهٔ خصوصی» نیز لازم است.</li>
      </ol>
    </details>
    <button type="button" disabled={busy} onClick={() => void perform(load)}>
      {accounts ? "به‌روزرسانی فهرست" : "مشاهدهٔ کاربران"}
    </button>
    {error && <p role="alert">{error}</p>}
    {activation && <p role="status">کد فعال‌سازی را خصوصی در اختیار همان کاربر بگذارید.
      اعتبار ۲۴ ساعت است. <bdi>{activation}</bdi>
      <button type="button" onClick={() => setActivation("")}>بستن کد</button></p>}
    {accounts !== null && <>
      <details>
        <summary>ساخت حساب</summary>
        <form className="chart-fields" onSubmit={event => {
          const { data, form } = formData(event)
          void perform(async () => {
            form.reset()
            const updated = await accountCall<Schema["Activation"]>(base, "POST", data, token)
            setActivation(updated.code)
            await load()
          })
        }}>
          <label>نام نمایشی<input name="name" required maxLength={100} /></label>
          <label>نام کاربری تازه<input name="login" dir="ltr" required maxLength={48} pattern="[a-z0-9._\-]{1,48}" /></label>
          <label>توضیحات<input name="description" maxLength={500} /></label>
          <label>نقش<select name="role" defaultValue="viewer">{roleOptions}</select></label>
          <PasswordField label="رمز اولیهٔ خصوصی" initial />
          <button disabled={busy}>ساخت و دریافت کد فعال‌سازی</button>
        </form>
      </details>
      <details>
        <summary>ساخت یا ویرایش نقش سفارشی</summary>
        <label>بارگذاری نقش موجود<select value={roleDraft} onChange={event => setRoleDraft(event.target.value)}>
          <option value="">نقش جدید</option>
          {Object.keys(roles).filter(role => !(role in label)).map(role => <option key={role}>{role}</option>)}
        </select></label>
        <form key={roleDraft} className="chart-fields" onSubmit={event => {
          event.preventDefault()
          const fields = new FormData(event.currentTarget)
          const role = String(fields.get("role"))
          void perform(async () => {
            await accountCall("/v1/auth/roles/" + encodeURIComponent(role), "PUT",
              { permissions: fields.getAll("permissions") }, token)
            await load()
            setRoleDraft(role)
          })
        }}>
          <label>نام نقش<input name="role" dir="ltr" required maxLength={48}
            defaultValue={roleDraft} pattern="[a-z0-9._\-]{1,48}" /></label>
          {Object.entries(accessLabels).map(([key, text]) => <label key={key}>
            <input type="checkbox" name="permissions" value={key}
              defaultChecked={(roles[roleDraft] as string[] | undefined)?.includes(key) ?? key === "dashboard"} /> {text}
          </label>)}
          <button disabled={busy}>ذخیرهٔ نقش</button>
        </form>
      </details>
      <label>حساب مورد بررسی<select value={target} onChange={event => {
        setTarget(event.target.value)
        setSessions([])
        setActivity([])
        setActivation("")
      }}>
        <option value="">انتخاب کاربر</option>
        {accounts.map(account => <option value={account.login} key={account.login}>
          {account.name} ({account.login}) {account.deleted ? "، حذف‌شده" : ""}
        </option>)}
      </select></label>
    </>}
    {selected && <div key={selected.login}>
      <p>{selected.enrolled ? "TOTP ثبت شده است." : "در انتظار ثبت TOTP"}</p>
      {!selected.deleted && <>
        <form className="chart-fields" onSubmit={event => {
          const { data } = formData(event)
          void perform(async () => {
            await accountCall(path, "PUT", { ...data, enabled: data.enabled === "on",
              recipient_id: data.recipient_id || null }, token)
            await load()
          })
        }}>
          <label>نام نمایشی<input name="name" required maxLength={100} defaultValue={selected.name} /></label>
          <label>توضیحات<input name="description" maxLength={500} defaultValue={selected.description} /></label>
          <label>نقش<select name="role" defaultValue={selected.role}>{roleOptions}</select></label>
          <label>دریافت‌کنندهٔ اعلان<select name="recipient_id" defaultValue={selected.recipient_id ?? ""}>
            <option value="">بدون اتصال</option>
            {recipients.map(contact => <option key={contact.id} value={contact.id}>{contact.name}</option>)}
          </select></label>
          <label><input type="checkbox" name="enabled" defaultChecked={selected.enabled} /> فعال</label>
          <button disabled={busy}>ذخیرهٔ حساب</button>
          <button type="button" disabled={busy} onClick={() => {
            if (window.confirm("حساب غیرفعال و نشست‌های آن لغو شوند؟")) void perform(async () => {
              await accountCall(path, "DELETE", undefined, token)
              await load()
            })
          }}>حذف منطقی</button>
        </form>
        <details>
          <summary>بازنشانی رمز و TOTP کاربر</summary>
          <form className="chart-fields" onSubmit={event => {
            const { data, form } = formData(event)
            void perform(async () => {
              form.reset()
              const updated = await accountCall<Schema["Activation"]>(path + "/reset", "POST", data, token)
              setActivation(updated.code)
              await load()
              await inspect(target)
            })
          }}>
            <PasswordField label="رمز فعلی مالک" name="owner_password" />
            <TOTPField name="owner_code" />
            <PasswordField label="رمز اولیهٔ تازهٔ کاربر" initial />
            <button disabled={busy}>بازنشانی و لغو نشست‌های کاربر</button>
          </form>
        </details>
      </>}
      <button disabled={busy} type="button" onClick={() => void perform(() => inspect(target))}>نشست‌ها و تاریخچه</button>
      {sessions.length > 0 && <ul>{sessions.map(session => <li key={session.id}>
        {date.format(new Date(session.created_at))} تا {date.format(new Date(session.expires_at))}
        <button type="button" disabled={busy} onClick={() => void perform(async () => {
          await accountCall(path + "/sessions/" + session.id, "DELETE", undefined, token)
          await inspect(target)
        })}>قطع نشست</button>
      </li>)}</ul>}
      {activity.length > 0 && <ul>{activity.map((item, index) => <li key={index}>
        {date.format(new Date(item.at))}، {events[item.event] ?? item.event}، <bdi>{item.actor}</bdi>
      </li>)}</ul>}
    </div>}
  </section>
}
