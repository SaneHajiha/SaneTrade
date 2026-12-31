import { test, expect } from "@playwright/test"

test("isolated visual inventory", async ({page}) => {
  const dir = process.env.SANETRADE_SCREEN_DIR
  const url = process.env.SANETRADE_WORKSPACE_TEST_URL
  test.skip(!dir || !url, "requires disposable fixture and output path")
  test.setTimeout(80000)
  const errors: string[] = []
  page.on("pageerror", e => errors.push(e.name))
  page.on("response", r => {if(r.status()>=500) errors.push(String(r.status()))})
  await page.goto(url!)
  const shot = async (id:string) => {
    await page.evaluate(()=>document.fonts.ready)
    await page.screenshot({path:dir+"/"+id+".png", animations:"disabled"})
  }
  await expect(page.getByText("فعال‌سازی حساب تازه یا بازنشانی‌شده")).toHaveCount(0)
  await shot("login")
  await page.getByLabel("نام کاربری", {exact:true}).fill("browser-fixture")
  await page.getByLabel("رمز ورود").fill(process.env.SANETRADE_WORKSPACE_FIXTURE_PASSWORD!)
  await page.getByLabel("کد یک‌بارمصرف").fill(process.env.SANETRADE_WORKSPACE_FIXTURE_CODE!)
  await page.getByRole("button",{name:"ورود",exact:true}).click()
  await expect(page.getByText("خروج",{exact:true})).toBeVisible()
  for (const width of [1440,820,390]) {
    await page.setViewportSize({width,height:900})
    for (const id of ["capture","price-chart","research","workspace","notification","data","accounts","help","security"]) {
      const go = page.locator('[data-page="'+id+'"]')
      if (await go.count()) {
        if (!await go.isVisible()) await page.locator("#nav-toggle").click()
        await go.click()
      }
      const heading = page.locator("#"+id+"-title")
      await expect(heading).toBeVisible()
      if (!await go.count()) await heading.evaluate(el=>el.closest("section")?.scrollIntoView())
      if (process.env.SANETRADE_CHECK_LAYOUT) {
        expect.soft(await page.evaluate(()=>document.documentElement.scrollWidth), id).toBeLessThanOrEqual(width+1)
        await expect(page.locator("html")).toHaveAttribute("dir","rtl")
        await expect(page.locator("html")).toHaveAttribute("lang",/^fa/)
        const unlabeled=await page.locator("button:visible,select:visible,input:visible,textarea:visible").evaluateAll(nodes=>
          nodes.filter(node=>{
            const field=node as HTMLInputElement
            return !(node.hasAttribute("aria-label") || node.hasAttribute("title") ||
              node.getAttribute("aria-labelledby")?.split(" ").some(id=>document.getElementById(id)?.textContent?.trim()) ||
              (node.tagName==="BUTTON" && node.textContent?.trim()) ||
              (field.labels && Array.from(field.labels).some(l=>l.textContent?.trim())))
          }).map(n=>n.tagName+"#"+n.id))
        expect.soft(unlabeled,id).toEqual([])
      }
      if(id==="price-chart" && width===1440 && await go.count()) {
        await shot("empty-market")
        await page.getByRole("button",{name:"نمایش نمونهٔ مصنوعی"}).click()
        await expect(page.getByText("SYNTHETIC",{exact:true})).toBeVisible()
        await expect(page.locator(".ohlc")).toContainText(/C [0-9]+\.[0-9]{2}$/)
      }
      if(id==="research" && width===1440 && await go.count()){
        await page.getByRole("button",{name:"اجرای نمونهٔ پژوهشی"}).click()
        await expect(page.getByText("مسیرهای Monte Carlo")).toBeVisible()
      }
      if(id==="workspace" && width===1440 && await go.count()){
        await page.getByText("قواعد ورود و خروج · سازندهٔ بصری").click()
        await page.getByRole("button",{name:"افزودن قواعد پژوهشی"}).click()
      }
      await shot(id+"-"+width)
    }
  }
  await page.getByRole("button",{name:"پوستهٔ روشن"}).click()
  await expect(page.locator("html")).toHaveAttribute("data-theme","light")
  await page.keyboard.press("Control+k")
  const search=page.getByRole("searchbox")
  await expect(search).toBeFocused()
  await search.fill("نمودار")
  await page.keyboard.press("Enter")
  await expect(page.locator("#price-chart-title")).toBeVisible()
  await shot("light-mobile")
  expect(errors).toEqual([])
})
