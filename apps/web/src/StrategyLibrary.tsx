import { useState } from "react"
import { accountCall } from "./accountClient"
import type { components } from "./api-schema"

type Result = components["schemas"]["BaselineLibrary"]
const labels: Record<string, string> = { momentum: "مومنتوم", range_break: "شکست دامنه", mean_reversion: "بازگشت به میانگین", trend: "روند", volatility_break: "شکست نوسان", mtf_structure: "ساختار چندتایم‌فریمی", ensemble: "ترکیب قواعد" }
const number = new Intl.NumberFormat("fa-IR", { maximumFractionDigits: 4 })
const show = (value: string | number | null | undefined) => value == null ? "—" : number.format(Number(value))

export function StrategyLibrary({ token }: { token: string }) {
  const [result, receive] = useState<Result>()
  const [state, change] = useState<"idle" | "loading" | "ready" | "error">("idle")
  async function load() {
    change("loading")
    try {
      receive(await accountCall<Result>("/v1/workspace/baseline-library", "GET", undefined, token))
      change("ready")
    } catch { change("error") }
  }
  return <section className="chart" aria-labelledby="strategy-library">
    <h3 id="strategy-library">کتابخانهٔ استراتژی پژوهشی</h3>
    <p>نمونهٔ نمایشی · سه راهبرد مرجع و چهار کاندید پژوهشی با قواعد خروج و هزینهٔ مشترک مقایسه می‌شوند.</p>
    <button className="theme" type="button" disabled={state === "loading"} onClick={() => void load()}>
      {state === "loading" ? "در حال خواندن مقایسه…" : "مقایسهٔ راهبردهای مرجع"}
    </button>
    {state === "error" && <p role="alert">نتایج کتابخانه خوانده نشد. دوباره تلاش کنید.</p>}
    {state === "ready" && result && <>
      <p role="status">نامزد قابل ارتقا نیست. دادهٔ مستقل برای انتخاب راهبرد لازم است.</p>
      <div className="scroll-table"><table>
        <caption>مقایسهٔ مصنوعی با اصلاح هولم</caption>
        <thead><tr><th>راهبرد</th><th>فرصت</th><th>تسویه</th><th>خالص پژوهشی R</th><th>احتمال آزمون اصلاح‌شده</th></tr></thead>
        <tbody>{Object.entries(result.summaries).map(([id, summary]) => <tr key={id}>
          <th scope="row">{labels[id] ?? id}</th>
          <td>{show(summary.attempted_entries)}</td><td>{show(summary.settled)}</td>
          <td>{show(summary.net_r)}</td><td>{show(result.adjusted_tails[id])}</td>
        </tr>)}</tbody>
      </table></div>
    </>}
  </section>
}
