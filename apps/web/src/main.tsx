import React, { lazy, Suspense, useEffect, useLayoutEffect, useState } from "react"
import { QuoteTape } from "./QuoteTape"
import { WorkflowHelp } from "./WorkflowHelp"
import { createRoot } from "react-dom/client"
import "@fontsource/vazirmatn/400.css"
import "@fontsource/vazirmatn/700.css"
import { getReadiness } from "./api"
import { fa } from "./fa"
const PriceChart = lazy(()=>import("./PriceChart").then(m=>({default:m.PriceChart})))
const NotificationCenter = lazy(()=>import("./NotificationCenter").then(m=>({default:m.NotificationCenter})))
const SmsPanel = lazy(()=>import("./SmsPanel").then(m=>({default:m.SmsPanel})))
const ProjectProgress = lazy(()=>import("./ProjectProgress").then(m=>({default:m.ProjectProgress})))
const ResearchPanel = lazy(()=>import("./ResearchPanel").then(m=>({default:m.ResearchPanel})))
import { CaptureStatus } from "./CaptureStatus"
const DataCenter = lazy(()=>import("./DataCenter").then(m=>({default:m.DataCenter})))
import { SecurityPanel, Logout } from "./SecurityPanel"
import { MemberEnrollment } from "./MemberEnrollment"
const Workspace = lazy(()=>import("./Workspace").then(m=>({default:m.Workspace})))
const UserManagement = lazy(()=>import("./UserManagement").then(m=>({default:m.UserManagement})))
import { ManagedDashboard } from "./ManagedDashboard"
import { MarketSnapshot } from "./MarketSnapshot"
import type { Session } from "./accountClient"
import type { components } from "./api-schema"
import "./style.css"
import "./terminal.css"
import "./experience.css"
import { Icon, MarketArt } from "./Visuals"
import { useInstallApp } from "./InstallApp"
import { Brand, Terminal } from "./Terminal"

type State = keyof typeof fa
const freshnessMs = 60_000
const timeFormat = new Intl.DateTimeFormat("fa-IR", {
  timeZone: "Asia/Tehran", timeStyle: "medium",
})

function readInvitation() {
  const values = new URLSearchParams(location.hash.slice(1))
  const login = values.get("login") ?? ""
  const code = values.get("code") ?? ""
  return /^[a-z0-9._-]{1,48}$/.test(login) && /^[a-zA-Z0-9_-]{32}$/.test(code)
    ? { login, code } : undefined
}

