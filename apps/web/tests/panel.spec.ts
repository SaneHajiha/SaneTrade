import { expect, test } from "@playwright/test"

test.beforeEach(async ({ page }) => {
  await page.route("**/v1/auth/session", route => route.fulfill({ json: { production: false, role: null } }))
})

test("Persian layout, status, theme, and quote direction", async ({ page }) => {
  await page.route("**/v1/panel-readiness", route => route.fulfill({
    json: { status: "ready", database: "reachable" },
  }))
  await page.goto("/")
  await expect(page.locator("html")).toHaveAttribute("dir", "rtl")
  await expect(page.getByTestId("quote")).toHaveAttribute("dir", "ltr")
  await expect(page.getByRole("status")).toHaveAttribute("data-state", "ready")
  await page.screenshot({ path: "test-results/g0e-rtl.png", fullPage: true })
  await page.getByRole("button", { name: "پوستهٔ روشن" }).click()
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light")
})

for (const state of ["empty", "loading", "error", "degraded", "stale"] as const) {
  test("renders " + state, async ({ page }) => {
    await page.clock.install()
    await page.route("**/v1/panel-readiness", async route => {
      if (state === "loading") return
      const status = { empty: 204, error: 500, degraded: 503, stale: 200 }[state]
      if (state === "empty") {
        await route.fulfill({ status })
      } else {
        const json = state === "degraded" ? { status: "degraded", database: "unavailable" }
          : { status: "ready", database: "reachable" }
        await route.fulfill({ status, json })
      }
    })
    await page.goto("/")
    const region = page.getByRole("status")
    if (state === "stale") {
      await expect(region).toHaveAttribute("data-state", "ready")
      await page.clock.fastForward(61_000)
    }
    await expect(region).toHaveAttribute("data-state", state)
  })
}
