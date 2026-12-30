import { useEffect, useRef, useState } from "react"
import { CandlestickSeries, ColorType, createChart, createSeriesMarkers, LineSeries } from "lightweight-charts"
import type { UTCTimestamp } from "lightweight-charts"
import type { components, paths } from "./api-schema"

type Report = paths["/v1/research/synthetic-preview"]["get"]["responses"][200]["content"]["application/json"]
const number = new Intl.NumberFormat("fa-IR", { maximumFractionDigits: 3 })
const scenarioLabels: Record<string, string> = {
  low: "اسپرد کمتر",
  base: "اسپرد مرجع",
  high: "اسپرد بیشتر",
}
const titles: Record<string, string> = {
  CHOCH_WARN: "هشدار تغییر ساختار",
  MITIGATION: "بازگشت به ناحیهٔ باکس",
  BOX_CONFIRMED: "تأیید باکس",
  BOX_SUPERSEDED: "جایگزینی نسخهٔ باکس",
  LIFT: "تغییر مرز باکس",
  MITIGATION_AMBIGUOUS: "بازگشت مبهم به ناحیهٔ باکس",
  BOS_OPPOSITE: "شکست ساختار در جهت مخالف",
  BOX_INVALIDATED: "ابطال باکس",
  RESEARCH_SIGNAL_CANDIDATE: "سناریوی پژوهشی",
}

function StructureReplay({ report, theme }: { report: Report; theme: "dark" | "light" }) {
  const [index, setIndex] = useState(0)
  const node = useRef<HTMLDivElement>(null)
  const frame = report.frames[index]
  useEffect(() => {
    if (!node.current || !frame) return
    const dark = theme === "dark"
    const chart = createChart(node.current, {
      autoSize: true, height: 260,
      layout: { background: { type: ColorType.Solid, color: dark ? "#182527" : "#fff" },
        textColor: dark ? "#e7f2ef" : "#1b302e" },
      timeScale: { timeVisible: true },
    })
    const visible = report.frames.slice(0, index + 1)
    const series = chart.addSeries(CandlestickSeries)
    series.setData(visible.map(({ candle }) => ({ ...candle, time: candle.time as UTCTimestamp })))
    createSeriesMarkers(series, visible.filter(item => item.events.length > 0).map(item => ({
      time: item.candle.time as UTCTimestamp, position: "aboveBar", color: "#b87229",
      shape: "circle", text: item.events.some(event => event.startsWith("BOS")) ? "BOS"
        : item.events.includes("CHOCH_WARN") ? "CHoCH" : "باکس",
    })))
    const created = frame.box_created_time
    if (frame.box_lower !== null && frame.box_upper !== null && created !== null) {
      for (const price of [frame.box_lower, frame.box_upper]) {
        const boundary = chart.addSeries(LineSeries, { color: "#3d9d90", lineWidth: 1,
          crosshairMarkerVisible: false, lastValueVisible: false, priceLineVisible: false })
        boundary.setData(visible.filter(item => item.candle.time >= created)
          .map(item => ({ time: item.candle.time as UTCTimestamp, value: price })))
      }
    }
    chart.timeScale().fitContent()
    return () => chart.remove()
  }, [report, frame, index, theme])
  if (!frame) return null
  return <section aria-label="بازپخش ساختار">
    <h3>بازپخش ساختار</h3>
    <div className="chart-surface" dir="ltr" ref={node} />
    <div className="chart-fields">
      <button type="button" className="theme" disabled={index === 0} onClick={() => setIndex(index - 1)}>کندل قبل</button>
      <button type="button" className="theme" disabled={index + 1 >= report.frames.length}
        onClick={() => setIndex(index + 1)}>کندل بعد</button>
    </div>
    <p role="status">کندل {number.format(index + 1)} از {number.format(report.frames.length)} · نسخهٔ باکس {frame.box_version === null ? "—" : number.format(frame.box_version)}</p>
    <ul>{frame.events.map(event => <li key={event}>{titles[event] ?? event}</li>)}</ul>
  </section>
}

function ScenarioAnalysis({ scenarios }: { scenarios: Report["cost_sensitivity"] }) {
  const [selected, setSelected] = useState("base")
  const scenario = scenarios.find(row => row.scenario === selected) ?? scenarios[0]
  if (!scenario) return <p role="status">برآورد حساسیت هزینه در این گزارش موجود نیست.</p>
  return <section aria-label="حساسیت هزینه">
    <h3>حساسیت هزینه</h3>
    <p>مقایسهٔ یک مسیر قیمت مصنوعی با ضرایب مختلف اسپرد. مبالغ واحد آزمایشی دارند.</p>
    <label>سناریوی اسپرد
      <select value={scenario.scenario} onChange={event => setSelected(event.target.value)}>
        {scenarios.map(row => <option key={row.scenario} value={row.scenario}>{scenarioLabels[row.scenario]}</option>)}
      </select>
    </label>
    <dl className="facts" aria-live="polite">
      <div><dt>ضریب اسپرد</dt><dd>{number.format(Number(scenario.spread_multiplier))}</dd></div>
      <div><dt>هزینهٔ کل نمونه</dt><dd>{number.format(Number(scenario.total_cost_cash))}</dd></div>
      <div><dt>خالص نمونه</dt><dd>{number.format(Number(scenario.net_cash))}</dd></div>
      <div><dt>حرکت لازم برای سربه‌سر، تیک</dt><dd>{number.format(Number(scenario.break_even_ticks))}</dd></div>
    </dl>
  </section>
}

