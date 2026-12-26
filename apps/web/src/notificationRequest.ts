const errors: Record<number, string> = {
  401: "نشست منقضی شده است. دوباره وارد شوید.",
  403: "این عملیات به نشست معتبر مالک نیاز دارد.",
  404: "رکورد پیدا نشد.",
  409: "وضعیت اتصال، گیرندگان مجاز یا تنظیمات فعلی را بررسی کنید.",
  422: "اطلاعات واردشده معتبر نیست.",
  429: "تعداد درخواست‌ها زیاد است. کمی صبر کنید.",
  503: "سرویس اعلان‌ها موقتاً در دسترس نیست.",
}

export async function notificationRequest<T>(
  token: string, url: string, method = "GET", body?: unknown,
): Promise<T> {
  const signal = AbortSignal.timeout(8000)
  let response: Response | undefined
  const headers: Record<string, string> = { "Content-Type": "application/json" }
  if (token) headers.Authorization = "Bearer " + token
  try {
    response = await fetch(url, {
      method, headers, signal, cache: "no-store",
      body: body === undefined ? undefined : JSON.stringify(body),
    })
    if (response.ok) {
      if (response.status === 204) return undefined as T
      return await response.json() as T
    }
  } catch {
    throw new Error(signal.aborted ? "زمان پاسخ به پایان رسید. وضعیت درخواست را بررسی کنید."
      : "ارتباط با سرویس اعلان‌ها برقرار نشد.")
  }
  const id = response.headers.get("X-Correlation-ID")
  throw new Error((errors[response.status] || "درخواست اعلان انجام نشد.")
    + (id ? " شناسهٔ پیگیری " + id : ""))
}
