import { useEffect, useState } from "react"
import type { FormEvent } from "react"
import type { components } from "./api-schema"

type Schemas = components["schemas"]
type Login = Schemas["LoginResult"]
type Version = Schemas["Version"]
type Run = Schemas["Run"]
type Audit = Schemas["AuditRow"]
type Draft = Schemas["Draft"]
type Council = Schemas["CouncilResult"]
type Signal = Schemas["SignalRecord"]
const format = new Intl.NumberFormat("fa-IR")
const labels = {
  queued: "در صف", running: "در حال اجرا", cancelled: "متوقف", failed: "ناموفق", done: "پایان‌یافته",
}

async function request<T>(token: string, url: string, payload?: object): Promise<T> {
  const response = await fetch(url, {
    method: payload === undefined ? "GET" : "POST",
    headers: { Authorization: "Bearer " + token, "Content-Type": "application/json" },
    body: payload === undefined ? undefined : JSON.stringify(payload),
    signal: AbortSignal.timeout(12000),
    cache: "no-store",
  })
  if (!response.ok) {
    const messages: Record<number, string> = {
      403: "این کار به نشست معتبر و نقش مجاز نیاز دارد.",
      409: "وضعیت درخواست تغییر کرده است. فهرست را به‌روز کنید.",
      422: "مقادیر فرم معتبر نیستند.",
      503: "پایگاه داده در دسترس نیست.",
    }
    throw new Error(messages[response.status] || "درخواست انجام نشد.")
  }
  return response.json() as Promise<T>
}

