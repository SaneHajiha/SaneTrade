// Some mobile keyboards paste localized digits, separators and directional marks.
export function codeDigits(input: string) {
  return input.replace(/[۰-۹٠-٩]/g, c => String(c.charCodeAt(0) & 15))
    .replace(/[\s\u200e\u200f-]/g, "").toLowerCase()
}
