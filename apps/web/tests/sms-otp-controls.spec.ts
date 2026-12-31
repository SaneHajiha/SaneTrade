import { expect, test } from "@playwright/test"

test("SMS sign-in expires, permits a proof-bound resend, and submits localized six-digit codes", async ({ page }) => {
  await page.clock.install()
  let started = 0
  let finished = 0
  await page.route("**/v1/**", async route => {
    const path = new URL(route.request().url()).pathname
    if (path === "/v1/auth/session")
      return route.fulfill({ json: { production: true, managed: true, role: null } })
    if (path === "/v1/auth/sms/options")
      return route.fulfill({ json: { sign_in: true, recover_password: false } })
    if (path === "/v1/auth/sms/sign_in/start") {
      started++
      expect(route.request().postDataJSON().login).toBe("browser-fixture")
      return route.fulfill({ status: 202, json: { challenge: String(started), expires_in: 120 } })
    }
    if (path === "/v1/auth/sms/sign_in/finish") {
      finished++
      expect(route.request().postDataJSON()).toEqual({
        login: "browser-fixture", proof: "synthetic-password", challenge: "2", code: "123456",
      })
      return route.fulfill({ status: 401, json: {} })
    }
    return route.fulfill({ status: 403, json: {} })
  })
  await page.goto("/login")
  const sms = page.getByRole("region", { name: "دسترسی حساب با پیامک" })
  await sms.getByRole("button", { name: "ورود با کد پیامکی" }).click()
  await sms.getByLabel("نام کاربری حساب").fill("browser-fixture")
  await sms.getByLabel("رمز حساب").fill("synthetic-password")
  await sms.getByRole("button", { name: "درخواست کد" }).click()
  await expect(sms.getByLabel("کد پیامکی")).toBeFocused()
  await expect(sms.getByRole("button", { name: "درخواست دوباره" })).toBeDisabled()
  await page.clock.fastForward(121_000)
  await expect(sms.getByLabel("کد پیامکی")).toBeDisabled()
  await sms.getByLabel("رمز حساب").fill("synthetic-password")
  await sms.getByRole("button", { name: "درخواست دوباره" }).click()
  await expect(sms.getByLabel("کد پیامکی")).toBeEnabled()
  await sms.getByLabel("رمز حساب").fill("synthetic-password")
  await sms.getByLabel("کد پیامکی").fill("۱۲۳ ٤٥٦")
  await expect(sms.getByRole("alert")).toBeVisible()
  expect(started).toBe(2)
  expect(finished).toBe(1)
})
