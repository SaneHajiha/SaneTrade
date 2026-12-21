import { expect, test } from "@playwright/test"

test.beforeEach(async ({ page }) => {
  await page.route("**/v1/capture-status", route=>route.fulfill({ json:{
    status:"unavailable", reasons:["projection_unavailable"], market:"UNKNOWN", tick_flow:"UNKNOWN"
  } }))
  await page.route("**/v1/auth/session", route => route.fulfill({ json: { production: false, role: null } }))
})

test.beforeEach(async ({ page }) => {
  await page.route("**/v1/panel-readiness", route => route.fulfill({
    json: { status: "ready", database: "reachable" },
  }))
})

test("synthetic candlestick preview and local MT5 CSV in the Persian panel", async ({ page }) => {
  const requestedUploads: string[] = []
  page.on("request", request => {
    if (!["GET", "HEAD"].includes(request.method())) requestedUploads.push(request.url())
  })
  await page.goto("/")
  await expect(page.getByTestId("candlestick-chart").locator("canvas").first()).toBeVisible()
  await expect(page.getByText("نمونهٔ مصنوعی")).toBeVisible()
  await expect(page.getByTestId("candle-summary")).toContainText("12")
  await page.getByLabel("دورهٔ نمایش").selectOption("M15")
  await expect(page.getByTestId("candle-summary")).toContainText("192")
  await page.getByLabel("زمان نمایش").selectOption("UTC")
  await page.getByRole("button", { name: "بازنشانی زوم" }).click()
  await page.getByLabel("آفست زمان فایل").selectOption("7200")
  await page.getByLabel("فایل کندل CSV یا Parquet").setInputFiles({
    name: "synthetic.csv", mimeType: "text/csv", buffer: Buffer.from(
      "<DATE>\t<TIME>\t<OPEN>\t<HIGH>\t<LOW>\t<CLOSE>\n" +
      "2026.03.16\t04:00:00\t2000\t2002\t1999\t2001\n" +
      "2026.03.16\t04:15:00\t2001\t2003\t2000\t2002\n",
    ),
  })
  await expect(page.getByText("پیش‌نمایش فایل محلی، بدون تأیید DST")).toBeVisible()
  await expect(page.getByTestId("candle-summary")).toContainText("2")
  await page.getByLabel("دورهٔ نمایش").selectOption("H4")
  await expect(page.getByTestId("candle-summary")).toContainText("1")
  expect(requestedUploads).toEqual([])
})

test("synthetic Zstandard Parquet remains a local chart preview", async ({ page }) => {
  await page.goto("/")
  await page.getByLabel("فایل کندل CSV یا Parquet")
    .setInputFiles("tests/fixtures/synthetic-candles.parquet")
  await expect(page.getByText("پیش‌نمایش فایل محلی، بدون تأیید DST")).toBeVisible()
  await page.getByLabel("دورهٔ نمایش").selectOption("M15")
  await expect(page.getByTestId("candle-summary")).toContainText("2")
})
