import { useState } from "react"
import { accessLabels, accountCall, useAccountAction, type Session } from "./accountClient"
import { DataCenter } from "./DataCenter"
import { ResearchPanel } from "./ResearchPanel"
import { Workspace } from "./Workspace"

type Permission = NonNullable<Session["permissions"]>[number]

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
  return <>
    {allowed.has("dashboard") && <Records permission="dashboard" fetchRows={async () => {
      const row = await read<{ status: string }>("/v1/panel-readiness")
      return [row.status === "ready" ? "سامانه آماده است." : "سامانه محدود است."]
    }} />}
    {allowed.has("research") && <ResearchPanel theme={theme} token={session.access_token} />}
    {([...allowed].some(permission => !["dashboard", "research", "data"].includes(permission)))
      && <Workspace session={session} />}
    {allowed.has("data") && <DataCenter token={session.access_token} />}
  </>
}
