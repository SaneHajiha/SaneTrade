import type { paths } from "./api-schema"

type ReadyPath = paths["/ready"]["get"]["responses"]
export type Readiness = ReadyPath[200]["content"]["application/json"]

export async function getReadiness(signal: AbortSignal): Promise<Readiness | null> {
  const response = await fetch("/v1/panel-readiness", { signal, cache: "no-store" })
  if (response.status === 204) return null
  if (response.status !== 200 && response.status !== 503) throw new Error("readiness")
  const data = await response.json() as Readiness
  if (!["ready", "degraded"].includes(data.status) ||
      !["reachable", "unavailable", "unconfigured"].includes(data.database)) {
    throw new Error("invalid readiness")
  }
  return data
}
