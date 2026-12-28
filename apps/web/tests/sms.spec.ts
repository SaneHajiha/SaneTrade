import { expect, test } from "@playwright/test"

test("owner securely saves SMS settings and can retry a probe and track a test receipt", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.route("**/v1/auth/session", route =>
    route.fulfill({ json: { production: true, role: "owner" } }))
  await page.route("**/v1/panel-readiness", route =>
    route.fulfill({ json: { status: "ready", database: "reachable" } }))
  await page.route("**/v1/capture-status", route => route.fulfill({ json: {status: "unavailable", market: "UNKNOWN", tick_flow: "UNKNOWN", reasons: []} }))
  const initial = {
    available: true, revision: 0, username: null, key_stored: false,
    sender: null, templates: {}, requested: {}, test_enabled: false,
    test_daily_limit: 5, external_writes: true,
  }
  await page.route("**/v1/sms/settings", async route => {
    if (route.request().method() === "GET") return route.fulfill({json: initial})
    const data = route.request().postDataJSON()
    expect(data.owner_code).toBe("123456")
    expect(data.api_key).toBe("fixture-only-key")
    return route.fulfill({json: {
      ...initial, revision: 1, username: data.username, key_stored: true, sender: data.sender,
      templates: data.templates, requested: data.requested, test_enabled: data.test_enabled,
    }})
  })
  await page.route("**/v1/sms/history", route => route.fulfill({json: []}))
  let probes = 0
  await page.route("**/v1/sms/probe", route => ++probes === 1
    ? route.fulfill({ status: 502 })
    : route.fulfill({ json: {
      credits: "251.25", sender_lines: ["30009001"], sender_lines_status: "available",
    } }))
  const receipt = {
    id: "00000000-0000-4000-8000-000000000001",
    at: "2026-12-28T22:00:00Z", masked_mobile: "••••6789",
    mode: "sender", state: "accepted", provider_code: null,
    checked_at: null, can_check_delivery: true,
  }
  await page.route("**/v1/sms/test", route => {
    const body = route.request().postDataJSON()
    expect(body.mobile).toBe("09123456789")
    expect(body.destination_confirmed).toBe(true)
    return route.fulfill({ json: receipt })
  })
  await page.route("**/v1/sms/history/*/delivery", route => route.fulfill({
    json: { ...receipt, state: "delivered", provider_code: 1 },
  }))
  await page.goto("/#sms")
  const section = page.getByRole("region", { name: "ملی پیامک" })
  const approve = async () => {
    const dialog = page.getByRole("dialog")
    await dialog.getByLabel("رمز حساب مالک").fill("fixture local proof")
    await dialog.getByLabel("کد شش‌رقمی تازه").fill("123456")
    await dialog.getByRole("button", {name: "تأیید و ادامه"}).click()
    await expect(dialog).not.toBeVisible()
  }
  await section.getByLabel("نام کاربری ملی‌پیامک").fill("fixture-provider")
  const key = section.getByLabel("کلید API")
  await expect(key).toHaveAttribute("type", "password")
  await key.fill("fixture-only-key")
  await section.getByLabel("خط فرستنده", {exact: true}).fill("30009001")
  await section.getByLabel("اجازهٔ ارسال آزمایشی دستی").check()
  await section.getByRole("button", {name: "ذخیرهٔ تنظیمات"}).click()
  await approve()
  await expect(key).toHaveValue("")
  await expect(section.getByText("اعتبارنامه ثبت شده")).toBeVisible()
  const check = section.getByRole("button", { name: "بررسی اتصال و اعتبار" })
  await check.click()
  await approve()
  await expect(section.getByRole("alert")).toBeVisible()
  await expect(check).toBeEnabled()
  await check.click()
  await approve()
  await expect(section.getByText("251.25")).toBeVisible()
  await expect(section.getByRole("alert")).toHaveCount(0)
  expect(probes).toBe(2)
  await section.getByLabel("شمارهٔ مقصد").fill("09123456789")
  await section.getByLabel("اجازهٔ دریافت پیامک از صاحب شماره گرفته شده است.").check()
  await section.getByRole("button", { name: "بررسی و ارسال پیامک" }).click()
  await approve()
  const delivery = section.getByRole("row").filter({hasText: "••••6789"})
  await expect(delivery).toContainText("پذیرفته‌شده توسط پیام‌رسان")
  await delivery.getByRole("button", { name: "استعلام" }).click()
  await approve()
  await expect(delivery).toContainText("تحویل به گوشی")
  await expect(section.getByText("09123456789", {exact: true})).toHaveCount(0)
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390)
  if (process.env.SANETRADE_SMS_SCREEN_DIR) {
    await page.evaluate(() => window.scrollTo(0, 0))
    await page.screenshot({path: process.env.SANETRADE_SMS_SCREEN_DIR + "/sms-dark-mobile.png", fullPage: true})
  }
  await page.getByRole("button", {name: "پوستهٔ روشن"}).click()
  await page.setViewportSize({width: 1440, height: 940})
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light")
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(1440)
  if (process.env.SANETRADE_SMS_SCREEN_DIR) {
    await page.evaluate(() => window.scrollTo(0, 0))
    await page.screenshot({path: process.env.SANETRADE_SMS_SCREEN_DIR + "/sms-light-desktop.png", fullPage: true})
  }
})