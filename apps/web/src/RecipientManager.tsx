import { useEffect, useState } from "react"
import type { FormEvent } from "react"
import type { components } from "./api-schema"
import { notificationRequest } from "./notificationRequest"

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
type Pending = { prompt: string; submit: () => Promise<void>; preview?: string }
type Publication = Schemas["Publication"]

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
  const [publicationKind, setPublicationKind] = useState<Publication["kind"]>("MANUAL_TEXT")
  const [publicationText, setPublicationText] = useState("")
  const [publicationImage, setPublicationImage] = useState<File | null>(null)
  const [pending, setPending] = useState<Pending | null>(null)
  const [retry, setRetry] = useState<Pending | null>(null)
  const [batch, setBatch] = useState<Schemas["DeliveryBatch"] | null>(null)
  const [tracking, setTracking] = useState<string | null>(null)
  const [targetMode, setTargetMode] = useState<"selected" | "all">("selected")
  const [targets, setTargets] = useState<string[]>([])
  const [targetChannels, setTargetChannels] = useState<Channel[]>(["bale", "telegram"])
  const recipient = recipients?.find(item => item.id === selected)

  function choose(item?: Recipient) {
    setSelected(item?.id ?? null)
    setDraft(item ? editable(item) : emptyDraft)
    setInvitation(null)
    setHistory(null)
    setPending(null)
    setMessage("")
  }

  async function call<T>(path = "", method = "GET", body?: unknown): Promise<T> {
    return notificationRequest<T>(token, base + path, method, body)
  }

  const activeEvent = batch?.event_key
  const unsettled = batch?.records.some(row => row.state === "queued" || row.state === "sending")
  useEffect(() => {
    if (!activeEvent || !unsettled) return
    let active = true
    let running = false
    let attempts = 0
    const timer = setInterval(async () => {
      if (running) return
      if (++attempts > 40) { clearInterval(timer); return }
      running = true
      try {
        const report = await notificationRequest<Schemas["DeliveryBatch"]>(token, base + "/batches/" + activeEvent)
        if (active) setBatch(report)
      } catch {
        if (active) setMessage("به‌روزرسانی خودکار وضعیت موقتاً ممکن نیست. وضعیت را دستی بررسی کنید.")
      } finally { running = false }
    }, 3000)
    return () => { active = false; clearInterval(timer) }
  }, [activeEvent, unsettled, token])

  function prepare(body: Omit<Publication, "event_key" | "confirmed">, prompt: string) {
    const eventKey = crypto.randomUUID()
    const publication = { ...body, event_key: eventKey, confirmed: true }
    setPending({
      prompt, preview: body.kind === "TEST" ? "آزمایش SaneTrade" : body.content || body.kind,
      submit: async () => {
        setTracking(eventKey)
        setBatch(null)
        setBatch(await call<Schemas["DeliveryBatch"]>("/publish", "POST", publication))
        setRetry(null)
        setMessage("درخواست در صف ثبت شد.")
      },
    })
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
    if (operation === "test") {
      prepare({ kind: "TEST", content: "", recipients: [recipient.id], channels: [channel] },
        "یک پیام آزمایشی به " + recipient.name + " از طریق " + channels[channel] + " ارسال شود؟")
      return
    }
    const submit = async () => {
      if (operation === "invite") {
        setInvitation(null)
        setInvitation(await call<Schemas["Invitation"]>(where + "/invite", "POST"))
      } else {
        const updated = await call<Recipient>(operation === "unlink" ? where : where + "/approve",
          operation === "unlink" ? "DELETE" : "POST")
        choose(updated)
      }
      setRecipients(await call<Recipient[]>())
    }
    if (operation === "invite") void run(submit)
    else setPending({ prompt: operation === "approve" ? "هویت شخص را بررسی کرده‌اید و مقصد را تأیید می‌کنید؟"
      : "اتصال و دعوت این پیام‌رسان لغو شوند؟", submit })
  }

  function publish(event: FormEvent) {
    event.preventDefault()
    void run(async () => {
      if (!targetChannels.length || (targetMode === "selected" && !targets.length))
        throw new Error("دریافت‌کننده و پیام‌رسان را انتخاب کنید.")
      let png: string | null = null
      if (publicationKind === "CHART_IMAGE") {
        if (!publicationImage || publicationImage.size > 42000) throw new Error("یک تصویر PNG حداکثر ۴۲ کیلوبایتی انتخاب کنید.")
        png = btoa(Array.from(new Uint8Array(await publicationImage.arrayBuffer()), byte => String.fromCharCode(byte)).join(""))
      }
      const audience = targetMode === "all" ? "همهٔ دریافت‌کنندگان مجاز"
        : targets.map(id => recipients?.find(item => item.id === id)?.name ?? "—").join("، ")
      prepare({
        kind: publicationKind, content: publicationKind === "TEST_REPORT" ? "" : publicationText, png,
        recipients: targetMode === "all" ? null : targets, channels: targetChannels,
      }, "ارسال به " + audience + " از طریق " + targetChannels.map(channel => channels[channel]).join(" و ") + " تأیید شود؟")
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
        setPending({ prompt: "این دریافت‌کننده حذف و هر دو مقصد لغو شوند؟", submit: async () => {
          await call("/" + recipient.id, "DELETE")
          setRecipients(await call())
          choose()
        } })
      }}>حذف دریافت‌کننده</button>
      {history && (history.records.length ? <ul>
        {history.records.map((entry, i) => <li key={i}>{channels[entry.channel]} · {entry.incident} ·{" "}
          {statusLabels[entry.state]} · {entry.attempts} تلاش{" "}
          {entry.created_at && <bdi>{new Date(entry.created_at).toLocaleString("fa-IR")}</bdi>}</li>)}
      </ul> : <p>هنوز رکوردی وجود ندارد.</p>)}
    </div>}
    {live && <details>
      <summary>ارسال دستی و آزمایشی</summary>
      <form className="chart-fields" onSubmit={publish}>
        <label>نوع محتوا<select value={publicationKind} onChange={event => {
          setPublicationKind(event.target.value as Schemas["Publication"]["kind"])
          setPublicationImage(null)
        }}>
          <option value="CHART_IMAGE">تصویر نمودار</option><option value="AI_ANALYSIS">یادداشت تحلیل هوش مصنوعی</option>
          <option value="TRADE_REPORT">خلاصه معاملات مجازی</option>
          <option value="MANUAL_TEXT">متن دلخواه</option><option value="TEST_REPORT">گزارش آزمایشی</option>
        </select></label>
        {publicationKind !== "TEST_REPORT" && <label>متن پیام<textarea maxLength={400}
          required={publicationKind !== "CHART_IMAGE"} value={publicationText}
          onChange={event => setPublicationText(event.target.value)} /></label>}
        {publicationKind === "CHART_IMAGE" && <label>فایل PNG تا ۴۲ کیلوبایت
          <input type="file" accept="image/png" required onChange={event => setPublicationImage(event.target.files?.[0] ?? null)} />
        </label>}
        <label>مخاطبان<select value={targetMode} onChange={event => setTargetMode(event.target.value as "selected" | "all")}>
          <option value="selected">انتخاب دریافت‌کنندگان</option><option value="all">همهٔ دریافت‌کنندگان مجاز</option>
        </select></label>
        {targetMode === "selected" && <fieldset><legend>دریافت‌کنندگان پیام</legend>
          {recipients?.filter(item => item.enabled && Object.values(item.channels).includes("approved")).map(item =>
            <label key={item.id}><input type="checkbox" checked={targets.includes(item.id)} onChange={event =>
              setTargets(event.target.checked ? [...targets, item.id] : targets.filter(id => id !== item.id))
            } />{item.name}</label>)}
        </fieldset>}
        <fieldset><legend>پیام‌رسان‌های ارسال</legend>
          {(Object.keys(channels) as Channel[]).map(channel => <label key={channel}>
            <input type="checkbox" checked={targetChannels.includes(channel)} onChange={event =>
              setTargetChannels(event.target.checked ? [...targetChannels, channel] : targetChannels.filter(value => value !== channel))
            } />{channels[channel]}</label>)}
        </fieldset>
        <button type="submit" disabled={busy}>بازبینی و ارسال</button>
      </form>
    </details>}
    {pending && <aside role="group" aria-label="پیش‌نمایش و تأیید">
      <p>{pending.prompt}</p>
      {pending.preview && <p>{pending.preview}</p>}
      <button type="button" disabled={busy} onClick={() => {
        setPending(null)
        if (pending.preview) setRetry(pending)
        void run(pending.submit)
      }}>تأیید نهایی</button>{" "}
      <button type="button" onClick={() => setPending(null)}>لغو</button>
    </aside>}
    {tracking && <div>
      <p>شناسهٔ پیگیری <bdi>{tracking}</bdi></p>
      <button type="button" disabled={busy} onClick={() => void run(async () => {
        setBatch(await call<Schemas["DeliveryBatch"]>("/batches/" + tracking))
        setRetry(null)
      })}>بررسی وضعیت ارسال</button>{" "}
      {retry && <button type="button" disabled={busy} onClick={() => setPending(retry)}>بازبینی همان درخواست</button>}
      {batch && <ul aria-label="وضعیت ارسال">
        {batch.records.map(row => <li key={row.recipient_id + row.channel}>
          {row.recipient_name} · {channels[row.channel]} · {statusLabels[row.state]} · {row.attempts} تلاش
        </li>)}
      </ul>}
    </div>}
    {message && <p role="status">{message}</p>}
  </section>
}
