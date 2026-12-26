import type { FormEvent } from "react"
import type { components } from "./api-schema"

type Version = components["schemas"]["Version"]
type Report = components["schemas"]["OwnerStudyReport"]
type Parameters = components["schemas"]["OwnerStudy-Input"]
const fmt = new Intl.NumberFormat("fa-IR", { maximumFractionDigits: 3 })
const show = (value: string | number | null | undefined) =>
  value == null ? "—" : fmt.format(Number(value))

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
  return <section aria-label="نتیجهٔ بک‌تست سه‌پرتفویی">
    <h3>نتیجهٔ بک‌تست سه‌پرتفویی</h3>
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
      <div className="scroll-table"><table>
        <thead><tr><th>فرصت</th><th>خروجی</th><th>ورود (تیک)</th><th>خروج (تیک)</th><th>خالص USD</th></tr></thead>
        <tbody>{row.trades.map(item => <tr key={item.breakout_id}>
          <th scope="row"><bdi>{item.breakout_id}</bdi></th><td><bdi>{item.reason}</bdi></td>
          <td>{show(item.fill_ticks)}</td><td>{show(item.exit_ticks)}</td><td>{show(item.net_cash)}</td>
        </tr>)}</tbody>
      </table></div>
    </details>)}
    <p>شارپ، سورتینو، کالمار و ارزش روز پرتفوی برای این نمونه محاسبه نمی‌شوند. سری پیوستهٔ ارزش پرتفوی در دسترس نیست.</p>
  </section>
}
