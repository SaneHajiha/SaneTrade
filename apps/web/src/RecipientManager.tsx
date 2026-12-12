import { useState } from "react"
import type { FormEvent } from "react"
import type { components } from "./api-schema"

type Schemas = components["schemas"]
type Recipient = Schemas["Recipient"]
type Draft = Schemas["RecipientDraft"]
type Channel = Schemas["Channel"]
type Topic = Schemas["Topic"]

const channels: Record<Channel, string> = { bale: "بله", telegram: "تلگرام" }
const topicLabels: Record<Topic, string> = {
  buy_signal: "سیگنال خرید", sell_signal: "سیگنال فروش", chart_image: "تصویر نمودار",
  ai_analysis: "تحلیل هوش مصنوعی", trade_report: "گزارش پژوهشی معاملات",
  daily_report: "گزارش روزانه", weekly_report: "گزارش هفتگی", monthly_report: "گزارش ماهانه",
  sl_alert: "هشدار حد ضرر", tp_alert: "هشدار حد سود", technical: "هشدار فنی", health: "سلامت سیستم",
}
const linkLabels = { invited: "دعوت صادر شده", pending: "منتظر تأیید مالک", approved: "تأیید شده" }
const days = ["دوشنبه", "سه‌شنبه", "چهارشنبه", "پنج‌شنبه", "جمعه", "شنبه", "یک‌شنبه"]
const statusLabels = { queued: "در صف", sending: "در حال ارسال", sent: "پذیرفته‌شده توسط پیام‌رسان",
  failed: "ناموفق", expired: "منقضی", unknown: "نامشخص" }
const base = "/v1/workspace/notifications/recipients"
const emptyDraft: Draft = { name: "", description: "", enabled: false, access: "receiver" }

function editable(recipient: Recipient): Draft {
  const { name, description, enabled, access, topics, daily_tehran, weekly, monthly } = recipient
  return { name, description, enabled, access, topics, daily_tehran, weekly, monthly }
}

