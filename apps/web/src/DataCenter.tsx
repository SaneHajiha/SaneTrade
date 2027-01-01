import { useEffect, useRef, useState } from "react"
import type { components } from "./api-schema"

type ResearchCoverage = components["schemas"]["ResearchCoverage"]
type Inventory = components["schemas"]["ArchiveInventory"]
type Month = components["schemas"]["ArchiveMonth"]
type Source = "research" | "canonical"
const periodLabel = new Intl.DateTimeFormat("fa-IR-u-ca-gregory", {month: "long", year: "numeric", timeZone: "UTC"})
const monthKey = (m: Month) => String(m.year) + "-" + String(m.month).padStart(2, "0")

function visiblePeriods(data: Inventory, source: Source) {
  // Epoch labels in imported metadata are not usable xChief research dates.
  return data.months.filter(m => m.year > 1970 && (source === "research"
    ? m.h4_days_indexed || m.m1_days_indexed : m.canonical_manifests))
}


function ArchiveCalendar({ coverage }: {coverage: ResearchCoverage[]}) {
  const h4 = coverage.find(item => item.timeframe === "H4")
  const m1 = coverage.find(item => item.timeframe === "M1")
  const minutes = new Map((m1?.days ?? []).map(day => [day.day, day]))
  function display(day: ResearchCoverage["days"][number] | undefined) {
    if (!day || day.status === "MISSING") return "موجود نیست"
    if (day.status === "MARKET_CLOSED") return "تعطیلی اعلام‌شدهٔ بازار"
    if (day.status === "REJECTED") return "رد اعتبارسنجی"
    return day.missing_slots
      ? `${day.candles} کندل، ${day.missing_slots} فاصلهٔ داخلی`
      : `${day.candles} کندل`
  }
  return <section aria-label="تقویم کیفیت داده">
    <p>تاریخ‌ها برچسب تقویمی بروکرند. تعطیلی‌های مستند از روزهای فاقد فایل تفکیک شده‌اند.</p>
    <div className="scroll-table"><table>
      <caption>پوشش روزانهٔ آرشیو پژوهشی</caption>
      <thead><tr><th scope="col">روز</th><th scope="col">H4 بومی</th><th scope="col">M1 مشتق‌شده</th>
        <th scope="col">H1 و Tick اجرایی</th><th scope="col">DST و آمادگی اجرای مالی</th></tr></thead>
      <tbody>{(h4?.days ?? []).map(day => <tr key={day.day}>
        <th scope="row"><bdi>{day.day}</bdi>{day.closure_source && <> · <a href={day.closure_source} target="_blank" rel="noreferrer">اطلاعیهٔ بروکر</a></>}</th>
        <td>{display(day)}</td><td>{display(minutes.get(day.day))}</td>
        <td>در این کاتالوگ بررسی نشده</td>
        <td>{day.status === "MARKET_CLOSED" ? "معامله طبق اطلاعیه بسته بود" : day.status === "MISSING" ? "ساختار H4 موجود نیست" :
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
  const [inventory, setInventory] = useState<Inventory>()
  const [source, setSource] = useState<Source>(owner ? "research" : "canonical")
  const [query, setQuery] = useState<Month>()
  const [listing, setListing] = useState(true)
  const [attempt, setAttempt] = useState(0)
  const request = useRef<AbortController | null>(null)

  async function load(month: Month, page: number, picked: Source) {
    request.current?.abort()
    const active = new AbortController()
    request.current = active
    setBusy(true)
    setRows(null)
    setResearch(null)
    setMessage("")
    const params = new URLSearchParams({ year: String(month.year), month: String(month.month), page: String(page) })
    try {
      const path = picked === "research" ? "/v1/data/research-catalog?" : "/v1/data/chunks?"
      const response = await fetch(path + params, {
        headers: token ? { Authorization: "Bearer " + token } : {}, cache: "no-store",
        signal: AbortSignal.any([active.signal, AbortSignal.timeout(8000)]),
      })
      if (active.signal.aborted) return
      if (response.status === 503) setMessage("مخزن انتخاب‌شده برای این محیط تنظیم نشده است.")
      else if (response.status === 403) setMessage("برای مشاهدهٔ تاریخچه دوباره وارد شوید.")
      else if (!response.ok) setMessage("خواندن فرادادهٔ تاریخچه ناموفق بود.")
      else if (picked === "research") setResearch(await response.json())
      else setRows(await response.json())
    } catch {
      if (!active.signal.aborted) setMessage("سرویس تاریخچه در دسترس نیست.")
    } finally { if (!active.signal.aborted) setBusy(false) }
  }

  useEffect(() => {
    const active = new AbortController()
    setListing(true)
    setMessage("")
    setInventory(undefined)
    setQuery(undefined)
    setRows(null)
    setResearch(null)
    setBusy(false)
    fetch("/v1/data/periods", {
      headers: token ? { Authorization: "Bearer " + token } : {}, cache: "no-store",
      signal: AbortSignal.any([active.signal, AbortSignal.timeout(8000)]),
    }).then(async reply => {
      if (!reply.ok) throw new Error("archive periods")
      const data = await reply.json() as Inventory
      if (active.signal.aborted) return
      const firstSource = owner && (data.research_configured || !data.canonical_configured) ? "research" : "canonical"
      const month = visiblePeriods(data, firstSource)[0]
      setInventory(data)
      setSource(firstSource)
      setQuery(month)
      if (month) void load(month, 1, firstSource)
    }).catch(() => {
      if (!active.signal.aborted) setMessage("خواندن فهرست بازه‌ها ناموفق بود.")
    }).finally(() => { if (!active.signal.aborted) setListing(false) })
    return () => { active.abort(); request.current?.abort() }
  }, [token, owner, attempt])

  function chooseSource(picked: Source) {
    if (!inventory) return
    const month = visiblePeriods(inventory, picked)[0]
    setSource(picked)
    setQuery(month)
    setRows(null)
    setResearch(null)
    setMessage("")
    if (month) void load(month, 1, picked)
  }

  const periods = inventory ? visiblePeriods(inventory, source) : []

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
    {listing && <p role="status">در حال خواندن بازه‌های آرشیو…</p>}
    {inventory && <div className="chart-fields">
      <label>منبع<select value={source} disabled={busy}
        onChange={event => chooseSource(event.target.value as Source)}>
        {owner && <option value="research">آرشیو پژوهشی xChief</option>}
        <option value="canonical">دریاچهٔ دادهٔ تأییدشده</option>
      </select></label>
      <label>بازهٔ موجود<select value={query ? monthKey(query) : ""} disabled={busy || !periods.length}
        onChange={event => {
          const month = periods.find(item => monthKey(item) === event.target.value)
          if (month) { setQuery(month); void load(month, 1, source) }
        }}>
        {!periods.length && <option value="">بازه‌ای ثبت نشده است</option>}
        {periods.map(month => <option key={monthKey(month)} value={monthKey(month)}>
          {periodLabel.format(new Date(Date.UTC(month.year, month.month - 1, 1)))}
        </option>)}
      </select></label>
      <button type="button" disabled={!query || busy} onClick={() => query && void load(query, 1, source)}>
        بازخوانی پوشش
      </button>
    </div>}
    {inventory && !periods.length && <p>
      {(source === "research" ? inventory.research_configured : inventory.canonical_configured)
        ? "برای این منبع پرونده‌ای ثبت نشده است." : "مخزن این منبع در محیط فعلی تنظیم نشده است."}
    </p>}
    {busy && <p role="status">در حال بررسی فرادادهٔ بازه…</p>}
    {message && <div><p role="alert">{message}</p>
      {!inventory && <button type="button" disabled={listing} onClick={() => setAttempt(value => value + 1)}>تلاش دوباره</button>}
    </div>}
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
          onClick={() => query && void load(query, rows.page - 1, source)}>صفحهٔ قبل</button>
        <button type="button" disabled={!query || !rows.has_more}
          onClick={() => query && void load(query, rows.page + 1, source)}>صفحهٔ بعد</button>
      </div>
    </>}
  </section>
}
