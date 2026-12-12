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
import type { components } from "./api-schema"
import "./style.css"

type State = keyof typeof fa
const freshnessMs = 60_000
const timeFormat = new Intl.DateTimeFormat("fa-IR", {
  timeZone: "Asia/Tehran", timeStyle: "medium",
})

function App() {
  const [session, setSession] = useState<components["schemas"]["LoginResult"] | null>(null)
  const [theme, setTheme] = useState<"light" | "dark">(() => localStorage.getItem("sanetrade-theme") === "light"
    ? "light" : "dark")
  const [attempt, retry] = useState(0)
  const [result, setResult] = useState<{ state: State; observed: number | null }>({
    state: "loading", observed: null,
  })

  useEffect(() => {
    document.documentElement.dataset.theme = theme
    localStorage.setItem("sanetrade-theme", theme)
  }, [theme])

  useEffect(() => {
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
  }, [attempt])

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
        <section className="intro">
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
        <CaptureStatus />
        <PriceChart key={session?.role ?? "anonymous"} theme={theme} session={session} />
        <ResearchPanel theme={theme} />
        <SecurityPanel session={session} setSession={setSession} />
        <Workspace session={session} />
        {session?.role === "owner" && <NotificationCenter token={session.access_token} />}
        {session && <DataCenter key={session.access_token} token={session.access_token} />}
        <section className="chart" aria-labelledby="help-title">
          <h2 id="help-title">راهنمای اتصال و پژوهش</h2>
          <ol>
            <li>برای Preview از تونل مدیریتی SSH به پورت محلی <bdi>18001</bdi> استفاده کنید.</li>
            <li>در Windows، ترمینال xChief را با دسترسی Investor باز بگذارید و وضعیت ضبط را در داشبورد بررسی کنید.</li>
            <li>برای ذخیرهٔ نسخه، پردازش یا دیدن دفتر ممیزی، هویت محلی و TOTP را خصوصی ثبت کنید.</li>
            <li>در فضای پژوهش نسخه بسازید، بذر و تعداد ترکیب را وارد کنید و پیشرفت هر دسته را بررسی کنید.</li>
            <li>کلید ارائه‌دهندهٔ AI و توکن بله را مستقیم در محل خصوصی مدیر ثبت کنید. فرم‌های پژوهش و سیگنال برای اعتبارنامه کاربرد ندارند.</li>
          </ol>
        </section>
      </main>
    </>
  )
}

createRoot(document.getElementById("root")!).render(<App />)
