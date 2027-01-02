import "./historicalGrid.css"
import { PaperBook } from "./PaperBook"
import { HistoryReplay } from "./HistoryReplay"
import { Builder, decodeDraftRules, Tape } from "./RuleBuilder"
import { useEffect, useRef, useState } from "react"
import type { FormEvent } from "react"
import type { components } from "./api-schema"
import type { Session } from "./accountClient"
import { StrategyLibrary } from "./StrategyLibrary"
import { SignalReview, signalStateAt, signalStatus } from "./SignalReview"
import { ResearchLandscape } from "./ResearchLandscape"
import { HistoricalBacktestForm, OwnerArchiveShortScan, OwnerBacktestForm, OwnerBacktestResult } from "./OwnerBacktest"

type Schemas = components["schemas"]
type Version = Schemas["Version"]
type Run = Schemas["Run"]
type BacktestReport = Schemas["OwnerStudyReport"] | Schemas["HistoricalReport"]
type Audit = Schemas["AuditRow"]
type Draft = Schemas["Draft"]
type Council = Schemas["CouncilResult"]
type Signal = Schemas["SignalRecord"]
type DraftParameters = Pick<Draft, "title" | "spread_ticks" | "fee_minor" | "atr_ticks" | "change_reason" | "rules">
const format = new Intl.NumberFormat("fa-IR")
function HistoricalGrid({run}: {run: Run}) {
  const rows = run.grid_rows ?? []
  const number = (v: string | null) => v == null ? "قابل محاسبه نیست" : new Intl.NumberFormat("fa-IR", {maximumFractionDigits: 4}).format(Number(v))
  const reason: Record<string,string> = {SETTLED:"معاملهٔ بسته‌شده", NO_SETUP:"بدون ساختار ورود", NO_ELIGIBLE_SIGNAL:"بدون سیگنال واجد شرایط", NO_SETTLED_TRADE:"بدون معاملهٔ بسته‌شده"}
  return <section className="history-grid" aria-label="تحلیل حساسیت تاریخی">
    <header><strong>مقایسهٔ درون نمونه</strong><bdi dir="ltr">{run.historical_study?.start}</bdi></header>
    <p>هزینهٔ فرضی · یک روز، بدون تأیید مالی. سه پرتفوی از یک آرشیو استفاده می‌کنند.</p>
    {!rows.length && run.status !== "failed" && <p>هنوز ترکیبی پردازش نشده است.</p>}
    {rows.map((row,i) => <details key={row.replay}>
      <summary>{row.smoothing==="wilder"?"وایلدر":"میانگین ساده"} · {row.gap_policy==="ignore"?"چشم‌پوشی از شکاف":"عبور بدنه"} · {format.format(row.observations.reduce((n,b)=>n+b.settled,0))} خروج در سه پرتفوی</summary>
      <p>{reason[row.reason] ?? row.reason} · به دلار</p>
      <div className="hg-row">{row.observations.map(b=><article key={b.variant}>
        <h4><bdi>{b.variant.replace("_","-")}</bdi>{run.grid_fronts?.[b.variant]?.includes(i) && <span>روی مرز پارتو</span>}</h4>
        <dl>
          <dt>خالص</dt><dd><bdi>{number(b.net)}</bdi></dd>
          <dt>افت شناور</dt><dd><bdi>{number(b.drawdown)}</bdi></dd>
          <dt>هزینه</dt><dd><bdi>{number(b.cost)}</bdi></dd>
          <dt>بسته</dt><dd>{format.format(b.settled)}</dd>
          <dt>باز</dt><dd>{format.format(b.open_trades)}</dd>
        </dl>
      </article>)}</div>
    </details>)}
    {run.status==="done" && <p>{Object.values(run.grid_fronts??{}).some(list=>list.length)
      ? "مرز پارتو بر اساس بیشترین خالص و کمترین افت در همان روز است. این مقایسه توصیهٔ معاملاتی نیست."
      : "هیچ ترکیبی با معاملهٔ بسته و دادهٔ کامل برای رتبه‌بندی وجود ندارد."}</p>}
  </section>
}

const labels = {
  queued: "در صف", running: "در حال اجرا", cancelled: "متوقف", failed: "ناموفق", done: "پایان‌یافته",
}
const comparisonFields = {
  spread_ticks: "اسپرد مصنوعی، Tick", fee_minor: "هزینهٔ مصنوعی، دهم واحد",
  atr_ticks: "ATR مصنوعی، Tick", rules: "قواعد پژوهشی",
} as const

async function request<T>(token: string, url: string, payload?: object, cancellation?: AbortSignal): Promise<T> {
  const deadline = AbortSignal.timeout(12000)
  const response = await fetch(url, {
    method: payload === undefined ? "GET" : "POST",
    headers: { Authorization: "Bearer " + token, "Content-Type": "application/json" },
    body: payload === undefined ? undefined : JSON.stringify(payload),
    signal: cancellation ? AbortSignal.any([deadline, cancellation]) : deadline,
    cache: "no-store",
  })
  if (!response.ok) {
    const messages: Record<number, string> = {
      403: "این کار به نشست معتبر و نقش مجاز نیاز دارد.",
      409: "وضعیت درخواست تغییر کرده است. فهرست را به‌روز کنید.",
      422: "مقادیر فرم معتبر نیستند.",
      503: "پایگاه داده در دسترس نیست.",
    }
    if(response.status===422){
      const detail=(await response.json().catch(()=>({}))).detail
      if(Array.isArray(detail))throw new Error("مقدار این ورودی‌ها را بررسی کنید: "+detail.slice(0,5).map((item:{loc?:string[]})=>item.loc?.at(-1)).join("، "))
    }
    if(response.status===503 && (await response.json().catch(()=>({}))).detail==="pilot_unavailable")
      throw new Error("محیط مجزای Optuna در این سرویس فعال نیست.")
    throw new Error(messages[response.status] || "درخواست انجام نشد.")
  }
  return response.json() as Promise<T>
}

