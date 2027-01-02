import { useEffect, useRef, useState } from "react"
import {
  CandlestickSeries, ColorType, LineSeries, LineStyle, createChart, createSeriesMarkers,
  type SeriesMarker, type UTCTimestamp,
} from "lightweight-charts"
import type { components } from "./api-schema"

type Report = components["schemas"]["HistoricalReport"]
const price = (ticks: number | string) => Number(ticks) / 100
const time = (seconds: number) => seconds as UTCTimestamp
const formatPrice = new Intl.NumberFormat("fa-IR", { maximumFractionDigits: 2 })

export function HistoricalExecutionChart({ report,picked }: { report: Report; picked?: {id:string;portfolio:string} }) {
  const container = useRef<HTMLDivElement>(null)
  const printCanvas = useRef<HTMLCanvasElement>(null)
  const [selected, select] = useState(0)
  const bars = report.chart_bars
  const trades = report.portfolios.flatMap(book =>
    book.trades.filter(trade => trade.entry_at).map(trade => ({ trade, variant: book.variant })),
  )
  const active = trades[selected]?.trade
  const [focus,center]=useState(false)
  const [layers,change]=useState({box:true,events:true,prices:true,positions:true})
  const labels={box:"باکس",events:"ساختار",prices:"حدود",positions:"معاملات"}
  useEffect(()=>{
    if(!picked)return
    const i=trades.findIndex(v=>v.trade.breakout_id===picked.id&&v.variant===picked.portfolio)
    if(i<0)return
    select(i);center(true)
    container.current?.scrollIntoView({block:"center"})
  },[picked])
  useEffect(() => {
    if (!container.current || !bars?.length) return
    const palette = () => {
      const dark = document.documentElement.dataset.theme === "dark"
      return {layout: {background: {type: ColorType.Solid, color: dark ? "#152233" : "#f7fafc"},
        textColor: dark ? "#e6eef7" : "#172b3b"},
      grid: {vertLines: {color: dark ? "#243649" : "#e4edf4"},
        horzLines: {color: dark ? "#243649" : "#e4edf4"}}}
    }
    const chart = createChart(container.current, {
      ...palette(), autoSize: true, timeScale: {timeVisible: true, secondsVisible: false},
    })
    const theme = new MutationObserver(() => chart.applyOptions(palette()))
    theme.observe(document.documentElement, {attributeFilter: ["data-theme"]})
    const candles = chart.addSeries(CandlestickSeries, {
      upColor: "#0d947e", downColor: "#c75c5d", wickUpColor: "#0d947e",
      wickDownColor: "#c75c5d", borderVisible: false,
    })
    candles.setData(bars.map(bar => ({
      time: time(bar.time), open: price(bar.open_ticks), high: price(bar.high_ticks),
      low: price(bar.low_ticks), close: price(bar.close_ticks),
    })))
    if(layers.box)for (const bound of ["box_lower_ticks", "box_upper_ticks"] as const) {
      chart.addSeries(LineSeries, {color: "#518ae6", lineWidth: 1, lineStyle: LineStyle.Dashed,
        lastValueVisible: false, priceLineVisible: false}).setData(bars.map(bar => {
        const value = bar[bound]
        return value == null ? {time: time(bar.time)} : {time: time(bar.time), value: price(value)}
      }))
    }
    const markers: SeriesMarker<UTCTimestamp>[] = []
    if(layers.events)for (const bar of bars) {
      if(bar.events?.some(e=>e.includes("CHOCH"))){
        markers.push({time:time(bar.time),position:"aboveBar",shape:"square",color:"#c67936",text:"CHoCH"})
      }
      if (bar.events?.some(event => event === "BOS" || event === "BOS_OPPOSITE")) {
        markers.push({time: time(bar.time), position: "aboveBar", shape: "circle",
          color: "#518ae6", text: "BOS"})
      }
      if (bar.events?.includes("RUN_CONFIRMED")) {
        markers.push({time: time(bar.time), position: "belowBar", shape: "square",
          color: "#a57b26", text: `Run ${report.parameters.run_count}`})
      }
    }
    if (active) {
      if(layers.prices)for (const [value, title, color] of [
        [active.fill_ticks,"Entry","#4c89e2"],
        [active.stop_ticks, "SL", "#c75c5d"], [active.target_ticks, "TP", "#0d947e"],
      ] as const) {
        if (value != null) candles.createPriceLine({price: price(value), title, color, lineWidth: 1})
      }
      if(layers.positions)for (const [stamp, text, color] of [
        [active.entry_at, "ورود", "#0d947e"], [active.exit_at, "خروج", "#c75c5d"],
      ] as const) {
        if (!stamp) continue
        const instant = Date.parse(stamp) / 1000
        const bar = bars.find(item => item.time <= instant && instant < item.time + 14400)
        if (bar) markers.push({time: time(bar.time), position: "inBar", shape: "circle", color, text})
      }
    }
    createSeriesMarkers(candles, markers.sort((a, b) => a.time - b.time))
    chart.timeScale().fitContent()
    if(focus && active?.entry_at){
      const epoch=Date.parse(active.entry_at)/1000
      const i=bars.findIndex(b=>b.time<=epoch&&epoch<b.time+14400)
      if(i>=0&&bars.length>10)chart.timeScale().setVisibleLogicalRange({from:i-6,to:i+5})
    }
    // The interactive chart uses several overlaid canvases. Print their composed image.
    const snapshot = () => {
      const target = printCanvas.current
      if (!target || !target.closest("[data-print]")) return
      const frame = chart.takeScreenshot()
      target.width = frame.width
      target.height = frame.height
      target.getContext("2d")?.drawImage(frame, 0, 0)
    }
    const host = container.current
    host.addEventListener("snapshot-chart", snapshot)
    return () => {
      host.removeEventListener("snapshot-chart", snapshot)
      theme.disconnect()
      chart.remove()
    }
  }, [active, bars, report.parameters.run_count,layers,focus,picked])

  if (!bars?.length) return null
  return <section aria-label="نمودار کندلی اجرای تاریخی" className="historical-execution-chart">
    <h4>کندل‌های H4 و رویدادهای اجرا</h4>
    <p>{report.clock === "REVIEWED_UTC" ? "زمان UTC" : "برچسب خام بروکر"} · خطوط آبی حدود باکس پس از بسته‌شدن کندل را نشان می‌دهند.</p>
    {trades.length > 0 && <label>معامله روی نمودار <select value={selected} onChange={event => select(Number(event.target.value))}>
      {trades.map(({ variant, trade }, index) =>
        <option key={variant + trade.breakout_id} value={index}>{variant} · {trade.breakout_id}</option>
      )}
    </select></label>}
    <div className="st-layers">
      {(Object.keys(labels) as Array<keyof typeof labels>).map(k=><button type="button" key={k} aria-pressed={layers[k]} onClick={()=>change({...layers,[k]:!layers[k]})}>{labels[k]}</button>)}
      {active&&<button type="button" aria-pressed={focus} onClick={()=>center(!focus)}>{focus?"کل بازه":"تمرکز روی ورود"}</button>}
    </div>
    <div ref={container} dir="ltr" className="historical-candle-canvas" />
    <canvas hidden ref={printCanvas} className="historical-print-chart" aria-label="نمودار کندلی برای چاپ" />
    {active && <p>ورود <bdi>{active.entry_at}</bdi> · خروج <bdi>{active.exit_at ?? "—"}</bdi>
      {" · "}حد ضرر <bdi>{active.stop_ticks == null ? "—" : formatPrice.format(price(active.stop_ticks))}</bdi>
      {" · "}هدف <bdi>{active.target_ticks == null ? "—" : formatPrice.format(price(active.target_ticks))}</bdi></p>}
  </section>
}
