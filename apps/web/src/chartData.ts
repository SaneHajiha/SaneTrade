import type { CandlestickData, UTCTimestamp } from "lightweight-charts"

export type Candle = CandlestickData<UTCTimestamp>
export const periods = { M1: 60, M15: 900, H1: 3600, H4: 14_400 } as const
export type Period = keyof typeof periods
export type Source = { candles: Candle[]; period: Period; offsetSeconds: number; synthetic: boolean }
const limit = 100_000

function assertCandle(time: number, prices: unknown[]): Candle {
  const [open, high, low, close] = prices.map(value => {
    if (typeof value !== "number" && (typeof value !== "string" || !value.trim())) return NaN
    return Number(value)
  })
  if (!Number.isSafeInteger(time) || time <= 0 ||
      ![open, high, low, close].every(value => Number.isFinite(value) && value > 0) ||
      low > Math.min(open, close) || high < Math.max(open, close)) {
    throw new Error("ردیف زمان یا قیمت نامعتبر دارد.")
  }
  return { time: time as UTCTimestamp, open, high, low, close }
}

function asTimestamp(value: unknown, offsetSeconds: number): number {
  if (value instanceof Date) return value.getTime() / 1000
  if (typeof value === "number") return value
  if (typeof value !== "string") return NaN
  if (/^\d{10}$/.test(value)) return Number(value)
  const normalized = value.trim().replace(/^"|"$/g, "")
    .replace(/^(\d{4})[./](\d{2})[./](\d{2})/, "$1-$2-$3").replace(" ", "T")
  const end = /(?:[zZ]|[+-]\d{2}:?\d{2})$/.test(normalized)
  return Date.parse(end ? normalized : normalized + "Z") / 1000 - (end ? 0 : offsetSeconds)
}

function csv(text: string, offset: number): Candle[] {
  const rows = text.replace(/^\uFEFF/, "").trim().split(/\r?\n/)
  if (rows.length > limit + 1) throw new Error("فایل از سقف ۱۰۰٬۰۰۰ کندل بیشتر است.")
  const delimiter = rows[0].includes("\t") ? "\t" : rows[0].includes(";") ? ";" : ","
  const fields = (line: string) => line.split(delimiter).map(value => value.trim().replace(/^"|"$/g, ""))
  const headers = fields(rows[0]).map(value => value.replace(/[<>]/g, "").toLowerCase())
  const [open, high, low, close] = ["open", "high", "low", "close"].map(name => headers.indexOf(name))
  const date = headers.indexOf("date")
  const time = headers.indexOf("time")
  const stamp = headers.findIndex(name => ["event_time", "timestamp"].includes(name))
  if ([open, high, low, close].some(column => column < 0) || (stamp < 0 && time < 0)) {
    throw new Error("ستون‌های زمان و OHLC در فایل پیدا نشد.")
  }
  return rows.slice(1).filter(row => row.trim()).map(line => {
    const row = fields(line)
    const timestamp = stamp >= 0 ? row[stamp] : date >= 0 ? row[date] + " " + row[time] : row[time]
    return assertCandle(asTimestamp(timestamp, offset), [row[open], row[high], row[low], row[close]])
  })
}

async function parquet(file: File, offset: number): Promise<Candle[]> {
  const { asyncBufferFromBlob, parquetMetadataAsync, parquetReadObjects } = await import("hyparquet")
  const { decompress } = await import("fzstd")
  const data = asyncBufferFromBlob(file)
  const metadata = await parquetMetadataAsync(data)
  if (metadata.num_rows > BigInt(limit)) throw new Error("فایل از سقف ۱۰۰٬۰۰۰ کندل بیشتر است.")
  const names = metadata.schema.map(field => field.name)
  const time = ["event_time", "timestamp", "time"].find(name => names.includes(name))
  if (!time) throw new Error("ستون زمان در فایل پیدا نشد.")
  const rows = await parquetReadObjects({
    file: data, metadata, columns: [time, "open", "high", "low", "close"],
    compressors: { ZSTD: (input, size) => {
      if (size > 32 * 1024 * 1024) throw new Error("حجم فشرده‌گشایی بیشتر از حد مجاز است.")
      return decompress(input, new Uint8Array(size))
    } },
  })
  return rows.map(row => assertCandle(asTimestamp(row[time], offset), [row.open, row.high, row.low, row.close]))
}

export async function importChart(file: File, period: Period, offsetSeconds: number): Promise<Source> {
  if (file.size > 24 * 1024 * 1024) throw new Error("حجم فایل باید حداکثر ۲۴ مگابایت باشد.")
  let candles: Candle[]
  if (/\.parquet$/i.test(file.name)) candles = await parquet(file, offsetSeconds)
  else if (/\.csv$/i.test(file.name)) candles = csv(await file.text(), offsetSeconds)
  else throw new Error("فایل CSV یا Parquet انتخاب کنید.")
  candles.sort((left, right) => left.time - right.time)
  if (!candles.length) throw new Error("فایل کندلی برای نمایش ندارد.")
  if (candles.some((bar, i) => (bar.time + offsetSeconds) % periods[period] !== 0 ||
      (i > 0 && candles[i - 1].time === bar.time))) {
    throw new Error("زمان تکراری یا ناسازگار با دورهٔ فایل پیدا شد.")
  }
  return { candles, period, offsetSeconds, synthetic: false }
}

export function aggregate(source: Source, period: Period): Candle[] {
  const bars: Candle[] = []
  for (const candle of source.candles) {
    const utc = Math.floor((candle.time + source.offsetSeconds) / periods[period]) * periods[period]
      - source.offsetSeconds
    const tail = bars.at(-1)
    if (tail?.time === utc) {
      tail.high = Math.max(tail.high, candle.high)
      tail.low = Math.min(tail.low, candle.low)
      tail.close = candle.close
    } else bars.push({ ...candle, time: utc as UTCTimestamp })
  }
  return bars
}

export const syntheticChart: Source = {
  period: "M15", offsetSeconds: 0, synthetic: true,
  candles: Array.from({ length: 192 }, (_, i) => {
    const open = 2400 + 13 * Math.sin(i / 13) + i * 0.06
    const close = open + 2.3 * Math.cos(i * 2.1)
    return assertCandle(1_773_619_200 + 900 * i, [open, Math.max(open, close) + .6, Math.min(open, close) - .6, close])
  }),
}
