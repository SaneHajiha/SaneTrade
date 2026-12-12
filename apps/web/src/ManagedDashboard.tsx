import { useState } from "react"
import { accessLabels, accountCall, useAccountAction, type Session } from "./accountClient"
import { DataCenter } from "./DataCenter"
import { ResearchPanel } from "./ResearchPanel"
import type { components } from "./api-schema"

type Schema = components["schemas"]
type Permission = NonNullable<Session["permissions"]>[number]
const status: Record<string, string> = {
  queued: "در صف", running: "در حال اجرا", cancelled: "متوقف", failed: "ناموفق", done: "پایان‌یافته",
  ACTIVE: "فعال", EXPIRED: "منقضی", SUPERSEDED: "جایگزین شده",
  agreement: "توافق", disagreement: "اختلاف نظر", insufficient: "شاهد ناکافی",
}

function Records({ permission, fetchRows }: { permission: Permission; fetchRows: () => Promise<string[]> }) {
  const [rows, setRows] = useState<string[] | null>(null)
  const { busy, error, perform } = useAccountAction()
  return <section className="chart" aria-label={accessLabels[permission]}>
    <h2>{accessLabels[permission]}</h2>
    <button type="button" disabled={busy} onClick={() => void perform(async () => setRows(await fetchRows()))}>
      {busy ? "در حال دریافت…" : "نمایش اطلاعات"}
    </button>
    {error && <p role="alert">{error}</p>}
    {rows?.length === 0 && <p>رکوردی ثبت نشده است.</p>}
    {rows && rows.length > 0 && <ul>{rows.map((row, index) => <li key={index}>{row}</li>)}</ul>}
  </section>
}

export function ManagedDashboard({ session, theme }: { session: Session; theme: "light" | "dark" }) {
  const allowed = new Set(session.permissions ?? [])
  const read = <T,>(url: string) => accountCall<T>(url, "GET", undefined, session.access_token)
  const runs = async (mode: "replay" | "grid") => (await read<Schema["Run"][]>("/v1/workspace/runs"))
    .filter(row => row.mode === mode).map(row => `${status[row.status]} ـ ${row.position}/${row.candidates} ـ دادهٔ مصنوعی`)
  return <>
    {allowed.has("dashboard") && <Records permission="dashboard" fetchRows={async () => {
      const row = await read<{ status: string }>("/v1/panel-readiness")
      return [row.status === "ready" ? "سامانه آماده است." : "سامانه محدود است."]
    }} />}
    {allowed.has("research") && <ResearchPanel theme={theme} />}
    {allowed.has("strategies") && <Records permission="strategies" fetchRows={async () =>
      (await read<Schema["Version"][]>("/v1/workspace/strategies")).map(row => row.title)} />}
    {allowed.has("backtest") && <Records permission="backtest" fetchRows={() => runs("replay")} />}
    {allowed.has("optimization") && <Records permission="optimization" fetchRows={() => runs("grid")} />}
    {allowed.has("scanner") && <Records permission="scanner" fetchRows={async () =>
      (await read<Schema["SignalRecord"][]>("/v1/workspace/signals")).map(row =>
        `${status[row.status]} ـ ورود ${row.entry_ticks} ـ حد ضرر ${row.stop_ticks} ـ هدف ${row.target_ticks} ـ مصنوعی`)} />}
    {allowed.has("ai") && <Records permission="ai" fetchRows={async () =>
      (await read<Schema["CouncilResult"][]>("/v1/workspace/ai/runs")).map(row =>
        `${status[row.agreement]} ـ ${row.rounds} دور ـ مصنوعی`)} />}
    {allowed.has("data") && <DataCenter token={session.access_token} />}
  </>
}
