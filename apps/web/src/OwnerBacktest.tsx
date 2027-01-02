import { useEffect, useRef, useState } from "react"
import type { FormEvent, MouseEvent } from "react"
import { StructuralChart, type Query } from "./StructuralChart"
import "./studio.css"
import { accountCall } from "./accountClient"
import { StudyControls, ControlsSummary, limits } from "./StudyControls"
import { HistoricalExecutionChart } from "./HistoricalExecutionChart"
import type { components } from "./api-schema"

type Version = components["schemas"]["Version"]
type HistoricalReport = components["schemas"]["HistoricalReport"]
type Report = components["schemas"]["OwnerStudyReport"] | HistoricalReport
type Parameters = components["schemas"]["OwnerStudy-Input"]
type HistoricalParameters = components["schemas"]["HistoricalStudy-Input"]
type Coverage = components["schemas"]["HistoricalCoverage"]
const fmt = new Intl.NumberFormat("fa-IR", { maximumFractionDigits: 3 })
const show = (value: string | number | null | undefined) =>
  value == null ? "—" : fmt.format(Number(value))

function SettledCurve({ points }: {points: Report["portfolios"][number]["balance"]}) {
  const graph = useRef<HTMLCanvasElement>(null)
  const [selected, setSelected] = useState(0)
  const index = Math.min(selected, points.length - 1)
  const point = points[index]
  useEffect(() => {
    const canvas = graph.current
    const context = canvas?.getContext("2d")
    if (!canvas || !context || !points.length) return
    const { width, height } = canvas
    context.clearRect(0, 0, width, height)
    const x = (n: number) => 12 + n * (width - 24) / Math.max(1, points.length - 1)
    for (const [field, color, offset] of [["balance", "#149882", 0], ["drawdown", "#d36547", 1]] as const) {
      const values = points.map(item => Number(item[field]))
      const lo = Math.min(...values)
      const hi = Math.max(...values)
      context.lineWidth = 2
      context.strokeStyle = color
      context.beginPath()
      values.forEach((value, n) => {
        const y = (offset + 1) * height / 2 - 12 - (value - lo) / (hi - lo || 1) * (height / 2 - 24)
        if (n === 0) context.moveTo(x(n), y)
        else context.lineTo(x(n), y)
      })
      context.stroke()
    }
    context.strokeStyle = "#8092a7"
    context.beginPath()
    context.moveTo(x(index), 0)
    context.lineTo(x(index), height)
    context.stroke()
  }, [points, index])
  if (!point) return null
  return <>
    <canvas ref={graph} width={760} height={180} style={{width: "100%", height: "auto"}}
      role="img" aria-label="نمودار مانده و افت مانده بعد از تسویه"/>
    <label>انتخاب تسویه<input dir="ltr" type="range" min={0} max={points.length - 1}
      value={index} onChange={event => setSelected(Number(event.target.value))}/></label>
    <p aria-live="polite"><bdi>{point.at}</bdi> · مانده {show(point.balance)} · افت {show(point.drawdown)} USD</p>
  </>
}

export function OwnerArchiveShortScan({ token }: { token: string }) {
  const [report, setReport] = useState<components["schemas"]["ArchiveShortReport"] | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    setBusy(true)
    setError("")
    setReport(null)
    try {
      setReport(await accountCall("/v1/workspace/archive-short-scan", "POST", {
        start: String(form.get("start")), end: String(form.get("end")),
        research_preset: "A_G1_RESEARCH", run_count: Number(form.get("count")),
      }, token))
    } catch { setError("خواندن بازهٔ پژوهشی ممکن نبود. تاریخ‌های موجود و حداکثر بازهٔ ۳۲ روز را بررسی کنید.") }
    finally { setBusy(false) }
  }
  return <details>
    <summary>بررسی فروش هم‌جهت روی تاریخچهٔ xChief</summary>
    <p>H4 بومی، XAUUSD.p و برچسب خام بروکر. نتیجه فقط فرصت ساختاری است. محاسبهٔ اجرا و سود به شاهد Bid/Ask و ساعت معتبر نیاز دارد.</p>
    <form className="chart-fields" onSubmit={submit}>
      <label>آغاز آرشیو H4<input name="start" type="date" required /></label>
      <label>پایان آرشیو H4<input name="end" type="date" required /></label>
      <label>فاصلهٔ حد ضرر ثابت (واحد قیمت XAUUSD)<input name="fixed_stop_price" type="number" min={0.01} max={10000} step={0.01} defaultValue={20} required /></label>
      <label>فاصلهٔ حد سود فروش ثابت (واحد قیمت XAUUSD)<input name="fixed_target_price" type="number" min={0.01} max={10000} step={0.01} defaultValue={40} required /></label>
      <fieldset className="historical-range-summary">
        <legend>آزمایش مستقل فاصله و نسبت سود به ریسک</legend>
        <label><input name="normalize_levels" type="checkbox" /> اعمال شبکهٔ تیک به حدود تحلیلی</label>
        <label>حداقل نسبت برنامه‌ریزی‌شده<select name="min_reward_risk">
          <option value="">غیرفعال (خط پایه)</option>
          <option value="1.0">۱٫۰</option><option value="1.25">۱٫۲۵</option>
          <option value="1.5">۱٫۵</option><option value="2.0">۲٫۰</option>
        </select></label>
      </fieldset>
      <label>تعداد کندل حرکت H4<input name="count" type="number" defaultValue={5} min={2} max={15} required /></label>
      <button type="submit" disabled={busy}>{busy ? "در حال خواندن…" : "بررسی فرصت‌های فروش"}</button>
    </form>
    {error && <p role="alert">{error}</p>}
    {report && <>
      <p role="status"><bdi>{report.classification} · {report.time_basis}</bdi> · {show(report.eligible_bars)} کندل قابل بررسی · {show(report.gap_resets)} گسست</p>
      <p>روزهای موجود <bdi>{report.snapshot_days.join("، ")}</bdi></p>
      {report.candidates.length > 0 ? <div className="scroll-table"><table>
        <caption>فرصت‌های فروش هم‌جهت، واحد قیمت</caption>
        <thead><tr><th>کلوز به ساعت خام بروکر</th><th>کلوز</th><th>BOS</th><th>استاپ Fixed نظری</th></tr></thead>
        <tbody>{report.candidates.map(item => <tr key={item.close_label_s}>
          <th scope="row"><bdi>{new Date(item.close_label_s * 1000).toISOString().slice(0, 16).replace("T", " ")}</bdi></th>
          <td>{show(item.close_ticks / 100)}</td><td>{show(item.bos_ticks / 100)}</td>
          <td>{show(item.fixed_stop_ticks / 100)}</td>
        </tr>)}</tbody>
      </table></div> : <p>در بازه و فرضیهٔ انتخاب‌شده فرصت واجد شرایط ثبت نشد.</p>}
    </>}
  </details>
}

