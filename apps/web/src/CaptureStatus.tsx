import { Icon, type Glyph } from "./Visuals"
import { useEffect, useState } from "react"
import type { components } from "./api-schema"

type Capture = components["schemas"]["CaptureStatus"]
type Operations = components["schemas"]["OperationsHealth"]
const labels = {
  unavailable: "وضعیت ضبط در دسترس نیست", active: "ضبط و انتقال برقرار",
  degraded: "ضبط یا فضای ذخیره در وضعیت محدود", stale: "شاهد تازهٔ ضبط یا انتقال دریافت نشد",
}

const markets = {
  OPEN: "بازهٔ باز مستند بازار",
  CLOSED: "بازهٔ تعطیلی مستند بازار",
  UNKNOWN: "وضعیت تقویم بازار نامشخص است",
}

const reasons: Record<string, string> = {
  tick_label_divergence: "تاریخ تیک با زمان دریافت بیش از ۳۶ ساعت فاصله دارد. بازیابی تاریخچه یا اختلاف ساعت را بررسی کنید.",
  tick_label_missing: "برچسب زمانی تیک موجود نیست.",
  open_market_quiet: "در بازهٔ باز بازار، دستهٔ تازه‌ای حاوی تیک نرسیده است.",
  transfer_stale: "مهلت انتقال به Core گذشته است",
  capture_stale: "مهلت heartbeat ضبط گذشته است",
  disk_headroom_low: "فضای ذخیره کم است",
  disconnected: "اتصال ترمینال قطع است",
  permission_blocked: "کنترل مجوز ضبط را متوقف کرده است",
  projection_unavailable: "هیچ گزارش تازه‌ای از ضبط در دسترس نیست",
  invalid_projection: "قالب گزارش ضبط معتبر نیست",
}

const count = new Intl.NumberFormat("fa-IR")
function Metric({icon, label, value}:{icon:Glyph; label:string; value?:number|null}) {
  return <div><dt><Icon name={icon}/>{label}</dt><dd>{value == null ? "—" : count.format(value)}</dd></div>
}

function UtcStamp({value}:{value?:string|null}) {
  if (!value || Number.isNaN(Date.parse(value))) return <>—</>
  const iso = new Date(value).toISOString()
  return <time dir="ltr" dateTime={iso} title={value}>{iso.slice(0,10)} <b>{iso.slice(11,23)}</b></time>
}

function BrokerLabel({value}:{value?:number|null}) {
  if (value == null || !Number.isSafeInteger(value) || value <= 0 || value > 8.64e15) return <>—</>
  const iso = new Date(value).toISOString()
  return <bdi dir="ltr" title={String(value)}>{iso.slice(0,23).replace("T"," ")}</bdi>
}

