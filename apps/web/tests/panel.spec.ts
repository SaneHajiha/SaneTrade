import { emptyMarketArchive } from "./isolatedApi"
import { expect, test } from "@playwright/test"

test.beforeEach(async ({ page }) => {
  await page.route("**/v1/capture-status", route => route.fulfill({ json: {
    status:"unavailable",reasons:["projection_unavailable"],market:"UNKNOWN",tick_flow:"UNKNOWN"
  } }))
  await page.route("**/v1/auth/session", route => route.fulfill({ json: { production: false, role: null } }))
})

test("Production hides the dashboard until a server-verified session", async ({ page }) => {
  await emptyMarketArchive(page)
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

test("a documented closure stays visible during a terminal outage", async ({ page }, testInfo) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.route("**/v1/panel-readiness", route => route.fulfill({
    json: { status: "ready", database: "reachable" },
  }))
  await page.route("**/v1/capture-status", route => route.fulfill({
    json: {
      status: "degraded",
      market: "CLOSED",
      tick_flow: "UNKNOWN",
      reasons: ["disconnected"],
      observation: {
        replicated_batches: 2,
        observed_rows_with_overlap: 3,
        unverified_windows: 1,
        last_tick_server_msc: Date.parse("2026-03-16T18:44:55.744Z"),
        last_tick_batch_receipt_utc: "2026-03-16T15:45:00.990Z",
        transfer_utc: "2026-03-16T15:45:29.451Z",
        capture_utc: "2026-03-16T15:45:15.129Z",
        dst: "UNVERIFIED_DST",
        capture_state: "DISCONNECTED",
        windows_free_bytes: 8 * 1024 ** 3,
        core_free_bytes: 16 * 1024 ** 3,
      },
    },
  }))
  await page.goto("/")
  const capture = page.getByRole("region", { name: "ضبط و انتقال تیک" })
  await expect(capture.getByText("بازهٔ تعطیلی مستند بازار")).toBeVisible()
  await expect(capture.getByText("اتصال ترمینال قطع است")).toBeVisible()
  await expect(capture.getByText(/وضعیت جریان تیک نامشخص است/)).toBeVisible()
  await expect(capture.getByText(/وقفهٔ دریافت تیک در این بازه/)).toHaveCount(0)
  await expect(capture.locator("time")).toHaveCount(3)
  await expect(capture.locator('time[datetime="2026-03-16T15:45:00.990Z"]')).toBeVisible()
  await expect(page.getByText("2026-03-16 18:44:55.744")).toBeVisible()
  await expect(page.locator("html")).toHaveAttribute("dir", "rtl")
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390)
  await page.screenshot({path: testInfo.outputPath("capture-closed-mobile.png"), fullPage: true})
})


test("SYNTHETIC stale quote stays dated, RTL and visible in both themes", async ({page})=>{
  await emptyMarketArchive(page)
  await page.route("**/v1/auth/session", route=>route.fulfill({json:{production:true,role:"owner"}}))
  await page.route("**/v1/panel-readiness",route=>route.fulfill({json:{status:"ready",database:"reachable"}}))
  const quote={bid_ticks:10012,ask_ticks:10025,label_ms:1798761298893,receipt_utc:"2026-12-31T21:55:12Z",lane:"contiguous",bars:[[1798761000000,10000,10017,9994,10012]]}
  await page.route("**/v1/capture-status", route=>route.fulfill({json:{status:"stale",recent_quote:false,reasons:["capture_stale"],market:"UNKNOWN",tick_flow:"UNKNOWN",quote}}))
  await page.goto("/")
  const region=page.getByRole("region",{name:"قیمت مشاهده‌شدهٔ طلا"})
  await expect(region).toContainText("قیمت لحظه‌ای تأیید نشده")
  await expect(page.getByTestId("quote")).toHaveText("100.12")
  await expect(region).toContainText("0.13")
  await expect(region.getByRole("img")).toBeVisible()
  for (const theme of ["dark","light"]){
    await page.locator("html").evaluate((el,t)=>el.setAttribute("data-theme",t),theme)
    for (const width of [1440,820,390]){
      await page.setViewportSize({width,height:900})
      expect(await region.evaluate(e=>e.scrollWidth<=e.clientWidth+1)).toBe(true)
      if(process.env.SANETRADE_QUOTE_GALLERY) await region.screenshot({path:process.env.SANETRADE_QUOTE_GALLERY+"/synthetic-"+width+"-"+theme+".png"})
    }
  }
})