export function OwnerBacktestForm({ versions, busy, onRun }: {
  versions: Version[]
  busy: boolean
  onRun: (id: string, seed: number, inputs: Parameters) => void
}) {
  const allowed = versions.filter(version => !version.rules)
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    onRun(String(form.get("owner_strategy")), Number(form.get("owner_seed")), {
      broker: "xChief", account: "XCHIEF_DEMO_SCENARIO", symbol: "XAUUSD.p",
      timeframe: "H4", currency: "USD",
      start: String(form.get("owner_start")),
      capital: String(form.get("owner_capital")),
      lots: String(form.get("owner_volume")),
      spread_ticks: Number(form.get("owner_spread")),
      slippage_ticks: Number(form.get("owner_slippage")),
      commission_per_lot_side: String(form.get("owner_commission")),
      smoothing: form.get("owner_smoothing") === "wilder" ? "wilder" : "sma_tr",
    })
  }
  return <section className="study-form synthetic" aria-label="بک‌تست سه‌پرتفویی">
    <h3>بک‌تست سه‌پرتفویی</h3>
    <p>دادهٔ مصنوعی، XAUUSD.p و ساختار H4. هزینه‌ها فرضی‌اند. اجرای تاریخی معتبر به داده و شاهد هزینه نیاز دارد.</p>
    {!allowed.length ? <p>برای شروع، یک نسخهٔ پژوهشی در بخش استراتژی‌ها ذخیره کنید.</p> :
      <form className="chart-fields" onSubmit={submit}>
        <label>نسخهٔ بک‌تست<select name="owner_strategy" required>
          {allowed.map(version => <option key={version.id} value={version.id}>{version.title}</option>)}
        </select></label>
        <label>شروع تقویم مصنوعی<input name="owner_start" type="date" min="2000-01-01" max="2090-01-01" defaultValue="2026-03-16" required /></label>
        <label>بذر سناریوی بک‌تست<input name="owner_seed" type="number" min={0} max={2147483647} defaultValue={247} required /></label>
        <label>سرمایهٔ فرضی (USD)<input name="owner_capital" type="number" min={0.01} max={10000000} step={0.01} defaultValue={1000} required /></label>
        <label>حجم پژوهشی (لات)<input name="owner_volume" type="number" min={0.01} max={0.1} step={0.01} defaultValue={0.01} required /></label>
        <label>اسپرد فرضی (تیک)<input name="owner_spread" type="number" min={0} max={50} defaultValue={15} required /></label>
        <label>لغزش فرضی (تیک)<input name="owner_slippage" type="number" min={0} max={20} defaultValue={0} required /></label>
        <label>کمیسیون فرضی هر سمت و لات<input name="owner_commission" type="number" min={0} max={100} step={0.01} defaultValue={0} required /></label>
        <label>هموارسازی ATR<select name="owner_smoothing"><option value="sma_tr">میانگین ساده</option><option value="wilder">Wilder</option></select></label>
        <button type="submit" disabled={busy}>اجرای سه پرتفوی</button>
      </form>}
  </section>
}

