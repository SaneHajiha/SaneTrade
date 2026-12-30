import { emptyMarketArchive } from "./isolatedApi"
import { expect, test } from "@playwright/test"

test.beforeEach(async ({ page }) => {
  await page.route("**/v1/auth/session", route => route.fulfill({ json: { production: true, role: null } }))
})

test("install metadata launches at the root and all icons decode at the advertised size", async ({ page }) => {
  await page.goto("/#workspace")
  const manifestURL = await page.locator("link[rel=manifest]").getAttribute("href")
  const response = await page.request.get(manifestURL!)
  expect(response.ok()).toBe(true)
  const manifest = await response.json()
  expect(manifest).toMatchObject({ name: "SaneTrade", id: "/", start_url: "/", scope: "/", display: "standalone" })
  expect(manifest.icons).toEqual(expect.arrayContaining([
    expect.objectContaining({ sizes: "192x192" }),
    expect.objectContaining({ sizes: "512x512", purpose: "maskable" }),
  ]))
  const apple = await page.locator("link[rel=apple-touch-icon]").getAttribute("href")
  for (const icon of [...manifest.icons, { src: apple, sizes: "180x180" }]) {
    expect(await page.evaluate(async src => {
      const image = new Image()
      image.src = src
      await image.decode()
      return image.naturalWidth + "x" + image.naturalHeight
    }, icon.src)).toBe(icon.sizes)
  }
  await expect(page.getByRole("button", { name: "ورود", exact: true })).toBeVisible()
})

test("install prompts are one-shot and completed installs hide the button", async ({ page }) => {
  await page.goto("/")
  const button = page.getByRole("button", { name: "نصب برنامه" })
  await expect(button).toBeVisible()
  expect(await page.evaluate(() => {
    const event = Object.assign(new Event("beforeinstallprompt", { cancelable: true }), {
      prompt: async () => {
        document.body.dataset.prompted = "yes"
        return { outcome: "dismissed" }
      }
    })
    window.dispatchEvent(event)
    return event.defaultPrevented
  })).toBe(true)
  await button.click()
  await expect(page.locator("body")).toHaveAttribute("data-prompted", "yes")
  await expect(page.getByRole("dialog")).toBeHidden()
  await button.click()
  await expect(page.getByRole("dialog")).toBeVisible()
  await page.keyboard.press("Escape")
  await page.evaluate(() => window.dispatchEvent(new Event("appinstalled")))
  await expect(button).toHaveCount(0)
})

test("standalone launch keeps the login screen without install controls", async ({ page }) => {
  await page.addInitScript(() => Object.defineProperty(navigator, "standalone", { value: true }))
  await page.goto("/")
  await expect(page.getByRole("button", { name: "ورود", exact: true })).toBeVisible()
  await expect(page.getByRole("button", { name: "نصب برنامه" })).toHaveCount(0)
})

for (const [platform, expected] of [["iPhone", "Add to Home Screen"], ["Android", "Chrome"]]) {
  test(platform + " installation help fits narrow screens", async ({ page }) => {
    await page.setViewportSize({ width: 320, height: 600 })
    await page.addInitScript(agent => Object.defineProperty(navigator, "userAgent", { value: agent }), platform)
    await page.goto("/")
    await page.getByRole("button", { name: "نصب برنامه" }).click()
    await expect(page.getByRole("dialog")).toContainText(expected)
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320)
    await page.getByRole("button", { name: "بستن" }).click()
    await expect(page.getByRole("dialog")).toBeHidden()
  })
}

test("signed-in users can open install help from the mobile menu", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await emptyMarketArchive(page)
  await page.route("**/v1/auth/session", route => route.fulfill({ json: { production: true, role: "owner" } }))
  await page.route("**/v1/panel-readiness", route => route.fulfill({ json: { status: "ready", database: "reachable" } }))
  await page.route("**/v1/capture-status", route => route.fulfill({ json: {
    status: "unavailable", reasons: ["projection_unavailable"], market: "UNKNOWN", tick_flow: "UNKNOWN"
  } }))
  await page.goto("/")
  await page.getByRole("button", { name: "فهرست بخش‌ها" }).click()
  await page.getByRole("button", { name: "نصب برنامه" }).click()
  await expect(page.getByRole("dialog")).toBeVisible()
  await page.keyboard.press("Escape")
  await expect(page.getByRole("dialog")).toBeHidden()
})
