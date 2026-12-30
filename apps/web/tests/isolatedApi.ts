import type { Page } from "@playwright/test"

export async function emptyMarketArchive(page: Page) {
  await page.route("**/v1/workspace/market-snapshot", route => route.fulfill({ json: {
    source: "XCHIEF_NATIVE_H4", time_basis: "UNVERIFIED_DST",
    last_bar_label_s: null, close_usd: null, atr14_sma_usd: null, consecutive_bars: 0,
    structure: { status: "INSUFFICIENT_HISTORY" },
  } }))
}