export function HistoricalBacktestForm({ versions, busy, token, onRun, guided, studio }: {
  guided?:string
  studio?:boolean
  versions: Version[]
  busy: boolean
  token: string
  onRun: (id: string, inputs: HistoricalParameters) => void
}) {
  const allowed = versions.filter(version => version.rules != null)
  const ref=useRef<HTMLFormElement>(null)
  const [query,update]=useState<Query>()
  const [change,touched]=useState(0)
  const [hint,explain]=useState("")
  const [collapsed,fold]=useState(false)
  const [tab,switchTo]=useState("setup")
  const [expanded,expand]=useState(false)
  const [start, setStart] = useState("")
  const [end, setEnd] = useState("")
  const [coverage, setCoverage] = useState<Coverage>()
  const [inventory, setInventory] = useState<string[]>()
  const [inventoryUnavailable, setInventoryUnavailable] = useState(false)
  useEffect(() => {
    const controller = new AbortController()
    setInventory(undefined)
    setInventoryUnavailable(false)
    void fetch("/v1/data/periods", {
      cache: "no-store",
      headers: token ? { Authorization: "Bearer " + token } : {},
      signal: AbortSignal.any([controller.signal, AbortSignal.timeout(8000)]),
    }).then(async result => {
      if (!result.ok) throw new Error("archive_inventory_unavailable")
      const data: components["schemas"]["ArchiveInventory"] = await result.json()
      if (!Array.isArray(data.native_h4_dates)) throw new Error("archive_inventory_invalid")
      if (!controller.signal.aborted) {
        setInventory(data.native_h4_dates)
        if(guided&&data.native_h4_dates.includes("2026-11-12")){
          setStart(s=>s||"2026-11-12")
          setEnd(s=>s||"2026-11-12")
        }
      }
    }).catch(() => {
      if (!controller.signal.aborted) setInventoryUnavailable(true)
    })
    return () => controller.abort()
  }, [token])
  const [useDatedCommission, setUseDatedCommission] = useState(false)
  const [scenarioCommission, setScenarioCommission] = useState(guided?"3":"")
  const [checking, setChecking] = useState(false)
  const [coverageError, setCoverageError] = useState("")
  const ordered = start !== "" && end !== "" && start <= end
  const currentCoverage = coverage?.start === start && coverage.end === end ? coverage : undefined
  const datedCommission = useDatedCommission && currentCoverage?.dated_commission_available === true

  async function checkCoverage() {
    setUseDatedCommission(false)
    setChecking(true)
    setCoverage(undefined)
    setCoverageError("")
    const dates = new URLSearchParams({ start, end })
    try {
      const result = await fetch("/v1/workspace/historical-coverage?" + dates, {
        cache: "no-store",
        headers: token ? { Authorization: "Bearer " + token } : {},
        signal: AbortSignal.timeout(8000),
      })
      if (!result.ok) {
        setCoverageError(result.status === 422 ? "یک بازهٔ معتبر حداکثر ۳۶۶ روزه انتخاب کنید." :
          "پوشش آرشیو خوانده نشد. دوباره تلاش کنید.")
        return
      }
      setCoverage(await result.json() as Coverage)
    } catch {
      setCoverageError("پوشش آرشیو در مهلت مقرر خوانده نشد. دوباره تلاش کنید.")
    } finally {
      setChecking(false)
    }
  }

  function config(form:FormData):HistoricalParameters {
    return {
      broker: "xChief", account: "XCHIEF_DEMO_SCENARIO", symbol: "XAUUSD.p",
      timeframe: "H4", currency: "USD", controls: studio?limits(form):undefined,
      start: String(form.get("start")), end: String(form.get("end")),
      capital: String(form.get("capital")), lots: String(form.get("lots")),
      run_count: Number(form.get("run_count")), spread_ticks: Number(form.get("spread")),
      fixed_semantics: "ABSOLUTE_PRICE_V1",
      normalize_levels: form.get("normalize_levels") === "on",
      min_reward_risk: (form.get("min_reward_risk") || null) as HistoricalParameters["min_reward_risk"],
      fixed_stop_price: String(form.get("fixed_stop_price")),
      fixed_target_price: String(form.get("fixed_target_price")),
      run_variant: form.get("run_variant") === "B" ? "B" : "A",
      geometry: form.get("geometry") === "G2b" ? "G2b" : form.get("geometry") === "G3" ? "G3" : form.get("geometry") === "G2" ? "G2" : "G1",
      run_max_span: form.get("run_max_span") ? Number(form.get("run_max_span")) : null,
      inside_ref: form.get("inside_ref") === "last_counted" ? "last_counted" : "immediate_prev",
      inside_strict: form.get("inside_strict") === "on",
      doji_body_ratio: String(form.get("doji_body_ratio")),
      slippage_ticks: Number(form.get("slippage")),
      commission_basis: datedCommission ? "DATED_XCHIEF" : "SCENARIO",
      commission_per_lot_side: datedCommission ? "0" : String(form.get("commission")),
      entry_window_seconds: Number(form.get("window")),
      confirmation_delay_seconds: Number(form.get("delay")),
      max_entry_ticks: Number(form.get("deviation")),
      max_bos_ticks: form.get("bos_limit") ? Number(form.get("bos_limit")) : null,
      gap_policy: (form.get("gap_policy") || "ignore") as HistoricalParameters["gap_policy"],
      smoothing: form.get("atr") === "wilder" ? "wilder" : "sma_tr",
      spread_basis: !datedCommission && form.get("spread_basis") === "FIXED_SCENARIO" ? "FIXED_SCENARIO" : "OBSERVED",
    }
  }
  const key=allowed.map(item=>item.id).join()
  useEffect(()=>{
    const form=ref.current
    if(!studio||!form||!form.checkValidity()||!ordered){update(undefined);return}
    const data=new FormData(form)
    update({id:String(data.get("strategy")),params:config(data)})
  },[studio,change,start,end,datedCommission,scenarioCommission,key])
  function launch(){
    const form=ref.current
    const invalid=form?.querySelector<HTMLInputElement>(":invalid")
    if(!form){explain("برای اجرا ابتدا قالب را کپی کنید یا نسخهٔ دارای قواعد بسازید.");return}
    if(invalid)invalid.closest("details")?.setAttribute("open","")
    if(invalid||!ordered||currentCoverage?.h4_candles===0){
      const label=invalid?.closest("label")?.firstChild?.textContent
      explain(invalid?"مقدار «"+(label||invalid.name)+"» را تکمیل یا اصلاح کنید.":!ordered?"تاریخ پایان نباید قبل از شروع باشد.":"در این بازه دادهٔ H4 نیست. روز دیگری انتخاب کنید.")
      fold(false);switchTo("setup")
      requestAnimationFrame(()=>{(invalid??form.querySelector<HTMLInputElement>('[name="start"]'))?.focus()})
      return
    }
    const data=new FormData(form)
    if(studio&&data.get("min_height")&&data.get("max_height")&&Number(data.get("min_height"))>Number(data.get("max_height"))){
      fold(false);switchTo("setup")
      form.querySelector(".st-controls")?.setAttribute("open","")
      explain("کف ارتفاع باکس نباید از سقف بیشتر باشد.");return
    }
    if(studio&&Number(data.get("start_hour"))>=Number(data.get("end_hour"))){
      fold(false);switchTo("setup")
      form.querySelector(".st-controls")?.setAttribute("open","")
      explain("برای فیلتر ساعت، شروع باید پیش از پایان باشد.");return
    }
    if(data.get("run_max_span")&&Number(data.get("run_max_span"))<Number(data.get("run_count"))){
      explain("سقف طول حرکت نمی‌تواند کمتر از تعداد کندل حرکت باشد.");return
    }
    explain("")
    onRun(String(data.get("strategy")),config(data))
    if(studio){
      expand(false)
      requestAnimationFrame(()=>document.getElementById("studio-results")?.scrollIntoView({block:"start"}))
    }
  }
  return <section className={"study-form historical"+(studio?" st-lab":"")+(expanded?" st-wide":"")} aria-label="بک‌تست تاریخچهٔ xChief">
    <h3>بک‌تست تاریخچهٔ xChief · XAUUSD.p</h3>
    <p>نسخهٔ قواعد و بازهٔ آرشیو را انتخاب کنید. نتیجهٔ نقدی فقط برای بازهٔ دارای ساعت بازبینی‌شده و پوشش کامل M1 و Bid/Ask ارائه می‌شود.</p>
    <div className="st-toolbar">
      {studio&&<>
        <button type="button" aria-pressed={tab==="setup"&&!collapsed} onClick={()=>{fold(false);switchTo("setup")}}>تنظیمات</button>
        <button type="button" aria-pressed={tab==="chart"} onClick={()=>{fold(true);switchTo("chart")}}>نمودار</button>
        <button type="button" onClick={()=>expand(!expanded)}>{expanded?"بازگشت":"تمام‌صفحه"}</button>
        <button type="button" onClick={()=>{expand(false);requestAnimationFrame(()=>document.getElementById("studio-results")?.scrollIntoView())}}>نتایج</button>
      </>}
      <button type="button" className="st-run" onClick={launch} disabled={busy}>{busy?"در حال ثبت…":"ثبت بک‌تست تاریخی"}</button>
    </div>
    {hint&&<p role="alert">{hint}</p>}
    {guided&&<p className="st-note">نمونهٔ قابل ویرایش · سرمایه و هزینه‌ها صرفاً سناریو هستند. در صورت وجود آرشیو، ۱۲ نوامبر ۲۰۲۶ انتخاب می‌شود. برای اعتبار آماری کافی نیست.</p>}
    <div className={studio?"st-layout"+(collapsed?" st-fold":""):""}>
    {allowed.length ? <form ref={ref} className="chart-fields" onChange={()=>{explain("");touched(v=>v+1)}} onSubmit={event=>{event.preventDefault();launch()}}>
      <strong className="st-group">نسخه و دادهٔ بازار</strong>
      <label>نسخهٔ قواعد تاریخی<select name="strategy" defaultValue={guided||undefined} required>
        {allowed.map(version => <option key={version.id} value={version.id}>{version.title} · {version.id.slice(0,6)}</option>)}
      </select></label>
      {inventory?.length ? <label>انتخاب یکی از روزهای دارای H4 بومی
        <select value={start === end && inventory.includes(start) ? start : ""} onChange={event => {
          const day = event.target.value
          if (!day) return
          setCoverage(undefined)
          setCoverageError("")
          setUseDatedCommission(false)
          setStart(day)
          setEnd(day)
        }}>
          <option value="">انتخاب بازه با تاریخ شروع و پایان</option>
          {inventory.map(day => <option value={day} key={day}>{day}</option>)}
        </select>
      </label> : <p>{inventoryUnavailable ? "فهرست روزهای آرشیو خوانده نشد. تاریخ را دستی وارد کنید."
        : inventory ? "روز دارای H4 بومی در فهرست آرشیو نیست." : "در حال خواندن روزهای آرشیو…"}</p>}
      <label>شروع تاریخچه<input name="start" type="date" min="2000-01-01" max="2090-01-01"
        value={start} onChange={event => { setStart(event.target.value); setCoverageError(""); setUseDatedCommission(false) }} required /></label>
      <label>پایان تاریخچه<input name="end" type="date" min={start || "2000-01-01"} max="2090-01-01"
        value={end} onChange={event => { setEnd(event.target.value); setCoverageError(""); setUseDatedCommission(false) }} required /></label>
      <button type="button" className="theme" disabled={!ordered || checking}
        onClick={() => void checkCoverage()}>{checking ? "در حال بررسی پوشش…" : "بررسی پوشش بازه"}</button>
      {coverageError && <p role="alert">{coverageError}</p>}
      {currentCoverage && <div role="status" className="historical-range-summary">
        <p>H4 بومی: {show(currentCoverage.h4_days)} از {show(currentCoverage.calendar_days)} روز تقویمی
          {" · "}{show(currentCoverage.h4_candles)} کندل · {show(currentCoverage.h4_rejected)} روز ردشده</p>
        <p>M1 مشتق‌شده: {show(currentCoverage.m1_chart_days)} روز
          {" · "}{show(currentCoverage.m1_chart_candles)} کندل · {show(currentCoverage.m1_chart_rejected)} روز ردشده</p>
        <p>{({
          MISSING: "شاهد مستقل اجرای مالی موجود نیست. بازپخش ساختاری قابل بررسی است.",
          REJECTED: "فایل شاهد به علت اعتبارسنجی اولیه رد شد. آرشیو باید بررسی شود.",
          MANIFEST_CHECKED: "فایل شاهد خوانده شد. تطبیق کندل‌ها و Bid/Ask هنگام اجرا انجام می‌شود.",
        })[currentCoverage.execution_witness]}</p>
      </div>}
      <strong className="st-group">سرمایه و حدود معامله</strong>
      <label>سرمایهٔ پژوهشی USD<input defaultValue={guided?1000:undefined} name="capital" type="number" min={0.01} max={10000000} step={0.01} required /></label>
      <label>حجم پژوهشی (لات)<input name="lots" type="number" min={0.01} max={0.1} step={0.01} defaultValue={0.01} required /></label>
      <label>فاصلهٔ حد ضرر ثابت (واحد قیمت XAUUSD)<input name="fixed_stop_price" type="number" min={0.01} max={10000} step={0.01} defaultValue={20} required /></label>
      <label>فاصلهٔ حد سود فروش ثابت (واحد قیمت XAUUSD)<input name="fixed_target_price" type="number" min={0.01} max={10000} step={0.01} defaultValue={40} required /></label>
      <fieldset className="historical-range-summary">
        <legend>آزمایش مستقل فاصله و نسبت سود به ریسک</legend>
        <label><input name="normalize_levels" type="checkbox" /> اعمال شبکهٔ تیک به حدود تحلیلی</label>
        <label>حداقل نسبت برنامه‌ریزی‌شده<select name="min_reward_risk">
          <option value="">غیرفعال (خط پایه)</option>
          <option value="1.0">۱٫۰</option><option value="1.25">۱٫۲۵</option>
          <option value="1.5">۱٫۵</option><option value="2.0">۲٫۰</option>
        </select></label>
      </fieldset>
      {studio&&<StudyControls refresh={()=>touched(v=>v+1)}/>}
      <strong className="st-group">ساختار، حرکت و باکس</strong>
      <label>تعداد کندل حرکت H4<input defaultValue={guided?5:undefined} name="run_count" type="number" min={2} max={15} required /></label>
      <label>روش شمارش پژوهشی<select name="run_variant">
        <option value="A">A · شمارش سخت‌گیرانه</option><option value="B">B · عبور از کندل نامنطبق</option>
      </select></label>
      <label>هندسهٔ پژوهشی باکس<select name="geometry">
        <option value="G1">G1 · سایه</option><option value="G2">G2 · سوئینگ مخالف تأییدشده</option><option value="G3">G3 · بدنه</option>
        <option value="G2b">G2b · سوئینگ مخالف با جایگزین پیش از حرکت</option>
      </select></label>
      <label>سقف طول حرکت (اختیاری)<input name="run_max_span" type="number" min={2} max={128} /></label>
      <label>نسبت بدنهٔ دوجی<input name="doji_body_ratio" type="number" min={0} max={1} step={0.01} defaultValue={0.1} required /></label>
      <label>مرجع کندل داخلی<select name="inside_ref">
        <option value="immediate_prev">کندل بلافاصله قبل</option><option value="last_counted">آخرین کندل شمرده‌شده</option>
      </select></label>
      <label><input name="inside_strict" type="checkbox" defaultChecked /> کندل داخلی با مرز اکید</label>
      <strong className="st-group">اجرای پژوهشی و هزینه‌ها</strong>
      <label>تأخیر تأیید پژوهشی (ثانیه)<input name="delay" type="number" min={0} max={3600} defaultValue={0} required /></label>
      <label>حد مهلت ورود (ثانیه)<input defaultValue={guided?120:undefined} name="window" type="number" min={1} max={3600} required /></label>
      <label>رفتار شکست با شکاف قیمت<select name="gap_policy" defaultValue="ignore">
        <option value="ignore">نادیده گرفتن شکاف · رفتار قبلی</option>
        <option value="require_body_cross">عبور بدنه الزامی است</option>
        <option value="count_as_bos">شمارش به‌عنوان شکست · پژوهشی</option>
      </select></label>
      <label>حد فاصلهٔ اجرا تا BOS (تیک، اختیاری)<input name="bos_limit" type="number" min={0} max={1000000} placeholder="بدون فیلتر اضافی" /></label>
      <label>حد انحراف ورود (تیک)<input defaultValue={guided?30:undefined} name="deviation" type="number" min={0} max={10000} required /></label>
      {currentCoverage?.dated_commission_available && <label>
        <input type="checkbox" checked={datedCommission} onChange={event => setUseDatedCommission(event.target.checked)} />
        استفاده از کمیسیون مستند xChief و اسپرد مشاهده‌شده
      </label>}
      {!datedCommission && <><label>منبع اسپرد<select name="spread_basis">
        <option value="OBSERVED">Bid/Ask مشاهده‌شده</option>
        <option value="FIXED_SCENARIO">فاصلهٔ فرضی روی Bid مشاهده‌شده</option>
      </select></label>
      <label>اسپرد سناریو (تیک)<input name="spread" type="number" min={0} max={50} defaultValue={0} required /></label></>}
      <label>لغزش فرضی هر سمت (تیک)<input defaultValue={guided?0:undefined} name="slippage" type="number" min={0} max={20} required /></label>
      {!datedCommission && <>
        <label>کمیسیون فرضی هر سمت و لات (USD)<input name="commission" type="number" min={0} max={100} step={0.01}
          value={scenarioCommission} onChange={event => setScenarioCommission(event.target.value)} required /></label>
        <button type="button" className="theme" onClick={() => setScenarioCommission("3")}>
          سناریوی پژوهشی xPRIME · ۳ دلار هر سمت
        </button>
      </>}
      <label>هموارسازی ATR<select name="atr"><option value="sma_tr">میانگین ساده</option><option value="wilder">Wilder</option></select></label>
      <button type="button" onClick={launch} disabled={busy}>اجرای نسخهٔ انتخابی</button>
    </form> : <p>ابتدا یک نسخهٔ دارای قواعد ورود و خروج در استراتژی‌ساز ذخیره کنید.</p>}
    {studio&&<StructuralChart query={query} token={token}/>}
    </div>
  </section>
}

