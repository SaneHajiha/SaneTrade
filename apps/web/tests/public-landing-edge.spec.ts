import { expect, test } from "@playwright/test"

const origin = process.env.SANETRADE_LANDING_URL
test.skip(!origin, "Set SANETRADE_LANDING_URL to the private edge or public release.")
test.use({
  launchOptions: process.env.SANETRADE_LANDING_LOOPBACK === "1"
    ? { args: ["--host-resolver-rules=MAP trade.sanehajiha.ir 127.0.0.1"] }
    : undefined,
})

for (const width of [320, 390, 768, 1440]) {
  test(`anonymous root redirects to Persian login at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 })
    const response = await page.goto(origin!)
    expect(response?.request().redirectedFrom()).not.toBeNull()
    await expect(page).toHaveURL(origin + "/login")
    await expect(page.locator("html")).toHaveAttribute("dir", "rtl")
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("ورود به حساب کاربری")
    await expect(page.getByLabel("نام کاربری", { exact: true })).toBeVisible()
    await expect(page.getByText("فعال‌سازی حساب تازه یا بازنشانی‌شده")).toHaveCount(0)
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
    expect(await page.evaluate(async () => (await fetch("/v1/workspace/runs")).status)).toBe(403)
    const screenshots = process.env.SANETRADE_LANDING_SCREENSHOTS
    if (screenshots) await page.screenshot({ path: `${screenshots}/login-${width}.png`, fullPage: true })
  })
}

test("private invitation shell clears fragments", async ({ page }) => {
  await page.goto(origin + "/activate#login=synthetic-fixture&code=" + "X".repeat(32))
  await expect(page).toHaveURL(origin + "/activate")
  await expect(page.getByLabel("کد فعال‌سازی خصوصی")).toHaveValue("X".repeat(32))
  await expect(page.getByLabel("نام کاربری حساب تازه")).toHaveValue("synthetic-fixture")
  expect(await page.evaluate(async () => (await fetch("/v1/auth/users")).status)).toBe(403)
})