function SignedWorkspace({ session, preview }: { session: Session; preview:boolean }) {
  const [versions, setVersions] = useState<Version[]>([])
  const [runs, setRuns] = useState<Run[]>([])
  const [selectedGrid, selectGrid] = useState<string|null>(null)
  const gridReport = runs.find(r=>r.id===selectedGrid && r.sampler==="optuna_history")
  useEffect(()=>{
    if (selectedGrid) document.getElementById("historical-comparison")?.focus()
  },[selectedGrid])
  const [audit, setAudit] = useState<Audit[]>([])
  const [catalog,showModels]=useState<Schemas["ModelCard"][]>([])
  const [council, setCouncil] = useState<Council[]>([])
  const [signals, setSignals] = useState<Signal[]>([])
  const [signalFilter, setSignalFilter] = useState<Signal["status"] | "ALL">("ALL")
  const [signalClock, setSignalClock] = useState(Date.now)
  const [error, setError] = useState("")
  const [busy, setBusy] = useState(false)
  const [loading, setLoading] = useState(true)
  const [guided,guide]=useState("")
  const [focus,choose]=useState("all")
  useEffect(()=>{
    function readSection(){
      const [page,section]=location.hash.slice(1).split("/")
      if(page==="workspace") choose(["studio","runs","strategies","signals","ai","audit"].includes(section)?section:"all")
    }
    readSection()
    window.addEventListener("hashchange",readSection)
    return ()=>window.removeEventListener("hashchange",readSection)
  },[])
  const [failed,unavailable]=useState<string[]>([])
  const [reload, setReload] = useState(0)
  const [parent, setParent] = useState("")
  const [comparison, setComparison] = useState({ from: "", to: "" })
  const [imported, setImported] = useState<DraftParameters | null>(null)
  const draftFile = useRef<HTMLInputElement>(null)
  const [previousSignal, setPreviousSignal] = useState("")
  const [ruleCheck, setRuleCheck] = useState<Schemas["RuleEvaluation"] | null>(null)
  const [pilot,pilotMode]=useState(false)
  const [pilotAvailability, setPilotAvailability] = useState<Schemas["PilotAvailability"] | null>(null)
  const [ownerBacktest, setOwnerBacktest] = useState<BacktestReport | null>(null)
  const [reportPending, setReportPending] = useState(false)
  const [reportError, setReportError] = useState("")
  const reportRequest = useRef<AbortController | null>(null)
  useEffect(() => () => reportRequest.current?.abort(), [])
  const [type, setType] = useState<"replay" | "grid">("grid")
  const write = session.role === "owner" || session.role === "researcher"
  const inspectAudit = session.role === "owner" || session.role === "operator"
  const permissions = session.permissions
  const delegated = permissions != null
  const strategies = !delegated || ["strategies", "strategy_write", "backtest_execute", "optimization_execute"]
    .some(permission => permissions.some(item => item === permission))
  const draftWrite = delegated ? permissions.includes("strategy_write") : write
  const backtest = delegated ? permissions.includes("backtest_execute") : write
  const historicalBacktest = backtest && (delegated
    ? permissions.includes("historical_research_execute") : session.role === "owner")
  const optimize = delegated ? permissions.includes("optimization_execute") : write
  const runRead = !delegated || backtest || optimize || permissions.includes("backtest") || permissions.includes("optimization")
  const aiWrite = delegated ? permissions.includes("ai_execute") : write
  const aiRead = !delegated || aiWrite || permissions.includes("ai")
  const signalRead = !delegated || permissions.includes("scanner")
  const selectedMode = type === "grid" && optimize ? "grid" : backtest ? "replay" : "grid"
  const token = session.access_token
  const previous = versions.find(item => item.id === parent)
  const initial = imported ?? previous
  const comparisonFrom = versions.find(item => item.id === comparison.from)
  const comparisonTo = versions.find(item => item.id === comparison.to)
  const selectedPilot = pilot && pilotAvailability?.grid === true
  const activeRuns = runRead && !busy && !loading && runs.some(run => run.status === "queued" || run.status === "running")

  function clearReport() {
    reportRequest.current?.abort()
    setOwnerBacktest(null)
    setReportPending(false)
    setReportError("")
  }

  async function showReport(run: Run) {
    clearReport()
    const active = new AbortController()
    reportRequest.current = active
    const historical = run.sampler === "historical_research"
    const suffix = historical ? "historical-report" : "owner-report"
    setReportPending(true)
    try {
      const result = await request<BacktestReport>(
        token, `/v1/workspace/runs/${run.id}/${suffix}`, undefined, active.signal,
      )
      if (!active.signal.aborted) setOwnerBacktest(result)
    } catch {
      if (!active.signal.aborted) {
        setReportError(historical ? "نتیجهٔ بک‌تست تاریخی قابل خواندن نیست." : "نتیجهٔ بک‌تست قابل خواندن نیست.")
      }
    } finally {
      if (!active.signal.aborted) {
        reportRequest.current = null
        setReportPending(false)
      }
    }
  }

  const displayedSignals = signals.filter(item =>
    signalFilter === "ALL" || signalStateAt(item, signalClock) === signalFilter
  )

  useEffect(() => {
    const now = Date.now()
    const deadlines = signals
      .filter(item => item.status === "ACTIVE")
      .map(item => Date.parse(item.expires_at))
      .filter(at => at > now)
    if (deadlines.length === 0) return
    const timer = setTimeout(() => setSignalClock(Date.now()), Math.min(...deadlines) - now + 5)
    return () => clearTimeout(timer)
  }, [signals, signalClock])

  useEffect(() => {
    let active = true
    pilotMode(false)
    setPilotAvailability(null)
    if (runRead && (optimize || backtest)) {
      void request<Schemas["PilotAvailability"]>(token, "/v1/workspace/runs/pilot")
        .then(result => { if (active) setPilotAvailability(result) })
        .catch(() => { if (active) setPilotAvailability(null) })
    }
    return () => { active = false }
  }, [token, runRead, optimize, backtest])

  useEffect(() => {
    if (!activeRuns) return
    let active = true
    let timer: ReturnType<typeof setTimeout>
    const refresh = async () => {
      try {
        if (document.visibilityState === "visible") {
          const current = await request<Run[]>(token, "/v1/workspace/runs")
          if (active && Array.isArray(current)) setRuns(current)
        }
      } finally {
        if (active) timer = setTimeout(() => void refresh().catch(() => undefined), 5000)
      }
    }
    timer = setTimeout(() => void refresh().catch(() => undefined), 5000)
    return () => { active = false; clearTimeout(timer) }
  }, [activeRuns, token])

  useEffect(() => {
    let active = true
    setLoading(true)
    const blocked:string[]=[]
    async function readList<T>(allowed:boolean,url:string,label:string,save:(items:T[])=>void){
      if(!allowed)return
      try{
        const items=await request<T[]>(token,"/v1/workspace/"+url)
        if(!Array.isArray(items))throw new Error()
        if(active)save(items)
      }catch{
        if(active){save([]);blocked.push(label);unavailable([...blocked])}
      }
    }
    unavailable([])
    void Promise.all([
      readList<Version>(strategies,"strategies","نسخه‌ها",setVersions),
      readList<Run>(runRead,"runs","اجراها",setRuns),
      readList<Audit>(inspectAudit,"audit","ممیزی",setAudit),
      readList<Council>(aiRead,"ai/runs","شورا",setCouncil),
      readList<Signal>(signalRead,"signals","سیگنال‌ها",items => {
        setSignals(items)
        setSignalClock(Date.now())
      }),
    ]).finally(()=>{if(active)setLoading(false)})
    return () => { active = false }
  }, [token, strategies, runRead, aiRead, signalRead, inspectAudit, reload])

  async function mutate(url: string, value: object) {
    setBusy(true)
    setError("")
    try {
      await request(token, url, value)
      setReload(item => item + 1)
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "ارتباط برقرار نشد.")
    } finally {
      setBusy(false)
    }
  }

  async function copyTemplate() {
    if (!draftWrite || !historicalBacktest || busy) return
    setBusy(true)
    setError("")
    try {
      // The three legacy values belong to the separate synthetic laboratory only.
      const copy=await request<Version>(token,"/v1/workspace/strategies",{
        title:"نسخه پژوهشی مالک "+(versions.length+1), spread_ticks:0,fee_minor:0,atr_ticks:3,
        parent_id:null,change_reason:"Owner Baseline Template v1 · research clone",
        rules:{schema_version:1,entry:{combine:"all",conditions:[{kind:"structure",flag:"bos",expected:true,lag:0}]},
          exit:{combine:"any",conditions:[{kind:"structure",flag:"choch",expected:true,lag:0}]}}
      } satisfies Draft)
      setVersions(items=>[copy,...items.filter(v=>v.id!==copy.id)])
      guide(copy.id)
      location.hash="workspace/studio"
      clearReport()
    } catch (reason) {setError(reason instanceof Error?reason.message:"نسخه ساخته نشد.")}
    finally {setBusy(false)}
  }

  function draft(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const data = new FormData(event.currentTarget)
    let rules: Draft["rules"] = null
    try {
      const input = String(data.get("rules") || "").trim()
      if (input) rules = JSON.parse(input) as Draft["rules"]
    } catch { setError("قواعد باید JSON معتبر باشند."); return }
    void mutate("/v1/workspace/strategies", {
      title: data.get("title"),
      spread_ticks: Number(data.get("spread")),
      fee_minor: Number(data.get("fee")),
      atr_ticks: Number(data.get("atr")),
      parent_id: parent || null,
      change_reason: String(data.get("reason")).trim() || null,
      rules,
    } satisfies Omit<Draft, "title"> & { title: FormDataEntryValue | null })
  }

  function exportDraft(source: Version) {
    const { title, spread_ticks, fee_minor, atr_ticks, change_reason, rules } = source
    const body = { schema: rules ? "sanetrade-research-draft-v2" : "sanetrade-research-draft-v1",
      provenance: "SYNTHETIC", title, spread_ticks, fee_minor, atr_ticks, change_reason, rules }
    const url = URL.createObjectURL(new Blob([JSON.stringify(body, null, 2)], { type: "application/json" }))
    const link = document.createElement("a")
    link.href = url
    link.download = "sanetrade-research-" + source.id + ".json"
    link.click()
    setTimeout(() => URL.revokeObjectURL(url), 1000)
  }

  async function importDraft(file: File) {
    try {
      if (file.size > 16384) throw new Error()
      const body = JSON.parse(await file.text()) as Record<string, unknown> | null
      if (!body || !["sanetrade-research-draft-v1", "sanetrade-research-draft-v2"].includes(String(body.schema)) || body.provenance !== "SYNTHETIC" ||
          typeof body.title !== "string" || !body.title.length || body.title.length > 60) throw new Error()
      const fromNumber = (key: string, low: number, high: number) => {
        const n = body[key]
        if (typeof n !== "number" || !Number.isInteger(n) || n < low || n > high) throw new Error()
        return n
      }
      setImported({ title: body.title, spread_ticks: fromNumber("spread_ticks", 0, 6),
        fee_minor: fromNumber("fee_minor", 0, 10), atr_ticks: fromNumber("atr_ticks", 2, 8),
        change_reason: typeof body.change_reason === "string" ? body.change_reason.slice(0, 500) : null,
        rules: body.schema === "sanetrade-research-draft-v2" ? decodeDraftRules(body.rules) : null })
      setParent("")
      setError("")
    } catch { setError("فایل پیش‌نویس پژوهشی معتبر نیست.") }
  }

  async function checkRules(event: FormEvent<HTMLFormElement>, id: string) {
    event.preventDefault()
    const data = new FormData(event.currentTarget)
    setBusy(true)
    setError("")
    setRuleCheck(null)
    try {
      const values = JSON.parse(String(data.get("observation"))) as object
      setRuleCheck(await request<Schemas["RuleEvaluation"]>(token, `/v1/workspace/strategies/${id}/evaluate`, values))
    } catch (reason) { setError(reason instanceof SyntaxError ? "مشاهدهٔ پژوهشی JSON معتبر نیست."
      : reason instanceof Error ? reason.message : "ارزیابی انجام نشد.") }
    finally { setBusy(false) }
  }

  async function exportRun(id: string, type: "csv" | "json" | "xlsx" | "html") {
    setError("")
    try {
      const response = await fetch(`/v1/workspace/runs/${id}/report/${type}`, {
        headers: { Authorization: "Bearer " + token }, cache: "no-store",
        signal: AbortSignal.timeout(10000),
      })
      if (!response.ok) throw new Error("report")
      const url = URL.createObjectURL(await response.blob())
      const link = document.createElement("a")
      link.href = url
      link.download = `sanetrade-research-${id}.${type}`
      link.click()
      setTimeout(() => URL.revokeObjectURL(url), 1000)
    } catch { setError("گزارش اجرا در دسترس نیست یا زمان پاسخ به پایان رسید.") }
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const data = new FormData(event.currentTarget)
    void mutate("/v1/workspace/runs", {
      id: crypto.randomUUID(), mode: selectedMode, sampler:selectedMode==="grid" && selectedPilot?"optuna_grid":"sequential", strategy_id: data.get("strategy"),
      seed: Number(data.get("seed")), candidates: selectedMode === "replay" ? 1 : Number(data.get("count")),
    })
  }

  function signal(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const data = new FormData(event.currentTarget)
    const at = Date.now()
    const share=event.currentTarget.querySelector<HTMLInputElement>('[name="share_scanner"]')
    if(share)share.checked=false
    void mutate("/v1/workspace/signals", {
      share_scanner: data.has("share_scanner"),
      side: data.get("side"), entry_ticks: Number(data.get("entry")), stop_ticks: Number(data.get("stop")),
      target_ticks: Number(data.get("target")), available_at: new Date(at - 1000).toISOString(),
      expires_at: new Date(at + Number(data.get("ttl")) * 60_000).toISOString(),
      supersedes: previousSignal || null,
    })
  }

  return <>
    <div className="lab-switch" role="group" aria-label="نمای فضای پژوهش">
      {([["all","همه",true],["studio","استودیوی استراتژی",historicalBacktest],["strategies","نسخه‌ها و قواعد",strategies],["runs","بک‌تست و بهینه‌سازی",runRead],
        ["signals","سیگنال و سناریو",signalRead],["ai","شورای پژوهش",aiRead],["audit","ممیزی",inspectAudit]] as const)
        .map(([id,label,allowed])=>allowed&&<button type="button" key={id} aria-pressed={focus===id}
          onClick={()=>{choose(id); location.hash=id==="all"?"workspace":"workspace/"+id}}>{label}</button>)}
    </div>
    {failed.length>0&&<p role="alert">دریافت این بخش‌ها ناموفق بود. دوباره به‌روزرسانی کنید. {failed.join("، ")}</p>}
    <button className="theme" type="button" onClick={() => { setError(""); setReload(i => i + 1) }}>به‌روزرسانی فهرست</button>
    {error && <p role="alert">{error}</p>}
    {loading && <p role="status">در حال دریافت فضای پژوهش</p>}
    <div hidden={focus!=="all"&&focus!=="strategies"}>
    {!delegated && session.role === "owner" && <StrategyLibrary token={token} />}
    {strategies && <><h3>نسخه‌های استراتژی</h3>
    {draftWrite && <>
      <div className="chart-fields">
        <label>نسخهٔ مادر
          <select value={parent} onChange={event => { setImported(null); setParent(event.target.value) }}>
            <option value="">نسخهٔ مستقل</option>
            {versions.map(item => <option key={item.id} value={item.id}>{item.title}</option>)}
          </select>
        </label>
        <button type="button" disabled={busy} onClick={() => draftFile.current?.click()}>
          ورود پیش‌نویس از فایل JSON
        </button>
        <input ref={draftFile} hidden type="file" accept=".json,application/json"
          onChange={event => {
            const file = event.target.files?.[0]
            event.target.value = ""
            if (file) void importDraft(file)
          }} />
      </div>
      <form className="chart-fields" onSubmit={draft} key={parent + JSON.stringify(imported)}>
        <label>عنوان<input name="title" required maxLength={60} defaultValue={imported?.title} /></label>
        <label>اسپرد مصنوعی، Tick<input name="spread" type="number" min={0} max={6} defaultValue={initial?.spread_ticks} required /></label>
        <label>هزینهٔ مصنوعی، دهم واحد<input name="fee" type="number" min={0} max={10} defaultValue={initial?.fee_minor} required /></label>
        <label>ATR مصنوعی، Tick<input name="atr" type="number" min={2} max={8} defaultValue={initial?.atr_ticks} required /></label>
        <label>دلیل تغییر<input name="reason" maxLength={500} defaultValue={imported?.change_reason ?? ""} /></label>
        <Builder initial={initial?.rules}/>
        <button type="submit" disabled={busy}>ذخیرهٔ نسخه</button>
      </form>
    </>}
    {versions.length ? <div className="scroll-table"><table>
      <caption>مقایسهٔ نسخه‌های ذخیره‌شده</caption>
      <thead><tr><th scope="col">عنوان</th><th scope="col">اسپرد</th><th scope="col">هزینه</th><th scope="col">ATR</th><th scope="col">مادر</th><th scope="col">دلیل تغییر</th><th scope="col">عملیات</th></tr></thead>
      <tbody>{versions.map(item => <tr key={item.id}>
        <th scope="row">{item.title}</th><td>{item.spread_ticks}</td><td>{item.fee_minor}</td><td>{item.atr_ticks}</td>
        <td>{versions.find(found => found.id === item.parent_id)?.title ?? "—"}</td>
        <td>{item.change_reason || "—"}</td>
        <td><button type="button" onClick={() => exportDraft(item)}>خروجی JSON</button>
          {item.rules && backtest && <Tape id={item.id} token={token} sweep={optimize&&pilotAvailability?.rules?async data=>{
            await request(token,"/v1/workspace/runs",data)
            setReload(i=>i+1)
          }:undefined}/>}
          {item.rules && <details><summary>ارزیابی قواعد روی یک مشاهده</summary>
            <form onSubmit={event => void checkRules(event, item.id)}>
              <label>مشاهدهٔ کندل بسته (JSON)<textarea required dir="ltr" name="observation" maxLength={6000}
                placeholder={'{"provenance":"SYNTHETIC","metrics":{},"structure":{}}'} /></label>
              <button disabled={busy}>ارزیابی</button>
            </form>
          </details>}
          {draftWrite && <button type="button" onClick={() => { setImported(null); setParent(item.id) }}>کپی به نسخهٔ تازه</button>}
          {draftWrite && parent && parent !== item.id && <button type="button" disabled={busy}
            onClick={() => {
              if (!window.confirm("پارامترهای این نسخه در یک نسخهٔ پژوهشی تازه بازیابی شوند؟")) return
              void mutate("/v1/workspace/strategies/" + item.id + "/restore", {
                current: parent, reason: "بازیابی پارامترهای نسخهٔ انتخاب‌شده",
              })
            }}>بازیابی به نسخهٔ تازه</button>}
        </td>
      </tr>)}</tbody>
    </table></div> : !loading && !failed.includes("نسخه‌ها") && <p>نسخه‌ای ذخیره نشده است.</p>}</>}
    {session.role==="owner" && !delegated && versions.some(v=>v.rules) &&
      <HistoryReplay versions={versions.filter(v=>v.rules)} token={token}/>}
    {strategies && versions.length > 1 && <details>
      <summary>اختلاف پارامترهای دو نسخه</summary>
      <div className="chart-fields">
        {(["from", "to"] as const).map(key => <label key={key}>
          {key === "from" ? "نسخهٔ مبنا برای مقایسه" : "نسخهٔ مقصد برای مقایسه"}
          <select value={comparison[key]} onChange={event => {
            const value = event.target.value
            setComparison(current => ({ ...current, [key]: value }))
          }}>
            <option value="">یک نسخه انتخاب کنید</option>
            {versions.filter(item => item.id !== comparison[key === "from" ? "to" : "from"]).map(item =>
              <option key={item.id} value={item.id}>{item.title} ({item.id.slice(0, 8)})</option>)}
          </select>
        </label>)}
      </div>
      {comparisonFrom && comparisonTo && <table>
        <caption>مقایسهٔ پارامترها و قواعد ذخیره‌شده</caption>
        <thead><tr><th scope="col">پارامتر</th><th scope="col">مبنا</th><th scope="col">مقصد</th><th scope="col">نتیجه</th></tr></thead>
        <tbody>{(Object.keys(comparisonFields) as (keyof typeof comparisonFields)[]).map(key => {
          const before = JSON.stringify(comparisonFrom[key], null, 2)
          const after = JSON.stringify(comparisonTo[key], null, 2)
          return <tr key={key}><th scope="row">{comparisonFields[key]}</th>
            <td><code dir="ltr">{before}</code></td><td><code dir="ltr">{after}</code></td>
            <td>{before === after ? "یکسان" : "تغییر کرده"}</td></tr>
        })}</tbody>
      </table>}
    </details>}
    {ruleCheck && <p role="status" dir="rtl">ورود <bdi>{ruleCheck.entry.outcome}</bdi> · خروج <bdi>{ruleCheck.exit.outcome}</bdi>
      {" · "}منشأ <bdi>{ruleCheck.provenance}</bdi>
      {[...ruleCheck.entry.missing, ...ruleCheck.exit.missing].length > 0 &&
        <> · شاهد غایب <bdi>{[...new Set([...ruleCheck.entry.missing, ...ruleCheck.exit.missing])].join(", ")}</bdi></>}
    </p>}
    </div>
    <div className={focus==="studio"?"st-workspace":undefined} hidden={focus!=="all"&&focus!=="runs"&&focus!=="studio"}>
    {runRead && <>
    {historicalBacktest&&<section className="st-baseline" aria-label="قالب مرجع">
      <div><h3>استودیوی استراتژی</h3><strong>Owner Baseline Template · v1</strong>
      <p>مرجع فقط‌خواندنی · پژوهشی، بدون پذیرش نهایی B · شرط ورود BOS و خروج CHoCH</p>
      <small>۰٫۰۱ لات · ATR ۱۴ · فروش با استاپ ۲۰ واحد قیمت بالای BOS و هدف ۴۰ واحد زیر ورود · خرید مشروط به شاهد B، استاپ ۲۰ واحد زیر کف باکس و هدف میانه</small></div>
      {draftWrite?<button type="button" disabled={busy||loading} onClick={()=>void copyTemplate()}>کپی قالب و شروع نمونهٔ تاریخی</button>:<p>برای ساخت نسخه، مجوز ویرایش استراتژی لازم است.</p>}
    </section>}
    {!historicalBacktest && backtest && <p>برای اجرای تاریخی باید مجوز پژوهش تاریخی نیز فعال باشد.</p>}
    {historicalBacktest && draftWrite && !versions.some(v=>v.rules) && !loading &&
      <a className="strategy-link" href="#workspace/strategies">ساخت نسخهٔ دارای قواعد ورود و خروج ←</a>}
    {historicalBacktest && <HistoricalBacktestForm
      key={guided} guided={guided} studio={focus==="studio"} versions={versions} busy={busy} token={token} onRun={(strategy_id, historical_study) => {
        clearReport()
        void mutate("/v1/workspace/runs", {id: crypto.randomUUID(), mode: "replay",
          sampler: "historical_research", strategy_id, seed: 0, candidates: 1, historical_study})
      }} />}
    {focus!=="studio"&&backtest && <OwnerBacktestForm versions={versions} busy={busy} onRun={(strategy_id, seed, owner_study) => {
      clearReport()
      void mutate("/v1/workspace/runs", {id: crypto.randomUUID(), mode: "replay",
        sampler: "owner_replay", strategy_id, seed, candidates: 1, owner_study})
    }} />}
    {focus!=="studio"&&(backtest || optimize) && versions.some(item => !item.rules) && <form className="chart-fields" onSubmit={submit}>
      <label>نسخهٔ پژوهش<select name="strategy" required>
        {versions.filter(item => !item.rules).map(item => <option key={item.id} value={item.id}>{item.title}</option>)}
      </select></label>
      <label>نوع اجرا<select value={selectedMode} onChange={e => setType(e.target.value as "replay" | "grid")}>
        {optimize && <option value="grid">جست‌وجوی شبکه‌ای</option>}{backtest && <option value="replay">بک‌تست تک‌نمونه</option>}
      </select></label>
      <label>بذر آزمایش<input name="seed" type="number" min={0} max={2147483647} required /></label>
      {selectedMode === "grid" && <>
        <label>روش جست‌وجو<select value={selectedPilot?"optuna":"sequential"} onChange={e=>pilotMode(e.target.value==="optuna")}>
          <option value="sequential">ترتیبی</option>
          <option value="optuna" disabled={!pilotAvailability?.grid}>Optuna Grid · پایلوت مصنوعی</option>
        </select></label>
        <label>تعداد ترکیب<input name="count" type="number" min={1} max={selectedPilot?100:1000} required /></label>
        {selectedPilot && <p>تا ۱۰۰ ترکیب بدون تکرار.</p>}
        {pilotAvailability?.grid === false && <p>اجرای Optuna برای این نشست در دسترس نیست.</p>}
      </>}
      <button type="submit" disabled={busy}>ثبت اجرا</button>
    </form>}
    <h3 id="studio-results">صف اجرای پژوهش</h3>
    {runs.length ? <div className="scroll-table st-results"><table>
      <caption>پیشرفت و نتایج اجراهای پژوهشی</caption>
      <thead><tr><th scope="col">نسخه</th><th scope="col">وضعیت</th><th scope="col">پیشرفت</th><th scope="col">Fixed / ATR</th><th scope="col">کنترل</th></tr></thead>
      <tbody>{runs.map(run => <tr key={run.id}>
        <th scope="row">{versions.find(v => v.id === run.strategy_id)?.title ?? "نسخهٔ پژوهشی"}</th>
        <td>{labels[run.status]} {run.sampler==="owner_replay" && "· سه پرتفوی مصنوعی"} {run.sampler==="historical_research" && "· تاریخچهٔ xChief"} {run.sampler==="optuna_history" && "· Optuna تاریخی"} {run.sampler==="optuna_grid" && <bdi>Optuna</bdi>} {run.sampler==="optuna_rules" && <bdi>Optuna DSL</bdi>}
          {run.failure_reason && <p>{run.failure_reason === "research_chart_unconfigured" ? "دسترسی آرشیو برای Worker تنظیم نشده است." :
            run.failure_reason === "pilot_failed" ? "اجرای مستقل Optuna در دسترس نبود. وضعیت صف را بررسی کنید." :
            run.failure_reason === "unqualified_or_changed_window" ? "آرشیو، تاریخچهٔ مقدماتی یا شواهد مظنه برای مقایسه کافی نیست یا در حین اجرا تغییر کرده است." :
            run.failure_reason === "input_drift" ? "پارامترها یا نسخهٔ قواعد با درخواست اولیه همسان نیست." : "برای این بازه دادهٔ کافی وجود ندارد یا اعتبار آرشیو تأیید نشد."}</p>}
        </td><td><progress aria-label="پیشرفت ترکیب‌ها" max={run.candidates} value={run.position} />
          {" "}{format.format(run.position)} / {format.format(run.candidates)}</td>
        <td>{run.sampler==="optuna_history" ? <button type="button" onClick={()=>selectGrid(selectedGrid===run.id ? null : run.id)}
          aria-expanded={selectedGrid===run.id}>{selectedGrid===run.id?"بستن مقایسه":"مقایسهٔ ترکیب‌ها"}</button> : <bdi>{run.best?.fixed_net_r ?? "—"} / {run.best?.atr_net_r ?? "—"}</bdi>}
          {run.sampler==="optuna_rules" && <p>{run.best?"ضریب منتخب در نمونه "+run.best.candidate:
            run.status==="done"?"نامزد با تسویهٔ کامل پیدا نشد":"هنوز نتیجهٔ قابل رتبه‌بندی نداریم"}</p>}
          {(run.best?.fixed || run.best?.atr) && <details>
            <summary>جزئیات سود، هزینه و حرکت قیمت</summary>
            {(["fixed", "atr"] as const).map(portfolio => {
              const metrics = run.best?.[portfolio]
              return metrics && <p key={portfolio}>
                <bdi>{portfolio.toUpperCase()}</bdi>
                {" · "}خالص <bdi>{metrics.net_cash ?? "—"}</bdi>
                {" · "}هزینه <bdi>{metrics.total_cost_cash ?? "—"}</bdi>
                {" · "}حرکت مساعد / نامساعد (Tick) <bdi>{metrics.mfe_ticks ?? "—"} / {metrics.mae_ticks ?? "—"}</bdi>
              </p>
            })}
          </details>}
        </td>
        <td>{(run.mode === "grid" ? optimize : backtest) && (run.status === "queued" || run.status === "running") && <>
          {(!pilotAvailability?.worker_only && preview) && <button type="button" disabled={busy} onClick={() => void mutate("/v1/workspace/runs/" + run.id + "/process", {})}>پردازش دسته</button>}{" "}
          <button type="button" disabled={busy} onClick={() => void mutate("/v1/workspace/runs/" + run.id + "/cancel", {})}>توقف</button>
        </>}{(run.mode === "grid" ? optimize : backtest) && (run.status === "cancelled" || run.status === "failed") &&
          <button type="button" disabled={busy} onClick={() => void mutate("/v1/workspace/runs/" + run.id + "/resume", {})}>ادامه</button>}
          {historicalBacktest && optimize && pilotAvailability?.grid && run.status==="done" &&
           run.sampler==="historical_research" && run.historical_study &&
           run.historical_study.start===run.historical_study.end && run.historical_study.spread_basis==="OBSERVED" &&
           run.historical_study.spread_ticks===0 && run.historical_study.commission_basis==="SCENARIO" &&
           run.historical_study.fixed_semantics==="ABSOLUTE_PRICE_V1" &&
           <details><summary>تنظیم Optuna تاریخی</summary>
            <p>همین نسخه و روز، دو روش ATR و دو حالت شکاف (چشم‌پوشی و عبور بدنه). هزینه و حجم ثابت می‌ماند. فقط روز دارای شواهد کامل پذیرفته می‌شود.</p>
            <button type="button" disabled={busy} onClick={()=> void mutate("/v1/workspace/runs",{
             id:crypto.randomUUID(),mode:"grid",sampler:"optuna_history",strategy_id:run.strategy_id,
             seed:47,candidates:4,historical_study:run.historical_study
            })}>اجرای ۴ ترکیب تاریخی</button>
           </details>}
          {run.sampler==="optuna_history" && run.status==="done" &&
            <button type="button" onClick={()=>void exportRun(run.id,"json")}>گزارش مقایسه JSON</button>}
          {run.status === "done" && run.sampler === "owner_replay" &&
            <button type="button" onClick={() => void showReport(run)}>مشاهدهٔ نتیجهٔ سه پرتفوی</button>}
          {run.status === "done" && run.sampler === "historical_research" &&
            <button type="button" onClick={() => void showReport(run)}>مشاهدهٔ نتیجهٔ تاریخی</button>}
          {run.status === "done" && (run.best || run.sampler === "owner_replay" || run.sampler === "historical_research") && <>
            <button type="button" onClick={() => void exportRun(run.id, "csv")}>گزارش اجرا CSV</button>
            <button type="button" onClick={() => void exportRun(run.id, "json")}>گزارش اجرا JSON</button>
            {(run.sampler === "owner_replay" || run.sampler === "historical_research") && <>
              <button type="button" onClick={() => void exportRun(run.id, "xlsx")}>گزارش اجرا Excel</button>
              {!delegated && <button type="button" onClick={() => void exportRun(run.id, "html")}>گزارش قابل چاپ HTML</button>}
            </>}
          </>}
          {run.mode === "grid" && run.sampler!=="optuna_history" && run.position > 0 && <ResearchLandscape rules={run.sampler==="optuna_rules"} run={run.id} token={token} />}
        </td>
      </tr>)}</tbody>
    </table></div> : !loading && !failed.includes("اجراها") && <p>اجرایی در صف ثبت نشده است.</p>}</>}
    {gridReport && <div tabIndex={-1} id="historical-comparison"><HistoricalGrid run={gridReport}/></div>}
    {reportPending && <p role="status">در حال خواندن نتیجهٔ بک‌تست…</p>}
    {reportError && <p role="alert">{reportError}</p>}
    {ownerBacktest && <OwnerBacktestResult report={ownerBacktest} />}
    {focus!=="studio"&&!delegated && session.role === "owner" && <OwnerArchiveShortScan token={token} />}
    {!delegated && session.role === "owner" && !preview && <nav aria-label="کارگاه نمونه‌گذاری">
      <a href="/v1/workspace/owner-workshop/review">باز کردن کارگاه خصوصی H1 و H4</a>
      {" · "}<a href="/v1/workspace/owner-workshop" download>دریافت نسخهٔ آفلاین</a>
    </nav>}
    </div>
    {signalRead && <section hidden={focus!=="all"&&focus!=="signals"} aria-label="سیگنال‌های پژوهشی">
      <h3>سیگنال‌های پژوهشی</h3>
      <p>نمونه‌ی نمایشی · اسکن زندهٔ XAUUSD.p فعال نیست. این فهرست فقط سناریوهای مصنوعی ثبت‌شده را نشان می‌دهد.</p>
      {!delegated && write && <form className="chart-fields" onSubmit={signal}>
        <label>جایگزین سیگنال<select value={previousSignal} onChange={event => setPreviousSignal(event.target.value)}>
          <option value="">سیگنال جدید</option>
          {signals.filter(item => item.status !== "SUPERSEDED").map(item =>
            <option key={item.id} value={item.id}>{item.side} · {item.entry_ticks}</option>)}
        </select></label>
        <label>جهت<select name="side"><option value="LONG">خرید</option><option value="SHORT">فروش</option></select></label>
        <label>ورود، Tick<input name="entry" type="number" min={1} required /></label>
        <label>حد ضرر، Tick<input name="stop" type="number" min={1} required /></label>
        <label>حد سود، Tick<input name="target" type="number" min={1} required /></label>
        <label>مهلت، دقیقه<input name="ttl" type="number" min={1} max={60} required /></label>
        {session.role==="owner"&&<label><input name="share_scanner" type="checkbox"/>
          نمایش همین نمونه برای کاربران دارای مجوز اسکنر</label>}
        <button type="submit" disabled={busy}>ثبت سیگنال مصنوعی</button>
      </form>}
      {signals.length > 0 && <label>وضعیت سیگنال‌های پژوهشی
        <select value={signalFilter} onChange={event => setSignalFilter(event.target.value as Signal["status"] | "ALL")}>
          <option value="ALL">همه</option>
          {Object.entries(signalStatus).map(([state, name]) => <option key={state} value={state}>{name}</option>)}
        </select>
      </label>}
      {displayedSignals.length ? <ul>{displayedSignals.map(item => <li key={item.id}>
        <SignalReview signal={item} owner={session.role === "owner" && !delegated} token={token} />
        {session.role==="owner"&&!delegated && preview && <PaperBook token={token} id={item.id} active={signalStateAt(item, signalClock)==="ACTIVE"}/> }
      </li>)}</ul> : !loading && !failed.includes("سیگنال‌ها") && <p>{signals.length ?
        "سیگنالی با این وضعیت پیدا نشد." : "سیگنال پژوهشی ثبت نشده است."}</p>}
    </section>}
    {aiRead && <section hidden={focus!=="all"&&focus!=="ai"} aria-label="شورای هوش مصنوعی">
      <h3>شورای هوش مصنوعی</h3>
      <p>دفتر ارزیابی با ارائه‌دهندهٔ مصنوعی</p>
      <button className="theme" type="button" disabled={busy} onClick={async()=>{
        setBusy(true);setError("")
        try{showModels(await request<Schemas["ModelCard"][]>(token,"/v1/workspace/ai/registry"))}
        catch{setError("فهرست مدل‌ها در دسترس نیست.")}
        finally{setBusy(false)}
      }}>مدل‌ها و نسخهٔ دستورها</button>
      {catalog.map(card=><details key={card.digest}>
        <summary>{card.provider} · {format.format(card.prompts.length)} نقش · بودجه {card.budget}</summary>
        <p><bdi>{card.model}</bdi> · سقف خروجی {card.output_limit} · مهلت {card.timeout_seconds} ثانیه</p>
        <code dir="ltr">{card.digest}</code>
        <ul>{card.prompts.map(pin=><li key={pin.role}><bdi>{pin.version}</bdi> · <code dir="ltr">{pin.sha256}</code></li>)}</ul>
      </details>)}
      {aiWrite && <div className="chart-fields">
        {!delegated && <button type="button" disabled={busy} onClick={() => void mutate("/v1/workspace/ai/runs", { panel: "live" })}>اجرای شورای بازار روی نمونه</button>}
        <button type="button" disabled={busy} onClick={() => void mutate("/v1/workspace/ai/runs", { panel: "research" })}>اجرای شورای پژوهش روی نمونه</button>
        <button type="button" className="theme" disabled={busy} onClick={()=>void mutate("/v1/workspace/ai/runs",{panel:"research",scenario:"missing_evidence"})}>آزمون نبود شاهد</button>
      </div>}
      {council.length ? council.map(item => <details key={item.id}>
        <summary>{item.panel === "live" ? "شورای بازار" : "شورای پژوهش"} · {format.format(item.records.length)} پاسخ · {format.format(item.rounds)} دور</summary>
        {item.decision==="ABSTAIN" && <p>خودداری از صدور سیگنال · نقش غیرفعال {format.format(item.inactive?.length??0)}</p>}
        <p>وضعیت نظرها {item.agreement==="disagreement"?"اختلاف":item.agreement==="agreement"?"توافق":"شاهد ناکافی"}</p>
        <ul>{item.records.map((record, index) => <li key={record.role + index}>
          <bdi>{record.role}</bdi> · {record.advisory?.statement_fa ?? "شاهد کافی نیست"}
          <p><bdi>{record.prompt_version}</bdi> · هزینه {record.cost??"نامشخص"} · توکن ورودی و خروجی <bdi>{record.input_tokens??"—"} / {record.output_tokens??"—"}</bdi></p>
        </li>)}</ul>
      </details>) : !loading && !failed.includes("شورا") && <p>ارزیابی ثبت نشده است.</p>}
    </section>}
    {inspectAudit && <section hidden={focus!=="all"&&focus!=="audit"} aria-label="دفتر ممیزی">
      <h3>دفتر ممیزی</h3>
      {audit.length ? <ul>{audit.map(item => <li key={item.index}>
        <bdi>{item.action}</bdi> · {new Date(item.occurred_at).toLocaleString("fa-IR", { timeZone: "Asia/Tehran" })}
      </li>)}</ul> : !loading && !failed.includes("ممیزی") && <p>رویدادی برای فضای پژوهش ثبت نشده است.</p>}
    </section>}
  </>
}

export function Workspace({ session,preview=false }: { session: Session | null;preview?:boolean }) {
  return <section className="chart workspace" aria-labelledby="workspace-title">
    <h2 id="workspace-title">فضای اجرای پژوهش</h2>
    <p>نسخهٔ استراتژی را ذخیره کنید و نتیجهٔ هر اجرا را در صف پژوهش ببینید.</p>
    {session ? <SignedWorkspace preview={preview} key={session.access_token} session={session} /> :
      <p>برای ذخیرهٔ نسخه و اجرای پژوهش، ورود دومرحله‌ای لازم است.</p>}
  </section>
}
