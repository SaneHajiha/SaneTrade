import { useState } from "react"

const categories = {
  SWING: "سوئینگ", BOX: "باکس", BOS: "شکست ساختار",
  B: "نقطهٔ B", ENTRY: "ورود", REJECT: "رد",
} as const
type Category = keyof typeof categories
type Annotation = { id: string; version: number; from: number; to: number; category: Category }

export function AnnotationPanel({
  picked, synthetic, sourceIdentity,
}: { picked: number | null; synthetic: boolean; sourceIdentity: string }) {
  const [history, setHistory] = useState<Annotation[]>([])
  const [start, setStart] = useState<number | null>(null)
  const [end, setEnd] = useState<number | null>(null)
  const [category, setCategory] = useState<Category>("SWING")
  const [editing, setEditing] = useState<string | null>(null)
  const recent = [...new Map(history.map(item => [item.id, item])).values()]
  const label = (seconds: number | null) => seconds === null ? "—" : new Date(seconds * 1000).toISOString()

  function save() {
    if (start === null || end === null || start > end) return
    const previous = recent.find(item => item.id === editing)
    const update: Annotation = {
      id: previous?.id ?? crypto.randomUUID(), version: (previous?.version ?? 0) + 1,
      from: start, to: end, category,
    }
    setHistory(items => [...items, update])
    setEditing(null)
  }

  function download() {
    const data = {
      schema_version: 1, source: synthetic ? "SYNTHETIC" : "LOCAL_UNVERIFIED",
      approval: "UNSIGNED_DRAFT", time_basis: "DISPLAY_UTC_PREVIEW",
      source_identity: sourceIdentity, revisions: history,
    }
    const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: "application/json" }))
    const link = document.createElement("a")
    link.href = url
    link.download = "sanetrade-annotation-draft.json"
    link.click()
    setTimeout(() => URL.revokeObjectURL(url), 1000)
  }

  return (
    <details className="chart">
      <summary>حاشیه‌نویسی نمونه‌ها</summary>
      <p>کلیک روی کندل، زمان آن را برای تعیین ابتدا یا انتهای بازه انتخاب می‌کند.</p>
      <div className="chart-fields">
        <button type="button" disabled={picked === null} onClick={() => setStart(picked)}>ابتدای بازه</button>
        <button type="button" disabled={picked === null} onClick={() => setEnd(picked)}>انتهای بازه</button>
        <label>برچسب
          <select value={category} onChange={event => setCategory(event.target.value as Category)}>
            {(Object.keys(categories) as Category[]).map(item =>
              <option key={item} value={item}>{categories[item]}</option>)}
          </select>
        </label>
        <button type="button" disabled={start === null || end === null || start > end} onClick={save}>
          {editing ? "ثبت نسخهٔ بعد" : "ثبت پیش‌نویس"}
        </button>
      </div>
      <p><bdi dir="ltr">{label(start)}</bdi> تا <bdi dir="ltr">{label(end)}</bdi></p>
      {recent.length > 0 && (
        <ul>{recent.map(item => (
          <li key={item.id}>
            {categories[item.category]}، نسخهٔ {item.version}
            <button type="button" className="theme" onClick={() => {
              setEditing(item.id)
              setStart(item.from)
              setEnd(item.to)
              setCategory(item.category)
            }}>ویرایش</button>
          </li>
        ))}</ul>
      )}
      <button type="button" className="theme" disabled={!history.length} onClick={download}>
        دریافت JSON پیش‌نویس بدون امضا
      </button>
    </details>
  )
}
