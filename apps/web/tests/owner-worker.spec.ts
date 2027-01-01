import { readFile, writeFile } from "node:fs/promises"
import { expect, test } from "@playwright/test"

const server = process.env.SANETRADE_WORKSPACE_TEST_URL

test("owner saves and reopens a three-portfolio run completed by the separate worker", async ({ page }) => {
  test.skip(process.env.SANETRADE_BROWSER_WORKER_ONLY !== "1" || !server, "Runs in the worker-only fixture")
  test.setTimeout(60_000)
  await page.goto(server!)
  await page.getByLabel("نام کاربری", { exact: true }).fill("browser-fixture")
  await page.getByLabel("رمز ورود").fill(process.env.SANETRADE_WORKSPACE_FIXTURE_PASSWORD ?? "")
  await page.getByLabel("کد یک‌بارمصرف").fill(process.env.SANETRADE_WORKSPACE_FIXTURE_CODE ?? "")
  await page.getByRole("button", { name: "ورود", exact: true }).click()
  await page.locator('[data-page="workspace"]').click()
  const lab = page.getByRole("region", { name: "فضای اجرای پژوهش" })
  await lab.getByLabel("عنوان").fill("آزمون صف پژوهش")
  await lab.getByLabel("اسپرد مصنوعی، Tick").fill("2")
  await lab.getByLabel("هزینهٔ مصنوعی، دهم واحد").fill("1")
  await lab.getByLabel("ATR مصنوعی، Tick").fill("4")
  await lab.getByRole("button", { name: "ذخیرهٔ نسخه" }).click()
  await lab.getByRole("button", { name: "بک‌تست و بهینه‌سازی" }).click()
  const section = lab.getByRole("region", {name: "بک‌تست سه‌پرتفویی", exact: true})
  await section.getByLabel("سرمایهٔ فرضی (USD)").fill("1500")
  const response = page.waitForResponse(item =>
    item.url().endsWith("/v1/workspace/runs") && item.request().method() === "POST")
  await section.getByRole("button", {name:"اجرای سه پرتفوی"}).click()
  const submitted = await response
  expect(submitted.status()).toBe(201)
  const { id } = await submitted.json()
  const run = lab.getByRole("row").filter({hasText: "سه پرتفوی"})
  await expect(run.getByRole("button", {name: "مشاهدهٔ نتیجهٔ سه پرتفوی"})).toBeVisible({timeout: 26000})
  await expect(run.getByRole("button", {name: "پردازش دسته"})).toHaveCount(0)
  await run.getByRole("button", {name: "مشاهدهٔ نتیجهٔ سه پرتفوی"}).click()
  const result = lab.getByRole("region", {name: "نتیجهٔ بک‌تست سه‌پرتفویی"})
  await expect(result.getByText("ATR_B", {exact: true}).first()).toBeVisible()
  // Inspect the exact print state synchronously, before window.print returns and restores the UI.
  const closed = result.locator("details:not([open])")
  const before = await closed.count()
  await page.emulateMedia({media:"print"})
  await page.evaluate(() => {
    window.print = () => {
      const area = document.querySelector<HTMLElement>(".owner-study-report[data-print]")
      if (!area) return
      const fits = [...area.querySelectorAll("table")].every(table =>
        table.getBoundingClientRect().left >= -1 && table.getBoundingClientRect().right <= innerWidth+1)
      const isolated = Array.from(document.querySelectorAll("button")).every(button => !button.getClientRects().length)
      document.body.dataset.printCheck = String(fits && isolated && area.offsetWidth > 0.9*innerWidth &&
        !area.querySelector("details:not([open])") && getComputedStyle(document.body).backgroundColor === "rgb(255, 255, 255)")
    }
  })
  for (const [width, theme] of [[794,"dark"],[390,"light"]] as const) {
    await page.setViewportSize({width,height:1000})
    await page.evaluate(t => {
      document.documentElement.dataset.theme = t
      delete document.body.dataset.printCheck
    },theme)
    await result.getByRole("button",{name:"چاپ یا ذخیرهٔ PDF"}).click()
    await expect(page.locator("body")).toHaveAttribute("data-print-check","true")
    await expect(page.locator("[data-print]")).toHaveCount(0)
    await expect(closed).toHaveCount(before)
  }
  await page.emulateMedia({media:"screen"})
  await page.setViewportSize({width:1280,height:900})
  const save = page.waitForEvent("download")
  await run.getByRole("button", {name: "گزارش اجرا JSON"}).click()
  const report = JSON.parse(await readFile(await (await save).path(), "utf8"))
  const saveWorkbook = page.waitForEvent("download")
  await run.getByRole("button", {name: "گزارش اجرا Excel"}).click()
  const spreadsheet = await saveWorkbook
  expect(spreadsheet.suggestedFilename()).toMatch(/\.xlsx$/)
  expect((await readFile(await spreadsheet.path())).subarray(0, 2).toString()).toBe("PK")
  expect(report.provenance).toBe("SYNTHETIC")
  expect(report.parameters.capital).toBe("1500")
  expect(report.portfolios.map((row: {variant: string}) => row.variant)).toEqual(["FIXED", "ATR_A", "ATR_B"])
  expect(report.portfolios.every((row: {settled: number}) => row.settled > 0)).toBe(true)
  for (const book of report.portfolios) {
    const gross = Number(book.gross_pnl)
    const net = Number(book.net_profit)
    expect(gross - net).toBeCloseTo(Number(book.total_cost), 8)
    expect(Number(book.cost_components.spread)).toBeGreaterThan(0)
  }
  await lab.getByRole("button", {name: "به‌روزرسانی فهرست"}).click()
  await expect(run.getByRole("button", {name: "مشاهدهٔ نتیجهٔ سه پرتفوی"})).toBeVisible()
  await lab.getByText("بررسی فروش هم‌جهت روی تاریخچهٔ xChief").click()
  await lab.getByLabel("آغاز آرشیو H4").fill("2026-03-17")
  await lab.getByLabel("پایان آرشیو H4").fill("2026-03-17")
  await lab.getByRole("button", {name: "بررسی فرصت‌های فروش"}).click()
  await expect(lab.getByText("RESEARCH_UNVERIFIED · UNVERIFIED_DST")).toBeVisible()
  if (process.env.SANETRADE_OWNER_REPORT) {
    await writeFile(process.env.SANETRADE_OWNER_REPORT, JSON.stringify({
      run_id: id, provenance: report.provenance, costs: report.costs,
      source_sha256: report.source_sha256, parameters: report.parameters,
      results: report.portfolios.map((row: Record<string, unknown>) => ({
        portfolio: row.variant, settled: row.settled, gross_cash: row.gross_pnl,
        net_cash: row.net_profit, busy: row.busy,
      })),
    }), "utf8")
  }
  expect(id).toBeTruthy()
})
