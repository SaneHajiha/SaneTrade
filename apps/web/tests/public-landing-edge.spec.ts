import { expect, test } from "@playwright/test"

const origin = process.env.SANETRADE_LANDING_URL
test.skip(!origin, "Set SANETRADE_LANDING_URL to the private edge or public release.")
test.use({
  launchOptions: process.env.SANETRADE_LANDING_LOOPBACK === "1"
    ? { args: ["--host-resolver-rules=MAP trade.sanehajiha.ir 127.0.0.1"] }
    : undefined,
})

for (const width of [320, 390, 768, 1440]) {
  test(`anonymous Persian landing and existing login at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 })
    const response = await page.goto(origin!)
    expect(response?.status()).toBe(200)
    await expect(page.locator("html")).toHaveAttribute("dir", "rtl")
    await expect(page.getByRole("heading", { level: 1 })).toHaveText("پژوهش و پایش بازار با سن‌ترید")
    for (const section of ["about", "contact", "privacy", "terms", "service-sms"]) {
      await expect(page.locator(`#${section}`)).toBeVisible()
    }
    for (const purpose of ["تأیید شمارهٔ موبایل", "احراز هویت دومرحله‌ای", "بازیابی رمز عبور", "هشدارهای امنیتی"]) {
      await expect(page.getByRole("heading", { name: purpose, exact: true })).toBeVisible()
    }
    await page.keyboard.press("Tab")
    await expect(page.getByRole("link", { name: "رفتن به محتوای اصلی" })).toBeFocused()
    await page.keyboard.press("Enter")
    await expect(page.locator("main")).toBeFocused()
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
    expect(await page.evaluate(async () => (await fetch("/v1/workspace/runs")).status)).toBe(403)
    const screenshots = process.env.SANETRADE_LANDING_SCREENSHOTS
    if (screenshots) await page.screenshot({ path: `${screenshots}/landing-${width}.png`, fullPage: true })
    await page.getByRole("link", { name: "ورود به پنل" }).first().click()
    await expect(page).toHaveURL(origin + "/login")
    await expect(page.getByLabel("نام کاربری", { exact: true })).toBeVisible()
  })
}

test("legacy account link and installed window still open the existing panel", async ({ page }) => {
  await page.goto(origin + "/#service-sms")
  await expect(page).toHaveURL(origin + "/#service-sms")
  await page.goto(origin + "/#sms")
  await expect(page).toHaveURL(origin + "/login#sms")
  await page.goto(origin + "/#workspace/runs")
  await expect(page).toHaveURL(origin + "/login#workspace/runs")
  await page.addInitScript(() => Object.defineProperty(navigator, "standalone", { value: true }))
  await page.goto(origin!)
  await expect(page).toHaveURL(origin + "/login")
})
