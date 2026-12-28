import { expect, test } from "@playwright/test"

test("owner can check SMS diagnostics, recover from an error and see sending is off", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.route("**/v1/auth/session", route =>
    route.fulfill({ json: { production: true, role: "owner" } }))
  await page.route("**/v1/panel-readiness", route =>
    route.fulfill({ json: { status: "ready", database: "reachable" } }))
  await page.route("**/v1/sms/status", route => route.fulfill({ json: {
    provider: "MeliPayamak", configured: true, diagnostics_enabled: true,
    sending_enabled: false, sms_mfa_enabled: false, sender: "30009001", otp_body_id: 37,
  } }))
  let probes = 0
  await page.route("**/v1/sms/probe", route => ++probes === 1
    ? route.fulfill({ status: 502 })
    : route.fulfill({ json: {
      credits: "251.25", sender_lines: ["30009001"], sender_lines_status: "available",
    } }))
  await page.goto("/#sms")
  const section = page.getByRole("region", { name: "ملی پیامک" })
  await expect(section.getByText("غیرفعال")).toHaveCount(2)
  const check = section.getByRole("button", { name: "بررسی اتصال و اعتبار" })
  await check.click()
  await expect(section.getByRole("alert")).toBeVisible()
  await expect(check).toBeEnabled()
  await check.click()
  await expect(section.getByRole("status")).toContainText("251.25")
  await expect(section.getByRole("alert")).toHaveCount(0)
  await expect(check).toBeEnabled()
  expect(probes).toBe(2)
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390)
})
