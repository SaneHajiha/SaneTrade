import { useCallback, useEffect, useMemo, useRef, useState } from "react"
import { CandlestickSeries, ColorType, LineStyle, createChart, createSeriesMarkers } from "lightweight-charts"
import type { IChartApi, ISeriesApi, ISeriesMarkersPluginApi, Time, UTCTimestamp } from "lightweight-charts"
import { aggregate, importChart, periods, syntheticChart } from "./chartData"
import type { Period } from "./chartData"
import { AnnotationPanel } from "./AnnotationPanel"
import type { Mark, Pick } from "./AnnotationPanel"
import type { components } from "./api-schema"

export function PriceChart({ theme, session }: {
  theme: "dark" | "light"; session: components["schemas"]["LoginResult"] | null
}) {
  const [source, setSource] = useState(()=>session?{...syntheticChart,candles:[]}:syntheticChart)
  const [period, setPeriod] = useState<Period>("H4")
  const [filePeriod, setFilePeriod] = useState<Period>("M15")
  const [fileOffset, setFileOffset] = useState(0)
  const [zone, setZone] = useState("Asia/Tehran")
  const [message, setMessage] = useState("")
  const [loading, setLoading] = useState(false)
  const [picked, setPicked] = useState<Pick | null>(null)
  const [replay, setReplay] = useState<number | null>(null)
  const [marks, setMarks] = useState<Mark[]>([])
  const [sourceIdentity, setSourceIdentity] = useState("synthetic-v1")
  const [coreDate, setCoreDate] = useState("")
  const [inventory, setInventory] = useState<components["schemas"]["ArchiveInventory"]>()
  const latestRequest = useRef(0)
  const [dataset, setDataset] = useState<components["schemas"]["Dataset"]>("xchief-h4-native")
  const [coreSource, setCoreSource] = useState<components["schemas"]["ChartSnapshot"] | null>(null)
  const [fullScreen, setFullScreen] = useState(false)
  const nativeClock = coreSource?.time_basis === "UNVERIFIED_DST"
  const container = useRef<HTMLDivElement>(null)
  const section = useRef<HTMLElement>(null)
  const api = useRef<IChartApi | null>(null)
  const series = useRef<ISeriesApi<"Candlestick"> | null>(null)
  const markerPlugin = useRef<ISeriesMarkersPluginApi<Time> | null>(null)
  const bars = useMemo(() => aggregate(source, period), [source, period])

  useEffect(() => {
    if (!container.current) return
    const chart = createChart(container.current, {
      autoSize: true, height: 330,
      layout: { attributionLogo: true },
      timeScale: { timeVisible: true, secondsVisible: false, lockVisibleTimeRangeOnResize: true },
    })
    api.current = chart
    chart.subscribeClick(event => {
      const price = event.point ? series.current?.coordinateToPrice(event.point.y) : null
      if (typeof event.time === "number" && price != null && price > 0)
        setPicked({ time: event.time, price: Number(price.toFixed(8)).toString() })
    })
    series.current = chart.addSeries(CandlestickSeries, {
      upColor: "#22b589", downColor: "#eb687a",
      wickUpColor: "#22b589", wickDownColor: "#eb687a", borderVisible: false,
    })
    markerPlugin.current = createSeriesMarkers(series.current, [])
    return () => {
      chart.remove()
      series.current = null
      markerPlugin.current = null
      api.current = null
    }
  }, [])

  useEffect(() => {
    const isDark = theme === "dark"
    const timeLabel = new Intl.DateTimeFormat("en-GB", {
      timeZone: nativeClock ? "UTC" : zone, month: "short", day: "numeric", hour: "2-digit", minute: "2-digit",
    })
    const format = (time: Time) => typeof time === "number" ? timeLabel.format(time * 1000) : ""
    const border = isDark ? "#233543" : "#e0e7eb"
    api.current?.applyOptions({
      layout: {
        background: { type: ColorType.Solid, color: isDark ? "#101d2a" : "#ffffff" },
        textColor: isDark ? "#e7f2ef" : "#1b302e",
      },
      grid: { vertLines: { color: border }, horzLines: { color: border } },
      rightPriceScale: { borderColor: border },
      timeScale: { borderColor: border, tickMarkFormatter: format },
      localization: { timeFormatter: format },
    })
  }, [theme, zone, nativeClock])

  useEffect(() => {
    series.current?.setData(replay === null ? bars : bars.slice(0, replay))
    const node = container.current
    if (!node || !bars.length) return
    // A hidden pane has no chart width until its first layout after opening.
    const resize = new ResizeObserver(([entry]) => {
      if (entry.contentRect.width > 0) {
        api.current?.timeScale().fitContent()
        resize.disconnect()
      }
    })
    resize.observe(node)
    return () => resize.disconnect()
  }, [bars, replay])

  useEffect(() => {
    const visible = new Set((replay === null ? bars : bars.slice(0, replay)).map(bar => Number(bar.time)))
    markerPlugin.current?.setMarkers([...marks]
      .filter(mark => visible.has(mark.display_time))
      .sort((a, b) => a.display_time - b.display_time)
      .map(mark => ({ time: mark.display_time as UTCTimestamp, position: "aboveBar",
        shape: "circle", text: mark.label, color: "#b87229" })))
  }, [bars, marks, replay])

  useEffect(() => {
    const active = series.current
    if (!active) return
    const visible = new Set((replay === null ? bars : bars.slice(0, replay)).map(bar => Number(bar.time)))
    const floor = marks.find(mark => mark.label === "BOX_LOW" && visible.has(mark.display_time))
    const ceiling = marks.find(mark => mark.label === "BOX_HIGH" && visible.has(mark.display_time))
    if (!floor || !ceiling || Number(floor.price) >= Number(ceiling.price)) return
    const lines = [
      { price: Number(floor.price), color: "#b87229", title: "کف باکس" },
      { price: Number(ceiling.price), color: "#b87229", title: "سقف باکس" },
      { price: (Number(floor.price) + Number(ceiling.price)) / 2, color: "#738cce", title: "۵۰٪" },
    ].map(line => active.createPriceLine({ ...line, lineStyle: LineStyle.Dashed, lineWidth: 1 }))
    return () => {
      if (series.current === active) lines.forEach(line => active.removePriceLine(line))
    }
  }, [bars, marks, replay])

  useEffect(() => {
    const changed = () => setFullScreen(document.fullscreenElement === section.current)
    document.addEventListener("fullscreenchange", changed)
    return () => document.removeEventListener("fullscreenchange", changed)
  }, [])

  async function toggleFullScreen() {
    try {
      if (document.fullscreenElement === section.current) await document.exitFullscreen()
      else await section.current?.requestFullscreen()
    } catch { setMessage("نمای تمام‌صفحه در این مرورگر در دسترس نیست.") }
  }

  function downloadResearchChart() {
    const screenshot = api.current?.takeScreenshot()
    if (!screenshot) return
    const canvas = document.createElement("canvas")
    const scale = Math.min(1, 620 / screenshot.width)
    canvas.width = Math.max(1, Math.round(screenshot.width * scale))
    canvas.height = Math.max(1, Math.round(screenshot.height * scale))
    canvas.getContext("2d")?.drawImage(screenshot, 0, 0, canvas.width, canvas.height)
    canvas.toBlob(file => {
      if (!file || file.size > 42000) {
        setMessage("اندازهٔ تصویر از سقف ۴۲ کیلوبایت بیشتر است. بازه یا ابعاد نمودار را کوچک‌تر کنید.")
        return
      }
      const url = URL.createObjectURL(file)
      const download = document.createElement("a")
      download.href = url
      download.download = "sanetrade-research-chart.png"
      download.click()
      setTimeout(() => URL.revokeObjectURL(url), 1000)
    }, "image/png")
  }

  async function load(file: File) {
    setLoading(true)
    setMessage("")
    try {
      const imported = await importChart(file, filePeriod, fileOffset)
      const checksum = await crypto.subtle.digest("SHA-256", await file.arrayBuffer())
      setSourceIdentity(Array.from(new Uint8Array(checksum), byte => byte.toString(16).padStart(2, "0")).join(""))
      setPicked(null)
      setReplay(null)
      setSource(imported)
      setCoreSource(null)
      setPeriod(current => periods[current] >= periods[imported.period] ? current : imported.period)
    } catch (error) {
      const detail = error instanceof Error && /[آ-ی]/.test(error.message) ? error.message : ""
      setMessage(detail || "قالب فایل خوانده نشد.")
    } finally {
      setLoading(false)
    }
  }

  const accessToken = session?.access_token ?? ""
  const isOwner = session?.role === "owner"

  const loadSnapshot = useCallback(async (date: string, selected: NonNullable<typeof dataset>,
    frame: Period, selectionSignal?: AbortSignal) => {
    const next = ++latestRequest.current
    setLoading(true)
    setMessage("")
    const timeout = AbortSignal.timeout(10000)
    try {
      const response = await fetch("/v1/workspace/chart/XAUUSD.p/" + frame + "/" + date + "?dataset=" + selected, {
        headers: accessToken ? { Authorization: "Bearer " + accessToken } : {},
        signal: selectionSignal ? AbortSignal.any([selectionSignal, timeout]) : timeout, cache: "no-store",
      })
      if (next !== latestRequest.current || selectionSignal?.aborted) return false
      if (!response.ok) {
        setMessage(response.status === 503 ? "مخزن انتخاب‌شدهٔ Core هنوز تنظیم نشده است."
          : response.status === 404 ? "برای این تاریخ و دوره در مجموعهٔ انتخاب‌شده کندلی موجود نیست."
            : "دریافت نمودار از Core ممکن نشد.")
        return false
      }
      const item = await response.json() as components["schemas"]["ChartSnapshot"]
      if (next !== latestRequest.current || selectionSignal?.aborted) return false
      setSource({
        candles: item.candles.map(bar => ({ ...bar, time: bar.time as UTCTimestamp })),
        period: item.timeframe, offsetSeconds: 0, synthetic: false,
      })
      setPeriod(item.timeframe)
      setCoreDate(date)
      setSourceIdentity(item.source_sha256)
      setCoreSource(item)
      setPicked(null)
      setReplay(null)
      return true
    } catch {
      if (next === latestRequest.current && !selectionSignal?.aborted) setMessage("ارتباط با Core برقرار نشد.")
      return false
    } finally { if (next === latestRequest.current && !selectionSignal?.aborted) setLoading(false) }
  }, [accessToken])

  useEffect(() => {
    if (!isOwner) return
    const active = new AbortController()
    fetch("/v1/data/periods", {
      headers: accessToken ? { Authorization: "Bearer " + accessToken } : {},
      signal: AbortSignal.any([active.signal, AbortSignal.timeout(8000)]), cache: "no-store",
    }).then(async reply => {
      if (!reply.ok) return
      const listing = await reply.json() as components["schemas"]["ArchiveInventory"]
      if (active.signal.aborted) return
      setInventory(listing)
      if (latestRequest.current) return
      const dates = listing.native_h4_dates.length ? listing.native_h4_dates : listing.derived_m1_dates
      const selected = listing.native_h4_dates.length ? "xchief-h4-native" : "xchief-m1-derived"
      const frame = selected === "xchief-h4-native" ? "H4" : "M1"
      if (!dates.length) return
      setDataset(selected)
      setCoreDate(dates[0] ?? "")
      for (const date of dates.slice(0, 3)) {
        const before = latestRequest.current
        if (await loadSnapshot(date, selected, frame, active.signal)) break
        if (active.signal.aborted || latestRequest.current !== before + 1) break
      }
    }).catch(() => undefined)
    return () => active.abort()
  }, [isOwner, accessToken, loadSnapshot])

  const indexedDates = dataset === "xchief-h4-native" ? inventory?.native_h4_dates
    : dataset === "xchief-m1-derived" ? inventory?.derived_m1_dates : undefined

  async function loadCore() {
    if (!isOwner || !coreDate) return
    const frame = dataset === "xchief-h4-native" ? "H4" : dataset === "xchief-m1-derived" ? "M1" : period
    await loadSnapshot(coreDate, dataset, frame)
  }

  function showSynthetic() {
    latestRequest.current++
    setMessage("")
    setLoading(false)
    setPicked(null)
    setReplay(null)
    setMarks([])
    setPeriod(syntheticChart.period)
    setSourceIdentity("synthetic-v1")
    setCoreSource(null)
    setSource(syntheticChart)
  }

  const shown=bars[(replay??bars.length)-1]
  const displayPrice=(value:number)=>source.synthetic?value.toFixed(2):String(value)
  return (
    <section ref={section} className="chart price-chart" aria-labelledby="price-chart-title">
      <div className="chart-heading">
        <div>
          <h2 id="price-chart-title">نمودار کندلی</h2>
          <p>{!bars.length?"از Core یا فایل شخصی داده بخوانید. نرخ زنده در این صفحه فعال نیست.":source.synthetic ? "نمونهٔ مصنوعی" : nativeClock
            ? "ساعت بومی بروکر • UNVERIFIED_DST • استفادهٔ پژوهشی و بصری"
            : coreSource ? "نمودار تأییدشدهٔ Core، UTC" : "پیش‌نمایش فایل محلی، بدون تأیید DST"}</p>
          {coreSource?.quality === "H4_CLOSE_AND_VOLUME_MISMATCH" &&
            <p>در مقایسه با H4 بومی، اختلاف قیمت پایانی و تعداد Tick مشاهده شده است.</p>}
          {coreSource?.quality === "H4_PRICE_MATCH_M1_UNVERIFIED" &&
            <p>OHLC تجمیعی با H4 بومی مطابق است. تطبیق مستقل کندل‌های M1 با تاریخچهٔ خود بروکر باز است.</p>}
          {nativeClock && <details><summary>شناسهٔ نسخه و هش منابع</summary>
            <p dir="ltr">{sourceIdentity}</p>
            {coreSource.input_sha256?.map(hash => <p key={hash} dir="ltr">{hash}</p>)}
          </details>}
        </div>
        <div className="chart-fields">
          <button type="button" className="theme" onClick={() => api.current?.timeScale().fitContent()}>
            بازنشانی زوم
          </button>
          <button type="button" className="theme" onClick={() => void toggleFullScreen()}>
            {fullScreen ? "خروج از تمام‌صفحه" : "نمای تمام‌صفحه"}
          </button>
          {session?.role === "owner" && <button type="button" className="theme" onClick={downloadResearchChart}>
            خروجی تصویر پژوهشی
          </button>}
          {session && !source.synthetic && <button type="button" className="theme" onClick={showSynthetic}>
            نمایش نمونهٔ مصنوعی
          </button>}
          {session && !bars.length && source.synthetic && !loading && <button type="button" className="theme" onClick={showSynthetic}>
            نمایش نمونهٔ مصنوعی
          </button>}
        </div>
      </div>
      {session?.role === "owner" && <div className="chart-fields">
        <label>نماد Core<select dir="ltr"><option>XAUUSD.p</option></select></label>
        <label>مجموعهٔ داده<select value={dataset} onChange={event => {
          const selected = event.target.value as components["schemas"]["Dataset"]
          setDataset(selected)
          setCoreDate(selected === "xchief-h4-native" ? inventory?.native_h4_dates[0] ?? "" :
            selected === "xchief-m1-derived" ? inventory?.derived_m1_dates[0] ?? "" : "")
        }}>
          <option value="xchief-h4-native">xChief H4 بومی</option>
          <option value="xchief-m1-derived">xChief M1 بازسازی‌شده</option>
          <option value="reviewed">کندل‌های تأییدشدهٔ UTC</option>
        </select></label>
        {indexedDates?.length ? <label>روز موجود<select dir="ltr" value={coreDate}
          disabled={loading} onChange={event => setCoreDate(event.target.value)}>
          {indexedDates.map(day => <option key={day} value={day}>{day}</option>)}
        </select></label> : <label>{dataset === "reviewed" ? "تاریخ UTC" : "تاریخ طبق ساعت بروکر"}<input type="date" value={coreDate}
          onChange={event => setCoreDate(event.target.value)} /></label>}
        <button type="button" disabled={!coreDate || loading} onClick={() => void loadCore()}>خواندن نمودار از Core</button>
      </div>}
      <div className="chart-fields">
        <label>دورهٔ نمایش
          <select dir="ltr" value={period} disabled={nativeClock} onChange={event => {
            setReplay(null)
            setPicked(null)
            setPeriod(event.target.value as Period)
          }}>
            {(Object.keys(periods) as Period[]).map(name =>
              <option key={name} disabled={periods[name] < periods[source.period]}>{name}</option>)}
          </select>
        </label>
        {!nativeClock && <label>زمان نمایش
          <select value={zone} onChange={event => setZone(event.target.value)}>
            <option value="Asia/Tehran">تهران</option><option value="UTC">UTC</option>
          </select>
        </label>}
      </div>
      {session && !bars.length && <div className="chart-placeholder">
        <bdi>XAUUSD.p</bdi>
        <strong>نمودار آمادهٔ بارگذاری است</strong>
        <p>{session.role==="owner"?"تاریخ آرشیو را انتخاب کنید یا از پایین صفحه فایل خود را باز کنید.":"از پایین صفحه فایل کندل‌ها را انتخاب کنید."}</p>
      </div>}
      {shown && <div dir="ltr" className="ohlc"><strong>{source.synthetic?"SYNTHETIC":coreSource?"XAUUSD.p":"LOCAL"}</strong>
        <span>{period}</span><span>O {displayPrice(shown.open)}</span><span>H {displayPrice(shown.high)}</span>
        <span>L {displayPrice(shown.low)}</span><span>C {displayPrice(shown.close)}</span>
      </div>}
      <div ref={container} hidden={!!session && !bars.length} className="chart-surface" dir="ltr" data-testid="candlestick-chart" />
      <p data-testid="candle-summary">تعداد کندل‌ها <bdi dir="ltr">{bars.length}</bdi></p>
      <div className="chart-fields">
        <button type="button" disabled={!bars.length} onClick={() => {
          setReplay(replay === null ? 1 : null)
          setPicked(null)
        }}>{replay === null ? "شروع بازپخش فایل" : "خروج از بازپخش فایل"}</button>
        {replay !== null && <>
          <button type="button" disabled={replay <= 1} onClick={() => {
            setReplay(replay - 1)
            setPicked(null)
          }}>کندل قبلی فایل</button>
          <button type="button" disabled={replay >= bars.length} onClick={() => setReplay(replay + 1)}>
            کندل بعدی فایل
          </button>
          <output aria-label="تعداد کندل قابل مشاهده">{replay}</output>
        </>}
      </div>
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
      <AnnotationPanel key={sourceIdentity + period} picked={picked} synthetic={source.synthetic}
        sourceIdentity={sourceIdentity} session={session} offset={source.offsetSeconds} timeframe={period}
        displayMarks={setMarks} verifiedUtc={coreSource?.time_basis === "EXPLICIT_UTC"}
        dataset={nativeClock ? coreSource.dataset : undefined} />
    </section>
  )
}