export function ResearchPanel({ theme, token = "" }: { theme: "dark" | "light"; token?: string }) {
  const [attempt, setAttempt] = useState(0)
  const [report, setReport] = useState<Report | null>(null)
  const [state, setState] = useState<"idle" | "loading" | "ready" | "error">("idle")
  const [readiness, setReadiness] = useState<components["schemas"]["ProbabilityReadiness"] | null>(null)
  const [auxiliaryBusy, setAuxiliaryBusy] = useState(false)
  const [auxiliaryError, setAuxiliaryError] = useState("")
  async function auxiliary(format?: string) {
    setAuxiliaryBusy(true)
    setAuxiliaryError("")
    try {
      const path = format ? `/v1/research/synthetic-report/${format}` : "/v1/research/probability-readiness"
      const reply = await fetch(path, { headers: headers(token), cache: "no-store", signal: AbortSignal.timeout(8000) })
      if (!reply.ok) throw new Error("research")
      if (!format) setReadiness(await reply.json())
      else {
        const url = URL.createObjectURL(await reply.blob())
        const link = document.createElement("a")
        link.href = url
        link.download = `sanetrade-research-synthetic.${format}`
        link.click()
        setTimeout(() => URL.revokeObjectURL(url), 1000)
      }
    } catch { setAuxiliaryError("دریافت اطلاعات پژوهش ممکن نبود.") }
    finally { setAuxiliaryBusy(false) }
  }
  useEffect(() => {
    if (!attempt) return
    const controller = new AbortController()
    const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(8_000)])
    setState("loading")
    fetch("/v1/research/synthetic-preview", { signal, cache: "no-store", headers: headers(token) }).then(async response => {
      if (!response.ok) throw new Error("research response")
      const data = await response.json() as Report
      if (data.provenance !== "SYNTHETIC" || !data.frames.length) throw new Error("research data")
      setReport(data)
      setState("ready")
    }).catch(() => { if (!controller.signal.aborted) setState("error") })
    return () => controller.abort()
  }, [attempt, token])
  const field = (value: number | null) => value === null ? "ناموجود" : number.format(value)
  return <section className="chart" aria-labelledby="research-title">
    <div className="chart-heading">
      <div>
        <h2 id="research-title">آزمایشگاه پژوهش</h2>
        <p>دادهٔ مصنوعی · بازپخش ساختار و سنجش بیش‌برازش</p>
      </div>
      <button type="button" className="theme" disabled={state === "loading"} onClick={() => setAttempt(attempt + 1)}>
        اجرای نمونهٔ پژوهشی
      </button>
    </div>
    <button type="button" disabled={auxiliaryBusy} onClick={() => void auxiliary()}>بررسی آمادگی برآورد احتمال</button>
    {auxiliaryError && <p role="alert">{auxiliaryError}</p>}
    {readiness && <p role="status">سطح <bdi>{readiness.level}</bdi> · {readiness.level === "L0"
      ? ({ INSUFFICIENT_VALIDATED_DATA: "دادهٔ معتبر کافی نیست", OUT_OF_DISTRIBUTION: "خارج از دامنهٔ داده", MODEL_UNAVAILABLE: "مدل معتبر در دسترس نیست" })[readiness.reason]
      : (readiness.level === "L1" ? "بسامد تاریخی" : "احتمال کالیبره‌شده") +
        ` ${number.format(readiness.probability * 100)}٪، بازه ${number.format(readiness.lower * 100)} تا ${number.format(readiness.upper * 100)}٪، نمونه ${number.format(readiness.sample_size)}، ${readiness.provenance}`}
    </p>}
    {state === "loading" && <p role="status">در حال محاسبه</p>}
    {state === "error" && <p role="alert">گزارش پژوهشی دریافت نشد.</p>}
    {state === "ready" && report && <>
      <dl className="facts">
        <div><dt>تقسیم‌های CSCV</dt><dd>{field(report.splits)}</dd></div>
        <div><dt>PBO</dt><dd>{field(report.pbo)}</dd></div>
        <div><dt>DSR</dt><dd>{field(report.dsr)}</dd></div>
        <div><dt>Brier مدل / مبنا</dt><dd>{field(report.brier)} / {field(report.baseline_brier)}</dd></div>
        <div><dt>پنجره‌های Walk-Forward</dt><dd>{field(report.walk_forward_test_sizes?.length ?? null)}</dd></div>
        <div><dt>مسیرهای Monte Carlo</dt><dd>{field(report.monte_carlo_paths ?? null)}</dd></div>
        <div><dt>بازهٔ ۹۵٪ بازده میانگین شبیه‌سازی، R</dt><dd>
          {report.monte_carlo_r_interval?.map(value => field(value)).join(" تا ") ?? "ناموجود"}
        </dd></div>
        <div><dt>صدک ۹۵ افت شبیه‌سازی، R</dt><dd>{field(report.monte_carlo_drawdown_r95 ?? null)}</dd></div>
        <div><dt>بازده نمونه، Fixed / ATR، R</dt><dd>
          <bdi>{report.fixed_synthetic_net_r ?? "—"}</bdi> / <bdi>{report.atr_synthetic_net_r ?? "—"}</bdi>
        </dd></div>
      </dl>
      <ul className="chart-fields" aria-label="قالب‌های گزارش پژوهش">
        {["json", "csv", "html", "md"].map(format =>
          <li key={format}><button type="button" disabled={auxiliaryBusy} onClick={() => void auxiliary(format)}>
            دریافت <bdi>{format.toUpperCase()}</bdi>
          </button></li>)}
      </ul>
      <ScenarioAnalysis scenarios={report.cost_sensitivity ?? []} />
      <StructureReplay report={report} theme={theme} />
    </>}
  </section>
}

function headers(token: string): HeadersInit {
  return token ? { Authorization: "Bearer " + token } : {}
}
