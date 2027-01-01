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
  test.skip(!server || !qualifiedWindow, "Requires a private qualified replay window")
  test.setTimeout(60_000)
  await page.goto(server!)
  await page.getByLabel("نام کاربری", {exact: true}).fill("browser-fixture")
  await page.getByLabel("رمز ورود").fill(process.env.SANETRADE_WORKSPACE_FIXTURE_PASSWORD!)
  await page.getByLabel("کد یک‌بارمصرف").fill(process.env.SANETRADE_WORKSPACE_FIXTURE_CODE!)
  const signed = page.waitForResponse(item => item.url().endsWith("/v1/auth/login"))
  await page.getByRole("button", {name: "ورود", exact: true}).click()
  const {access_token} = await (await signed).json()
  const headers = {Authorization: "Bearer " + access_token}
  const strategy = await page.request.post(server + "/v1/workspace/strategies", {
    headers,
    data: {title: "آزمون بومی پژوهشی", spread_ticks: 0, fee_minor: 0, atr_ticks: 4, rules: {
      schema_version: 1,
      entry: {combine: "all", conditions: [{kind: "structure", flag: "bos", expected: true}]},
      exit: {combine: "any", conditions: [{kind: "structure", flag: "choch", expected: true}]},
    }},
  })
  expect(strategy.status()).toBe(201)
  await page.locator('[data-page="workspace"]').click()
  const lab = page.getByRole("region", {name: "فضای اجرای پژوهش"})
  await lab.getByRole("button", {name: "بک‌تست و بهینه‌سازی"}).click()
  const form = lab.getByRole("region", {name: "بک‌تست تاریخچهٔ xChief"})
  for (const [label, value] of [
    ["شروع تاریخچه", qualifiedWindow!], ["پایان تاریخچه", qualifiedWindow!],
    ["سرمایهٔ پژوهشی USD", "1000"], ["تعداد کندل حرکت H4", "5"],
    ["حد مهلت ورود (ثانیه)", "60"], ["حد انحراف ورود (تیک)", "20"], ["لغزش فرضی هر سمت (تیک)", "1"],
  ] as const) {
    await form.getByLabel(label).fill(value)
  }
  await form.getByRole("button", {name: "سناریوی پژوهشی xPRIME · ۳ دلار هر سمت"}).click()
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
  await trades.selectOption("2")
  await expect(chart.getByText("حد ضرر", {exact: false})).toBeVisible()
  const gallery = process.env.SANETRADE_SCREEN_DIR
  if (gallery) await chart.screenshot({path: gallery + "/qualified-execution.png", animations: "disabled"})
  if (process.env.SANETRADE_GRID_CHECK === "1") {
    test.setTimeout(150_000)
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
})
