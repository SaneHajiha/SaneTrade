import { useState } from "react"
import type { FormEvent } from "react"
import type { components } from "./api-schema"

type ResearchCoverage = components["schemas"]["ResearchCoverage"]

function ArchiveCalendar({ coverage }: {coverage: ResearchCoverage[]}) {
  const h4 = coverage.find(item => item.timeframe === "H4")
  const m1 = coverage.find(item => item.timeframe === "M1")
  const minutes = new Map((m1?.days ?? []).map(day => [day.day, day]))
  function display(day: ResearchCoverage["days"][number] | undefined) {
    if (!day || day.status === "MISSING") return "موجود نیست"
    if (day.status === "REJECTED") return "رد اعتبارسنجی"
    return day.missing_slots
      ? `${day.candles} کندل، ${day.missing_slots} فاصلهٔ داخلی`
      : `${day.candles} کندل`
  }
  return <section aria-label="تقویم کیفیت داده">
    <p>تاریخ‌ها برچسب تقویمی بروکرند. نبود فایل در این تقویم علت تعطیلی بازار یا وقفهٔ ضبط را تعیین نمی‌کند.</p>
    <div className="scroll-table"><table>
      <caption>پوشش روزانهٔ آرشیو پژوهشی</caption>
      <thead><tr><th scope="col">روز</th><th scope="col">H4 بومی</th><th scope="col">M1 مشتق‌شده</th>
        <th scope="col">H1 و Tick اجرایی</th><th scope="col">DST و آمادگی اجرای مالی</th></tr></thead>
      <tbody>{(h4?.days ?? []).map(day => <tr key={day.day}>
        <th scope="row"><bdi>{day.day}</bdi></th>
        <td>{display(day)}</td><td>{display(minutes.get(day.day))}</td>
        <td>در این کاتالوگ بررسی نشده</td>
        <td>{day.status === "MISSING" ? "ساختار H4 موجود نیست" :
          day.status === "REJECTED" ? "ساختار H4 اعتبارسنجی نشد" :
          "UNVERIFIED_DST · نیازمند شاهد UTC و M1/Bid/Ask"}</td>
      </tr>)}</tbody>
    </table></div>
  </section>
}

export function DataCenter({ token, owner = false }: { token: string; owner?: boolean }) {
  const [rows, setRows] = useState<components["schemas"]["ChunkPage"] | null>(null)
  const [research, setResearch] = useState<components["schemas"]["ResearchCoverage"][] | null>(null)
  const [message, setMessage] = useState("")
  const [busy, setBusy] = useState(false)
  const [query, setQuery] = useState<{ year: string; month: string } | null>(null)

  async function load(year: string, month: string, page: number, catalog = false) {
    setBusy(true)
    setRows(null)
    setResearch(null)
    setMessage("")
    const params = new URLSearchParams({ year, month, page: String(page) })
    try {
      const path = catalog ? "/v1/data/research-catalog?" : "/v1/data/chunks?"
      const response = await fetch(path + params, {
        headers: { Authorization: "Bearer " + token }, cache: "no-store",
        signal: AbortSignal.timeout(8000),
      })
      if (response.status === 503) setMessage(catalog ? "آرشیو پژوهشی تنظیم نشده است."
        : "دریاچهٔ دادهٔ تأییدشده برای این محیط تنظیم نشده است.")
      else if (response.status === 403) setMessage("برای مشاهدهٔ تاریخچه دوباره وارد شوید.")
      else if (!response.ok) setMessage("خواندن فرادادهٔ تاریخچه ناموفق بود.")
      else if (catalog) setResearch(await response.json())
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
    const submitter = (event.nativeEvent as SubmitEvent).submitter
    void load(String(form.get("year")), String(form.get("month")), 1, submitter?.getAttribute("value") === "research")
  }

  return <section className="chart" aria-labelledby="data-title">
    <h2 id="data-title">مرکز داده</h2>
    <details>
      <summary>وضعیت مقایسهٔ بروکرها</summary>
      <dl className="facts">
        <div><dt>xChief</dt><dd>منبع فعلی ضبط طلا · ساعت تاریخی در انتظار تأیید DST</dd></div>
        <div><dt>Errante</dt><dd>فاقد دادهٔ قابل مقایسه · در انتظار احراز دسترسی و مجوز تاریخچه</dd></div>
      </dl>
      <p>خروجی‌های مقایسه پس از احراز بازهٔ مشترک و هزینهٔ هر دو حساب تهیه می‌شوند.</p>
    </details>
    <form className="chart-fields" onSubmit={search}>
      <label>سال میلادی<input name="year" type="number" min={1970} max={9999} required /></label>
      <label>ماه میلادی<input name="month" type="number" min={1} max={12} required /></label>
      <button type="submit" disabled={busy}>خواندن فرادادهٔ تاریخچه</button>
      {owner && <button type="submit" value="research" disabled={busy}>وارسی آرشیو پژوهشی xChief</button>}
    </form>
    {busy && <p role="status">در حال بررسی فراداده</p>}
    {message && <p role="alert">{message}</p>}
    {research && <><div className="scroll-table"><table>
      <caption>دادهٔ پژوهشی · <bdi>RESEARCH_UNVERIFIED · UNVERIFIED_DST</bdi></caption>
      <thead><tr><th>مجموعه</th><th>روزهای دارای داده به ساعت بروکر</th><th>ردشده</th><th>کندل</th><th>فاصلهٔ داخل پرونده</th></tr></thead>
      <tbody>{research.map(item => <tr key={item.dataset}>
        <th scope="row"><bdi>{item.dataset}</bdi></th><td>{item.valid_snapshots ?
          <details><summary>{item.valid_snapshots} روز ثبت‌شده</summary><bdi>{item.snapshot_days.join("، ")}</bdi></details> : "روز قابل استفاده یافت نشد"}</td>
        <td>{item.rejected_snapshots}</td><td>{item.candles}</td><td>{item.missing_slots_inside_snapshots}</td>
      </tr>)}</tbody>
    </table></div><ArchiveCalendar coverage={research}/></>}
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
