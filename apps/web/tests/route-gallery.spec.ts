import { randomUUID } from "node:crypto"
import { expect, test } from "@playwright/test"

const routes = [
  "capture", "price-chart", "workspace", "research", "data", "notification",
  "sms", "project", "accounts", "security", "help",
]
const workspaceRoutes = [
  ["strategies", "نسخه‌ها و قواعد"],
  ["runs", "بک‌تست و بهینه‌سازی"],
  ["signals", "سیگنال و سناریو"],
  ["ai", "شورای پژوهش"],
  ["audit", "ممیزی"],
] as const

test("owner route inventory in both themes against the disposable API and database", async ({ page }) => {
  const url = process.env.SANETRADE_WORKSPACE_TEST_URL
  const output = process.env.SANETRADE_SCREEN_DIR
  test.skip(!url || !output, "Requires local PostgreSQL gallery fixture")
  test.setTimeout(180_000)
  const failures: string[] = []
  page.on("pageerror", error => failures.push(error.message))
  page.on("response", response => {
    if (response.status() >= 500) failures.push(`${response.status()} ${new URL(response.url()).pathname}`)
  })
  await page.goto(url!)
  await expect(page.getByLabel("نام کاربری", {exact: true})).toBeVisible()
  await page.screenshot({path: `${output}/login.png`, animations: "disabled"})
  await page.getByLabel("نام کاربری", {exact: true}).fill("browser-fixture")
  await page.getByLabel("رمز ورود").fill(process.env.SANETRADE_WORKSPACE_FIXTURE_PASSWORD!)
  await page.getByLabel("کد یک‌بارمصرف").fill(process.env.SANETRADE_WORKSPACE_FIXTURE_CODE!)
  await page.getByRole("button", {name: "ورود", exact: true}).click()
  await expect(page.locator("main .trail h1")).toBeVisible()
  await expect(page.locator("html")).toHaveAttribute("dir", "rtl")
  const inventory = await page.locator("aside [data-page]").evaluateAll(elements =>
    elements.map(el => el.getAttribute("data-page")),
  )
  expect(inventory).toEqual(routes)
  for (const theme of ["dark", "light"] as const) {
    if (theme === "light") await page.getByRole("button", {name: "پوستهٔ روشن"}).click()
    await expect(page.locator("html")).toHaveAttribute("data-theme", theme)
    for (const width of [1440, 820, 390]) {
      await page.setViewportSize({width, height: 900})
      for (const id of routes) {
        await page.evaluate(route => { location.hash = route }, id)
        const nav = page.locator(`[data-page="${id}"]`).first()
        await expect(nav).toHaveAttribute("aria-current", "page")
        const section = page.locator("main .pane:visible")
        await expect(section).toBeVisible()
        await expect(section.getByText("در حال بارگیری…", {exact: true})).toHaveCount(0)
        await expect(section.getByText(/بارگیری (این )?بخش ناموفق بود/)).toHaveCount(0)
        expect.soft(await page.evaluate(() => document.documentElement.scrollWidth), `${id} ${theme} ${width}`)
          .toBeLessThanOrEqual(width + 1)
        await page.screenshot({path: `${output}/${id}-${theme}-${width}.png`, animations: "disabled"})
      }
      for (const [id, label] of workspaceRoutes) {
        await page.evaluate(route => { location.hash = "workspace/" + route }, id)
        const tab = page.getByRole("button", {name: label, exact: true})
        await expect(tab).toHaveAttribute("aria-pressed", "true")
        expect.soft(await page.evaluate(() => document.documentElement.scrollWidth), `${id} ${theme} ${width}`)
          .toBeLessThanOrEqual(width + 1)
        await page.screenshot({
          path: `${output}/workspace-${id}-${theme}-${width}.png`, animations: "disabled",
        })
      }
    }
  }
  await page.evaluate(() => { location.hash = "research" })
  const research = page.getByRole("region", { name: "آزمایشگاه پژوهش" })
  await research.getByRole("button", { name: "اجرای نمونهٔ پژوهشی" }).click()
  const sensitivity = research.getByRole("region", { name: "حساسیت هزینه" })
  const scenario = sensitivity.getByLabel("سناریوی اسپرد")
  await expect(scenario).toHaveValue("base")
  const cost = sensitivity.locator("dd").nth(1)
  const baseCost = await cost.innerText()
  await scenario.selectOption("high")
  await expect(cost).not.toHaveText(baseCost)
  await expect(sensitivity.getByText(/واحد آزمایشی/)).toBeVisible()
  await page.screenshot({path: `${output}/research-sensitivity-light-390.png`, animations: "disabled"})
  await page.evaluate(() => { location.hash = "accounts" })
  await page.getByRole("button", { name: "مشاهدهٔ کاربران" }).click()
  await expect(page.getByText("هنوز حساب مدیریتی دیگری ثبت نشده است.")).toBeVisible()
  await page.locator("summary").getByText("ساخت حساب", { exact: true }).click()
  await page.getByLabel("نام نمایشی", { exact: true }).fill("کاربر پژوهش مرورگر")
  await page.getByLabel("نام کاربری تازه").fill("gallery-analyst")
  await page.getByLabel("رمز اولیهٔ خصوصی").fill(randomUUID() + "Aa4!")
  await page.getByRole("button", { name: "ساخت و دریافت کد فعال‌سازی" }).click()
  await page.getByRole("button", { name: "بستن کد" }).click()
  const list = page.getByRole("region", { name: "فهرست حساب‌ها" })
  await list.getByLabel("جست‌وجوی کاربر").fill("ناشناخته")
  await expect(list.getByText("هیچ حسابی با این فیلترها پیدا نشد.")).toBeVisible()
  await list.getByLabel("جست‌وجوی کاربر").fill("كاربر")
  await list.getByLabel("وضعیت حساب").selectOption("deleted")
  await expect(list.getByRole("table")).toHaveCount(0)
  await list.getByLabel("وضعیت حساب").selectOption("enabled")
  await list.getByRole("button", { name: /gallery-analyst/ }).click()
  await expect(list.getByRole("button", { name: /gallery-analyst/ })).toHaveAttribute("aria-pressed", "true")
  await expect(page.getByRole("heading", { name: /جزئیات حساب.*gallery-analyst/ })).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(391)
  expect(failures).toEqual([])
})