function App() {
  const activationPage = location.pathname === "/activate"
  const [invitation] = useState(() => activationPage ? readInvitation() : undefined)
  useLayoutEffect(() => {
    if (activationPage && location.hash) history.replaceState(null, "", "/activate")
  }, [activationPage])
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

  useEffect(() => {
    if (production !== true || activationPage) return
    const path = location.pathname
    if (path === "/" || path === "/login" || path === "/panel") {
      history.replaceState(null, "", (session ? "/panel" : "/login") + location.hash)
    }
  }, [activationPage, production, session])

  const showData = !activationPage && !session?.permissions && ((!managed && production === false) || session !== null)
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
    document.querySelector('meta[name="theme-color"]')?.setAttribute("content", theme === "dark" ? "#0a121b" : "#f4f7fa")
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

  useEffect(() => {
    if (!session || !showData) return
    function refreshOverview() {
      if (!document.hidden && (!location.hash || location.hash === "#capture")) retry(i => i + 1)
    }
    const timer = setInterval(refreshOverview, 45_000)
    window.addEventListener("hashchange", refreshOverview)
    document.addEventListener("visibilitychange", refreshOverview)
    return () => {
      clearInterval(timer)
      window.removeEventListener("hashchange", refreshOverview)
      document.removeEventListener("visibilitychange", refreshOverview)
    }
  }, [session, showData])

  const { state, observed } = result
  const themeButton=<button className="theme" onClick={()=>setTheme(theme==="dark"?"light":"dark")}
    aria-label={theme==="dark"?"پوستهٔ روشن":"پوستهٔ تیره"}><Icon name={theme==="dark"?"sun":"moon"}/></button>
  const security=<SecurityPanel session={session} setSession={value=>{observe(null);setExpired(false);setSession(value)}} managed={managed}/>
  const status=<div className="overview">
    {session && <section className="market-cover">
      {!capture?.quote && <><MarketArt/>
      <small className="illustration-note">نمودار نمایشی</small></>}
      <div className="cover-content">
        <bdi dir="ltr">xChief · H4</bdi>
        <h2>طلای جهانی <bdi>XAUUSD.p</bdi></h2>
        <div className="market-actions">
          <a href="#price-chart"><Icon name="chart"/>نمودار و بازپخش</a>
          <a href="#workspace/studio"><Icon name="test"/>استودیوی بک‌تست</a>
        </div>
      </div>
    </section>}
    <section className="service-panel">
      <div className="chart-heading">
        <h2>پایش زیرساخت</h2>
        <button type="button" className="theme refresh" onClick={()=>retry(i=>i+1)}
          disabled={state==="loading"}><Icon name="refresh" size={16}/>به‌روزرسانی</button>
      </div>
      <div className="service-state" role="status" aria-live="polite" data-state={state}>
        <div className="status-title"><span className="lamp"/><strong>{fa[state][0]}</strong></div>
        <p>{fa[state][1]}</p>
      </div>
      <dl className="service-times">
        <div><dt>آخرین بررسی سرویس</dt><dd>{observed === null ? "—" : timeFormat.format(observed)}
          {observed !== null && <small> تهران</small>}</dd></div>
        <div><dt>آخرین قیمت Bid</dt><dd><bdi dir="ltr" data-testid="quote">{capture?.quote ? (capture.quote.bid_ticks/100).toFixed(2) : "—"}</bdi>
          <small>{capture?.quote ? " · زمان و اعتبار در بخش مظنه‌ها" : " هنوز مظنهٔ قابل نمایش دریافت نشده"}</small></dd></div>
      </dl>
    </section>
        <QuoteTape capture={capture}/>
        {session?.role === "owner" && <MarketSnapshot token={session.access_token}/>}
        <CaptureStatus live={production === true} token={session?.access_token ?? ""}
          onChange={observe} queueAllowed={session?.role === "owner" || session?.role === "operator"} />
</div>
  const help=<WorkflowHelp owner={session?.role==="owner"} preview={production===false}
    researcher={session?.role==="owner" || session?.permissions?.includes("historical_research_execute") === true}/>
  if(session && !activationPage){
    const access=session.permissions
    const owner=session.role==="owner"
    const mt= capture?.status==="stale"?"کهنه":capture?.observation?.capture_state==="CONNECTED"?"متصل":
      capture?.observation?.capture_state==="DISCONNECTED"?"قطع":"نامشخص"
    const health=!access && <div className="feed" data-stream={capture?.status}>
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
        sms: owner && <SmsPanel token={session.access_token}/>,
        project: owner && <ProjectProgress token={session.access_token}/>,
        security, help,
      }}/>
  }
  return <div className={showData?"sandbox":"entry"}>
    <header className="top"><Brand/><div className="entry-actions">{installApp}{themeButton}</div></header>
    {!showData && <aside className="entry-art" aria-hidden="true">
      <div className="art-copy"><bdi dir="ltr">XAUUSD.p <i/> H4</bdi>
        <strong>تحلیل و بازپخش بازار طلا</strong>
        <p>نمودار، آزمون استراتژی و مقایسهٔ نتایج</p>
      </div>
      <MarketArt/>
    </aside>}
    <main>
      {expired && <p role="status">نشست پایان یافته است. دوباره وارد شوید.</p>}
      {!showData && <div className="entry-copy"><span className="entry-badge"><Icon name="shield" size={25}/></span>
        <h1>{activationPage ? "فعال‌سازی حساب کاربری" : "ورود به حساب کاربری"}</h1>
        <p>{activationPage ? "رمز اولیه را جداگانه از مالک بگیرید." : <>برای ورود به <bdi>SaneTrade</bdi> مشخصات حساب خود را وارد کنید.</>}</p></div>}
      {activationPage
        ? <section className="chart" aria-label="دعوت‌نامهٔ حساب">
          <MemberEnrollment invitation={invitation} />
          <a href="/login">بازگشت به ورود</a>
        </section> : security}
      {showData && <Suspense fallback={<p>بارگیری…</p>}>{status}<PriceChart theme={theme} session={null}/>
        <ResearchPanel theme={theme}/><Workspace session={null}/>{help}</Suspense>}
    </main>
  </div>
}

createRoot(document.getElementById("root")!).render(<App />)
