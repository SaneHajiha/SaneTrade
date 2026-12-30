import { execFileSync } from "node:child_process"
import { readFile, writeFile } from "node:fs/promises"
import { resolve } from "node:path"
import { pathToFileURL } from "node:url"
import { expect, test, type Page } from "@playwright/test"

const root = resolve("../..")
const python = process.env.SANETRADE_BROWSER_PYTHON ?? resolve(root, process.platform === "win32" ? ".venv/Scripts/python.exe" : ".venv/bin/python")
const script = "tests/acceptance/fixtures/cx055.py"
const start = 1773619200
const hour = 3600

function fixture(html: string, ...args: string[]) {
  return execFileSync(python, [script, html, ...args], {
    cwd: root, env: { ...process.env, PYTHONPATH: root }, encoding: "utf8", stdio: "pipe",
  }).trim()
}

async function advance(page: Page, count: number) {
  for (let index = 0; index < count; index++) await page.locator("#next").click()
}

async function visibleReplay(page: Page) {
  return page.evaluate(() => ({
    bars: document.querySelector("#bars")?.textContent,
    h4: (document.querySelector("#chart-h4") as HTMLCanvasElement).toDataURL(),
    h1: (document.querySelector("#chart-h1") as HTMLCanvasElement).toDataURL(),
    choices: [...document.querySelectorAll("select option")].map(option => ({
      text: option.textContent, value: (option as HTMLOptionElement).value,
    })),
  }))
}

for (const width of [390, 1280]) {
  test(`CX-055 causal replay, B validation and notes round trip at ${width}px`, async ({ page }, info) => {
    const html = info.outputPath("synthetic-cx055.html")
    fixture(html)
    await page.setViewportSize({ width, height: 900 })
    await page.goto(pathToFileURL(html).href)
    const prefixes = []
    for (let step = 0; step < 4; step++) {
      prefixes.push(await visibleReplay(page))
      await expect(page.locator("#bars tr")).toHaveCount(5 + step)
      if (step < 3) await advance(page, 1)
    }
    await page.locator("#cut").selectOption({ value: "1" })
    for (let step = 0; step < 4; step++) {
      expect(await visibleReplay(page)).toEqual(prefixes[step])
      if (step < 3) await advance(page, 1)
    }
    await advance(page, 1)
    await expect(page.locator("#bars tr")).toHaveCount(10)
    expect(await visibleReplay(page)).not.toEqual(prefixes[3])

    // Start the annotation exercise in a clean synthetic ledger after the prefix comparison.
    await page.evaluate(() => localStorage.clear())
    await page.reload()
    await page.locator("#cut").selectOption({ value: "0" })
    await advance(page, 2)
    await page.locator("#occurrence").selectOption(String(start + hour))
    await page.locator("#level").fill("1.00")
    await page.locator("#reference").fill("۳۴۰۴")
    await page.locator("#lock").click()
    await expect(page.locator("#message")).toContainText("برابر کف")
    await expect(page.locator("#lock-summary")).toBeEmpty()
    await page.locator("#level").fill("3398.00")
    await page.locator("#lock").click()
    await expect(page.locator("#reference")).toBeDisabled()
    await advance(page, 1)
    await page.locator("#assessment").selectOption("CONFIRMED")
    await page.locator("#break").selectOption(String(start + 3 * hour))
    await page.locator("#save").click()
    await expect(page.locator("#message")).toContainText("عبور کرده")
    await advance(page, 1)
    await page.locator("#break").selectOption(String(start + 4 * hour))
    await page.locator("#save").click()
    await expect(page.locator("#message")).toContainText("در دفتر ثبت شد")
    await expect(page.locator("#review-progress")).toContainText("1 از 2 ثبت‌شده")
    await page.locator("#next-unreviewed").click()
    await expect(page.locator("#cut")).toHaveValue("1")
    await expect(page.locator("#cut option:checked")).toContainText("ثبت‌نشده")
    await page.locator("#cut").selectOption({ value: "0" })

    await page.locator("#revision").click()
    await advance(page, 4)
    await page.locator("#occurrence").selectOption(String(start + hour))
    await page.locator("#level").fill("3398.00")
    await page.locator("#reference").fill("3404")
    await page.locator("#lock").click()
    await page.locator("#assessment").selectOption("NO_FRESH_BOS")
    await page.locator("#save").click()
    await expect(page.locator("#message")).toContainText("پوشش پیگیری")
    await page.locator("#assessment").selectOption("INSUFFICIENT_DATA")
    await page.locator("#shortfall").selectOption("NO_FOLLOWUP")
    await page.locator("#save").click()
    const notes = info.outputPath("synthetic-notes.json")
    const file = page.waitForEvent("download")
    await page.locator("#download").click()
    await (await file).saveAs(notes)
    expect(fixture(html, "--validate", notes)).toBe("2")
    const data = JSON.parse(await readFile(notes, "utf8"))
    expect(data.data_class).toBe("SYNTHETIC")
    expect(data.notes.map((note: { assessment: string }) => note.assessment))
      .toEqual(["CONFIRMED", "INSUFFICIENT_DATA"])
    expect(data.notes[1].supersedes).toBe(data.notes[0].record_id)
    expect(data.notes.map((note: { mode: string }) => note.mode)).toEqual(["INITIAL", "REVIEW"])
    await expect(page.locator("#review-progress")).toContainText("1 با شاهد ناکافی")
    expect(data.notes[0].locked_b.occurrence_end).toBe(start + 2 * hour)
    await page.locator("#import").setInputFiles(notes)
    await expect(page.locator("#message")).toContainText("2 نسخه")

    data.notes[0].locked_b.level = "1.00"
    const tampered = info.outputPath("invalid-notes.json")
    await writeFile(tampered, JSON.stringify(data))
    expect(() => fixture(html, "--validate", tampered)).toThrow()
    await page.locator("#import").setInputFiles(tampered)
    await expect(page.locator("#message")).toContainText("برابر کف")
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
  })
}
