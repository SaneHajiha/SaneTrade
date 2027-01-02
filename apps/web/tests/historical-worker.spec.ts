import { createHmac,randomBytes } from "node:crypto"
import { readFile, writeFile } from "node:fs/promises"
import { expect, test } from "@playwright/test"

const server = process.env.SANETRADE_WORKSPACE_TEST_URL
const qualifiedWindow = process.env.SANETRADE_QUALIFIED_WINDOW

test("owner submits the native archive to the PostgreSQL worker and exports a structural result", async ({page}) => {
  test.skip(!server || !process.env.SANETRADE_BROWSER_ARCHIVE_ROOT || !!qualifiedWindow, "Uses a private structural archive")
  test.setTimeout(60_000)
  await page.goto(server!)
  await page.getByLabel("نام کاربری", {exact: true}).fill("browser-fixture")
  await page.getByLabel("رمز ورود").fill(process.env.SANETRADE_WORKSPACE_FIXTURE_PASSWORD ?? "")
  await page.getByLabel("کد یک‌بارمصرف").fill(process.env.SANETRADE_WORKSPACE_FIXTURE_CODE ?? "")
  await page.getByRole("button", {name: "ورود", exact: true}).click()
  await page.locator('[data-page="workspace"]').click()
  const lab = page.getByRole("region", {name: "فضای اجرای پژوهش"})
  await lab.getByLabel("عنوان").fill("پژوهش ساختاری xChief")
  await lab.getByLabel("اسپرد مصنوعی، Tick").fill("2")
  await lab.getByLabel("هزینهٔ مصنوعی، دهم واحد").fill("1")
  await lab.getByLabel("ATR مصنوعی، Tick").fill("4")
  await lab.getByText("قواعد ورود و خروج · سازندهٔ بصری").click()
  await lab.getByRole("button", {name: "افزودن قواعد پژوهشی"}).click()
  await lab.getByRole("button", {name: "ذخیرهٔ نسخه"}).click()
  await lab.getByRole("button", {name: "بک‌تست و بهینه‌سازی"}).click()
  const form = lab.getByRole("region", {name: "بک‌تست تاریخچهٔ xChief"})
  await form.getByLabel("شروع تاریخچه").fill("2026-03-02")
  await form.getByLabel("پایان تاریخچه").fill("2026-11-13")
  await form.getByRole("button", {name: "بررسی پوشش بازه"}).click()
  await expect(form.getByRole("status")).toContainText("شاهد مستقل اجرای مالی موجود نیست.")
  await expect(form.getByRole("status")).toContainText("H4 بومی")
  await form.getByLabel("سرمایهٔ پژوهشی USD").fill("1000")
  await form.getByLabel("تعداد کندل حرکت H4").fill("5")
  await form.getByLabel("حد مهلت ورود (ثانیه)").fill("60")
  await form.getByLabel("حد انحراف ورود (تیک)").fill("20")
  await form.getByLabel("لغزش فرضی هر سمت (تیک)").fill("0")
  await expect(form.getByRole("checkbox", {name: "استفاده از کمیسیون مستند xChief و اسپرد مشاهده‌شده"})).toHaveCount(0)
  await form.getByRole("button", {name: "سناریوی پژوهشی xPRIME · ۳ دلار هر سمت"}).click()
  await expect(form.getByLabel("کمیسیون فرضی هر سمت و لات")).toHaveValue("3")
  const submitted = page.waitForResponse(item =>
    item.url().endsWith("/v1/workspace/runs") && item.request().method() === "POST")
  await form.getByRole("button", {name: "ثبت بک‌تست تاریخی"}).click()
  expect((await submitted).status()).toBe(201)
  const run = lab.getByRole("row").filter({hasText: "· تاریخچهٔ xChief"})
  const open = run.getByRole("button", {name: "مشاهدهٔ نتیجهٔ تاریخی"})
  await expect(open).toBeVisible({timeout: 26000})
  await open.click()
  await expect(lab.getByRole("region", {name: "نمودار کندلی اجرای تاریخی"}).locator("canvas").first()).toBeVisible()
  await expect(lab.getByText("RESEARCH_UNVERIFIED · UNVERIFIED_DST")).toBeVisible()
  const limitations = lab.getByRole("region", {name: "محدودیت‌های گزارش"})
  await expect(limitations).toContainText("پوشش کامل M1 و قیمت‌های خرید و فروش با ساعت UTC")
  await expect(limitations).toContainText("سند هزینهٔ حساب برای این اجرا ثبت نشده است.")
  await expect(limitations).toContainText("ماندهٔ پس از تسویه")
  await expect(limitations).toContainText("نقطهٔ B لازم است.")
  await expect(limitations).not.toContainText("NO_REVIEWED_UTC_AND_COMPLETE_M1_BID_ASK")
  const json = page.waitForEvent("download")
  await run.getByRole("button", {name: "گزارش اجرا JSON"}).click()
  const report = JSON.parse(await readFile(await (await json).path(), "utf8"))
  expect(report.provenance).toBe("RESEARCH_UNVERIFIED")
  expect(report.parameters.commission_basis).toBe("SCENARIO")
  expect(report.parameters.commission_per_lot_side).toBe("3")
  expect(report.costs).toBe("HYPOTHETICAL")
  expect(report.execution).toBe("STRUCTURAL_ONLY")
  expect(report.h4_steps).toBeGreaterThan(80)
  expect(report.portfolios).toEqual([])
  expect(report.chart_bars.length).toBeGreaterThan(80)
  const workbook = page.waitForEvent("download")
  await run.getByRole("button", {name: "گزارش اجرا Excel"}).click()
  const spreadsheet = await readFile(await (await workbook).path())
  expect(spreadsheet.subarray(0, 2).toString()).toBe("PK")
  if (process.env.SANETRADE_OWNER_REPORT) {
    const {snapshot_days, m1_chart_days, parameters, execution, provenance,
      source_sha256, h4_steps, gap_resets, candidates, unavailable} = report
    await writeFile(process.env.SANETRADE_OWNER_REPORT, JSON.stringify({
      parameters, execution, provenance, source_sha256, h4_steps, gap_resets,
      snapshot_days: snapshot_days.length, m1_chart_days: m1_chart_days.length,
      candidates: candidates.length, unavailable,
    }))
  }
})

