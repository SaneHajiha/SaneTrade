import { useEffect, useMemo, useRef, useState } from "react"
import { CandlestickSeries, ColorType, createChart } from "lightweight-charts"
import type { IChartApi, ISeriesApi, Time } from "lightweight-charts"
import { aggregate, importChart, periods, syntheticChart } from "./chartData"
import type { Period } from "./chartData"
import { AnnotationPanel } from "./AnnotationPanel"

export function PriceChart({ theme }: { theme: "dark" | "light" }) {
  const [source, setSource] = useState(syntheticChart)
  const [period, setPeriod] = useState<Period>("H4")
  const [filePeriod, setFilePeriod] = useState<Period>("M15")
  const [fileOffset, setFileOffset] = useState(0)
  const [zone, setZone] = useState("Asia/Tehran")
  const [message, setMessage] = useState("")
  const [loading, setLoading] = useState(false)
  const [picked, setPicked] = useState<number | null>(null)
  const [sourceIdentity, setSourceIdentity] = useState("synthetic-v1")
  const container = useRef<HTMLDivElement>(null)
  const api = useRef<IChartApi | null>(null)
  const series = useRef<ISeriesApi<"Candlestick"> | null>(null)
  const bars = useMemo(() => aggregate(source, period), [source, period])

  useEffect(() => {
    if (!container.current) return
    const chart = createChart(container.current, {
      autoSize: true, height: 330,
      layout: { attributionLogo: true },
      timeScale: { timeVisible: true, secondsVisible: false },
    })
    api.current = chart
    chart.subscribeClick(event => {
      if (typeof event.time === "number") setPicked(event.time)
    })
    series.current = chart.addSeries(CandlestickSeries, {
      upColor: "#2eaa89", downColor: "#d77958",
      wickUpColor: "#2eaa89", wickDownColor: "#d77958", borderVisible: false,
    })
    return () => {
      chart.remove()
      series.current = null
      api.current = null
    }
  }, [])

  useEffect(() => {
    const isDark = theme === "dark"
    const timeLabel = new Intl.DateTimeFormat("en-GB", {
      timeZone: zone, month: "short", day: "numeric", hour: "2-digit", minute: "2-digit",
    })
    const format = (time: Time) => typeof time === "number" ? timeLabel.format(time * 1000) : ""
    const border = isDark ? "#33494a" : "#c2cfca"
    api.current?.applyOptions({
      layout: {
        background: { type: ColorType.Solid, color: isDark ? "#182527" : "#ffffff" },
        textColor: isDark ? "#e7f2ef" : "#1b302e",
      },
      grid: { vertLines: { color: border }, horzLines: { color: border } },
      rightPriceScale: { borderColor: border },
      timeScale: { borderColor: border, tickMarkFormatter: format },
      localization: { timeFormatter: format },
    })
  }, [theme, zone])

  useEffect(() => {
    series.current?.setData(bars)
    api.current?.timeScale().fitContent()
  }, [bars])

  async function load(file: File) {
    setLoading(true)
    setMessage("")
    try {
      const imported = await importChart(file, filePeriod, fileOffset)
      const checksum = await crypto.subtle.digest("SHA-256", await file.arrayBuffer())
      setSourceIdentity(Array.from(new Uint8Array(checksum), byte => byte.toString(16).padStart(2, "0")).join(""))
      setPicked(null)
      setSource(imported)
      setPeriod(current => periods[current] >= periods[imported.period] ? current : imported.period)
    } catch (error) {
      const detail = error instanceof Error && /[آ-ی]/.test(error.message) ? error.message : ""
      setMessage(detail || "قالب فایل خوانده نشد.")
    } finally {
      setLoading(false)
    }
  }

  return (
    <section className="chart" aria-labelledby="price-chart-title">
      <div className="chart-heading">
        <div>
          <h2 id="price-chart-title">نمودار کندلی</h2>
          <p>{source.synthetic ? "نمونهٔ مصنوعی" : "پیش‌نمایش فایل محلی، بدون تأیید DST"}</p>
        </div>
        <button type="button" className="theme" onClick={() => api.current?.timeScale().fitContent()}>
          بازنشانی زوم
        </button>
      </div>
      <div className="chart-fields">
        <label>دورهٔ نمایش
          <select dir="ltr" value={period} onChange={event => setPeriod(event.target.value as Period)}>
            {(Object.keys(periods) as Period[]).map(name =>
              <option key={name} disabled={periods[name] < periods[source.period]}>{name}</option>)}
          </select>
        </label>
        <label>زمان نمایش
          <select value={zone} onChange={event => setZone(event.target.value)}>
            <option value="Asia/Tehran">تهران</option><option value="UTC">UTC</option>
          </select>
        </label>
      </div>
      <div ref={container} className="chart-surface" dir="ltr" data-testid="candlestick-chart" />
      <p data-testid="candle-summary">تعداد کندل‌ها <bdi dir="ltr">{bars.length}</bdi></p>
      <div className="chart-fields">
        <label>دورهٔ فایل
          <select dir="ltr" value={filePeriod} disabled={loading}
            onChange={event => setFilePeriod(event.target.value as Period)}>
            {Object.keys(periods).map(name => <option key={name}>{name}</option>)}
          </select>
        </label>
        <label>آفست زمان فایل
          <select dir="ltr" value={fileOffset} disabled={loading}
            onChange={event => setFileOffset(Number(event.target.value))}>
            <option value={0}>UTC</option><option value={7200}>UTC+02:00</option>
            <option value={10800}>UTC+03:00</option>
          </select>
        </label>
        <label>فایل کندل CSV یا Parquet
          <input type="file" accept=".csv,.parquet" disabled={loading} onChange={event => {
            const file = event.currentTarget.files?.[0]
            event.currentTarget.value = ""
            if (file) void load(file)
          }} />
        </label>
      </div>
      {message && <p role="alert">{message}</p>}
      <AnnotationPanel key={sourceIdentity} picked={picked} synthetic={source.synthetic} sourceIdentity={sourceIdentity} />
    </section>
  )
}
