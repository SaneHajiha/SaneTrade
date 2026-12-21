import { expect, test } from "@playwright/test"

test("Persian research preview displays only the selected replay prefix", async ({ page }) => {
  await page.route("**/v1/panel-readiness", route=>route.fulfill({ json:{
    status:"ready",database:"reachable"
  } }))
  await page.route("**/v1/capture-status", route=>route.fulfill({ json:{
    status:"unavailable", reasons:["projection_unavailable"], market:"UNKNOWN", tick_flow:"UNKNOWN"
  } }))
  await page.route("**/v1/auth/session", route => route.fulfill({ json: { production: false, role: null } }))
  await page.route("**/v1/research/probability-readiness", route => route.fulfill({
    json: { level: "L0", reason: "INSUFFICIENT_VALIDATED_DATA", probability: null },
  }))
  await page.route("**/v1/research/synthetic-report/json", route => route.fulfill({
    json: { provenance: "SYNTHETIC" },
  }))
  await page.route("**/v1/research/synthetic-preview", route => route.fulfill({ json: {
    provenance: "SYNTHETIC", seed: 247, candidates: 16, observations: 96, splits: 70,
    pbo: 0.4, dsr: 0.3, brier: 0.16, baseline_brier: 0.25,
    frames: [
      { candle: { time: 1773648000, open: 60, high: 67, low: 55, close: 60 },
        events: [], box_version: 1, box_lower: 50, box_upper: 80, box_created_time: 1773648000 },
      { candle: { time: 1773662400, open: 60, high: 84, low: 55, close: 80 },
        events: ["CHOCH_WARN", "MITIGATION"], box_version: 1, box_lower: 50, box_upper: 80,
        box_created_time: 1773648000 },
    ],
  } }))
  await page.goto("/")
  const research = page.getByRole("region", { name: "آزمایشگاه پژوهش" })
  await research.getByRole("button", { name: "اجرای نمونهٔ پژوهشی" }).click()
  await expect(research.getByText("هشدار تغییر ساختار")).toHaveCount(0)
  await expect(research.getByRole("button", { name: "کندل قبل" })).toBeDisabled()
  await research.getByRole("button", { name: "کندل بعد" }).click()
  await expect(research.getByText("هشدار تغییر ساختار")).toBeVisible()
  await expect(research.getByText("بازگشت به ناحیهٔ باکس")).toBeVisible()
  await research.getByRole("button", { name: "کندل قبل" }).click()
  await expect(research.getByText("هشدار تغییر ساختار")).toHaveCount(0)
  await research.getByRole("button", { name: "بررسی آمادگی برآورد احتمال" }).click()
  await expect(research.getByText("دادهٔ معتبر کافی نیست", { exact: false })).toBeVisible()
  const [download] = await Promise.all([
    page.waitForEvent("download"),
    research.getByRole("button", { name: /دریافت.*JSON/ }).click(),
  ])
  expect(download.suggestedFilename()).toBe("sanetrade-research-synthetic.json")
})
