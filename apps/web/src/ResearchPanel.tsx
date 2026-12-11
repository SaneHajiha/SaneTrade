import { useEffect, useRef, useState } from "react"
import { CandlestickSeries, ColorType, createChart, createSeriesMarkers, LineSeries } from "lightweight-charts"
import type { UTCTimestamp } from "lightweight-charts"
import type { paths } from "./api-schema"

type Report = paths["/v1/research/synthetic-preview"]["get"]["responses"][200]["content"]["application/json"]
const number = new Intl.NumberFormat("fa-IR", { maximumFractionDigits: 3 })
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

export function ResearchPanel({ theme }: { theme: "dark" | "light" }) {
  const [attempt, setAttempt] = useState(0)
  const [report, setReport] = useState<Report | null>(null)
  const [state, setState] = useState<"idle" | "loading" | "ready" | "error">("idle")
  useEffect(() => {
    if (!attempt) return
    const controller = new AbortController()
    const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(8_000)])
    setState("loading")
    fetch("/v1/research/synthetic-preview", { signal, cache: "no-store" }).then(async response => {
      if (!response.ok) throw new Error("research response")
      const data = await response.json() as Report
      if (data.provenance !== "SYNTHETIC" || !data.frames.length) throw new Error("research data")
      setReport(data)
      setState("ready")
    }).catch(() => { if (!controller.signal.aborted) setState("error") })
    return () => controller.abort()
  }, [attempt])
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
        <div><dt>صدک ۹۵ افت شبیه‌سازی، R</dt><dd>{field(report.monte_carlo_drawdown_r95 ?? null)}</dd></div>
        <div><dt>بازده نمونه، Fixed / ATR، R</dt><dd>
          <bdi>{report.fixed_synthetic_net_r ?? "—"}</bdi> / <bdi>{report.atr_synthetic_net_r ?? "—"}</bdi>
        </dd></div>
      </dl>
      <a href={"/v1/research/synthetic-report/json"} download="sanetrade-research-synthetic.json">دریافت گزارش JSON</a>
      <ul className="chart-fields" aria-label="قالب‌های گزارش پژوهش">
        {["csv", "html", "md"].map(format =>
          <li key={format}><a href={"/v1/research/synthetic-report/" + format} download>
            <bdi>{format.toUpperCase()}</bdi>
          </a></li>)}
      </ul>
      <StructureReplay report={report} theme={theme} />
    </>}
  </section>
}
