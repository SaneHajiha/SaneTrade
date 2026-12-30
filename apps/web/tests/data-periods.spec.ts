import { emptyMarketArchive } from "./isolatedApi"
import { expect, test } from "@playwright/test"

test("real archive periods drive the data center and latest chart at desktop, tablet and mobile widths", async ({ page }) => {
  await emptyMarketArchive(page)
  await page.route("**/v1/auth/session", route =>
    route.fulfill({ json: { production: true, role: "owner" } }))
  await page.route("**/v1/panel-readiness", route =>
    route.fulfill({ json: { status: "ready", database: "reachable" } }))
  await page.route("**/v1/capture-status", route => route.fulfill({ json: {
    status: "unavailable", market: "UNKNOWN", tick_flow: "UNKNOWN", reasons: [],
  } }))
  const dates = ["2026-12-28", "2026-11-09"]
  const availability = [
    {year:2026, month:12, h4_days_indexed:1, m1_days_indexed:0, canonical_manifests:0},
    {year:2026, month:11, h4_days_indexed:1, m1_days_indexed:0, canonical_manifests:0},
  ]
  await page.route("**/v1/data/periods", route => route.fulfill({json: {
    canonical_configured:false, research_configured:true, months:availability,
    native_h4_dates:dates, derived_m1_dates:[],
  }}))
  await page.route("**/v1/data/research-catalog?*", route => route.fulfill({json: [{
    dataset: "xchief-h4-native", timeframe:"H4", time_basis:"UNVERIFIED_DST",
    valid_snapshots:1, rejected_snapshots:0, candles:8, missing_slots_inside_snapshots:0,
    snapshot_days:["2026-12-28"], days:[
      {day:"2026-12-25",status:"MARKET_CLOSED",closure_source:"https://www.xchief.com/about/news/trading-winter-holiday-12-2026/"},
      {day:"2026-12-26",status:"MISSING"}, {day:"2026-12-28",status:"AVAILABLE",candles:8,missing_slots:0},
    ],
  }]}))
  const candleTime = Date.UTC(2026, 11, 28, 4) / 1000
  let charts = 0
  await page.route("**/v1/workspace/chart/XAUUSD.p/H4/*?dataset=xchief-h4-native", route => {
    charts++
    expect(route.request().url()).toContain("/2026-12-28?")
    return route.fulfill({json: {
      timeframe:"H4", provenance:"XCHIEF_NATIVE_H4", time_basis:"UNVERIFIED_DST", source_sha256:"a".repeat(64),
      candles:[{time:candleTime,open:4200,high:4210,low:4195,close:4205}],
    }})
  })
  await page.goto("/#data")
  const data = page.getByRole("region", {name:"مرکز داده", exact:true})
  const choices = data.getByLabel("بازهٔ موجود")
  await expect(choices).toHaveValue("2026-12")
  await expect(choices.locator("option")).toHaveCount(2)
  await expect(data.getByText("تعطیلی اعلام‌شدهٔ بازار").first()).toBeVisible()
  await expect(data.getByText("ساختار H4 موجود نیست")).toBeVisible()
  await expect(data.getByText("۸ کندل").or(data.getByText("8 کندل")).first()).toBeVisible()
  for (const theme of ["dark","light"]) {
    if (theme === "light") await page.getByRole("button",{name:"پوستهٔ روشن"}).click()
    for (const width of [390,768,1440]) {
      await page.setViewportSize({width,height:900})
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(width)
      if (process.env.SANETRADE_CALENDAR_SCREEN_DIR) {
        await page.screenshot({path:process.env.SANETRADE_CALENDAR_SCREEN_DIR + "/data-" + theme + "-" + width + ".png"})
      }
    }
  }
  await page.evaluate(() => {location.hash = "price-chart"})
  await expect(page.getByLabel("روز موجود")).toHaveValue("2026-12-28")
  await expect(page.getByText("ساعت بومی بروکر • UNVERIFIED_DST • استفادهٔ پژوهشی و بصری")).toBeVisible()
  expect(charts).toBe(1)
})