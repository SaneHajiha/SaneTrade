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
  expect(failures).toEqual([])
})