export function CaptureStatus({ live, token, queueAllowed, onChange }: {
  live: boolean; token: string; queueAllowed: boolean; onChange?: (v:Capture)=>void;
}) {
  const [capture, setCapture] = useState<Capture>({ status: "unavailable", recent_quote:false, reasons: [], tick_flow:"UNKNOWN",market:"UNKNOWN" })
  const [queue, setQueue] = useState<Operations["queue"]>(null)
  const [queueState, setQueueState] = useState<"idle" | "loading" | "ready" | "unavailable">("idle")
  const headers: HeadersInit = token ? { Authorization: "Bearer " + token } : {}

  async function loadQueue() {
    setQueueState("loading")
    try {
      const response = await fetch("/v1/operations/health", { headers, cache: "no-store", signal: AbortSignal.timeout(6000) })
      if (!response.ok) throw new Error("operations")
      const data = await response.json() as Operations
      setQueue(data.queue)
      setQueueState(data.queue ? "ready" : "unavailable")
    } catch {
      setQueue(null)
      setQueueState("unavailable")
    }
  }
  useEffect(() => {
    let active = true
    let generation=0
    let received=-Infinity
    function validate(value:Capture){
      if(!value || !Object.prototype.hasOwnProperty.call(labels,value.status) || !Array.isArray(value.reasons)) throw new Error("capture format")
      return value
    }
    async function refresh() {
      const current=++generation
      try {
        const reply = await fetch("/v1/capture-status", {
          headers: token ? { Authorization: "Bearer " + token } : {},
          signal: AbortSignal.timeout(6000), cache: "no-store",
        })
        if (reply.status === 401 || reply.status === 403) {
          if (active && generation===current) setCapture({status:"unavailable",recent_quote:false,reasons:[],tick_flow:"UNKNOWN",market:"UNKNOWN"})
          return
        }
        if (!reply.ok) throw new Error("capture status")
        const value: Capture = await reply.json()
        if (active && generation===current) setCapture(validate(value))
      } catch {
        if (active && generation===current) setCapture(previous=>({
          status:"unavailable", recent_quote:false, quote:previous.quote, reasons:[], tick_flow:"UNKNOWN",market:"UNKNOWN"
        }))
      }
    }
    void refresh()
    // A connected socket can fall silent without a close frame.
    const timer=setInterval(()=>{if(performance.now()-received>=20000)void refresh()},15000)
    const socket = live && location.protocol === "https:"
      ? new WebSocket(`wss://${location.host}/v1/live/capture-status`) : null
    if (socket) {
      socket.onmessage = event => {
        if (!active) return
        try{
          const next=validate(JSON.parse(event.data))
          received=performance.now()
          generation++
          setCapture(next)
        }catch{
          received=-Infinity
          socket.close()
        }
      }
      socket.onclose = () => {
        received=-Infinity
        if(active)void refresh()
      }
    }
    return () => { active = false; clearInterval(timer); socket?.close() }
  }, [live, token])
  useEffect(()=>{onChange?.(capture)},[capture,onChange])
  const observed = capture.observation
  return (
    <section className="capture-panel" aria-labelledby="capture-title">
      <dl className="metrics">
        <Metric icon="storage" label="ردیف خام با همپوشانی" value={observed?.observed_rows_with_overlap}/>
        <Metric icon="stack" label="دسته‌های منتقل‌شده" value={observed?.replicated_batches}/>
        <Metric icon="warning" label="پنجره‌های نیازمند بررسی" value={observed?.unverified_windows}/>
      </dl>
      <div className="capture-grid">
      <section className="chart capture-state">
      <div className="chart-heading">
        <h2 id="capture-title">ضبط و انتقال تیک</h2>
        <span className="stream-flag" data-stream={capture.status}>{labels[capture.status]}</span>
      </div>
      <p>{capture.tick_flow==="RECENT_BATCH"?"دستهٔ تیک به‌تازگی دریافت شده است. زمان بازار جداگانه بررسی می‌شود.":
        capture.tick_flow==="EXPECTED_PAUSE"?"وقفهٔ دریافت تیک در این بازه انتظار می‌رود.":capture.tick_flow==="QUIET"?"دریافت تیک نیازمند بررسی است.":
        "وضعیت جریان تیک نامشخص است. اتصال به‌تنهایی دریافت قیمت را ثابت نمی‌کند."}</p>
      {!!capture.reasons?.length && <ul>
        {capture.reasons.map(reason => <li key={reason}>{reasons[reason] ?? "وضعیت ضبط نیازمند بررسی است"}</li>)}
      </ul>}
      <dl className="reading-list">
        <div><dt>تقویم بازار</dt><dd>{markets[capture.market]}</dd></div>
        <div><dt>دریافت آخرین دستهٔ تیک در Windows <bdi>(UTC)</bdi></dt><dd><UtcStamp value={observed?.last_tick_batch_receipt_utc}/></dd></div>
        <div><dt>آخرین انتقال به Core <bdi>(UTC)</bdi></dt><dd><UtcStamp value={observed?.transfer_utc}/></dd></div>
        <div><dt>آخرین نبض ضبط <bdi>(UTC)</bdi></dt><dd><UtcStamp value={observed?.capture_utc}/></dd></div>
      </dl>
      </section>
      <section className="chart">
        <div className="chart-heading"><h2>زمان و فضای ذخیره</h2><Icon name="time"/></div>
        <dl className="reading-list">
          <div><dt>آفست ساعت بروکر</dt><dd className="unverified">تأییدنشده (DST)</dd></div>
          <div><dt>آخرین تیک، ساعت خام بروکر</dt><dd><BrokerLabel value={observed?.last_tick_server_msc}/></dd></div>
          <div><dt>آخرین مظنهٔ ترمینال، ساعت خام بروکر</dt><dd><BrokerLabel value={observed?.terminal_quote_label_ms}/></dd></div>
          <div><dt>فضای آزاد Core</dt><dd dir="ltr">{observed?.core_free_bytes==null?"—":(observed.core_free_bytes/2**30).toFixed(1)+" GiB"}</dd></div>
          <div><dt>فضای آزاد Windows</dt><dd dir="ltr">{observed?.windows_free_bytes==null?"—":(observed.windows_free_bytes/2**30).toFixed(1)+" GiB"}</dd></div>
        </dl>
      </section>
      </div>
      <details className="capture-details"><summary>جزئیات فنی ضبط و همگام‌سازی</summary>
      {observed ? <dl className="reading-list">
        <div><dt>مسیر آخرین مشاهده</dt><dd>{observed.observation_lane==="recent"?"دریافت اخیر هم‌زمان با جبران تاریخچه":observed.observation_lane==="contiguous"?"دریافت پیوسته":"نامشخص"}</dd></div>
        <div><dt>شروع درخواست ضبط <bdi>(UTC)</bdi></dt><dd><UtcStamp value={observed.capture_started_utc}/></dd></div>
        <div><dt>آخرین تیک، برچسب خام سرور (ms)</dt><dd><bdi>{observed.last_tick_server_msc??"—"}</bdi></dd></div>
        <div><dt>اختلاف ساعت Windows و Core</dt><dd>{observed.windows_minus_core_ms && capture.status!=="stale"
          ? <bdi dir="ltr">[{observed.windows_minus_core_ms.join(", ")}] ms</bdi>:"اندازه‌گیری تازه نداریم"}</dd></div>
      </dl> : <p>گزارش ضبط در دسترس نیست.</p>}
      </details>
      {queueAllowed && <div>
        <button className="theme" type="button" disabled={queueState === "loading"} onClick={() => void loadQueue()}>
          بررسی صف عملیاتی
        </button>
        {queueState === "ready" && queue && <p role="status">
          {queue.due === 0 ? "صف آمادهٔ پردازش خالی است." :
            `${queue.due} پیام آمادهٔ پردازش · قدیمی‌ترین ${Math.round(queue.oldest_due_age_seconds)} ثانیه`}
        </p>}
        {queueState === "unavailable" && <p role="alert">وضعیت صف عملیاتی در دسترس نیست.</p>}
      </div>}
    </section>
  )
}
