import { useState } from "react"
import type { FormEvent } from "react"
import type { components } from "./api-schema"

export function DataCenter({ token }: { token: string }) {
  const [rows, setRows] = useState<components["schemas"]["ChunkPage"] | null>(null)
  const [message, setMessage] = useState("")
  const [busy, setBusy] = useState(false)
  const [query, setQuery] = useState<{ year: string; month: string } | null>(null)

  async function load(year: string, month: string, page: number) {
    setBusy(true)
    setRows(null)
    setMessage("")
    const params = new URLSearchParams({ year, month, page: String(page) })
    try {
      const response = await fetch("/v1/data/chunks?" + params, {
        headers: { Authorization: "Bearer " + token }, cache: "no-store",
        signal: AbortSignal.timeout(8000),
      })
      if (response.status === 503) setMessage("دریاچهٔ دادهٔ تأییدشده برای این محیط تنظیم نشده است.")
      else if (response.status === 403) setMessage("برای مشاهدهٔ تاریخچه دوباره وارد شوید.")
      else if (!response.ok) setMessage("خواندن فرادادهٔ تاریخچه ناموفق بود.")
      else {
        setRows(await response.json())
        setQuery({ year, month })
      }
    } catch {
      setMessage("سرویس تاریخچه در دسترس نیست.")
    } finally { setBusy(false) }
  }

  function search(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    void load(String(form.get("year")), String(form.get("month")), 1)
  }

  return <section className="chart" aria-labelledby="data-title">
    <h2 id="data-title">مرکز داده</h2>
    <form className="chart-fields" onSubmit={search}>
      <label>سال میلادی<input name="year" type="number" min={1970} max={9999} required /></label>
      <label>ماه میلادی<input name="month" type="number" min={1} max={12} required /></label>
      <button type="submit" disabled={busy}>خواندن فرادادهٔ تاریخچه</button>
    </form>
    {busy && <p role="status">در حال بررسی فراداده</p>}
    {message && <p role="alert">{message}</p>}
    {rows && <>
      <p>ردیف‌های این صفحه {rows.page_coverage.rows} · بسته‌های ردشده {rows.rejected_chunks}</p>
      {rows.chunks.length ? <div className="scroll-table"><table>
        <caption>قطعات معتبر در این صفحه</caption>
        <thead><tr><th scope="col">منبع</th><th scope="col">لایه</th><th scope="col">ردیف</th><th scope="col">کیفیت</th></tr></thead>
        <tbody>{rows.chunks.map(chunk => <tr key={chunk.chunk_id}>
          <th scope="row"><bdi>{chunk.feed_id} · {chunk.origin}</bdi></th>
          <td>{chunk.tier ?? "—"}</td><td>{chunk.rows}</td>
          <td>{chunk.quality_flags.join("، ") || "—"} · {chunk.gaps.length} شکاف اعلام‌شده</td>
        </tr>)}</tbody>
      </table></div> : <p>قطعه‌ای در این صفحه پیدا نشد.</p>}
      <div className="chart-fields">
        <button type="button" disabled={!query || rows.page < 2}
          onClick={() => query && void load(query.year, query.month, rows.page - 1)}>صفحهٔ قبل</button>
        <button type="button" disabled={!query || !rows.has_more}
          onClick={() => query && void load(query.year, query.month, rows.page + 1)}>صفحهٔ بعد</button>
      </div>
    </>}
  </section>
}