function SignedWorkspace({ session }: { session: Login }) {
  const [versions, setVersions] = useState<Version[]>([])
  const [runs, setRuns] = useState<Run[]>([])
  const [audit, setAudit] = useState<Audit[]>([])
  const [council, setCouncil] = useState<Council[]>([])
  const [signals, setSignals] = useState<Signal[]>([])
  const [error, setError] = useState("")
  const [busy, setBusy] = useState(false)
  const [loading, setLoading] = useState(true)
  const [reload, setReload] = useState(0)
  const [parent, setParent] = useState("")
  const [previousSignal, setPreviousSignal] = useState("")
  const [type, setType] = useState<"replay" | "grid">("grid")
  const write = session.role === "owner" || session.role === "researcher"
  const inspectAudit = session.role === "owner" || session.role === "operator"
  const token = session.access_token
  const previous = versions.find(item => item.id === parent)

  useEffect(() => {
    let active = true
    setLoading(true)
    Promise.all([
      request<Version[]>(token, "/v1/workspace/strategies"),
      request<Run[]>(token, "/v1/workspace/runs"),
      inspectAudit ? request<Audit[]>(token, "/v1/workspace/audit") : Promise.resolve([]),
      request<Council[]>(token, "/v1/workspace/ai/runs"),
      request<Signal[]>(token, "/v1/workspace/signals"),
    ]).then(([found, jobs, journal, opinions, observed]) => {
      if (!active) return
      setVersions(found)
      setRuns(jobs)
      setAudit(journal)
      setCouncil(opinions)
      setSignals(observed)
    }).catch(reason => {
      if (active) setError(reason instanceof Error ? reason.message : "دریافت اطلاعات ناموفق بود.")
    }).finally(() => { if (active) setLoading(false) })
    return () => { active = false }
  }, [token, inspectAudit, reload])

  async function mutate(url: string, value: object) {
    setBusy(true)
    setError("")
    try {
      await request(token, url, value)
      setReload(item => item + 1)
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "ارتباط برقرار نشد.")
    } finally {
      setBusy(false)
    }
  }

  function draft(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const data = new FormData(event.currentTarget)
    void mutate("/v1/workspace/strategies", {
      title: data.get("title"),
      spread_ticks: Number(data.get("spread")),
      fee_minor: Number(data.get("fee")),
      atr_ticks: Number(data.get("atr")),
      parent_id: parent || null,
    } satisfies Omit<Draft, "title"> & { title: FormDataEntryValue | null })
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const data = new FormData(event.currentTarget)
    void mutate("/v1/workspace/runs", {
      id: crypto.randomUUID(), mode: type, strategy_id: data.get("strategy"),
      seed: Number(data.get("seed")), candidates: type === "replay" ? 1 : Number(data.get("count")),
    })
  }

  function signal(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const data = new FormData(event.currentTarget)
    const at = Date.now()
    void mutate("/v1/workspace/signals", {
      side: data.get("side"), entry_ticks: Number(data.get("entry")), stop_ticks: Number(data.get("stop")),
      target_ticks: Number(data.get("target")), available_at: new Date(at - 1000).toISOString(),
      expires_at: new Date(at + Number(data.get("ttl")) * 60_000).toISOString(),
      supersedes: previousSignal || null,
    })
  }

  return <>
    <button className="theme" type="button" onClick={() => { setError(""); setReload(i => i + 1) }}>به‌روزرسانی فهرست</button>
    {error && <p role="alert">{error}</p>}
    {loading && <p role="status">در حال دریافت فضای پژوهش</p>}
    <h3>نسخه‌های استراتژی</h3>
    {write && <>
      <label>نسخهٔ مادر
        <select value={parent} onChange={event => setParent(event.target.value)}>
          <option value="">نسخهٔ مستقل</option>
          {versions.map(item => <option key={item.id} value={item.id}>{item.title}</option>)}
        </select>
      </label>
      <form className="chart-fields" onSubmit={draft} key={parent}>
        <label>عنوان<input name="title" required maxLength={60} /></label>
        <label>اسپرد مصنوعی، Tick<input name="spread" type="number" min={0} max={6} defaultValue={previous?.spread_ticks} required /></label>
        <label>هزینهٔ مصنوعی، دهم واحد<input name="fee" type="number" min={0} max={10} defaultValue={previous?.fee_minor} required /></label>
        <label>ATR مصنوعی، Tick<input name="atr" type="number" min={2} max={8} defaultValue={previous?.atr_ticks} required /></label>
        <button type="submit" disabled={busy}>ذخیرهٔ نسخه</button>
      </form>
    </>}
    {versions.length ? <div className="scroll-table"><table>
      <caption>مقایسهٔ نسخه‌های ذخیره‌شده</caption>
      <thead><tr><th scope="col">عنوان</th><th scope="col">اسپرد</th><th scope="col">هزینه</th><th scope="col">ATR</th><th scope="col">مادر</th></tr></thead>
      <tbody>{versions.map(item => <tr key={item.id}>
        <th scope="row">{item.title}</th><td>{item.spread_ticks}</td><td>{item.fee_minor}</td><td>{item.atr_ticks}</td>
        <td>{versions.find(found => found.id === item.parent_id)?.title ?? "—"}</td>
      </tr>)}</tbody>
    </table></div> : !loading && <p>نسخه‌ای ذخیره نشده است.</p>}
    <h3>صف اجرای پژوهش</h3>
    {write && versions.length > 0 && <form className="chart-fields" onSubmit={submit}>
      <label>نسخهٔ پژوهش<select name="strategy" required>
        {versions.map(item => <option key={item.id} value={item.id}>{item.title}</option>)}
      </select></label>
      <label>نوع اجرا<select value={type} onChange={e => setType(e.target.value as "replay" | "grid")}>
        <option value="grid">جست‌وجوی شبکه‌ای</option><option value="replay">بک‌تست تک‌نمونه</option>
      </select></label>
      <label>بذر آزمایش<input name="seed" type="number" min={0} max={2147483647} required /></label>
      {type === "grid" && <label>تعداد ترکیب<input name="count" type="number" min={1} max={1000} required /></label>}
      <button type="submit" disabled={busy}>ثبت اجرا</button>
    </form>}
    {runs.length ? <div className="scroll-table"><table>
      <caption>پیشرفت و نتایج مصنوعی</caption>
      <thead><tr><th scope="col">نسخه</th><th scope="col">وضعیت</th><th scope="col">پیشرفت</th><th scope="col">Fixed / ATR</th><th scope="col">کنترل</th></tr></thead>
      <tbody>{runs.map(run => <tr key={run.id}>
        <th scope="row">{versions.find(v => v.id === run.strategy_id)?.title ?? "نسخهٔ پژوهشی"}</th>
        <td>{labels[run.status]}</td><td><progress aria-label="پیشرفت ترکیب‌ها" max={run.candidates} value={run.position} />
          {" "}{format.format(run.position)} / {format.format(run.candidates)}</td>
        <td><bdi>{run.best?.fixed_net_r ?? "—"} / {run.best?.atr_net_r ?? "—"}</bdi>
          {(run.best?.fixed || run.best?.atr) && <details>
            <summary>جزئیات سود، هزینه و حرکت قیمت</summary>
            {(["fixed", "atr"] as const).map(portfolio => {
              const metrics = run.best?.[portfolio]
              return metrics && <p key={portfolio}>
                <bdi>{portfolio.toUpperCase()}</bdi>
                {" · "}خالص <bdi>{metrics.net_cash ?? "—"}</bdi>
                {" · "}هزینه <bdi>{metrics.total_cost_cash ?? "—"}</bdi>
                {" · "}حرکت مساعد / نامساعد (Tick) <bdi>{metrics.mfe_ticks ?? "—"} / {metrics.mae_ticks ?? "—"}</bdi>
              </p>
            })}
          </details>}
        </td>
        <td>{write && (run.status === "queued" || run.status === "running") && <>
          <button type="button" disabled={busy} onClick={() => void mutate("/v1/workspace/runs/" + run.id + "/process", {})}>پردازش دسته</button>{" "}
          <button type="button" disabled={busy} onClick={() => void mutate("/v1/workspace/runs/" + run.id + "/cancel", {})}>توقف</button>
        </>}{write && (run.status === "cancelled" || run.status === "failed") &&
          <button type="button" disabled={busy} onClick={() => void mutate("/v1/workspace/runs/" + run.id + "/resume", {})}>ادامه</button>}</td>
      </tr>)}</tbody>
    </table></div> : !loading && <p>اجرایی در صف ثبت نشده است.</p>}
    <section aria-label="سیگنال‌های پژوهشی">
      <h3>سیگنال‌های پژوهشی</h3>
      {write && <form className="chart-fields" onSubmit={signal}>
        <label>جایگزین سیگنال<select value={previousSignal} onChange={event => setPreviousSignal(event.target.value)}>
          <option value="">سیگنال جدید</option>
          {signals.filter(item => item.status !== "SUPERSEDED").map(item =>
            <option key={item.id} value={item.id}>{item.side} · {item.entry_ticks}</option>)}
        </select></label>
        <label>جهت<select name="side"><option value="LONG">خرید</option><option value="SHORT">فروش</option></select></label>
        <label>ورود، Tick<input name="entry" type="number" min={1} required /></label>
        <label>حد ضرر، Tick<input name="stop" type="number" min={1} required /></label>
        <label>حد سود، Tick<input name="target" type="number" min={1} required /></label>
        <label>مهلت، دقیقه<input name="ttl" type="number" min={1} max={60} required /></label>
        <button type="submit" disabled={busy}>ثبت سیگنال مصنوعی</button>
      </form>}
      {signals.length ? <ul>{signals.map(item => <li key={item.id}>
        <bdi>{item.side} · {item.entry_ticks} · {item.stop_ticks} / {item.target_ticks}</bdi>
        {" · "}{({ ACTIVE: "فعال", EXPIRED: "منقضی", SUPERSEDED: "جایگزین‌شده" })[item.status]}
      </li>)}</ul> : !loading && <p>سیگنال پژوهشی ثبت نشده است.</p>}
    </section>
    <section aria-label="شورای هوش مصنوعی">
      <h3>شورای هوش مصنوعی</h3>
      <p>دفتر ارزیابی با ارائه‌دهندهٔ مصنوعی</p>
      {write && <div className="chart-fields">
        <button type="button" disabled={busy} onClick={() => void mutate("/v1/workspace/ai/runs", { panel: "live" })}>اجرای شورای بازار روی نمونه</button>
        <button type="button" disabled={busy} onClick={() => void mutate("/v1/workspace/ai/runs", { panel: "research" })}>اجرای شورای پژوهش روی نمونه</button>
      </div>}
      {council.length ? council.map(item => <details key={item.id}>
        <summary>{item.panel === "live" ? "شورای بازار" : "شورای پژوهش"} · {format.format(item.records.length)} پاسخ · {format.format(item.rounds)} دور</summary>
        <ul>{item.records.map((record, index) => <li key={record.role + index}>
          <bdi>{record.role}</bdi> · {record.advisory?.statement_fa ?? "شاهد کافی نیست"}
        </li>)}</ul>
      </details>) : !loading && <p>ارزیابی ثبت نشده است.</p>}
    </section>
    {inspectAudit && <section aria-label="دفتر ممیزی">
      <h3>دفتر ممیزی</h3>
      {audit.length ? <ul>{audit.map(item => <li key={item.index}>
        <bdi>{item.action}</bdi> · {new Date(item.occurred_at).toLocaleString("fa-IR", { timeZone: "Asia/Tehran" })}
      </li>)}</ul> : !loading && <p>رویدادی برای فضای پژوهش ثبت نشده است.</p>}
    </section>}
  </>
}

export function Workspace({ session }: { session: Login | null }) {
  return <section className="chart" aria-labelledby="workspace-title">
    <h2 id="workspace-title">فضای اجرای پژوهش</h2>
    <p>نسخه‌های آزمایشی، بک‌تست روی دادهٔ مصنوعی و صف پردازش دسته‌ای</p>
    {session ? <SignedWorkspace key={session.access_token} session={session} /> :
      <p>برای ذخیرهٔ نسخه و اجرای پژوهش، ورود دومرحله‌ای لازم است.</p>}
  </section>
}
