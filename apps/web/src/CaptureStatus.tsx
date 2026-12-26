import { useEffect, useState } from "react"
import type { components } from "./api-schema"

type Capture = components["schemas"]["CaptureStatus"]
type Operations = components["schemas"]["OperationsHealth"]
const labels = {
  unavailable: "وضعیت ضبط در دسترس نیست", active: "ضبط و انتقال برقرار",
  degraded: "ضبط یا فضای ذخیره در وضعیت محدود", stale: "شاهد تازهٔ ضبط یا انتقال دریافت نشد",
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

export function CaptureStatus({ live, token, queueAllowed, onChange }: {
  live: boolean; token: string; queueAllowed: boolean; onChange?: (v:Capture)=>void;
}) {
  const [capture, setCapture] = useState<Capture>({ status: "unavailable", reasons: [], tick_flow:"UNKNOWN",market:"UNKNOWN" })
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
        if (!reply.ok) throw new Error("capture status")
        const value: Capture = await reply.json()
        if (active && generation===current) setCapture(validate(value))
      } catch {
        if (active && generation===current) setCapture({ status: "unavailable", reasons: [], tick_flow:"UNKNOWN",market:"UNKNOWN" })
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
    <section className="chart" aria-labelledby="capture-title">
      <h2 id="capture-title">ضبط و انتقال تیک</h2>
      <p>{labels[capture.status]}</p>
      <p>{capture.tick_flow==="RECENT_BATCH"?"دستهٔ تیک به‌تازگی دریافت شده است. زمان بازار جداگانه بررسی می‌شود.":
        capture.tick_flow==="EXPECTED_PAUSE"?"بازهٔ تعطیلی مستند بازار":capture.tick_flow==="QUIET"?"دریافت تیک نیازمند بررسی است.":
        "وضعیت جریان تیک نامشخص است. اتصال به‌تنهایی دریافت قیمت را ثابت نمی‌کند."}</p>
      {!!capture.reasons?.length && <ul>
        {capture.reasons.map(reason => <li key={reason}>{reasons[reason] ?? "وضعیت ضبط نیازمند بررسی است"}</li>)}
      </ul>}
      {observed && (
        <dl className="facts">
          <div><dt>ردیف خام با همپوشانی</dt><dd><bdi>{observed.observed_rows_with_overlap}</bdi></dd></div>
          <div><dt>مسیر آخرین مشاهده</dt><dd>{observed.observation_lane==="recent"?"دریافت اخیر هم‌زمان با جبران تاریخچه":observed.observation_lane==="contiguous"?"دریافت پیوسته":"نامشخص"}</dd></div>
          <div><dt>زمان آخرین مظنه در ترمینال، برچسب بروکر</dt><dd><bdi dir="ltr">{observed.terminal_quote_label_ms && observed.terminal_quote_label_ms<8.64e15?new Date(observed.terminal_quote_label_ms).toISOString().slice(0,-1).replace("T"," "):"—"}</bdi></dd></div>
          <div><dt>شروع درخواست ضبط (UTC)</dt><dd><bdi>{observed.capture_started_utc ?? "—"}</bdi></dd></div>
          <div><dt>آخرین تیک، برچسب خام سرور (ms)</dt><dd><bdi>{observed.last_tick_server_msc ?? "—"}</bdi></dd></div>
          <div><dt>پنجره‌های نیازمند بررسی</dt><dd><bdi>{observed.unverified_windows}</bdi></dd></div>
          <div><dt>آخرین دریافت دستهٔ تیک در Windows (UTC)</dt><dd><bdi>{observed.last_tick_batch_receipt_utc ?? "—"}</bdi></dd></div>
          <div><dt>آخرین انتقال به Core (UTC)</dt><dd><bdi>{observed.transfer_utc ?? "—"}</bdi></dd></div>
          <div><dt>آخرین heartbeat ضبط</dt><dd><bdi>{observed.capture_utc ?? "—"}</bdi></dd></div>
          <div><dt>دسته‌های منتقل‌شده</dt><dd>{observed.replicated_batches}</dd></div>
          <div><dt>فضای آزاد Core</dt><dd dir="ltr">{(observed.core_free_bytes/2**30).toFixed(1)} GiB</dd></div>
          <div><dt>فضای آزاد Windows</dt><dd dir="ltr">{observed.windows_free_bytes==null?"—":(observed.windows_free_bytes/2**30).toFixed(1)+" GiB"}</dd></div>
          <div><dt>اختلاف ساعت Windows و Core</dt><dd>{observed.windows_minus_core_ms && capture.status!=="stale"
            ? <bdi dir="ltr">[{observed.windows_minus_core_ms.join(", ")}] ms</bdi>:"اندازه‌گیری تازه نداریم"}</dd></div>
          <div><dt>زمان بروکر</dt><dd>تأییدنشده (DST)</dd></div>
        </dl>
      )}
      {queueAllowed && <div>
        <button type="button" disabled={queueState === "loading"} onClick={() => void loadQueue()}>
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
