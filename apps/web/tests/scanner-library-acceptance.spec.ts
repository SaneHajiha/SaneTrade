import { randomUUID } from "node:crypto"
import { readFile } from "node:fs/promises"
import { expect, test } from "@playwright/test"

test("archive scanner, strategy library and signal approval distinguish research from live", async ({ page }) => {
  const end = new Date(Date.now() + 180_000).toISOString()
  const issued = new Date(Date.now() - 3_600_000).toISOString()
  const key = "12345678-1234-4234-8123-123456789012"
  const syntheticProof = randomUUID()
  const catalogFile = process.env.SANETRADE_ACCEPTANCE_LIBRARY_FIXTURE
  const simulatedLibrary = catalogFile ? JSON.parse(await readFile(catalogFile, "utf8")) : {
    provenance: "SYNTHETIC", decision: "NO_CANDIDATE",
    summaries: Object.fromEntries(["momentum", "range_break", "mean_reversion", "trend",
      "volatility_break", "mtf_structure", "ensemble"].map(id=>[id,{attempted_entries:30,settled:12,net_r:"1.2"}])),
    adjusted_tails: {},
  }
  let approved = false
  await page.route("**/v1/**", route => {
    const path = new URL(route.request().url()).pathname
    const values: Record<string, unknown> = {
      "/v1/auth/session": { production: true, role: "owner", managed: true },
      "/v1/panel-readiness": { status: "ready", database: "reachable" },
      "/v1/workspace/market-snapshot": {
        last_bar_label_s: 1794484800, close_usd: "3943.86", atr14_sma_usd: "31.9",
        structure: { status:"RESEARCH_CANDIDATE", trend:"DOWN", last_closed_label:1794470400, run_up:0, run_down:4,
          box_floor_ticks:396868, box_midpoint_ticks:400000, box_ceiling_ticks:406697,
          bos_ticks:396868, stop_ticks:398868, target_ticks:390386, reward_risk:"0.88" },
      },
      "/v1/workspace/baseline-library": simulatedLibrary,
      "/v1/workspace/signals": [
        { id:key, status:"ACTIVE", provenance:"SYNTHETIC", side:"SHORT", entry_ticks:10000, stop_ticks:10100,
          target_ticks:9800, available_at:issued, expires_at:end },
        { id:"82345678-1234-4234-8123-123456789012", status:"EXPIRED", provenance:"SYNTHETIC", side:"LONG",
          entry_ticks:10000, stop_ticks:9900, target_ticks:10200, available_at:issued, expires_at:issued },
      ],
      "/v1/auth/research-proofs/issue": { token:syntheticProof, expires_at:end },
    }
    if(path.endsWith("/research-proofs/consume")) {
      expect(route.request().postDataJSON()).toEqual({token:syntheticProof,signal_id:key,observed_ticks:10010})
      approved=true
      return route.fulfill({ json:{accepted:true} })
    }
    return route.fulfill({json:values[path] ?? []})
  })
  await page.setViewportSize({width:1440,height:940})
  await page.goto("/#capture")
  await expect(page.getByRole("heading",{name:"اسکنر ساختار H4"})).toBeVisible()
  await expect(page.getByText("بازپخش تاریخی · قیمت زنده و انقضای قابل اجرا در دسترس نیستند.")).toBeVisible()
  const screenshots = process.env.SANETRADE_ACCEPTANCE_SCREEN_DIR
  if (screenshots) await page.screenshot({path:screenshots+"/scanner-fa.png",fullPage:true})
  await page.goto("/#workspace/strategies")
  await page.getByRole("button",{name:"مقایسهٔ راهبردهای مرجع"}).click()
  await expect(page.getByRole("table",{name:"مقایسهٔ مصنوعی با اصلاح هولم"})).toBeVisible()
  if (screenshots) await page.screenshot({path:screenshots+"/strategy-library-fa.png",fullPage:true})
  await page.goto("/#workspace/signals")
  await expect(page.getByText(/نمونه‌ی نمایشی/)).toBeVisible()
  const filter = page.getByLabel("وضعیت سیگنال‌های پژوهشی")
  await filter.selectOption("EXPIRED")
  await page.locator("summary").filter({hasText:"خرید پژوهشی"}).click()
  await expect(page.getByRole("button",{name:"درخواست تأیید پژوهشی"})).toHaveCount(0)
  await filter.selectOption("ACTIVE")
  await page.locator("summary").filter({hasText:"فروش پژوهشی"}).click()
  await page.getByText("سناریوی هزینه و دلیل رد",{exact:true}).click()
  await page.getByLabel("اسپرد",{exact:true}).fill("75")
  await page.getByLabel("مجموع لغزش").fill("75")
  await page.getByLabel("کمیسیون معادل تیک").fill("75")
  await expect(page.getByText("رد پژوهشی، هزینه به کل هدف می‌رسد.")).toBeVisible()
  await page.getByLabel("انحراف مجاز، Tick").fill("20")
  await page.getByLabel("مهلت مجوز، ثانیه").fill("120")
  await page.getByLabel("رمز مالک",{exact:true}).fill("synthetic-browser-only")
  await page.getByLabel("کد تازه Authenticator").fill("123456")
  await page.getByRole("button",{name:"درخواست تأیید پژوهشی"}).click()
  await page.getByLabel("قیمت مشاهده‌شدهٔ مصنوعی، Tick").fill("10010")
  await page.getByRole("button",{name:"ثبت تأیید پژوهشی"}).click()
  await expect(page.getByText("تأیید پژوهشی در تاریخچه ثبت شد.")).toBeVisible()
  expect(approved).toBe(true)
  await page.setViewportSize({width:390,height:844})
  await expect(page.locator("html")).toHaveAttribute("dir","rtl")
  expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(390)
})
