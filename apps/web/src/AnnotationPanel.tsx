import { useEffect, useState } from "react"
import type { components } from "./api-schema"
import type { Period } from "./chartData"

const categories = {
  A: "نقطهٔ A", B: "نقطهٔ B", BOX_HIGH: "سقف باکس", BOX_LOW: "کف باکس",
  BOS: "شکست ساختار", CHOCH: "تغییر ساختار", MITIGATION: "Mitigation",
  DISCOUNT: "Discount مالک", VALID_CANDLE: "کندل معتبر", INVALID_CANDLE: "کندل نامعتبر",
  SWING: "سوئینگ", REJECT: "رد سناریو",
  ENTRY: "ورود", SL: "حد ضرر", TP: "حد سود",
} as const
type Category = keyof typeof categories
export type Pick = { time: number; price: string }
export type Mark = { label: Category; display_time: number; price: string }
type Reviewed = components["schemas"]["ReviewedFixture"]
type Session = components["schemas"]["LoginResult"]

export function AnnotationPanel({
  picked, synthetic, sourceIdentity, session, offset, timeframe, displayMarks, verifiedUtc, dataset,
}: {
  picked: Pick | null; synthetic: boolean; sourceIdentity: string;
  session: Session | null; offset: number; timeframe: Period; displayMarks: (marks: Mark[]) => void
  verifiedUtc: boolean
  dataset?: components["schemas"]["Dataset"]
}) {
  const [marks, setMarks] = useState<Mark[]>([])
  const [start, setStart] = useState<number | null>(null)
  const [end, setEnd] = useState<number | null>(null)
  const [category, setCategory] = useState<Category>("A")
  const [direction, setDirection] = useState<"DOWN" | "UP">("DOWN")
  const [reason, setReason] = useState("")
  const [parent, setParent] = useState<string | null>(null)
  const [saved, setSaved] = useState<Reviewed[]>([])
  const [message, setMessage] = useState("")
  const [busy, setBusy] = useState(false)
  const label = (seconds: number | null) => seconds === null ? "—" : dataset
    ? new Date(seconds * 1000).toISOString().slice(0, 16).replace("T", " ")
    : new Date(seconds * 1000).toISOString()
  const owner = session?.role === "owner"
  const complete = start !== null && end !== null && start <= end &&
    ["A", "B", "BOX_HIGH", "BOX_LOW"].every(key => marks.filter(mark => mark.label === key).length === 1) &&
    marks.every(mark => mark.display_time >= start && mark.display_time <= end) && reason.trim().length >= 8
  const upper = marks.find(mark => mark.label === "BOX_HIGH")
  const lower = marks.find(mark => mark.label === "BOX_LOW")
  const midpoint = upper && lower && Number(upper.price) > Number(lower.price)
    ? (Number(upper.price) + Number(lower.price)) / 2 : null
  useEffect(() => displayMarks(marks), [displayMarks, marks])

  function place() {
    if (!picked) return
    const mark = { label: category, display_time: picked.time, price: picked.price }
    setMarks(items => [...(category === "VALID_CANDLE" || category === "INVALID_CANDLE"
      ? items : items.filter(item => item.label !== category)), mark].slice(-80))
  }

  const data = {
    schema_version: 1, source: synthetic ? "SYNTHETIC" : "OWNER_REFERENCE",
    time_basis: verifiedUtc ? "EXPLICIT_UTC" : "UNVERIFIED_DST", source_sha256: sourceIdentity,
    input_offset_seconds: offset, timeframe, direction, rationale: reason.trim(),
    from_time: start, through_time: end, marks, parent_id: parent, dataset,
  }

  function download(reviewed?: Reviewed) {
    const url = URL.createObjectURL(new Blob([JSON.stringify(reviewed
      ? { ...reviewed, approval: "OWNER_REVIEWED" }
      : { ...data, approval: "UNSIGNED_DRAFT" }, null, 2)], { type: "application/json" }))
    const link = document.createElement("a")
    link.href = url
    link.download = reviewed ? "sanetrade-annotation-v" + reviewed.version + ".json" : "sanetrade-annotation-draft.json"
    link.click()
    setTimeout(() => URL.revokeObjectURL(url), 1000)
  }

  async function approve() {
    if (!owner || synthetic || !complete || busy ||
      !window.confirm("این نمونهٔ مرجع و یادداشت شما در پایگاه خصوصی ثبت شود؟")) return
    setBusy(true)
    setMessage("")
    try {
      const response = await fetch("/v1/workspace/owner-fixtures", {
        method: "POST",
        headers: { "Content-Type": "application/json", Authorization: "Bearer " + session.access_token },
        body: JSON.stringify(data), signal: AbortSignal.timeout(10000), cache: "no-store",
      })
      if (!response.ok) throw new Error("لطفاً نشست مالک، ترتیب بازه و سقف و کف باکس را بررسی کنید.")
      const record = await response.json() as Reviewed
      setSaved(previous => [...previous, record])
      setParent(record.id)
      setMessage("نسخهٔ نمونه در دفتر مالک ثبت شد. تطبیق موتور پس از تصویب baseline انجام می‌شود.")
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "ثبت نمونه انجام نشد.")
    } finally { setBusy(false) }
  }

  async function recover() {
    if (!owner || busy) return
    setBusy(true)
    try {
      const response = await fetch("/v1/workspace/owner-fixtures", {
        headers: { Authorization: "Bearer " + session.access_token }, signal: AbortSignal.timeout(10000),
      })
      if (!response.ok) throw new Error()
      const records = await response.json() as Reviewed[]
      setSaved(records.filter(item => item.source_sha256 === sourceIdentity &&
        item.timeframe === timeframe && item.input_offset_seconds === offset))
    } catch { setMessage("دریافت نمونه‌های قبلی ناموفق بود.") }
    finally { setBusy(false) }
  }

  function revise(record: Reviewed) {
    setStart(record.from_time)
    setEnd(record.through_time)
    setDirection(record.direction)
    setReason(record.rationale)
    setMarks(record.marks.map(item => ({ ...item, price: String(item.price) })))
    setParent(record.id)
  }

  return (
    <details className="chart">
      <summary>حاشیه‌نویسی نمونه‌ها</summary>
      <p>روی کندل و سطح قیمت کلیک کنید. بازه، سقف و کف باکس، A و B و دلیل تصمیم را مشخص کنید.</p>
      <p>Discount مالک در روند نزولی نیمهٔ بالایی و در روند صعودی نیمهٔ پایینی است. علامت B فقط مشاهدهٔ نمونه است.</p>
      {midpoint !== null && upper && lower && <p>میانه <bdi>{midpoint.toFixed(5)}</bdi>
        {" · "}ناحیهٔ Discount <bdi>{direction === "DOWN" ? midpoint.toFixed(5) : lower.price}
          {" – "}{direction === "DOWN" ? upper.price : midpoint.toFixed(5)}</bdi></p>}
      <div className="chart-fields">
        <button type="button" disabled={!picked} onClick={() => setStart(picked?.time ?? null)}>ابتدای بازه</button>
        <button type="button" disabled={!picked} onClick={() => setEnd(picked?.time ?? null)}>انتهای بازه</button>
        <label>جهت نمونه<select value={direction} onChange={event => setDirection(event.target.value as "DOWN" | "UP")}>
          <option value="DOWN">نزولی</option><option value="UP">صعودی</option></select></label>
        <label>برچسب
          <select value={category} onChange={event => setCategory(event.target.value as Category)}>
            {(Object.keys(categories) as Category[]).map(item =>
              <option key={item} value={item}>{categories[item]}</option>
            )}
          </select>
        </label>
        <button type="button" disabled={!picked} onClick={place}>ثبت علامت</button>
      </div>
      <p><bdi dir="ltr">{label(start)}</bdi> تا <bdi dir="ltr">{label(end)}</bdi>
        {picked && <bdi dir="ltr"> · {picked.price}</bdi>}</p>
      <label>دلیل تصمیم مالک<textarea value={reason} maxLength={1000} onChange={event => setReason(event.target.value)} /></label>
      {marks.length > 0 && <ul>
        {marks.map((mark, index) => <li key={index}>
          {categories[mark.label]} · <bdi>{label(mark.display_time)} · {mark.price}</bdi>{" "}
          <button type="button" onClick={() => setMarks(items => items.filter((_, n) => n !== index))}>حذف علامت</button>
        </li>)}
      </ul>}
      <div className="chart-fields">
        <button type="button" className="theme" disabled={!marks.length} onClick={() => download()}>دریافت JSON پیش‌نویس بدون امضا</button>
        {owner && !synthetic && <>
          <button type="button" disabled={!complete || busy} onClick={() => void approve()}>
            {parent ? "تأیید نسخهٔ بعدی" : "تأیید و ذخیرهٔ نمونه"}
          </button>
          <button type="button" disabled={busy} onClick={() => void recover()}>بازیابی نسخه‌های این فایل</button>
        </>}
      </div>
      {saved.length > 0 && <p>تعداد نمونه‌های ثبت‌شده برای این منبع {saved.filter(item => !item.parent_id).length}</p>}
      {saved.map(record => <p key={record.id}>نسخهٔ {record.version} · <bdi>{record.id}</bdi>{" "}
        <button type="button" onClick={() => revise(record)}>آماده‌سازی نسخهٔ بعدی</button>{" "}
        <button type="button" onClick={() => download(record)}>دریافت JSON با امضای ثبت مالک</button></p>)}
      {message && <p role="status">{message}</p>}
    </details>
  )
}
