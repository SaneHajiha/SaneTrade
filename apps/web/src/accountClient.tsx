import { codeDigits } from "./codeDigits"
import { useState } from "react"
import type { FormEvent } from "react"
import type { components } from "./api-schema"

type Schema = components["schemas"]
type Permission = NonNullable<Schema["SessionStatus"]["permissions"]>[number]
export type Session = Schema["LoginResult"] & { permissions?: Permission[] | null }

export const accessLabels: Record<Permission, string> = {
  dashboard: "داشبورد", research: "آزمایشگاه نمونه", strategies: "نسخه‌های استراتژی",
  backtest: "بک‌تست", optimization: "بهینه‌سازی", scanner: "سیگنال‌های پژوهشی",
  ai: "شورای هوش مصنوعی", data: "مرکز داده",
  strategy_write: "ساخت و بازیابی نسخهٔ خصوصی",
  backtest_execute: "اجرای بک‌تست پژوهشی",
  optimization_execute: "اجرای بهینه‌سازی پژوهشی",
  historical_research_execute: "بک‌تست تاریخچه با هزینهٔ سناریویی",
  ai_execute: "اجرای شورای پژوهشی مصنوعی",
}

const errors: Record<number, string> = {
  401: "اطلاعات ورود یا کد تأیید معتبر نیست.", 403: "این عملیات به نشست و مجوز معتبر نیاز دارد.",
  404: "حساب یا تنظیم موردنظر در دسترس نیست.", 409: "نام تکراری است یا وضعیت حساب تغییر کرده است.",
  422: "مقادیر فرم معتبر نیستند.", 429: "کمی صبر کنید و دوباره تلاش کنید.",
  502: "پاسخ ارسال پیامک تأیید نشد. پیش از تلاش بعدی وضعیت تحویل را بررسی کنید.",
  503: "سرویس حساب‌ها موقتاً در دسترس نیست.",
}

export async function accountCall<T>(url: string, method = "GET", data?: object, token = ""): Promise<T> {
  const headers: Record<string, string> = { "Content-Type": "application/json" }
  if (token) headers.Authorization = "Bearer " + token
  const response = await fetch(url, {
    method, headers, body: data === undefined ? undefined : JSON.stringify(data),
    cache: "no-store", signal: AbortSignal.timeout(10000),
  })
  if (!response.ok && url.startsWith("/v1/auth/users")) {
    const problem=await response.json().catch(()=>({}))
    if(problem.detail==="mobile_unavailable") throw new Error("این شماره در اختیار حساب دیگری است.")
    if(problem.detail==="conflicting_mobile_change") throw new Error("برای لغو رزرو، فیلد موبایل را خالی بگذارید.")
    if(problem.detail==="invalid_mobile") throw new Error("شمارهٔ همراه ایران را با ۰۹ یا ‎+۹۸۹ وارد کنید.")
  }
  if (!response.ok && response.status===409 && url.startsWith("/v1/auth/mobile")) throw new Error("شماره برای اتصال به این حساب در دسترس نیست.")
  if (!response.ok) throw new Error(errors[response.status] || "درخواست انجام نشد.")
  return response.status === 204 ? undefined as T : await response.json() as T
}

export function useAccountAction() {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")
  async function perform(task: () => Promise<void>) {
    setBusy(true)
    setError("")
    try { await task() }
    catch (failure) { setError(failure instanceof Error ? failure.message : "درخواست انجام نشد.") }
    finally { setBusy(false) }
  }
  return { busy, error, perform }
}

export function formData(event: FormEvent<HTMLFormElement>) {
  event.preventDefault()
  const form = event.currentTarget
  return { form, data: Object.fromEntries(new FormData(form)) }
}

export function PasswordField({ name = "password", label, initial = false }: {
  name?: string; label: string; initial?: boolean
}) {
  const autocomplete = ["current-password", "new-password"][Number(initial)]
  return <label>{label}<input required type="password" dir="ltr" name={name}
    minLength={initial ? 15 : 1} maxLength={128}
    autoComplete={autocomplete} /></label>
}

export function TOTPField({ name = "code" }: { name?: string }) {
  return <label>کد شش‌رقمی تازه<input required name={name} dir="ltr" inputMode="numeric"
    autoComplete="one-time-code" pattern="[0-9]{6}" maxLength={16}
    onInput={e=>{e.currentTarget.value=codeDigits(e.currentTarget.value)}} /></label>
}