const historicalDecision = {
  ELIGIBLE: "مجاز برای شبیه‌سازی", RULE_REJECTED: "رد طبق قواعد نسخه",
  RULE_INPUT_MISSING: "ورودی قواعد موجود نیست", CONFIRMATION_REJECTED: "تأیید H1 یا شواهد B کافی نیست",
  NO_EXECUTION_EVIDENCE: "واجد ساختار؛ شاهد اجرا موجود نیست",
}

const executionOutcomes: Record<string, string> = {
  MIN_REWARD_RISK: "رد در فیلتر پژوهشی نسبت سود به ریسک",
  STOP: "خروج با حد ضرر", TARGET: "خروج در هدف", OTHER_EXIT: "خروج طبق قاعده",
  OPEN: "موقعیت باز در پایان بازه", BUSY: "پرتفوی موقعیت باز داشت",
  AMBIGUOUS: "ترتیب اجرای حدها نامشخص", UNFILLED: "ورود انجام نشد",
  ENTRY_EXPIRED: "پایان مهلت ورود", ENTRY_INVALIDATED: "ابطال سیگنال پیش از ورود",
  BOS_DISTANCE: "فاصلهٔ اجرا تا BOS بیش از حد یا سطح BOS ناموجود است",
  ENTRY_DEVIATION: "انحراف بیشتر از سقف ورود",
  VOLUME: "حجم نامعتبر", MARGIN: "وجه تضمین ناکافی", STOP_DISTANCE: "فاصلهٔ حد ضرر نامعتبر",
  HOUR_FILTER:"خارج از ساعت مجاز UTC",SIDE_FILTER:"جهت غیرفعال",SPREAD_LIMIT:"اسپرد بیش از سقف",RISK_CAP:"عبور از سقف ریسک اولیه",DAY_CAP:"سقف تعداد روزانه",SL_COOLDOWN:"توقف پس از حد ضرر",
  NO_QUOTE: "مظنهٔ اجرایی موجود نبود", ATR_UNAVAILABLE: "ATR هنگام سیگنال در دسترس نبود",
  INVALID_EXIT_PLAN: "حدهای خروج نامعتبر",
}

