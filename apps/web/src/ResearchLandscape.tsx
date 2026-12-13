import { useState } from "react"
import { accountCall } from "./accountClient"
import type { components } from "./api-schema"

type Landscape = components["schemas"]["Landscape"]
const number = new Intl.NumberFormat("fa-IR", { maximumFractionDigits: 3 })

export function ResearchLandscape({ run, token }: { run: string; token: string }) {
  const [values, setValues] = useState<Landscape | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")
  async function load() {
    setBusy(true)
    setError("")
    try { setValues(await accountCall<Landscape>(`/v1/workspace/runs/${run}/landscape`, "GET", undefined, token)) }
    catch { setError("نقشهٔ حساسیت دریافت نشد.") }
    finally { setBusy(false) }
  }
  const labels = (value: string | null) => value === null ? "فاقد نتیجه" : number.format(Number(value))
  const pareto = values?.points.filter(point => values.pareto_indices.includes(point.index))
  return <section aria-label="نقشهٔ حساسیت پژوهش">
    <button type="button" disabled={busy} onClick={() => void load()}>بارگیری حساسیت و پارتو</button>
    {error && <p role="alert">{error}</p>}
    {values && <p role="status">{number.format(values.points.length)} از {number.format(values.expected)} ترکیب دارای شاهد · <bdi>{values.provenance}</bdi></p>}
    {!!values?.points.length && <details>
      <summary>حساسیت ATR به ضریب هدف</summary>
      <ul className="research-landscape" aria-label="بازده خالص مصنوعی ATR">
        {values.points.map(point => {
          const value = Number(point.atr_net_r)
          return <li key={point.index} data-score={point.atr_net_r === null ? "unknown" : value < 0 ? "negative" : value > 0 ? "positive" : "neutral"}>
            <span>ضریب {number.format(1 + point.index / 1000)}</span>
            <bdi>{labels(point.atr_net_r)}</bdi>
          </li>
        })}
      </ul>
    </details>}
    {!!pareto?.length && <details>
      <summary>جبههٔ پارتو بر اساس خالص R</summary>
      <table>
        <thead><tr><th scope="col">ضریب ATR</th><th scope="col">Fixed</th><th scope="col">ATR</th></tr></thead>
        <tbody>{pareto.map(point => <tr key={point.index}>
          <th scope="row">{number.format(1 + point.index / 1000)}</th>
          <td>{labels(point.fixed_net_r)}</td><td>{labels(point.atr_net_r)}</td>
        </tr>)}</tbody>
      </table>
    </details>}
  </section>
}
