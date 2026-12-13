import React, { useEffect, useState } from "react"
import { createRoot } from "react-dom/client"
import "@fontsource/vazirmatn/400.css"
import "@fontsource/vazirmatn/700.css"
import { getReadiness } from "./api"
import { fa } from "./fa"
import { PriceChart } from "./PriceChart"
import { NotificationCenter } from "./NotificationCenter"
import { ResearchPanel } from "./ResearchPanel"
import { CaptureStatus } from "./CaptureStatus"
import { DataCenter } from "./DataCenter"
import { SecurityPanel } from "./SecurityPanel"
import { Workspace } from "./Workspace"
import { UserManagement } from "./UserManagement"
import { ManagedDashboard } from "./ManagedDashboard"
import type { Session } from "./accountClient"
import type { components } from "./api-schema"
import "./style.css"

type State = keyof typeof fa
const freshnessMs = 60_000
const timeFormat = new Intl.DateTimeFormat("fa-IR", {
  timeZone: "Asia/Tehran", timeStyle: "medium",
})

function App() {
  const [session, setSession] = useState<Session | null>(null)
  const [production, setProduction] = useState<boolean | null>(null)
  const [managed, setManaged] = useState(false)
  const [expired, setExpired] = useState(false)
  const [theme, setTheme] = useState<"light" | "dark">(() => localStorage.getItem("sanetrade-theme") === "light"
    ? "light" : "dark")
  const [attempt, retry] = useState(0)
  const [result, setResult] = useState<{ state: State; observed: number | null }>({
    state: "loading", observed: null,
  })

  useEffect(() => {
    const controller = new AbortController()
    fetch("/v1/auth/session", {
      signal: AbortSignal.any([controller.signal, AbortSignal.timeout(6000)]), cache: "no-store",
    }).then(async response => {
      if (!response.ok) throw new Error("session status")
      const state: components["schemas"]["SessionStatus"] = await response.json()
      if (controller.signal.aborted) return
      setProduction(state.production)
      setManaged(state.managed === true)
      if (state.production && state.role) {
        const role = state.role
        setSession(current => current ?? { role, access_token: "", expires_in: 0, permissions: state.permissions })
      }
    }).catch(() => {
      if (!controller.signal.aborted) setProduction(true)
    })
    return () => controller.abort()
  }, [])

  const showData = !session?.permissions && ((!managed && production === false) || session !== null)
  useEffect(() => {
    if (!session?.permissions) return
    const controller = new AbortController()
    let lastRenewal = Date.now()
    const headers: Record<string, string> = {}
    if (session.access_token) headers.Authorization = "Bearer " + session.access_token
    function expire() {
      if (controller.signal.aborted) return
      setExpired(true)
      setSession(current => current === session ? null : current)
    }
    function activity(event: Event) {
      if (!event.isTrusted || document.hidden || Date.now() - lastRenewal < 60_000) return
      lastRenewal = Date.now()
      void fetch("/v1/auth/session/renew", { method: "POST", headers, cache: "no-store",
        signal: AbortSignal.any([controller.signal, AbortSignal.timeout(6000)]) })
        .then(reply => { if (reply.status === 401) expire() }).catch(() => {})
    }
    const timer = setInterval(() => {
      if (document.hidden) return
      void fetch("/v1/auth/session", { headers, cache: "no-store",
        signal: AbortSignal.any([controller.signal, AbortSignal.timeout(6000)]) }).then(async reply => {
        if (reply.ok && !(await reply.json()).role) expire()
      }).catch(() => {})
    }, 60_000)
    document.addEventListener("pointerdown", activity)
    document.addEventListener("keydown", activity)
    return () => {
      controller.abort()
      clearInterval(timer)
      document.removeEventListener("pointerdown", activity)
      document.removeEventListener("keydown", activity)
    }
  }, [session])
  useEffect(() => {
    document.documentElement.dataset.theme = theme
    localStorage.setItem("sanetrade-theme", theme)
  }, [theme])

  useEffect(() => {
    if (!showData) return
    const controller = new AbortController()
    const deadline = AbortSignal.timeout(8_000)
    const signal = AbortSignal.any([controller.signal, deadline])
    let timer: ReturnType<typeof setTimeout> | undefined
    setResult({ state: "loading", observed: null })
    getReadiness(signal).then((data) => {
      if (controller.signal.aborted) return
      const state = data?.status ?? "empty"
      setResult({ state, observed: Date.now() })
      if (data) timer = setTimeout(
        () => setResult((previous) => ({ ...previous, state: "stale" })), freshnessMs,
      )
    }).catch(() => {
      if (!controller.signal.aborted) setResult({ state: "error", observed: null })
    })
    return () => {
      controller.abort()
      clearTimeout(timer)
    }
  }, [attempt, showData])

  const { state, observed } = result
  return (
    <>
      <header className="top">
        <a href="/" className="brand"><span className="mark" aria-hidden="true">S</span>
          <span dir="ltr">SaneTrade</span></a>
        <button type="button" className="theme" onClick={() =>
          setTheme(theme === "dark" ? "light" : "dark")}>
          {theme === "dark" ? "پوستهٔ روشن" : "پوستهٔ تیره"}
        </button>
      </header>
      <main>
        {expired && !session && <p role="status">نشست پایان یافته است. دوباره وارد شوید.</p>}
        <SecurityPanel session={session} setSession={value => { setExpired(false); setSession(value) }} managed={managed} />
        {managed && session?.role === "owner" && <UserManagement token={session.access_token} />}
        {session?.permissions && <ManagedDashboard session={session} theme={theme} />}
        {showData && <><section className="intro">
          <div className="context"><bdi>XAUUSD</bdi><span> / </span><bdi>xChief</bdi></div>
          <h1>پایش زیرساخت</h1>
          <p>وضعیت API و اتصال پایگاه داده</p>
        </section>
        <section className="status" aria-label="وضعیت سامانه">
          <div role="status" aria-live="polite" data-state={state}>
            <div className="status-title"><span className="lamp" /> <h2>{fa[state][0]}</h2></div>
            <p>{fa[state][1]}</p>
          </div>
          <button type="button" onClick={() => retry(attempt + 1)}
            disabled={state === "loading"}>به‌روزرسانی</button>
        </section>
        <dl className="facts">
          <div><dt>آخرین بررسی</dt><dd>{observed === null ? "—" : timeFormat.format(observed)}
            {observed !== null && <small> تهران</small>}</dd></div>
          <div><dt>آخرین قیمت</dt><dd><bdi dir="ltr" data-testid="quote">—</bdi></dd></div>
        </dl>
        <CaptureStatus live={production === true} token={session?.access_token ?? ""}
          queueAllowed={session?.role === "owner" || session?.role === "operator"} />
        <PriceChart key={session?.role ?? "anonymous"} theme={theme} session={session} />
        <ResearchPanel theme={theme} token={session?.access_token} />
        <Workspace session={session} />
        {session?.role === "owner" && <NotificationCenter token={session.access_token} />}
        {session && <DataCenter key={session.access_token} token={session.access_token} owner={session.role === "owner"} />}
        <section className="chart" aria-labelledby="help-title">
          <h2 id="help-title">راهنمای اتصال و پژوهش</h2>
          <ol>
            {production === false && <li>برای Preview از تونل مدیریتی SSH به پورت محلی <bdi>18001</bdi> استفاده کنید.</li>}
            <li>در Windows، ترمینال xChief را با دسترسی Investor باز بگذارید و وضعیت ضبط را در داشبورد بررسی کنید.</li>
            <li>برای ذخیرهٔ نسخه، پردازش یا دیدن دفتر ممیزی، هویت محلی و TOTP را خصوصی ثبت کنید.</li>
            <li>در فضای پژوهش نسخه بسازید، بذر و تعداد ترکیب را وارد کنید و پیشرفت هر دسته را بررسی کنید.</li>
            <li>کلید ارائه‌دهندهٔ AI و توکن بله را مستقیم در محل خصوصی مدیر ثبت کنید. فرم‌های پژوهش و سیگنال برای اعتبارنامه کاربرد ندارند.</li>
          </ol>
        </section></>}
      </main>
    </>
  )
}

createRoot(document.getElementById("root")!).render(<App />)
