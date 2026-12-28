import { expect, test } from "@playwright/test"

test("separate private links, live claim, explicit activation and scoped delivery", async ({page})=>{
  test.setTimeout(60000)
  const base = "/v1/workspace/notifications"
  const id = crypto.randomUUID(), pending = crypto.randomUUID()
  const channels: Record<string,string> = {}
  const invitations: Record<string,unknown> = {}
  const commands: Record<string,string> = {}
  const published: unknown[] = []
  const errors: string[] = []
  page.on("pageerror",error=>errors.push(error.message))
  await page.addInitScript(()=>{
    Object.defineProperty(navigator,"clipboard",{value:{writeText:async (text:string)=>{
      document.body.dataset.clip = text
    }}})
  })
  await page.route("**/v1/**",route=>{
    const url = new URL(route.request().url())
    const person = {id, name:"آرمان نمونه", channels, invitations, enabled:channels.telegram==="approved",
      pending_links:channels.telegram==="pending" ? {telegram:pending} : {}}
    const fixtures: Record<string, unknown> = {
      "/v1/auth/session": {production:true,role:"owner"},
      "/v1/panel-readiness": {status:"ready",database:"reachable"},
      "/v1/capture-status": {status:"unavailable",reasons:[],market:"UNKNOWN",tick_flow:"UNKNOWN"},
      [base]: {activation_available:true,dispatch:"OFF"},
      [base+"/recipients"]:[person,{id:crypto.randomUUID(),name:"عضو غیرفعال",channels:{},enabled:false}],
    }
    const ch = url.pathname.split("/").at(-2)!
    if (url.pathname.endsWith("/invite")) {
      const expires_at = new Date(Date.now()+1200000).toISOString()
      const command = "/start " + crypto.randomUUID().replaceAll("-","") + "abcd"
      commands[ch] = command.slice(7)
      channels[ch] = "invited"
      invitations[ch] = {expires_at, feedback: ch==="telegram" ? "owner" : null,
        bot_username:ch+"ExampleBot", polled_at:new Date().toISOString()}
      return route.fulfill({json:{command,expires_at}})
    }
    if (url.pathname.endsWith("/approve")) {
      expect(url.searchParams.get("activate_link")).toBe(pending)
      channels[ch] = "approved"
      return route.fulfill({json:{...person,enabled:true}})
    }
    if (url.pathname.endsWith("/publish")) {
      published.push(route.request().postDataJSON())
      return route.fulfill({json:{event_key:crypto.randomUUID(),records:[]}})
    }
    return route.fulfill({json:fixtures[url.pathname] ?? []})
  })
  const button = (name:string)=>page.getByRole("button",{name,exact:true})
  const shot = async (label:string)=>{
    const dir = process.env.SANETRADE_INVITE_SHOTS
    if (dir) await page.screenshot({path:dir+"/"+label+".png",fullPage:true,animations:"disabled"})
  }
  await page.setViewportSize({width:1440,height:910})
  await page.goto("/")
  await page.locator('[data-page="notification"]').click()
  await expect(button("دعوت تلگرام")).toBeVisible()
  await shot("directory")
  for (const [label,ch,host] of [["تلگرام","telegram","t.me"],["بله","bale","ble.ir"]]){
    await button("دعوت "+label).click()
    await button("کپی لینک "+label).click()
    await expect(page.locator("body")).toHaveAttribute("data-clip","https://"+host+"/"+ch+"ExampleBot?start="+commands[ch])
  }
  await expect(page.getByText(/حساب مالک نمی‌تواند/)).toBeVisible()
  await page.getByText("تنظیمات دریافت، موضوع‌ها و زمان‌بندی").click()
  await page.getByLabel("توضیحات دریافت‌کننده").fill("تغییر ذخیره نشده")
  await page.setViewportSize({width:360,height:840})
  expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(360)
  channels.telegram = "pending"
  delete invitations.telegram
  await button("تأیید و فعال‌سازی تلگرام").click({timeout:11000})
  expect(channels.telegram).toEqual("pending")
  await button("تأیید نهایی").click()
  await expect(page.getByLabel("توضیحات دریافت‌کننده")).toHaveValue("تغییر ذخیره نشده")
  await expect(page.locator(".nc-channel code")).toHaveCount(2)
  await expect(page.locator(".nc-channel code").last()).toHaveText("/start "+commands.bale)
  await button("پیام به این شخص").click()
  await expect(page.getByLabel("تلگرام",{exact:true})).toBeChecked()
  await expect(page.getByLabel("بله",{exact:true})).not.toBeChecked()
  await expect(page.getByText("عضو غیرفعال")).toBeHidden()
  await page.getByLabel("متن پیام").fill("آزمون رابط کاربری")
  await shot("mobile")
  await page.setViewportSize({width:1366,height:850})
  await button("پوستهٔ روشن").click()
  await shot("compose")
  await button("بازبینی و ارسال").click()
  await expect(page.getByRole("dialog")).toContainText("آرمان نمونه (تلگرام)")
  expect(published).toHaveLength(0)
  await button("تأیید نهایی").click()
  await expect(page.getByText("درخواست در صف ثبت شد.")).toBeVisible()
  expect(published).toEqual([expect.objectContaining({channels:["telegram"],recipients:[id],confirmed:true})])
  expect(errors).toEqual([])
})