const historicalLimitations: Record<string, { label: string; reason: string }> = {
  NO_REVIEWED_UTC_AND_COMPLETE_M1_BID_ASK: {
    label: "ورود، خروج و سود",
    reason: "پوشش کامل M1 و قیمت‌های خرید و فروش با ساعت UTC تأییدشده برای این بازه ثبت نشده است.",
  },
  HYPOTHETICAL_EXECUTION_COSTS: {
    label: "هزینهٔ معامله",
    reason: "هزینه‌های این اجرا از تنظیمات سناریو می‌آیند. سند هزینهٔ حساب برای این اجرا ثبت نشده است.",
  },
  SLIPPAGE_REMAINS_HYPOTHETICAL: {
    label: "لغزش قیمت",
    reason: "کمیسیون مستند در محاسبه اعمال شده است. لغزش ورود و خروج از تنظیمات سناریو می‌آید.",
  },
  INSUFFICIENT_REVIEWED_PRE_WINDOW_H4: {
    label: "آماده‌سازی پیش از بازه",
    reason: "شاهد بازبینی‌شدهٔ کندل‌های متوالی قبل از اجرا برای همهٔ محاسبات این نسخه کافی نیست.",
  },
  SETTLED_BALANCE_ONLY_NO_MARK_TO_MARKET: {
    label: "ارزش لحظه‌ای پرتفوی",
    reason: "این گزارش فقط ماندهٔ پس از تسویه را محاسبه می‌کند. ارزش معاملات باز در طول زمان محاسبه نشده است.",
  },
  B_REQUIRES_INDEPENDENTLY_APPROVED_ANNOTATION: {
    label: "کشف موقعیت خرید",
    reason: "شاهد مستقل و تأییدشده برای نقطهٔ B لازم است.",
  },
}

