import { useEffect, useState } from "react"
import type { components } from "./api-schema"

type Registry = components["schemas"]["ProjectProgress"]
type State = components["schemas"]["ProjectTask"]["state"]
const labels: Record<State, string> = {
  PASS: "پذیرفته‌شده", READY_NOW: "آماده اجرا", IN_PROGRESS: "در حال تکمیل",
  READY_FOR_VALIDATION: "آماده اعتبارسنجی", READY_FOR_RELEASE: "آماده انتشار",
  WAIT_EXTERNAL_DATA: "منتظر داده", WAIT_REAL_TIME: "منتظر ثبت در زمان واقعی",
  WAIT_OWNER: "نیازمند تصمیم مالک", BLOCKED_DEPENDENCY: "وابسته به تسک باز",
}
const fa = new Intl.NumberFormat("fa-IR")
const PAGE_SIZE = 15
type View = "tasks" | "criteria" | "sms_tasks" | "decisions"
const names: Record<View, string> = {
  tasks: "تسک‌های اصلی", criteria: "معیارهای پذیرش",
  sms_tasks: "تسک‌های پیامک", decisions: "تصمیم‌های مالک",
}

export function ProjectProgress({ token }: { token: string }) {
  const [registry, setRegistry] = useState<Registry>()
  const [failed, setFailed] = useState(false)
  const [reload, setReload] = useState(0)
  const [view, setView] = useState<View>("tasks")
  const [query, setQuery] = useState("")
  const [filter, setFilter] = useState<State | "">("")
  const [page, setPage] = useState(0)

  useEffect(() => {
    const request = new AbortController()
    setRegistry(undefined)
    setFailed(false)
    fetch("/v1/project/progress", {
      headers: token ? { Authorization: "Bearer " + token } : {},
      signal: AbortSignal.any([request.signal, AbortSignal.timeout(6000)]),
      cache: "no-store",
    }).then(async reply => {
      if (!reply.ok) throw new Error("project registry")
      const current: Registry = await reply.json()
      if (!request.signal.aborted) setRegistry(current)
    }).catch(() => {
      if (!request.signal.aborted) setFailed(true)
    })
    return () => request.abort()
  }, [token, reload])

  if (failed) return <section className="chart">
    <p role="alert">رجیستری معتبر پروژه در دسترس نیست.</p>
    <button className="theme" onClick={() => setReload(value => value + 1)}>تلاش دوباره</button>
  </section>
  if (!registry) return <p role="status">در حال بارگیری رجیستری…</p>

  const needle = query.trim().toLocaleLowerCase("fa")
  const matches = (id: string, title: string) => (id + " " + title).toLocaleLowerCase("fa").includes(needle)
  const tasks = view === "tasks" || view === "sms_tasks"
    ? registry[view].filter(item => matches(item.id, item.title) && (!filter || filter === item.state))
    : []
  const criteria = view === "criteria" ? registry.criteria.filter(item => matches(item.id, item.title)) : []
  const decisions = view === "decisions" ? registry.decisions.filter(item => matches(item.id, item.title)) : []
  const total = tasks.length + criteria.length + decisions.length
  const pageItems = <T,>(input: T[]) => input.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE)

  return <section className="chart" aria-labelledby="project-progress-title">
    <h2 id="project-progress-title">وضعیت پذیرش پروژه</h2>
    <p>منبع ثبت‌شده <bdi dir="ltr">{registry.revision.slice(0, 12)}</bdi> ·
      <time dir="ltr" dateTime={registry.as_of_utc}>{registry.as_of_utc.slice(0, 16).replace("T", " ")} UTC</time></p>
    <dl className="reading-list">
      {registry.measures.map(item => <div key={item.title}>
        <dt>{item.title}<small> · {item.basis}</small></dt>
        <dd>{fa.format(item.confirmed)} از {fa.format(item.total)}
          {" · "}{fa.format(Math.round(item.confirmed * 1000 / item.total) / 10)}٪</dd>
      </div>)}
    </dl>
    <div className="filters" aria-label="فیلترهای رجیستری">
      <label htmlFor="project-view">نمایش</label>
      <select id="project-view" value={view} onChange={event => {
        setView(event.target.value as View); setPage(0); setFilter("")
      }}>{Object.entries(names).map(([id, name]) => <option value={id} key={id}>{name}</option>)}</select>
      <label>جست‌وجو <input type="search" value={query} onChange={event => {
        setQuery(event.target.value); setPage(0)
      }}/></label>
      {(view === "tasks" || view === "sms_tasks") && <>
        <label htmlFor="project-filter">وضعیت</label><select id="project-filter" value={filter}
        onChange={event => { setFilter(event.target.value as State | ""); setPage(0) }}>
        <option value="">همه</option>
        {Object.entries(labels).map(([id, label]) => <option value={id} key={id}>{label}</option>)}
      </select></>}
    </div>
    {!total && <p>نتیجه‌ای با فیلترهای فعلی پیدا نشد.</p>}
    {!!total && <p role="status">{fa.format(total)} مورد</p>}
    {pageItems(tasks).map(item => <details key={item.id}>
      <summary><bdi>{item.id}</bdi> · {item.title} · {labels[item.state]}</summary>
      <dl className="reading-list">
        <div><dt>سطح شاهد</dt><dd><bdi>{item.evidence_level}</bdi></dd></div>
        <div><dt>معیار</dt><dd>{item.acceptance}</dd></div>
        <div><dt>وابستگی باز</dt><dd><bdi>{item.depends_on.join(" · ") || "—"}</bdi></dd></div>
        <div><dt>اقدام بعدی</dt><dd>{item.next_action}</dd></div>
      </dl>
    </details>)}
    {pageItems(criteria).map(item => <details key={item.id}>
      <summary><bdi>{item.id}</bdi> · {item.title}</summary>
      <p><bdi>{item.evidence_level}</bdi> · {item.evidence || "شاهد تازه ثبت نشده است."}</p>
    </details>)}
    {pageItems(decisions).map(item => <details key={item.id}>
      <summary>{item.title}</summary>
      <p>{item.example}</p><p>{item.recommendation}</p>
      <ul>{item.options.map(option => <li key={option}>{option}</li>)}</ul>
      <bdi>{item.affects.join(" · ")}</bdi>
    </details>)}
    {total > PAGE_SIZE && <nav aria-label="صفحه‌بندی رجیستری">
      <button className="theme" type="button" disabled={page === 0} onClick={() => setPage(page - 1)}>قبلی</button>
      <button className="theme" type="button" disabled={(page + 1) * PAGE_SIZE >= total}
        onClick={() => setPage(page + 1)}>بعدی</button>
    </nav>}
  </section>
}