export function RecipientManager({ token, live }: { token: string; live: boolean }) {
  const [recipients, setRecipients] = useState<Recipient[] | null>(null)
  const [selected, setSelected] = useState<string | null>(null)
  const [draft, setDraft] = useState<Draft>(emptyDraft)
  const [invitation, setInvitation] = useState<Schemas["Invitation"] | null>(null)
  const [history, setHistory] = useState<Schemas["DeliveryHistory"] | null>(null)
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState("")
  const [publicationKind, setPublicationKind] = useState<Schemas["Publication"]["kind"]>("CHART_IMAGE")
  const [publicationText, setPublicationText] = useState("")
  const [publicationImage, setPublicationImage] = useState<File | null>(null)
  const recipient = recipients?.find(item => item.id === selected)

  function choose(item?: Recipient) {
    setSelected(item?.id ?? null)
    setDraft(item ? editable(item) : emptyDraft)
    setInvitation(null)
    setHistory(null)
    setMessage("")
  }

  async function call<T>(path = "", method = "GET", body?: unknown): Promise<T> {
    const response = await fetch(base + path, {
      method, headers: { Authorization: "Bearer " + token, "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body), cache: "no-store",
      signal: AbortSignal.timeout(12000),
    })
    if (!response.ok) throw new Error(response.status === 409
      ? "وضعیت اتصال، تأیید دریافت‌کننده یا مجوز ارسال را بررسی کنید."
      : "درخواست مدیریت دریافت‌کنندگان انجام نشد.")
    return response.status === 204 || response.status === 202 ? undefined as T : response.json() as Promise<T>
  }

  async function run(operation: () => Promise<void>) {
    setBusy(true)
    setMessage("")
    try { await operation() }
    catch (error) { setMessage(error instanceof Error ? error.message : "درخواست انجام نشد.") }
    finally { setBusy(false) }
  }

  function save(event: FormEvent) {
    event.preventDefault()
    void run(async () => {
      const saved = await call<Recipient>(selected ? "/" + selected : "", selected ? "PUT" : "POST", draft)
      setRecipients(await call<Recipient[]>())
      choose(saved)
      setMessage("تنظیمات دریافت‌کننده ذخیره شد.")
    })
  }

  function action(channel: Channel, operation: "invite" | "approve" | "unlink" | "test") {
    if (!recipient) return
    const where = "/" + recipient.id + "/" + channel
    if (operation === "test" && !window.confirm("یک پیام آزمایشی به مقصد تأییدشدهٔ این کاربر ارسال شود؟")) return
    if (operation === "approve" && !window.confirm("هویت این شخص را بررسی کرده‌اید و مقصد را تأیید می‌کنید؟")) return
    if (operation === "unlink" && !window.confirm("اتصال و دعوت این پیام‌رسان لغو شوند؟")) return
    if (operation === "invite") setInvitation(null)
    void run(async () => {
      if (operation === "test") {
        await call(where + "/test", "POST", { event_key: crypto.randomUUID(), confirmed: true })
        setMessage("درخواست آزمایشی در صف قرار گرفت.")
      } else if (operation === "invite") {
        setInvitation(await call<Schemas["Invitation"]>(where + "/invite", "POST"))
      } else {
        const updated = await call<Recipient>(operation === "unlink" ? where : where + "/approve",
          operation === "unlink" ? "DELETE" : "POST")
        choose(updated)
      }
      setRecipients(await call<Recipient[]>())
    })
  }

  function publish(event: FormEvent) {
    event.preventDefault()
    if (!window.confirm("محتوا فاقد اطلاعات حساب و اسرار است و برای دریافت‌کنندگان مجاز این دسته ارسال شود؟")) return
    void run(async () => {
      let png: string | null = null
      if (publicationKind === "CHART_IMAGE") {
        if (!publicationImage || publicationImage.size > 42000) throw new Error("یک تصویر PNG حداکثر ۴۲ کیلوبایتی انتخاب کنید.")
        png = btoa(Array.from(new Uint8Array(await publicationImage.arrayBuffer()), byte => String.fromCharCode(byte)).join(""))
      }
      await call("/publish", "POST", {
        event_key: crypto.randomUUID(), confirmed: true, kind: publicationKind, content: publicationText, png,
      })
      setPublicationText("")
      setPublicationImage(null)
      setMessage("محتوای پژوهشی برای دریافت‌کنندگان مجاز در صف قرار گرفت.")
    })
  }

  return <section aria-labelledby="recipient-title">
    <h3 id="recipient-title">مدیریت دریافت‌کنندگان</h3>
    {!live && <p>ارسال و دریافت دعوت فقط پس از راه‌اندازی Dispatcher خصوصی انجام می‌شود.</p>}
    <div className="chart-fields">
      <button type="button" disabled={busy} onClick={() => void run(async () => setRecipients(await call()))}>
        به‌روزرسانی دریافت‌کنندگان
      </button>
      <button type="button" disabled={busy} onClick={() => { choose(); setRecipients(recipients ?? []) }}>افزودن دریافت‌کننده</button>
      {recipients && <label>دریافت‌کننده
        <select value={selected ?? ""} onChange={event => choose(recipients.find(item => item.id === event.target.value))}>
          <option value="">دریافت‌کنندهٔ جدید</option>
          {recipients.map(item => <option value={item.id} key={item.id}>{item.name}</option>)}
        </select>
      </label>}
    </div>
    {recipients && <form onSubmit={save} className="chart-fields">
      <label>نام دریافت‌کننده<input required maxLength={80} value={draft.name}
        onChange={event => setDraft({ ...draft, name: event.target.value })} /></label>
      <label>توضیحات دریافت‌کننده<input maxLength={500} value={draft.description ?? ""}
        onChange={event => setDraft({ ...draft, description: event.target.value })} /></label>
      <label>سطح دریافت<select value={draft.access ?? "receiver"} onChange={event => {
        setDraft({ ...draft, access: event.target.value as Draft["access"] })
      }}><option value="receiver">دریافت‌کننده</option><option value="technical_only">فقط اطلاع‌رسانی فنی</option></select></label>
      {recipient && <label><input type="checkbox" checked={draft.enabled ?? false}
        onChange={event => setDraft({ ...draft, enabled: event.target.checked })} />فعال</label>}
      <fieldset><legend>موضوع‌های درخواستی</legend>
        <p>سیگنال خرید و فروش و هشدارهای SL و TP تا پذیرش گیت مربوط ارسال نمی‌شوند.</p>
        {(Object.keys(topicLabels) as Topic[]).map(topic => <label key={topic}>
          <input type="checkbox" checked={draft.topics?.includes(topic) ?? false} onChange={event => {
            const choices = new Set(draft.topics)
            if (event.target.checked) choices.add(topic)
            else choices.delete(topic)
            setDraft({ ...draft, topics: [...choices] })
          }} />{topicLabels[topic]}
        </label>)}
      </fieldset>
      <label>ساعت گزارش روزانه تهران<input type="time" value={draft.daily_tehran ?? ""}
        onChange={event => setDraft({ ...draft, daily_tehran: event.target.value || null })} /></label>
      <label>روز گزارش هفتگی<select value={draft.weekly?.weekday ?? ""} onChange={event => {
        setDraft({ ...draft, weekly: event.target.value === "" ? null
          : { weekday: Number(event.target.value), tehran_time: draft.weekly?.tehran_time ?? "09:00" } })
      }}><option value="">غیرفعال</option>{days.map((day, i) => <option key={day} value={i}>{day}</option>)}</select></label>
      {draft.weekly && <label>ساعت گزارش هفتگی تهران<input type="time" required value={draft.weekly.tehran_time}
        onChange={event => draft.weekly && setDraft({ ...draft, weekly: { ...draft.weekly, tehran_time: event.target.value } })} /></label>}
      <label>روز گزارش ماهانه (میلادی)<input type="number" min={1} max={28} value={draft.monthly?.day ?? ""}
        onChange={event => setDraft({ ...draft, monthly: event.target.value === "" ? null
          : { day: Number(event.target.value), tehran_time: draft.monthly?.tehran_time ?? "09:00" } })} /></label>
      {draft.monthly && <label>ساعت گزارش ماهانه تهران<input type="time" required value={draft.monthly.tehran_time}
        onChange={event => draft.monthly && setDraft({ ...draft, monthly: { ...draft.monthly, tehran_time: event.target.value } })} /></label>}
      <button disabled={busy} type="submit">ذخیرهٔ دریافت‌کننده</button>
    </form>}
    {recipient && <div>
      {(Object.keys(channels) as Channel[]).map(channel => {
        const state = recipient.channels[channel]
        return <p key={channel}>{channels[channel]} · {state ? linkLabels[state] : "بدون اتصال"}{" "}
          {(!state || state === "invited") && <button type="button" disabled={busy}
            onClick={() => action(channel, "invite")}>دعوت {channels[channel]}</button>}{" "}
          {state === "pending" && <button type="button" disabled={busy}
            onClick={() => action(channel, "approve")}>تأیید {channels[channel]}</button>}{" "}
          {state === "approved" && <button type="button" disabled={busy || !live || !recipient.enabled}
            onClick={() => action(channel, "test")}>آزمون {channels[channel]}</button>}{" "}
          {state && <button type="button" disabled={busy} onClick={() => action(channel, "unlink")}>لغو {channels[channel]}</button>}
        </p>
      })}
      {invitation && <p>این فرمان را خصوصی به همین شخص بدهید. <code dir="ltr">{invitation.command}</code>{" "}
        <bdi>{new Date(invitation.expires_at).toLocaleTimeString("fa-IR")}</bdi></p>}
      <button type="button" disabled={busy} onClick={() => void run(async () => {
        setHistory(await call<Schemas["DeliveryHistory"]>("/" + recipient.id + "/history"))
      })}>تاریخچهٔ این دریافت‌کننده</button>{" "}
      <button type="button" disabled={busy} onClick={() => {
        if (window.confirm("این دریافت‌کننده حذف و هر دو مقصد لغو شوند؟")) void run(async () => {
          await call("/" + recipient.id, "DELETE")
          setRecipients(await call())
          choose()
        })
      }}>حذف دریافت‌کننده</button>
      {history && (history.records.length ? <ul>
        {history.records.map((entry, i) => <li key={i}>{channels[entry.channel]} · {entry.incident} ·{" "}
          {statusLabels[entry.state]} · {entry.attempts} تلاش{" "}
          {entry.created_at && <bdi>{new Date(entry.created_at).toLocaleString("fa-IR")}</bdi>}</li>)}
      </ul> : <p>هنوز رکوردی وجود ندارد.</p>)}
    </div>}
    {live && <details>
      <summary>ارسال دستی محتوای پژوهشی</summary>
      <form className="chart-fields" onSubmit={publish}>
        <label>نوع محتوا<select value={publicationKind} onChange={event => {
          setPublicationKind(event.target.value as Schemas["Publication"]["kind"])
          setPublicationImage(null)
        }}>
          <option value="CHART_IMAGE">تصویر نمودار</option><option value="AI_ANALYSIS">یادداشت تحلیل هوش مصنوعی</option>
          <option value="TRADE_REPORT">خلاصه معاملات مجازی</option>
        </select></label>
        <label>متن پژوهشی<textarea maxLength={400} required={publicationKind !== "CHART_IMAGE"}
          value={publicationText} onChange={event => setPublicationText(event.target.value)} /></label>
        {publicationKind === "CHART_IMAGE" && <label>فایل PNG تا ۴۲ کیلوبایت
          <input type="file" accept="image/png" required onChange={event => setPublicationImage(event.target.files?.[0] ?? null)} />
        </label>}
        <button type="submit" disabled={busy}>بازبینی و ارسال</button>
      </form>
    </details>}
    {message && <p role="status">{message}</p>}
  </section>
}