function HistoricalCandidates({ report }: {report: HistoricalReport}) {
  return <section aria-label="فرصت‌های تاریخچه">
    <p role="status"><bdi>{report.provenance} · {report.clock}</bdi> · {show(report.h4_steps)} گام H4
      {" · "}{show(report.gap_resets)} گسست · {show(report.m1_chart_days.length)} روز نمودار M1 مشتق‌شده</p>
    {report.execution_window && <dl className="reading-list">
      <div><dt>پنجرهٔ اجرای بازبینی‌شده UTC</dt><dd><bdi>{report.execution_window.covered_from}</bdi>
        {" تا "}<bdi>{report.execution_window.covered_through}</bdi></dd></div>
      {report.execution_window.selection === "REVIEWED_SUBWINDOW" &&
        <div><dt>پوشش اجرای این نتیجه</dt><dd>{show(report.execution_window.h4_bars)} کندل H4 داخل پنجره ·
          {show(report.execution_window.excluded_h4_bars)} کندل خارج از اجرا</dd></div>}
    </dl>}
    {report.diagnostics && <dl className="reading-list">
      <div><dt>کندل H4 پیش از اجرا</dt><dd>{show(report.diagnostics.warmup_h4)} از حداقل {show(report.diagnostics.minimum_warmup_h4)}</dd></div>
      <div><dt>سیگنال‌های واردشده به شبیه‌سازی</dt><dd>{show(report.diagnostics.entry_signals)}</dd></div>
      <div><dt>نتیجهٔ بررسی</dt><dd>{({
        STRUCTURAL_ONLY: "بررسی ساختاری",
        INSUFFICIENT_WARMUP: "پوشش H4 پیش از پنجره ناکافی است. نتیجه فقط مقدماتی است.",
        NO_SETUP: "ساختار ورود در پنجره شکل نگرفت",
        NO_ELIGIBLE_SIGNAL: "هیچ سیگنالی شرایط ورود را نداشت",
        NO_SETTLED_TRADE: "معاملهٔ تسویه‌شده ثبت نشد",
        SETTLED: "معاملهٔ تسویه‌شده ثبت شد",
      })[report.execution !== "STRUCTURAL_ONLY" &&
        report.diagnostics.warmup_h4 < report.diagnostics.minimum_warmup_h4
        ? "INSUFFICIENT_WARMUP" : report.diagnostics.result]}</dd></div>
    </dl>}
    {report.diagnostics && Object.keys(report.diagnostics.portfolio_outcomes).length > 0 &&
      <div className="scroll-table"><table>
        <caption>نتیجهٔ اجرا و دلیل رد در هر پرتفوی</caption>
        <thead><tr><th scope="col">پرتفوی</th><th scope="col">نتیجه</th><th scope="col">تعداد</th></tr></thead>
        <tbody>{Object.entries(report.diagnostics.portfolio_outcomes).flatMap(([variant, counts]) =>
          Object.keys(counts).length
            ? Object.entries(counts).map(([reason, count]) => <tr key={variant + reason}>
              <th scope="row"><bdi>{variant}</bdi></th><td>{executionOutcomes[reason] ?? reason}</td><td>{show(count)}</td>
            </tr>)
            : <tr key={variant}><th scope="row"><bdi>{variant}</bdi></th><td>فرصتی برای اجرا شکل نگرفت</td><td>{show(0)}</td></tr>
        )}</tbody>
      </table></div>}
    <p>شاهد اجرا · H1 {show(report.h1_bars)} · M1 {show(report.m1_bars)} · Tick {show(report.tick_count)}</p>
    {report.execution === "STRUCTURAL_ONLY" && <p>فقط نتیجهٔ ساختاری در دسترس است. ورود، خروج و سود بدون شاهد کامل اجرا محاسبه نمی‌شوند.</p>}
    {Object.keys(report.unavailable).length > 0 && <section aria-label="محدودیت‌های گزارش">
      <h4>محدودیت‌های گزارش</h4>
      <dl className="reading-list">
        {Object.entries(report.unavailable).map(([field, reason]) => {
          const limitation = historicalLimitations[reason]
          return <div key={field}>
            <dt>{limitation?.label ?? "شاخص گزارش"}</dt>
            <dd>{limitation?.reason ?? <>علت ثبت‌شده در موتور <bdi>{reason}</bdi></>}</dd>
          </div>
        })}
      </dl>
    </section>}
    {report.candidates.length > 0 ? <div className="scroll-table"><table>
      <caption>فرصت‌ها و علت رد</caption>
      <thead><tr><th>زمان برچسب خام بروکر</th><th>جهت</th><th>قیمت کلوز</th><th>تصمیم</th></tr></thead>
      <tbody>{report.candidates.map(item => <tr key={item.identity}>
        <th scope="row"><bdi>{new Date(item.label_s * 1000).toISOString().slice(0, 16).replace("T", " ")}</bdi></th>
        <td>{item.side === "LONG" ? "خرید" : "فروش"}</td><td>{item.close_ticks ? show(item.close_ticks / 100) : "—"}</td>
        <td>{historicalDecision[item.status]}</td>
      </tr>)}</tbody>
    </table></div> : <p>در بازهٔ انتخابی فرصتی ثبت نشد.</p>}
  </section>
}

