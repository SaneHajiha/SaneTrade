import { expect, test } from "@playwright/test"

test("the newest backtest selection owns the report and loading state", async ({ page }) => {
  const cases = ["slow", "latest", "retry"]
  let attempts = 0
  let releaseSlow = () => {}
  const held = new Promise<void>(resolve => { releaseSlow = resolve })
  const report = (capital: string) => ({
    provenance: "SYNTHETIC", parameters: { capital }, portfolios: [],
  })
  await page.route("**/v1/**", async route => {
    const path = new URL(route.request().url()).pathname
    if (path === "/v1/auth/session") {
      return route.fulfill({ json: { production: true, role: "owner", managed: true } })
    }
    if (path === "/v1/workspace/runs") {
      return route.fulfill({ json: cases.map(id => ({
        id, strategy_title: id, mode: "replay", sampler: "owner_replay",
        status: "done", candidates: 1, position: 1, provenance: "SYNTHETIC",
      })) })
    }
    if (path.endsWith("/slow/owner-report")) {
      await held
      try { await route.fulfill({ json: report("1234") }) }
      catch { /* The browser may have already cancelled the superseded request. */ }
      return
    }
    if (path.endsWith("/latest/owner-report")) return route.fulfill({ json: report("5678") })
    if (path.endsWith("/retry/owner-report")) {
      if (++attempts === 1) return route.fulfill({ status: 503 })
      return route.fulfill({ json: report("9876") })
    }
    return route.fulfill({ json: path.endsWith("readiness") ? { status: "ready" } : [] })
  })
  await page.goto("/#workspace/runs")
  const workspace = page.getByRole("region", { name: "فضای اجرای پژوهش" })
  const button = (index: number) => workspace.getByRole("button", { name: "مشاهدهٔ نتیجهٔ سه پرتفوی" }).nth(index)
  const pending = workspace.getByText("در حال خواندن نتیجهٔ بک‌تست…")
  const output = workspace.getByRole("region", { name: "نتیجهٔ بک‌تست سه‌پرتفویی" })
  const started = page.waitForRequest(request => request.url().endsWith("/slow/owner-report"))
  await button(0).click()
  await started
  await expect(pending).toBeVisible()
  const cancelled = page.waitForEvent("requestfailed", request => request.url().endsWith("/slow/owner-report"))
  await button(1).click()
  await expect(output).toContainText("۵٬۶۷۸")
  releaseSlow()
  await cancelled
  await expect(output).toContainText("۵٬۶۷۸")
  await expect(pending).toHaveCount(0)

  await button(2).click()
  await expect(workspace.getByRole("alert")).toContainText("نتیجهٔ بک‌تست قابل خواندن نیست.")
  await expect(output).toHaveCount(0)
  await expect(pending).toHaveCount(0)
  await button(2).click()
  await expect(output).toContainText("۹٬۸۷۶")
  await expect(workspace.getByRole("alert")).toHaveCount(0)
})