test("qualified native execution shows the chart and validates the portfolio report", async ({page}) => {
  test.skip(process.env.SANETRADE_MOBILE_PILOT==="1" || !server || !qualifiedWindow, "Requires a private qualified replay window")
  test.setTimeout(60_000)
  await page.goto(server!)
  await page.getByLabel("نام کاربری", {exact: true}).fill("browser-fixture")
  await page.getByLabel("رمز ورود").fill(process.env.SANETRADE_WORKSPACE_FIXTURE_PASSWORD!)
  await page.getByLabel("کد یک‌بارمصرف").fill(process.env.SANETRADE_WORKSPACE_FIXTURE_CODE!)
  const signed = page.waitForResponse(item => item.url().endsWith("/v1/auth/login"))
  await page.getByRole("button", {name: "ورود", exact: true}).click()
  const {access_token} = await (await signed).json()
  const headers = {Authorization: "Bearer " + access_token}
  await checkStudy(page,headers)
})

async function checkStudy(page:import("@playwright/test").Page,headers:Record<string,string>){
  await page.locator('[data-page="workspace"]').click()
  const lab = page.getByRole("region", {name: "فضای اجرای پژوهش"})
  await lab.getByRole("button", {name: "بک‌تست و بهینه‌سازی"}).click()
  const form = lab.getByRole("region", {name: "بک‌تست تاریخچهٔ xChief"})
  if (process.env.SANETRADE_STUDIO==="1") {
    test.setTimeout(240000)
    await expect(lab.getByRole("link",{name:/ساخت نسخهٔ دارای قواعد/})).toBeVisible()
    await form.getByRole("button",{name:"ثبت بک‌تست تاریخی"}).click()
    await expect(form.getByRole("alert")).toBeVisible()
    const preview=page.waitForResponse(item=>item.url().endsWith("/studio")&&item.request().method()==="POST")
    await lab.getByRole("button",{name:"کپی قالب و شروع نمونهٔ تاریخی"}).click()
    const traced=await preview
    expect(traced.status()).toBe(200)
    const trace=await traced.json()
    expect(trace.frames.length).toBeGreaterThan(1)
    expect(trace.scope).toBe("STRUCTURE_ONLY")
    await expect(form.getByLabel("شروع تاریخچه")).toHaveValue(qualifiedWindow!)
    await expect(form.getByLabel("فاصلهٔ حد ضرر ثابت")).toHaveValue("20")
    await expect(form.getByLabel("فاصلهٔ حد سود فروش ثابت")).toHaveValue("40")
    await expect(form.locator(".st-chart canvas").first()).toBeVisible()
    const slider=form.getByLabel("آخرین کندل قابل مشاهده")
    await form.getByRole("button",{name:"قبلی",exact:true}).click()
    await expect(slider).toHaveValue(String(trace.frames.length-1))
    await form.getByRole("button",{name:"بعدی",exact:true}).click()
    for (const width of [1440,820,390]) {
      await page.setViewportSize({width,height:1024})
      for(const theme of ["light","dark"]){
        await page.evaluate(t=>{document.documentElement.dataset.theme=t},theme)
        await expect.poll(()=>page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1)).toBe(true)
        if(process.env.SANETRADE_SCREEN_DIR) await form.screenshot({path:process.env.SANETRADE_SCREEN_DIR+"/studio-"+theme+"-"+width+".png",animations:"disabled"})
      }
    }
    await page.setViewportSize({width:1440,height:950})
    await form.locator(".st-controls summary").click()
    const factor=form.locator('input[name="target_atr"]')
    await factor.fill("2.1")
    await form.getByRole("button",{name:"واگرد",exact:true}).click()
    await expect(factor).toHaveValue("2")
    await form.getByRole("button",{name:"ازنو",exact:true}).click()
    await expect(factor).toHaveValue("2.1")
    await form.locator('input[name="end_hour"]').fill("1")
    await form.locator('input[name="start_hour"]').fill("1")
    await form.getByRole("button",{name:"ثبت بک‌تست تاریخی"}).click()
    await expect(form.getByText(/برای فیلتر ساعت/)).toBeVisible()
    await form.getByRole("button",{name:"بازنشانی این بخش"}).click()
    await form.locator('input[name="daily_count"]').fill("3")
    await form.locator(".st-controls summary").click()
  } else {
  const strategy = await page.request.post(server + "/v1/workspace/strategies", {
    headers,
    data: {title: "آزمون بومی پژوهشی", spread_ticks: 0, fee_minor: 0, atr_ticks: 4, rules: {
      schema_version: 1,
      entry: {combine: "all", conditions: [{kind: "structure", flag: "bos", expected: true}]},
      exit: {combine: "any", conditions: [{kind: "structure", flag: "choch", expected: true}]},
    }},
  })
  expect(strategy.status()).toBe(201)
  await lab.getByRole("button",{name:"به‌روزرسانی فهرست"}).click()
  for (const [label, value] of [
    ["شروع تاریخچه", qualifiedWindow!], ["پایان تاریخچه", qualifiedWindow!],
    ["سرمایهٔ پژوهشی USD", "1000"], ["تعداد کندل حرکت H4", "5"],
    ["حد مهلت ورود (ثانیه)", "60"], ["حد انحراف ورود (تیک)", "20"], ["لغزش فرضی هر سمت (تیک)", "1"],
  ] as const) {
    await form.getByLabel(label).fill(value)
  }
  await form.getByRole("button", {name: "سناریوی پژوهشی xPRIME · ۳ دلار هر سمت"}).click()
  }
  await form.getByRole("button", {name: "ثبت بک‌تست تاریخی"}).click()
  const open = lab.getByRole("button", {name: "مشاهدهٔ نتیجهٔ تاریخی"})
  await expect(open).toBeVisible({timeout: 26000})
  await open.click()
  const chart = lab.getByRole("region", {name: "نمودار کندلی اجرای تاریخی"})
  await expect(chart.locator("canvas").first()).toBeVisible()
  const trades = chart.getByLabel("معامله روی نمودار")
  if (process.env.SANETRADE_EXPECT_NO_SETUP === "1") {
    await expect(lab.getByText("ساختار ورود در پنجره شکل نگرفت", {exact: true})).toBeVisible()
    await expect(trades).toHaveCount(0)
    const download = page.waitForEvent("download")
    await lab.getByRole("button", {name: "گزارش اجرا JSON"}).click()
    const result = JSON.parse(await readFile(await (await download).path(), "utf8"))
    expect(result.provenance).toBe("RESEARCH_UNVERIFIED")
    expect(result.execution).toBe("M1_CHECKED_BID_ASK")
    expect(result.parameters.commission_basis).toBe("SCENARIO")
    expect(result.diagnostics.result).toBe("NO_SETUP")
    expect(result.diagnostics.warmup_h4).toBeGreaterThanOrEqual(result.diagnostics.minimum_warmup_h4)
    expect(result.portfolios.map((item: {settled: number}) => item.settled)).toEqual([0, 0, 0])
    if (process.env.SANETRADE_SCREEN_DIR) {
      await chart.screenshot({path: process.env.SANETRADE_SCREEN_DIR + "/native-no-setup.png", animations: "disabled"})
    }
    return
  }
  await expect(trades.locator("option")).toHaveCount(3)
  if(process.env.SANETRADE_STUDIO==="1"){
    await lab.locator("button.st-trade-link").nth(1).click()
    await expect(trades).toHaveValue("1")
    await chart.getByRole("button",{name:"کل بازه",exact:true}).click()
    await chart.getByRole("button",{name:"حدود",exact:true}).click()
    await expect(chart.getByRole("button",{name:"حدود",exact:true})).toHaveAttribute("aria-pressed","false")
    await chart.getByRole("button",{name:"حدود",exact:true}).click()
  }
  await trades.selectOption("2")
  await expect(chart.getByText("حد ضرر", {exact: false})).toBeVisible()
  const gallery = process.env.SANETRADE_SCREEN_DIR
  if (gallery) await chart.screenshot({path: gallery + "/qualified-execution.png", animations: "disabled"})
  if (process.env.SANETRADE_GRID_CHECK === "1") {
    test.setTimeout(180_000)
    if(process.env.SANETRADE_MOBILE_PILOT==="1") for (const kind of ["CSV","JSON","Excel"]){
      const exported=page.waitForEvent("download")
      await lab.getByRole("button",{name:"گزارش اجرا "+kind,exact:true}).click()
      expect((await readFile(await (await exported).path())).length).toBeGreaterThan(20)
    }
    await expect(lab.getByRole("button",{name:"چاپ یا ذخیرهٔ PDF"})).toBeVisible()
    await lab.getByText("تنظیم Optuna تاریخی").click()
    const queued = page.waitForResponse(item=>item.url().endsWith("/workspace/runs") && item.request().method()==="POST")
    await lab.getByRole("button",{name:"اجرای ۴ ترکیب تاریخی"}).click()
    const response=await queued
    expect(response.status()).toBe(201)
    const grid=await response.json()
    expect(grid.provenance).toBe("RESEARCH_UNVERIFIED")
    const row=lab.getByRole("row").filter({has:page.getByRole("button",{name:"مقایسهٔ ترکیب‌ها"})})
    await expect(row.getByRole("progressbar")).toHaveAttribute("value",/^[123]$/,{timeout:40_000})
    await row.getByRole("button",{name:"توقف"}).click()
    const stopped=Number(await row.getByRole("progressbar").getAttribute("value"))
    expect(stopped).toBeGreaterThanOrEqual(1)
    await row.getByRole("button",{name:"ادامه"}).click()
    const downloadButton = row.getByRole("button",{name:"گزارش مقایسه JSON"})
    await expect(downloadButton).toBeVisible({timeout:95000})
    const download=page.waitForEvent("download")
    await downloadButton.click()
    const result=JSON.parse(await readFile(await (await download).path(),"utf8"))
    expect(result.id).toBe(grid.id)
    if(process.env.SANETRADE_STUDIO==="1")expect(grid.historical_study.controls.daily_count).toBe(3)
    expect(result.grid_rows).toHaveLength(4)
    expect(new Set(result.grid_rows.map((r:{source:string})=>r.source)).size).toBe(1)
    expect(new Set(result.grid_rows.map((r:{replay:string})=>r.replay)).size).toBe(4)
    for (const point of result.grid_rows) {
      expect(point.observations.map((b:{settled:number})=>b.settled)).toEqual([1,1,1])
    }
    expect(Object.keys(result.grid_fronts).sort()).toEqual(["ATR_A","ATR_B","FIXED"])
    await row.getByRole("button",{name:"مقایسهٔ ترکیب‌ها"}).click()
    const comparison=lab.getByRole("region",{name:"تحلیل حساسیت تاریخی"})
    await comparison.locator("summary").first().click()
    await expect(comparison.getByText("روی مرز پارتو",{exact:false}).first()).toBeVisible()
    for (const width of [1440,820,390]){
      await page.setViewportSize({width,height:960})
      await expect.poll(()=>comparison.evaluate(e=>e.scrollWidth<=e.clientWidth+1 && e.getBoundingClientRect().right<=innerWidth+1)).toBe(true)
      await comparison.evaluate(el=>el.scrollIntoView({block:"start",behavior:"instant"}))
      await expect.poll(()=>comparison.evaluate(e=>{
        const title=e.querySelector("strong")!
        const r=title.getBoundingClientRect()
        return title.contains(document.elementFromPoint(r.left+r.width/2,r.top+r.height/2))
      })).toBe(true)
      if (gallery) {
        await page.setViewportSize({width,height:Math.max(960,await comparison.evaluate(e=>e.scrollHeight+240))})
        await comparison.evaluate(el=>el.scrollIntoView({block:"start",behavior:"instant"}))
      }
      if (gallery) await comparison.screenshot({path: gallery + "/grid-pilot-"+width+".png",animations:"disabled"})
    }
  }
}
function codeAt(seed: string, offset: number) {
  const alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"
  const bits = Array.from(seed, char => alphabet.indexOf(char).toString(2).padStart(5, "0")).join("")
  const key = Buffer.from(bits.match(/.{8}/g)!.map(byte => parseInt(byte, 2)))
  const time = Buffer.alloc(8)
  time.writeBigUInt64BE(BigInt(Math.floor(Date.now() / 30000) + offset))
  const digest = createHmac("sha1", key).update(time).digest()
  const position = digest[digest.length - 1] & 15
  return String((digest.readUInt32BE(position) & 0x7fffffff) % 1000000).padStart(6, "0")
}


