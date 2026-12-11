import React, { useEffect, useState } from "react"
import { createRoot } from "react-dom/client"
import "@fontsource/vazirmatn/400.css"
import "@fontsource/vazirmatn/700.css"
import { getReadiness } from "./api"
import { fa } from "./fa"
import { PriceChart } from "./PriceChart"
import { ResearchPanel } from "./ResearchPanel"
import { CaptureStatus } from "./CaptureStatus"
import { SecurityPanel } from "./SecurityPanel"
import "./style.css"

type State = keyof typeof fa
const freshnessMs = 60_000
const timeFormat = new Intl.DateTimeFormat("fa-IR", {
  timeZone: "Asia/Tehran", timeStyle: "medium",
})

function App() {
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
        <PriceChart theme={theme} />
        <ResearchPanel theme={theme} />
        <SecurityPanel />
      </main>
    </>
  )
}

createRoot(document.getElementById("root")!).render(<App />)
