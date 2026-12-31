import { expect, test } from "@playwright/test"

test("mobile sign-in handles localized codes, rate limits, recovery and theme", async ({page}) => {
  await page.setViewportSize({width: 390, height: 844})
  await page.route("**/v1/auth/session", route =>
    route.fulfill({ json: { production: true, managed: true, role: null } }))
  await page.route("**/v1/auth/sms/options", route =>
    route.fulfill({ json: { sign_in: false, recover_password: false } }))
  const codes: string[] = []
  await page.route("**/v1/auth/login", route => {
    codes.push(route.request().postDataJSON().code)
    return route.fulfill({ status: codes.length === 1 ? 401 : 429 })
  })
  await page.goto("/")
  await page.getByRole("button", { name: "پوستهٔ روشن" }).click()
  await page.reload()
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light")
  await expect(page.locator(".entry-art")).toBeHidden()
  await page.getByLabel("نام کاربری", {exact: true}).fill("browser-fixture")
  const secret = page.getByLabel("رمز ورود")
  await secret.fill(crypto.randomUUID())
  await page.getByRole("button", { name: "نمایش رمز" }).click()
  await expect(secret).toHaveAttribute("type", "text")
  const code = page.getByLabel("کد یک‌بارمصرف", {exact: true})
  await code.fill("۱۲۳ ٤٥٦")
  await expect(code).toHaveValue("123456")
  const submit = page.getByRole("button", { name: "ورود", exact: true })
  await submit.click()
  await expect(page.getByRole("alert")).toContainText("ورود تأیید نشد")
  await expect(secret).toHaveAttribute("type", "password")
  await expect(code).toHaveValue("")
  await page.getByRole("button", {name: "استفاده از کد بازیابی"}).click()
  await page.getByLabel("کد بازیابی", {exact: true}).fill("A".repeat(32))
  await submit.click()
  await expect(page.getByRole("alert")).toContainText("تعداد تلاش‌ها")
  expect(codes).toEqual(["123456", "a".repeat(32)])
  await expect(page.locator("#rail")).toHaveCount(0)
  await page.setViewportSize({width:320,height:640})
  await expect(page.getByText("فعال‌سازی حساب تازه یا بازنشانی‌شده")).toHaveCount(0)
  await page.goto("/activate")
  await expect(page.getByLabel("نام کاربری حساب تازه")).toBeVisible()
  expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(320)
})

test("overview links to historical runs and the rule builder with back navigation", async ({page}) => {
  await page.route("**/v1/**", route => {
    const path = new URL(route.request().url()).pathname
    const fixture: Record<string, unknown> = {
      "/v1/auth/session": {production:true,role:"owner"},
      "/v1/panel-readiness": {status:"ready",database:"reachable"},
      "/v1/capture-status": {status:"unavailable",reasons:[],market:"UNKNOWN",tick_flow:"UNKNOWN"},
    }
    return route.fulfill({json: fixture[path] ?? []})
  })
  await page.goto("/")
  await expect(page.locator(".service-state")).toHaveAttribute("data-state","ready")
  await page.setViewportSize({width:390,height:844})
  const menu = page.getByRole("button", {name:"فهرست بخش‌ها"})
  await menu.click()
  await expect(page.getByRole("button", {name:"بستن منو"})).toBeFocused()
  await page.keyboard.press("Escape")
  await expect(menu).toBeFocused()
  await page.getByRole("link", { name: "بک‌تست", exact: true }).click()
  const history = page.getByRole("region", {name:"بک‌تست تاریخچهٔ xChief"})
  await expect(history).toBeVisible()
  await expect(page).toHaveURL(/#workspace\/runs$/)
  await page.getByRole("link", {name:/ساخت نسخهٔ دارای قواعد/}).click()
  await expect(page.getByRole("heading", {name:"نسخه‌های استراتژی"})).toBeVisible()
  await expect(history).toBeHidden()
  await page.goBack()
  await expect(history).toBeVisible()
  await page.reload()
  await expect(history).toBeVisible()
})
