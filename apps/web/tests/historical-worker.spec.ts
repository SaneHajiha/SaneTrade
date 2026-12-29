import { readFile, writeFile } from "node:fs/promises"
import { expect, test } from "@playwright/test"

const server = process.env.SANETRADE_WORKSPACE_TEST_URL

test("owner submits the native archive to the PostgreSQL worker and exports a structural result", async ({page}) => {
  test.skip(!server || !process.env.SANETRADE_BROWSER_ARCHIVE_ROOT, "Uses a private native research archive")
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
