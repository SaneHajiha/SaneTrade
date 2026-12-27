import React, { lazy, Suspense, useEffect, useState } from "react"
import { createRoot } from "react-dom/client"
import "@fontsource/vazirmatn/400.css"
import "@fontsource/vazirmatn/700.css"
import { getReadiness } from "./api"
import { fa } from "./fa"
const PriceChart = lazy(()=>import("./PriceChart").then(m=>({default:m.PriceChart})))
const NotificationCenter = lazy(()=>import("./NotificationCenter").then(m=>({default:m.NotificationCenter})))
const ResearchPanel = lazy(()=>import("./ResearchPanel").then(m=>({default:m.ResearchPanel})))
import { CaptureStatus } from "./CaptureStatus"
const DataCenter = lazy(()=>import("./DataCenter").then(m=>({default:m.DataCenter})))
import { SecurityPanel, Logout } from "./SecurityPanel"
const Workspace = lazy(()=>import("./Workspace").then(m=>({default:m.Workspace})))
const UserManagement = lazy(()=>import("./UserManagement").then(m=>({default:m.UserManagement})))
import { ManagedDashboard } from "./ManagedDashboard"
import type { Session } from "./accountClient"
import type { components } from "./api-schema"
import "./style.css"
import "./terminal.css"
import { useInstallApp } from "./InstallApp"
import { Brand, Terminal } from "./Terminal"

type State = keyof typeof fa
const freshnessMs = 60_000
const timeFormat = new Intl.DateTimeFormat("fa-IR", {
  timeZone: "Asia/Tehran", timeStyle: "medium",
})

function App() {
  const installApp = useInstallApp()
  const [session, setSession] = useState<Session | null>(null)
  const [production, setProduction] = useState<boolean | null>(null)
  const [capture,observe]=useState<components["schemas"]["CaptureStatus"] | null>(null)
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
  const themeButton=<button className="theme" onClick={()=>setTheme(theme==="dark"?"light":"dark")}
    aria-label={theme==="dark"?"پوستهٔ روشن":"پوستهٔ تیره"}>{theme==="dark"?"☼":"☾"}</button>
  const security=<SecurityPanel session={session} setSession={value=>{observe(null);setExpired(false);setSession(value)}} managed={managed}/>
  const status=<> <section className="intro">
          <div className="context"><bdi>XAUUSD</bdi><span> / </span><bdi>xChief</bdi></div>
          <h2>پایش زیرساخت</h2>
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
          <div><dt>نماد بروکر</dt><dd><bdi>XAUUSD.p</bdi></dd></div>
          <div><dt>آخرین قیمت</dt><dd><bdi dir="ltr" data-testid="quote">—</bdi><small> نرخ زنده در دسترس نیست</small></dd></div>
        </dl>
        <CaptureStatus live={production === true} token={session?.access_token ?? ""}
          onChange={observe} queueAllowed={session?.role === "owner" || session?.role === "operator"} />
</>
  const help=        <section className="chart" aria-labelledby="help-title">
          <h2 id="help-title">راهنمای اتصال و پژوهش</h2>
          <ol>
            {production === false && <li>برای Preview از تونل مدیریتی SSH به پورت محلی <bdi>18001</bdi> استفاده کنید.</li>}
            <li>در Windows، ترمینال xChief را با دسترسی Investor باز بگذارید و وضعیت ضبط را در داشبورد بررسی کنید.</li>
            <li>برای ذخیرهٔ نسخه، پردازش یا دیدن دفتر ممیزی، هویت محلی و TOTP را خصوصی ثبت کنید.</li>
            <li>در فضای پژوهش نسخه بسازید، بذر و تعداد ترکیب را وارد کنید و پیشرفت هر دسته را بررسی کنید.</li>
            <li>کلید ارائه‌دهندهٔ AI و توکن بله را مستقیم در محل خصوصی مدیر ثبت کنید. فرم‌های پژوهش و سیگنال برای اعتبارنامه کاربرد ندارند.</li>
          </ol>
        </section>
  if(session){
    const access=session.permissions
    const owner=session.role==="owner"
    const mt= capture?.status==="stale"?"کهنه":capture?.observation?.capture_state==="CONNECTED"?"متصل":
      capture?.observation?.capture_state==="DISCONNECTED"?"قطع":"نامشخص"
    const health=!access && <div className="feed">
      <bdi>XAUUSD.p</bdi><span>{capture?.market==="CLOSED"?"بازار بسته":capture?.market==="OPEN"?"بازار باز":"بازار نامشخص"}</span><span>MT5 · {mt}</span>
      <span>{capture?.status==="active"?"ضبط فعال":capture?.status==="stale"?"دادهٔ کهنه":"داده بررسی شود"}</span>
    </div>
    return <Terminal installApp={installApp} session={session} themeButton={themeButton} health={health}
      logout={<Logout session={session} setSession={()=>{observe(null);setSession(null)}}/>}
      views={{
        capture: !access?status:access.includes("dashboard")&&<ManagedDashboard session={session} theme={theme}/>,
        "price-chart": !access && <PriceChart theme={theme} session={session}/>,
        workspace: (!access||access.some(v=>!["dashboard","data","research"].includes(v))) && <Workspace session={session} preview={production===false}/>,
        research: (!access||access.includes("research"))&&<ResearchPanel theme={theme} token={session.access_token}/>,
        data: (!access||access.includes("data"))&&<DataCenter token={session.access_token} owner={owner}/>,
        accounts: managed && owner && <UserManagement token={session.access_token}/>,
        notification: owner && <NotificationCenter token={session.access_token}/>,
        security, help,
      }}/>
  }
  return <div className={showData?"sandbox":"entry"}>
    <header className="top"><Brand/><div className="entry-actions">{installApp}{themeButton}</div></header>
    <main>
      {expired && <p role="status">نشست پایان یافته است. دوباره وارد شوید.</p>}
      {!showData && <div className="entry-copy"><bdi>SANETRADE / TERMINAL</bdi><h1>ورود به فضای کار</h1>
        <p>رمز حساب و کد برنامهٔ احراز هویت را وارد کنید.</p></div>}
      {security}
      {showData && <Suspense fallback={<p>بارگیری…</p>}>{status}<PriceChart theme={theme} session={null}/>
        <ResearchPanel theme={theme}/><Workspace session={null}/>{help}</Suspense>}
    </main>
  </div>
}

createRoot(document.getElementById("root")!).render(<App />)
