import { useEffect, useRef, useState } from "react"
import type { FormEvent, MouseEvent } from "react"
import { accountCall } from "./accountClient"
import type { components } from "./api-schema"

type Version = components["schemas"]["Version"]
type Report = components["schemas"]["OwnerStudyReport"]
type Parameters = components["schemas"]["OwnerStudy-Input"]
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
  return <section aria-label="بک‌تست سه‌پرتفویی">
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

export function OwnerBacktestResult({ report }: { report: Report }) {
  function printReport(event: MouseEvent<HTMLButtonElement>) {
    const report = event.currentTarget.closest("section")
    const closed = [...(report?.querySelectorAll<HTMLDetailsElement>("details:not([open])") ?? [])]
    closed.forEach(item => { item.open = true })
    document.body.classList.add("owner-study-printing")
    try { window.print() }
    finally {
      document.body.classList.remove("owner-study-printing")
      closed.forEach(item => { item.open = false })
    }
  }
  return <section className="owner-study-report" aria-label="نتیجهٔ بک‌تست سه‌پرتفویی">
    <h3>نتیجهٔ بک‌تست سه‌پرتفویی</h3>
    <button className="owner-study-print-control" type="button" onClick={printReport}>چاپ یا ذخیرهٔ PDF</button>
    <p>دادهٔ مصنوعی · هزینهٔ فرضی · سرمایه <bdi>{show(report.parameters.capital)}</bdi> USD</p>
    <div className="scroll-table"><table>
      <thead><tr><th>پرتفوی</th><th>بسته</th><th>برد</th><th>باخت</th><th>درصد برد</th>
        <th>خالص</th><th>ضریب سود</th><th>امید ریاضی</th><th>افت مانده</th><th>هزینه</th><th>اشغال</th></tr></thead>
      <tbody>{report.portfolios.map(row => <tr key={row.variant}>
        <th scope="row"><bdi>{row.variant}</bdi></th><td>{show(row.settled)}</td>
        <td>{show(row.wins)}</td><td>{show(row.losses)}</td>
        <td>{row.win_rate == null ? "—" : show(Number(row.win_rate) * 100)}</td>
        <td>{show(row.net_profit)}</td><td>{show(row.profit_factor)}</td><td>{show(row.expectancy)}</td>
        <td>{show(row.max_realized_drawdown)}</td><td>{show(row.total_cost)}</td><td>{show(row.busy)}</td>
      </tr>)}</tbody>
    </table></div>
    {report.portfolios.map(row => <details key={row.variant}><summary>دفتر معاملات <bdi>{row.variant}</bdi></summary>
      <p>میانگین حرکت مساعد {show(row.mean_mfe_ticks)} و نامساعد {show(row.mean_mae_ticks)} تیک. زمان نگهداری {show(row.mean_holding_seconds)} ثانیه.</p>
      <p>ناخالص {show(row.gross_pnl)} · نسبت برد به باخت {show(row.realized_rr)} · دنبالهٔ برد {show(row.longest_winning_streak)} · دنبالهٔ باخت {show(row.longest_losing_streak)}</p>
      <p>اسپرد {show(row.cost_components.spread)} · کمیسیون {show(row.cost_components.commission)} · لغزش {show(row.cost_components.slippage)} · اعتبار سوآپ {show(row.cost_components.swap_credit)}</p>
      <div className="scroll-table"><table>
        <thead><tr><th>فرصت</th><th>خروجی</th><th>ورود (تیک)</th><th>حد ضرر</th><th>هدف</th><th>خروج (تیک)</th><th>خالص USD</th></tr></thead>
        <tbody>{row.trades.map(item => <tr key={item.breakout_id}>
          <th scope="row"><bdi>{item.breakout_id}</bdi></th><td><bdi>{item.reason}</bdi></td>
          <td>{show(item.fill_ticks)}</td><td>{show(item.stop_ticks)}</td><td>{show(item.target_ticks)}</td>
          <td>{show(item.exit_ticks)}</td><td>{show(item.net_cash)}</td>
        </tr>)}</tbody>
      </table></div>
      {row.balance.length > 0 && <details><summary>مانده و افت پس از هر تسویه</summary>
        <SettledCurve points={row.balance} />
        <div className="scroll-table"><table>
          <thead><tr><th>زمان مصنوعی UTC</th><th>مانده USD</th><th>افت USD</th></tr></thead>
          <tbody>{row.balance.map((point, index) => <tr key={index}>
            <th scope="row"><bdi>{point.at}</bdi></th><td>{show(point.balance)}</td><td>{show(point.drawdown)}</td>
          </tr>)}</tbody>
        </table></div>
      </details>}
    </details>)}
    <p>شارپ، سورتینو، کالمار و ارزش روز پرتفوی برای این نمونه محاسبه نمی‌شوند. سری پیوستهٔ ارزش پرتفوی در دسترس نیست.</p>
  </section>
}