function TradePoints({ trades }: {trades: Report["portfolios"][number]["trades"]}) {
  const graph = useRef<HTMLCanvasElement>(null)
  const points = trades.flatMap(row => [[row.entry_at, row.fill_ticks, true], [row.exit_at, row.exit_ticks, false]] as const)
    .filter(([at, ticks]) => at != null && ticks != null)
  useEffect(() => {
    const canvas = graph.current
    const context = canvas?.getContext("2d")
    if (!canvas || !context || !points.length) return
    context.clearRect(0, 0, canvas.width, canvas.height)
    const times = points.map(([at]) => Date.parse(at ?? ""))
    const prices = points.map(([, ticks]) => Number(ticks))
    const first = Math.min(...times), last = Math.max(...times)
    const low = Math.min(...prices), high = Math.max(...prices)
    points.forEach(([, , entry], i) => {
      const x = 14 + (canvas.width - 28) * (times[i] - first) / (last - first || 1)
      const y = canvas.height - 14 - (canvas.height - 28) * (prices[i] - low) / (high - low || 1)
      context.fillStyle = entry ? "#149882" : "#d36547"
      context.beginPath()
      context.arc(x, y, 4, 0, Math.PI * 2)
      context.fill()
    })
  }, [points])
  return points.length > 0 && <figure>
    <canvas ref={graph} width={760} height={180} style={{width: "100%", height: "auto"}}
      role="img" aria-label="موقعیت زمانی و قیمتی ورود و خروج معاملات"/>
    <figcaption>نقطهٔ سبز ورود و نقطهٔ نارنجی خروج شبیه‌سازی‌شده است. زمان و قیمت دقیق در دفتر آمده‌اند.</figcaption>
  </figure>
}

