import { expect, test } from "@playwright/test"

test("owner can search, page and inspect source-linked project records in Persian RTL", async ({ page }) => {
  await page.setViewportSize({width: 390, height: 844})
  const task = { state: "READY_NOW", gate: "G2", evidence_level: "TESTED_SYNTHETIC",
    acceptance: "معیار نمونه", next_action: "بازبینی نمونه", depends_on: ["CX-025"] }
  await page.route("**/v1/**", route => {
    const path = new URL(route.request().url()).pathname
    const endpoints = {
      "/v1/auth/session": {production: true, role: "owner"},
      "/v1/panel-readiness": {status: "ready", database: "reachable"},
      "/v1/capture-status": {market: "UNKNOWN", status: "unavailable", tick_flow: "UNKNOWN", reasons: []},
      "/v1/project/progress": {
        schema_version: 1, revision: "a".repeat(40), as_of_utc: "2026-03-16T00:00:00Z",
        tasks: Array.from({length: 16}, (_, i) =>
          ({...task, title: `نمونه ${i + 1}`, id: `CX-${String(i + 1).padStart(3,"0")}`})),
        criteria: [{id: "A22", title: "شاهد ساعت", evidence_level: "BLOCKED", evidence: "DST"}],
        sms_tasks: [], decisions: [],
        measures: [{title: "پذیرش رسمی", confirmed: 0, total: 16, basis: "داده آزمایشی"}],
      },
    }
    return route.fulfill({ json: endpoints[path as keyof typeof endpoints] ?? [] })
  })
  await page.goto("/#project")
  const panel = page.getByRole("region", {name: "وضعیت پذیرش پروژه"})
  await expect(panel.getByText("aaaaaaaaaaaa")).toBeVisible()
  await panel.getByRole("button", {name: "بعدی"}).click()
  await expect(panel.getByText("CX-016")).toBeVisible()
  await panel.getByRole("searchbox", {name: "جست‌وجو", exact: true}).fill("CX-001")
  await panel.getByText("CX-001").click()
  await expect(panel.getByText("بازبینی نمونه")).toBeVisible()
  await panel.getByRole("searchbox", {name: "جست‌وجو", exact: true}).clear()
  await panel.getByLabel("نمایش", {exact: true}).selectOption("criteria")
  await panel.getByText("A22").click()
  await expect(panel.getByText("BLOCKED")).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390)
})
