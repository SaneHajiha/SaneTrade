import { emptyMarketArchive } from "./isolatedApi"
import { expect, test } from "@playwright/test"

test("project cards, queue shortcuts and practical help connect to their workflows", async ({ page }) => {
  await emptyMarketArchive(page)
  await page.route("**/v1/auth/session", route =>
    route.fulfill({ json: { production: true, role: "owner" } }))
  await page.route("**/v1/panel-readiness", route =>
    route.fulfill({ json: { status:"ready", database:"reachable" } }))
  await page.route("**/v1/capture-status", route => route.fulfill({json:{
    status:"unavailable", market:"UNKNOWN", tick_flow:"UNKNOWN", reasons:[],
  }}))
  await page.route("**/v1/sms/settings", route => route.fulfill({json:{
    available:true, templates:{}, requested:{}, external_writes:false, test_enabled:false,
  }}))
  await page.route("**/v1/sms/history", route => route.fulfill({json:[]}))
  const tasks = [
    {id:"CX-025",title:"تطبیق کندل",state:"READY_FOR_VALIDATION",evidence_level:"VERIFIED_REAL",
      acceptance:"تطبیق بومی",next_action:"بازبینی شاهد",depends_on:[]},
    {id:"CX-055",title:"ثبت نمونهٔ مالک",state:"WAIT_OWNER",evidence_level:"VERIFIED_REAL",
      acceptance:"نمونه‌ها ثبت شوند",next_action:"ثبت در کارگاه",depends_on:[]},
  ]
  await page.route("**/v1/project/progress", route => route.fulfill({json:{
    schema_version:1, revision:"a".repeat(40), as_of_utc:"2026-12-29T06:00:00Z",
    tasks, criteria:[], sms_tasks:[], decisions:[],
    measures:[{title:"پذیرش رسمی",confirmed:66,total:123,basis:"رجیستری آزمایشی"}],
  }}))
  await page.goto("/#project")
  const section=page.getByRole("region",{name:"وضعیت پذیرش پروژه",exact:true})
  const meter=section.getByRole("progressbar",{name:"پذیرش رسمی"})
  await expect(meter).toHaveAttribute("value","66")
  await expect(meter).toHaveAttribute("max","123")
  const action=section.getByRole("button",{name:/نیازمند تصمیم مالک/})
  await action.click()
  await expect(action).toHaveAttribute("aria-pressed","true")
  await expect(section.getByText("CX-055")).toBeVisible()
  await expect(section.getByText("CX-025")).toHaveCount(0)
  await section.getByText("CX-055").click()
  await expect(section.getByText("ثبت در کارگاه")).toBeVisible()
  for (const theme of ["dark","light"]) {
    if(theme==="light") await page.getByRole("button",{name:"پوستهٔ روشن"}).click()
    for(const width of [390,768,1440]) {
      await page.setViewportSize({width,height:900})
      expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBe(width)
      if (process.env.SANETRADE_PROGRESS_SCREEN_DIR) {
        await page.screenshot({path:process.env.SANETRADE_PROGRESS_SCREEN_DIR + "/progress-" + theme + "-" + width + ".png"})
      }
    }
  }
  await page.evaluate(()=>{location.hash="help"})
  const help=page.getByRole("region",{name:"راهنمای اتصال و پژوهش"})
  await expect(help.getByText(/بک‌تست تاریخی/).first()).toBeVisible()
  await help.getByRole("link",{name:"رفتن به مدیریت ملی‌پیامک"}).click()
  await expect(page.getByRole("region",{name:"ملی پیامک",exact:true})).toBeVisible()
})