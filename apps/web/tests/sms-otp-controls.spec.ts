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

test("verified mobile is an explicit alias, normalized and masked during confirmation", async ({page}) => {
  let starts = 0
  await page.route("**/v1/**", async route => {
    const path = new URL(route.request().url()).pathname
    if (path === "/v1/auth/session")
      return route.fulfill({ json: { production: true, managed: true, role: null } })
    if (path === "/v1/auth/sms/options")
      return route.fulfill({ json: { sign_in: true, recover_password: false } })
    if (path === "/v1/auth/sms/sign_in/start") {
      starts++
      expect(route.request().postDataJSON()).toMatchObject({ login: "09123456789", by_mobile: true })
      return route.fulfill({status: 202, json: {challenge:"1",expires_in:120}})
    }
    return route.fulfill({status:403,json:{}})
  })
  await page.goto("/login")
  const sms = page.getByRole("region", { name: "دسترسی حساب با پیامک" })
  await sms.getByRole("button", { name: "ورود با کد پیامکی" }).click()
  await sms.getByLabel("شناسهٔ حساب").selectOption("mobile")
  await sms.locator('input[type="tel"]').fill("+۹۸۹۱۲۳۴۵۶۷۸۹")
  await sms.getByLabel("رمز حساب").fill("synthetic-password")
  await sms.getByRole("button",{name:"درخواست کد"}).click()
  await expect(sms.getByLabel("کد پیامکی")).toBeFocused()
  await expect(sms).toContainText("6789")
  await expect(sms).not.toContainText("09123456789")
  expect(starts).toBe(1)
})


test("SYNTHETIC owner confirms a mobile with a new Authenticator proof and localized verification code",async({page})=>{
  let verified=false
  await page.route("**/v1/**",async route=>{
    const path=new URL(route.request().url()).pathname
    if(path==="/v1/auth/session") return route.fulfill({json:{production:true,role:"owner",managed:true}})
    if(path==="/v1/auth/mobile")return route.fulfill({json:{verified}})
    if(path==="/v1/auth/mobile/start"){
      expect(route.request().postDataJSON().authenticator).toBe("123456")
      return route.fulfill({status:202,json:{challenge:"demo",expires_in:120}})
    }
    if(path==="/v1/auth/mobile/confirm"){
      expect(route.request().postDataJSON()).toEqual({mobile:"09123456789",code:"654321",challenge:"demo"})
      verified=true
      return route.fulfill({json:{verified}})
    }
    return route.fulfill({status:403,json:{}})
  })
  await page.goto("/panel#security")
  const section=page.getByRole("region",{name:"تأیید تلفن همراه"})
  await section.getByLabel("شمارهٔ همراه").fill("09123456789",{timeout:8000})
  await section.getByLabel("رمز فعلی").fill("synthetic-browser-only")
  await section.getByLabel("کد Authenticator").fill("۱۲۳۴۵۶")
  await section.getByRole("button",{name:"درخواست کد تأیید"}).click()
  await expect(section.getByRole("button",{name:"درخواست تازه"})).toBeDisabled()
  await section.getByLabel("کد پیامکی").fill("۶۵۴۳۲۱")
  await expect(section).toContainText("شمارهٔ همراه تأیید شده است")
  expect(verified).toBeTruthy()
})
