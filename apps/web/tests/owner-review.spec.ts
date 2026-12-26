import { expect, test, type Page } from "@playwright/test"
import { readFileSync } from "node:fs"
import { resolve } from "node:path"

const template = readFileSync(resolve("../../tools/owner_review.html"), "utf8")
const first = Date.UTC(2026, 2, 16) / 1000
const H = 3600

function sample(high=3408) {
  const h1 = Array.from({length:16}, (_, i) => ({
    time:first+i*H, open:3400, low:3398, high:i===3?high:3408, close:i===3?3406:3402
  }))
  const h4 = h1.filter((_, i) => i%4===0).map((b, i) => ({
    ...b, high:i===0?high:3408, close:h1[i*4+3].close
  }))
  return {
    version:3, cut_sha256:"a".repeat(64), candles:h4, context_h4:[], h1_candles:h1,
    decision_label:first+16*H, time_basis:"UNVERIFIED_DST", h1_status:"COMPLETE",
    h1_method:"NATIVE_M1_AGGREGATION"
  }
}

async function load(page: Page, row=sample()) {
  await page.setContent(template.replace("__SOURCE__","SYNTHETIC").replace("__DATA__",JSON.stringify([row])))
  await expect(page.locator("#seen option")).toHaveCount(1)
}

async function snapshot(page: Page) {
  return page.evaluate(() => ({
    text:document.body.innerText,
    table:document.querySelector("#bars")?.textContent,
    options:document.querySelector("#seen")?.textContent,
    pixels:Array.from(document.querySelectorAll("canvas"), c=>c.toDataURL())
  }))
}

test("unclosed H4 and future hourly highs do not affect earlier steps",async ({page,context})=>{
  const other=await context.newPage()
  await load(page)
  await load(other,sample(7000))
  for(let i=1;i<=3;i++){
    expect(await snapshot(page)).toEqual(await snapshot(other))
    await expect(page.locator("#bars tr")).toHaveCount(i)
    for(const view of [page,other]) await view.locator("#next").click()
  }
  await expect(page.locator("#bars tr")).toHaveCount(5)
  expect((await snapshot(page)).table).not.toEqual((await snapshot(other)).table)
})

for (const width of [390,1280]) {
  test("binds B to candle low before a later close at "+width,async ({page})=>{
    await page.setViewportSize({width,height:850})
    await load(page)
    expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
    await page.locator("#next").click()
    await expect(page.locator("#level")).toHaveText("3398.00")
    await page.locator("#reference").fill("۳۴۰۴")
    await page.locator("#lock").click()
    await expect(page.locator("#reference")).toBeHidden()
    await expect(page.locator("#assessment option[value=CONFIRMED]")).toHaveCount(0)
    await page.locator("#next").click()
    await page.locator("#assessment").selectOption("CONFIRMED")
    await page.locator("#save").click()
    await expect(page.locator("#download")).toBeDisabled()
    await page.locator("#next").click()
    await page.locator("#assessment").selectOption("CONFIRMED")
    await page.locator("#save").click()
    await page.locator("#revise").click()
    await page.locator("#assessment").selectOption("UNRESOLVED")
    await page.locator("#save").click()
    const download=page.waitForEvent("download")
    await page.locator("#download").click()
    const notes=JSON.parse(readFileSync(await (await download).path(),"utf8"))
    expect(notes).toHaveLength(2)
    expect(notes[0]).toMatchObject({revision:1, b_bar_open:first+H,b_level:"3398.00",
      identified_label:first+2*H,bos_h1_close_label:first+4*H,bos_reference:"3404.00"})
    expect(notes[1]).toMatchObject({revision:2,assessment:"UNRESOLVED",b_level:null})
  })
}

test("no followup is distinct from a missing break",async ({page})=>{
  await load(page)
  for(let i=1;i<16;i++) await page.locator("#next").click()
  await expect(page.locator("#assessment option[value=NO_B]")).toHaveCount(1)
  await page.locator("#lock").click()
  await expect(page.locator("#assessment option[value=INSUFFICIENT_FOLLOWUP]")).toHaveCount(1)
  await expect(page.locator("#assessment option[value=NO_FRESH_BOS]")).toHaveCount(0)
})
