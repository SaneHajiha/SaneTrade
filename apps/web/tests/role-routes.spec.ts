import { expect, test } from "@playwright/test"

test("restricted role keeps private management out of navigation and direct routes", async ({page}) => {
  const privateRequests: string[] = []
  await page.route("**/v1/**", route => {
    const path = new URL(route.request().url()).pathname
    if (/\/sms|\/accounts|\/workspace\/notifications/.test(path)) privateRequests.push(path)
    if (path === "/v1/auth/session") {
      return route.fulfill({ json: { production: true, managed: true, role: "viewer", permissions: ["dashboard"] } })
    }
    if (path === "/v1/panel-readiness") return route.fulfill({json:{status:"ready",database:"reachable"}})
    return route.fulfill({json:[]})
  })
  for (const width of [390,820,1440]) {
    await page.setViewportSize({width,height:900})
    await page.goto("/#sms")
    await expect(page.getByText("این بخش برای نقش فعلی در دسترس نیست.")).toBeVisible()
    await expect(page.getByRole("button",{name:"مدیریت پیامک",exact:true})).toHaveCount(0)
    await expect(page.getByRole("button",{name:"کاربران",exact:true})).toHaveCount(0)
    await page.getByRole("button",{name:"نمایش اطلاعات"}).click()
    await expect(page.getByText("سامانه آماده است.",{exact:true})).toBeVisible()
    for (const theme of ["روشن","تیره"]) {
      const button = page.getByRole("button",{name:"پوستهٔ "+theme})
      if (await button.isVisible()) await button.click()
      expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
    }
  }
  expect(privateRequests).toEqual([])
})