export function OwnerBacktestResult({ report }: { report: Report }) {
  const [picked,jump]=useState<{id:string;portfolio:string}>()
  const historical = report.provenance === "RESEARCH_UNVERIFIED"
  function printReport(event: MouseEvent<HTMLButtonElement>) {
    const report = event.currentTarget.closest("section")
    const closed = [...(report?.querySelectorAll<HTMLDetailsElement>("details:not([open])") ?? [])]
    closed.forEach(item => { item.open = true })
    report?.setAttribute("data-print", "")
    report?.querySelector(".historical-candle-canvas")?.dispatchEvent(new Event("snapshot-chart"))
    document.body.classList.add("owner-study-printing")
    try { window.print() }
    finally {
      report?.removeAttribute("data-print")
      document.body.classList.remove("owner-study-printing")
      closed.forEach(item => { item.open = false })
    }
  }
  return <section className="owner-study-report" aria-label="نتیجهٔ بک‌تست سه‌پرتفویی">
    <h3>نتیجهٔ بک‌تست سه‌پرتفویی</h3>
    <p>سن‌ترید · <bdi>{report.provenance}</bdi> · {historical ? "پژوهشی با اعتبار مالی تأییدنشده" : "صرفاً آزمون نرم‌افزار"}</p>
    <button className="owner-study-print-control" type="button" onClick={printReport}>چاپ یا ذخیرهٔ PDF</button>
    <p>{historical ? "تاریخچهٔ بومی xChief" : "دادهٔ مصنوعی"} · {historical && report.costs === "DATED_XCHIEF_COMMISSION" ? "کمیسیون مستند · لغزش فرضی" : "هزینهٔ فرضی"} · سرمایه <bdi>{show(report.parameters.capital)}</bdi> USD</p>
    {historical && <p>{report.parameters.fixed_semantics === "ABSOLUTE_PRICE_V1"
      ? "حدهای ثابت بر حسب واحد قیمت XAUUSD محاسبه شده‌اند."
      : "اجرای پژوهشی قدیمی با واحد پیپ. برای مقایسهٔ قیمت مطلق اجرای جدید لازم است."}</p>}
    {historical && <p>مبنای R خالص {report.metrics_version
      ? "ریسک اولیهٔ ورود تا حد ضرر به دلار · نسخهٔ ۲"
      : "سرمایهٔ حساب · گزارش قدیمی بدون تبدیل"} · ATR <bdi>{report.parameters.smoothing}</bdi> · شکاف <bdi>{report.parameters.gap_policy ?? "ignore"}</bdi></p>}
    {historical && report.parameters.controls&&<ControlsSummary controls={report.parameters.controls}/>}
    {historical && <p>تأخیر تأیید پژوهشی {show(report.parameters.confirmation_delay_seconds ?? 0)} ثانیه</p>}
    {historical && <><HistoricalExecutionChart report={report} picked={picked}/><HistoricalCandidates report={report} /></>}
    {report.portfolios.length > 0 && <div className="scroll-table"><table>
      <thead><tr><th>پرتفوی</th><th>بسته</th><th>برد</th><th>باخت</th><th>درصد برد</th>
        <th>خالص</th><th>ضریب سود</th><th>امید ریاضی</th><th>افت مانده</th><th>هزینه</th><th>اشغال</th></tr></thead>
      <tbody>{report.portfolios.map(row => <tr key={row.variant}>
        <th scope="row"><bdi>{row.variant}</bdi></th><td>{show(row.settled)}</td>
        <td>{show(row.wins)}</td><td>{show(row.losses)}</td>
        <td>{row.win_rate == null ? "—" : show(Number(row.win_rate) * 100)}</td>
        <td>{show(row.net_profit)}</td><td>{show(row.profit_factor)}</td><td>{show(row.expectancy)}</td>
        <td>{show(row.max_realized_drawdown)}</td><td>{show(row.total_cost)}</td><td>{show(row.busy)}</td>
      </tr>)}</tbody>
    </table></div>}
    {report.portfolios.map(row => <details key={row.variant}><summary>دفتر معاملات <bdi>{row.variant}</bdi></summary>
      <p>میانگین حرکت مساعد {show(row.mean_mfe_ticks)} و نامساعد {show(row.mean_mae_ticks)} تیک. زمان نگهداری {show(row.mean_holding_seconds)} ثانیه.</p>
      {historical && row.max_liquidation_drawdown != null && <p>بیشترین افت شناور {show(row.max_liquidation_drawdown)} دلار · ارزش پایانی در صورت بستن {show(row.final_liquidation_equity)} دلار، با هزینهٔ خروج سناریو</p>}
      <p>ناخالص {show(row.gross_pnl)} · نسبت برد به باخت {show(row.realized_rr)} · دنبالهٔ برد {show(row.longest_winning_streak)} · دنبالهٔ باخت {show(row.longest_losing_streak)}</p>
      <p>سرمایهٔ آغازین {show(row.initial_capital)} · ماندهٔ پس از تسویه {show(row.settled_balance)}
        {" · "}بهترین معامله {show(row.best_trade)} · بدترین معامله {show(row.worst_trade)} USD</p>
      <p>اسپرد {show(row.cost_components.spread)} · کمیسیون {show(row.cost_components.commission)} · لغزش {show(row.cost_components.slippage)} · اعتبار سوآپ {show(row.cost_components.swap_credit)}</p>
      {historical && <TradePoints trades={row.trades} />}
      {historical && row.settled > 0 && ([
          ["month", "ماهانه"], ["week", "هفتگی"], ["day", "روزانه"], ["hour_utc", "ساعتی"],
        ] as const).map(([field, title]) => Object.keys(row.settled_periods[field] ?? {}).length > 0 &&
          <details key={field}><summary>تسویهٔ {title}</summary><div className="scroll-table"><table>
            <caption>سود خالص {title} بر پایهٔ تسویه</caption>
            <thead><tr><th>بازهٔ UTC</th><th>خالص USD</th></tr></thead>
            <tbody>{Object.entries(row.settled_periods[field] ?? {}).map(([period, value]) => <tr key={period}>
              <th scope="row"><bdi>{period}</bdi></th><td>{show(value)}</td>
            </tr>)}</tbody>
          </table></div></details>)}
      <div className="scroll-table"><table>
        <thead><tr><th>فرصت</th><th>خروجی</th><th>ورود (تیک)</th><th>حد ضرر</th><th>هدف</th><th>خروج (تیک)</th><th>خالص USD</th>{historical && <th>فاصله‌ها و نسبت ریسک</th>}</tr></thead>
        <tbody>{row.trades.map(item => <tr key={item.breakout_id}>
          <th scope="row">{historical&&item.entry_at&&report.chart_bars?.length?
            <button type="button" className="st-trade-link" title="نمایش روی نمودار" onClick={()=>jump({id:item.breakout_id,portfolio:row.variant})}><bdi>{item.breakout_id}</bdi> ↗</button>:
            <bdi>{item.breakout_id}</bdi>}</th><td>{executionOutcomes[item.rejection ?? item.reason] ?? item.reason}</td>
          <td>{show(item.fill_ticks)}{historical && item.entry_at && <p><bdi>{item.entry_at}</bdi></p>}</td>
          <td>{show(item.stop_ticks)}</td><td>{show(item.target_ticks)}</td>
          <td>{show(item.exit_ticks)}{historical && item.exit_at && <p><bdi>{item.exit_at}</bdi></p>}</td><td>{show(item.net_cash)}</td>
          {historical && <td>{item.geometry ? <>
            <p>خالص <bdi>{show(item.net_r)} R</bdi> · مخرج {show(report.metrics_version ? item.initial_risk_cash : report.parameters.capital)} دلار</p>
            <p>تا BOS {show(item.geometry.bos_distance_ticks)} · SL {show(item.geometry.stop_distance_ticks)} · TP {show(item.geometry.target_distance_ticks)} تیک</p>
            <p>نسبت برنامه‌ریزی‌شده {show(item.geometry.planned_reward_risk)} · تحقق‌یافته {show(item.geometry.realized_reward_risk)}</p>
            <p>تحلیلی SL/TP {show(item.geometry.raw_stop_ticks)} / {show(item.geometry.raw_target_ticks)} تیک</p>
            <p>روی شبکهٔ تیک SL/TP {show(item.geometry.grid_stop_ticks)} / {show(item.geometry.grid_target_ticks)}</p>
            <p>MFE {show(item.mfe_ticks)} · MAE {show(item.mae_ticks)} تیک</p>
          </> : "—"}</td>}
        </tr>)}</tbody>
      </table></div>
      {row.balance.length > 0 && <details><summary>مانده و افت پس از هر تسویه</summary>
        <SettledCurve points={row.balance} />
        <div className="scroll-table"><table>
          <thead><tr><th>زمان UTC</th><th>مانده USD</th><th>افت USD</th></tr></thead>
          <tbody>{row.balance.map((point, index) => <tr key={index}>
            <th scope="row"><bdi>{point.at}</bdi></th><td>{show(point.balance)}</td><td>{show(point.drawdown)}</td>
          </tr>)}</tbody>
        </table></div>
      </details>}
    </details>)}
    <p>شارپ، سورتینو، کالمار و ارزش روز پرتفوی برای این نمونه محاسبه نمی‌شوند. سری پیوستهٔ ارزش پرتفوی در دسترس نیست.</p>
  </section>
}
