import { useEffect, useState } from "react"
import type { components } from "./api-schema"

type Capture = components["schemas"]["CaptureStatus"]
const labels = {
  unavailable: "وضعیت ضبط در دسترس نیست", active: "ضبط و انتقال برقرار",
  degraded: "ضبط یا فضای ذخیره در وضعیت محدود", stale: "شاهد تازهٔ ضبط یا انتقال دریافت نشد",
}

export function CaptureStatus({ live }: { live: boolean }) {
  const [capture, setCapture] = useState<Capture>({ status: "unavailable", reasons: [] })
  useEffect(() => {
    let active = true
    async function refresh() {
      try {
        const reply = await fetch("/v1/capture-status", { signal: AbortSignal.timeout(6000) })
        if (!reply.ok) throw new Error("capture status")
        const value: Capture = await reply.json()
        if (active) setCapture(value)
      } catch {
        if (active) setCapture({ status: "unavailable", reasons: [] })
      }
    }
    void refresh()
    let timer: ReturnType<typeof setInterval> | undefined = setInterval(refresh, 15000)
    const socket = live && location.protocol === "https:"
      ? new WebSocket(`wss://${location.host}/v1/live/capture-status`) : null
    if (socket) {
      socket.onmessage = event => {
        if (!active) return
        clearInterval(timer)
        timer = undefined
        setCapture(JSON.parse(event.data) as Capture)
      }
      socket.onclose = () => {
        if (active && timer === undefined) {
          void refresh()
          timer = setInterval(refresh, 15000)
        }
      }
    }
    return () => { active = false; clearInterval(timer); socket?.close() }
  }, [live])
  const observed = capture.observation
  return (
    <section className="chart" aria-labelledby="capture-title">
      <h2 id="capture-title">ضبط و انتقال تیک</h2>
      <p>{labels[capture.status]}</p>
      {observed && (
        <dl className="facts">
          <div><dt>ردیف خام با همپوشانی</dt><dd><bdi>{observed.observed_rows_with_overlap}</bdi></dd></div>
          <div><dt>آخرین تیک، برچسب خام سرور (ms)</dt><dd><bdi>{observed.last_tick_server_msc ?? "—"}</bdi></dd></div>
          <div><dt>پنجره‌های نیازمند بررسی</dt><dd><bdi>{observed.unverified_windows}</bdi></dd></div>
          <div><dt>آخرین دریافت دستهٔ تیک</dt><dd><bdi>{observed.last_tick_batch_receipt_utc ?? "—"}</bdi></dd></div>
          <div><dt>آخرین انتقال به Core</dt><dd><bdi>{observed.transfer_utc ?? "—"}</bdi></dd></div>
          <div><dt>زمان بروکر</dt><dd>تأییدنشده (DST)</dd></div>
        </dl>
      )}
    </section>
  )
}