test("managed mobile invitation through historical replay and export with synthetic SMS", async ({browser,page})=>{
  test.skip(process.env.SANETRADE_MOBILE_PILOT!=="1" || !server || !qualifiedWindow || !process.env.SANETRADE_SYNTHETIC_INBOX, "loopback worker required")
  test.setTimeout(180000)
  await page.goto(server!)
  await page.getByLabel("نام کاربری",{exact:true}).fill("browser-fixture")
  await page.getByLabel("رمز ورود").fill(process.env.SANETRADE_WORKSPACE_FIXTURE_PASSWORD!)
  await page.getByLabel("کد یک‌بارمصرف").fill(process.env.SANETRADE_WORKSPACE_FIXTURE_CODE!)
  await page.getByRole("button",{name:"ورود",exact:true}).click()
  await page.locator('[data-page="accounts"]').click()
  const access=page.getByRole("region",{name:"مدیریت کاربران و سطح دسترسی"})
  await access.getByRole("button",{name:"مشاهدهٔ کاربران"}).click()
  await access.getByText("ساخت حساب",{exact:true}).click()
  await access.getByRole("combobox",{name:"نقش",exact:true}).selectOption("backtest-researcher")
  const initial = randomBytes(24).toString("base64url")
  const personal = randomBytes(24).toString("base64url")
  await access.getByLabel("نام نمایشی").fill("کاربر مرورگر")
  await access.getByLabel("نام کاربری تازه").fill("browser-member")
  await access.getByLabel("موبایل کاربر").fill("۰۹۱۲۳۴۵۶۷۸۹")
  await access.getByLabel("رمز اولیهٔ خصوصی").fill(initial)
  await access.getByRole("button", { name: "ساخت و دریافت کد فعال‌سازی" }).click()
  const invitation = await access.getByRole("link", { name: "پیوند خصوصی فعال‌سازی" }).getAttribute("href")
  expect(invitation).toMatch(/^\/activate#login=browser-member&code=[a-zA-Z0-9_-]{32}$/)
  const isolated = await browser.newContext({viewport:{width:1440,height:960}})
  try {
    const member = await isolated.newPage()
    await member.goto(new URL(invitation!, server!).href)
    await expect(member).toHaveURL(new URL("/activate", server!).href)
    await expect(member.getByLabel("نام کاربری حساب تازه")).toHaveValue("browser-member")
    await expect(member.getByLabel("کد فعال‌سازی خصوصی")).toHaveValue(/^[a-zA-Z0-9_-]{32}$/)
    await member.getByLabel("رمز اولیه", { exact: true }).fill(initial)
    await member.getByLabel("رمز تازهٔ شخصی").fill(personal)
    const [enrollment] = await Promise.all([
      member.waitForResponse(item => item.url().endsWith("/v1/auth/enrollment/start")),
      member.getByRole("button", { name: "دریافت QR" }).click(),
    ])
    expect(enrollment.status()).toBe(200)
    await expect(member.getByRole("img", { name: "QR اتصال Authenticator" })).toBeVisible()
    await member.getByText("تنظیم دستی Authenticator").click()
    const uri = await member.locator("p[dir=ltr]").innerText()
    const seed = new URL(uri).searchParams.get("secret")!
    await member.getByLabel("کد شش‌رقمی تازه").fill(codeAt(seed, -1))
    const [confirmed] = await Promise.all([
      member.waitForResponse(item => item.url().endsWith("/v1/auth/enrollment/confirm")),
      member.getByRole("button", { name: "تأیید و دریافت کد بازیابی" }).click(),
    ])
    expect(confirmed.status()).toBe(200)
    await expect(member.getByRole("region", { name: "کدهای بازیابی حساب" }).getByRole("listitem")).toHaveCount(8)
    await member.getByRole("button", { name: "کدها را ذخیره کردم" }).click()

    await member.getByRole("link",{name:"بازگشت به ورود"}).click()
    await member.getByLabel("نام کاربری",{exact:true}).fill("browser-member")
    await member.getByLabel("رمز ورود").fill(personal)
    await member.getByLabel("کد یک‌بارمصرف").fill(codeAt(seed,0))
    await member.getByRole("button",{name:"ورود",exact:true}).click()
    await member.locator('[data-page="security"]').click()
    const phone=member.getByRole("region",{name:"تأیید تلفن همراه"})
    await phone.getByLabel("شمارهٔ همراه").fill("09123456789")
    await phone.getByLabel("رمز فعلی").fill(personal)
    await phone.getByLabel("کد Authenticator").fill(codeAt(seed,1))
    await phone.getByRole("button",{name:"درخواست کد تأیید"}).click()
    await expect(phone.getByLabel("کد پیامکی")).toBeVisible()
    const inbox=process.env.SANETRADE_SYNTHETIC_INBOX!
    await phone.getByLabel("کد پیامکی").fill(await readFile(inbox+"/fixture-635762","ascii"))
    await expect(phone.getByRole("status")).toContainText("تأیید شده است")
    await member.close()
    const researcher=await isolated.newPage()
    await researcher.goto(server!)
    const sms=researcher.getByRole("region",{name:"دسترسی حساب با پیامک"})
    await sms.getByRole("button",{name:"ورود با کد پیامکی"}).click()
    await sms.getByRole("combobox").selectOption("mobile")
    await sms.locator("input[name=login]").fill("+989123456789")
    await sms.getByLabel("رمز حساب").fill(personal)
    const blocked=researcher.waitForResponse(item=>item.url().endsWith("/auth/sms/sign_in/start"))
    await sms.getByRole("button",{name:"درخواست کد"}).click()
    expect((await blocked).status()).toBe(429)
    // Let the actual server-side one-minute resend interval elapse.
    await new Promise(resolve=>setTimeout(resolve,61000))
    await sms.getByLabel("رمز حساب").fill(personal)
    await sms.getByRole("button",{name:"درخواست کد"}).click()
    await expect(sms.locator("input[name=code]")).toBeVisible()
    await sms.getByLabel("رمز حساب").fill(personal)
    const signed=researcher.waitForResponse(item=>item.url().endsWith("/auth/sms/sign_in/finish"))
    await sms.locator("input[name=code]").fill(await readFile(inbox+"/fixture-635761","ascii"))
    const response=await signed
    expect(response.status()).toBe(200)
    const headers={Authorization:"Bearer "+(await response.json()).access_token}
    expect((await researcher.request.get(server+"/v1/auth/users",{headers})).status()).toBe(403)
    await checkStudy(researcher,headers)
  }finally{await isolated.close()}
})
