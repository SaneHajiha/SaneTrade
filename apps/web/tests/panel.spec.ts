import { expect, test } from "@playwright/test"

test.beforeEach(async ({ page }) => {
  await page.route("**/v1/capture-status", route => route.fulfill({ json: {
    status:"unavailable",reasons:["projection_unavailable"],market:"UNKNOWN",tick_flow:"UNKNOWN"
  } }))
  await page.route("**/v1/auth/session", route => route.fulfill({ json: { production: false, role: null } }))
})

test("Production hides the dashboard until a server-verified session", async ({ page }) => {
  let role: "owner" | null = null
  await page.route("**/v1/auth/session", route => route.fulfill({ json: { production: true, role } }))
  await page.route("**/v1/panel-readiness", route => route.fulfill({
    json: { status: "ready", database: "reachable" },
  }))
  await page.route("**/v1/auth/logout", async route => {
    role = null
    await route.fulfill({ status: 204 })
  })
  await page.goto("/")
  await expect(page.getByRole("button", { name: "ورود", exact: true })).toBeVisible()
  await expect(page.getByText("پایش زیرساخت")).toHaveCount(0)
  role = "owner"
  await page.reload()
  await expect(page.getByRole("button", { name: "خروج", exact: true })).toBeVisible()
  await expect(page.getByRole("heading", { name: "پایش زیرساخت" })).toBeVisible()
  await page.getByRole("button", { name: "خروج", exact: true }).click()
  await expect(page.getByText("پایش زیرساخت")).toHaveCount(0)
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


test("degraded capture and recovery remain separate from API readiness",async({page})=>{
  await page.clock.install()
  await page.route("**/v1/panel-readiness",r=>r.fulfill({json:{status:"ready",database:"reachable"}}))
  let recovered=false
  await page.route("**/v1/capture-status",r=>r.fulfill({json:recovered?
    {status:"active",market:"CLOSED",tick_flow:"EXPECTED_PAUSE",reasons:[]}:
    {status:"degraded",market:"UNKNOWN",tick_flow:"UNKNOWN",reasons:["tick_label_divergence","disk_headroom_low"]}}))
  await page.goto("/")
  await expect(page.getByText(/تاریخ تیک با زمان دریافت/)).toBeVisible()
  await expect(page.getByText(/فضای ذخیره کم است/)).toBeVisible()
  recovered=true
  await page.clock.fastForward(16000)
  await expect(page.getByText(/بازهٔ تعطیلی مستند بازار/)).toBeVisible()
  await expect(page.getByText(/تاریخ تیک با زمان دریافت/)).toHaveCount(0)
})
