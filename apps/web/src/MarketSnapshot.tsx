import { useEffect, useState } from "react"
import type { components } from "./api-schema"

type Snapshot = components["schemas"]["MarketSnapshot"]
const usd = new Intl.NumberFormat("fa-IR", { maximumFractionDigits: 2, minimumFractionDigits: 2 })

export function MarketSnapshot({ token }: { token: string }) {
  const [snapshot, setSnapshot] = useState<Snapshot>()
  const [request, setRequest] = useState(0)
  const [state, setState] = useState<"loading" | "ready" | "error">("loading")
  useEffect(() => {
    const active = new AbortController()
    void fetch("/v1/workspace/market-snapshot", {
      headers: { Authorization: "Bearer " + token },
      cache: "no-store",
      signal: AbortSignal.any([active.signal, AbortSignal.timeout(6000)]),
    }).then(async response => {
      if (!response.ok) throw new Error("archive")
      const current = await response.json() as Snapshot
      if (!active.signal.aborted) {
        setSnapshot(current)
        setState("ready")
      }
    }).catch(() => { if (!active.signal.aborted) setState("error") })
    return () => active.abort()
  }, [request, token])

  const label = snapshot?.last_bar_label_s
  const price = snapshot?.close_usd
  const atr = snapshot?.atr14_sma_usd
  return <section className="chart market-snapshot" aria-labelledby="market-snapshot-title">
    <div className="chart-heading">
      <h2 id="market-snapshot-title">آخرین کندل بایگانی xChief</h2>
      <button className="theme" type="button" disabled={state === "loading"} onClick={() => {
        setState("loading")
        setSnapshot(undefined)
        setRequest(value => value + 1)
      }}>تازه‌سازی بایگانی</button>
    </div>
    {state === "loading" && <p role="status">در حال خواندن بایگانی…</p>}
    {state === "error" && <p role="alert">خواندن بایگانی ممکن نشد. دوباره تلاش کنید.</p>}
    {state === "ready" && label == null && <p role="status">هنوز کندل H4 در بایگانی ثبت نشده است.</p>}
    {state === "ready" && label != null && <dl className="reading-list">
      <div><dt>قیمت پایانی H4</dt><dd><bdi>{price == null ? "—" : usd.format(Number(price))} USD</bdi></dd></div>
      <div><dt>ATR(14) · میانگین ساده</dt><dd>{atr == null
        ? "برای محاسبه به ۱۵ کندل متوالی نیاز است."
        : <bdi>{usd.format(Number(atr))} USD</bdi>}</dd></div>
      <div><dt>زمان خام بروکر · DST تأییدنشده</dt>
        <dd><bdi>{new Date(label * 1000).toISOString().slice(0, 16).replace("T", " ")}</bdi></dd></div>
    </dl>}
  </section>
}
