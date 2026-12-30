import { useEffect, useRef, useState } from "react"
import type { FormEvent } from "react"
import type { components } from "./api-schema"
import { notificationRequest } from "./notificationRequest"

type Schemas = components["schemas"]
type Recipient = Schemas["Recipient"]
type Draft = Schemas["RecipientDraft"]
type Channel = Schemas["Channel"]
type Topic = Schemas["Topic"]

import { channels, providers, InviteCard, ChannelMark } from "./InviteCard"
import { Icon } from "./Visuals"
const topicLabels: Record<Topic, string> = {
  buy_signal: "سیگنال خرید", sell_signal: "سیگنال فروش", chart_image: "تصویر نمودار",
  ai_analysis: "تحلیل هوش مصنوعی", trade_report: "گزارش پژوهشی معاملات",
  daily_report: "گزارش روزانه", weekly_report: "گزارش هفتگی", monthly_report: "گزارش ماهانه",
  sl_alert: "هشدار حد ضرر", tp_alert: "هشدار حد سود", technical: "هشدار فنی", health: "سلامت سیستم",
}
const days = ["دوشنبه", "سه‌شنبه", "چهارشنبه", "پنج‌شنبه", "جمعه", "شنبه", "یک‌شنبه"]
const statusLabels = { queued: "در صف", sending: "در حال ارسال", sent: "پذیرفته‌شده توسط پیام‌رسان",
  failed: "ناموفق", expired: "منقضی", unknown: "نامشخص" }
const base = "/v1/workspace/notifications/recipients"
const emptyDraft: Draft = { name: "", description: "", enabled: false, access: "receiver" }
type Pending = { prompt: string; submit: () => Promise<void>; preview?: string }
type Publication = Schemas["Publication"]

function editable(recipient: Recipient): Draft {
  const { name, description, enabled, access, topics, topic_channels, quiet_hours, daily_tehran, weekly, monthly } = recipient
  return { name, description, enabled, access, topics, topic_channels, quiet_hours, daily_tehran, weekly, monthly }
}

const subscriptions: Partial<Record<Publication["kind"],Topic>> = {
  CHART_IMAGE:"chart_image", AI_ANALYSIS:"ai_analysis", TRADE_REPORT:"trade_report",
}

export function RecipientManager({ token, live, compose, setPage }: {
  token: string; live: boolean; compose: boolean; setPage: (page:"send"|"people")=>void
}) {
  const [recipients, setRecipients] = useState<Recipient[] | null>(null)
  const [selected, setSelected] = useState<string | null>(null)
  const [draft, setDraft] = useState<Draft>(emptyDraft)
  const [invitations, setInvitations] = useState<Record<string,Schemas["Invitation"]>>({})
  const [now, setNow] = useState(Date.now)
  const [syncError, setSyncError] = useState("")
  const [query, setQuery] = useState("")
  const dialog = useRef<HTMLDialogElement>(null)
  const first = useRef<HTMLInputElement>(null)
  const revision = useRef(0)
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
    setHistory(null)
    setPending(null)
    setMessage("")
  }

  async function call<T>(path = "", method = "GET", body?: unknown): Promise<T> {
    return notificationRequest<T>(token, base + path, method, body)
  }

  function updateList(rows: Recipient[]) {
    setRecipients(rows)
    setSyncError("")
    setNow(Date.now())
    setInvitations(current => {
      const next: typeof current = {}
      for (const item of rows) for (const channel of providers) {
        const key = item.id + channel
        const local = current[key]
        const meta = item.invitations?.[channel]
        if (local && item.channels[channel] === "invited" && meta &&
          Date.parse(local.expires_at) === Date.parse(meta.expires_at) && Date.parse(meta.expires_at) > Date.now())
          next[key] = local
      }
      return next
    })
  }

  useEffect(() => {
    let active = true
    notificationRequest<Recipient[]>(token,base).then(rows=>{
      if (active) {
        updateList(rows)
        choose(rows.find(item=>Object.values(item.channels).includes("pending")) ?? rows[0])
      }
    }).catch(error=>{ if(active) setSyncError(error.message) })
    return ()=>{active=false}
  },[token])

  const waiting = recipients?.some(row => Object.values(row.channels).includes("invited"))
  useEffect(()=>{
    if (!waiting || busy) return
    let reading = false
    const version = revision.current
    let active = true
    const timer = setInterval(async ()=>{
      setNow(Date.now())
      if (reading || document.hidden) return
      reading = true
      try {
        const rows = await notificationRequest<Recipient[]>(token,base)
        if (active && revision.current === version) updateList(rows)
      } catch {
        if (active) setSyncError("اتصال قطع شد. بررسی خودکار دوباره انجام می‌شود.")
      } finally { reading = false }
    },5000)
    return ()=>{active=false; clearInterval(timer)}
  },[waiting,busy,token])

  useEffect(()=>{
    if (pending) dialog.current?.showModal()
    else dialog.current?.close()
  },[pending])

  const topic = subscriptions[publicationKind]
  const eligible = recipients?.filter(item => item.enabled &&
    (publicationKind === "TEST_REPORT" || (item.access !== "technical_only" && (!topic || item.topics?.includes(topic)))) &&
    targetChannels.some(channel => item.channels[channel] === "approved")) ?? []
  const audience = eligible.filter(item=>targetMode==="all" || targets.includes(item.id))
  const count = audience.reduce((sum,item)=>sum+targetChannels.filter(ch=>item.channels[ch]==="approved").length,0)
  const matches = recipients?.filter(row=>row.name.toLowerCase().includes(query.trim().toLowerCase()))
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
    revision.current++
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
      updateList(await call<Recipient[]>())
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
        const invite = await call<Schemas["Invitation"]>(where + "/invite", "POST")
        setInvitations(current=>({...current, [recipient.id + channel]:invite}))
      } else {
        const updated = await call<Recipient>(operation === "unlink" ? where : where + "/approve?activate_link=" + recipient.pending_links?.[channel],
          operation === "unlink" ? "DELETE" : "POST")
        setDraft(current=>({...current,enabled:updated.enabled}))
        setMessage(operation==="approve" ? "اتصال تأیید و دریافت پیام فعال شد." : "اتصال و دعوت لغو شدند.")
      }
      updateList(await call<Recipient[]>())
    }
    const title = channels[channel] + " برای " + recipient.name
    if (operation === "invite" && recipient.channels[channel] !== "invited") void run(submit)
    else setPending({ prompt: operation === "approve" ? "هویت شخص را بررسی کردید؟ اتصال " + title +
      " تأیید شود؟ دریافت پیام برای تمام مقصدهای تأییدشدهٔ این شخص فعال خواهد شد."
      : operation === "invite" ? "دعوت قبلی " + title + " لغو و دعوت تازه ساخته شود؟"
      : "اتصال و دعوت " + title + " لغو شوند؟", submit })
  }

  function publish(event: FormEvent) {
    event.preventDefault()
    void run(async () => {
      if (audience.length > 200) throw new Error("در هر نوبت حداکثر ۲۰۰ نفر را انتخاب کنید.")
      if (!count)
        throw new Error("دریافت‌کننده و پیام‌رسان را انتخاب کنید.")
      let png: string | null = null
      if (publicationKind === "CHART_IMAGE") {
        if (!publicationImage || publicationImage.size > 42000) throw new Error("یک تصویر PNG حداکثر ۴۲ کیلوبایتی انتخاب کنید.")
        png = btoa(Array.from(new Uint8Array(await publicationImage.arrayBuffer()), byte => String.fromCharCode(byte)).join(""))
      }
      const names = audience.map(item=>item.name + " (" + targetChannels.filter(ch=>item.channels[ch]==="approved")
        .map(ch=>channels[ch]).join("، ") + ")").join("، ")
      prepare({
        kind: publicationKind, content: publicationKind === "TEST_REPORT" ? "" : publicationText, png,
        recipients: audience.map(item=>item.id), channels: targetChannels,
      }, "ارسال به " + names + " تأیید شود؟")
    })
  }

  return <section aria-label={compose ? "ارسال دستی و آزمایشی" : "مدیریت دریافت‌کنندگان"}>
    {syncError && <p role="alert">{syncError}</p>}
    {message && <p role="status">{message}</p>}
    <div hidden={compose}>
      <div className="nc-head nc-tools">
        <h3>مدیریت دریافت‌کنندگان <small>{recipients?.length.toLocaleString("fa")}</small></h3>
        <div className="nc-row">
          <button type="button" className="nc-sub" disabled={busy} onClick={()=>void run(async()=>{
            const rows = await call<Recipient[]>()
            updateList(rows)
            if (!recipients) choose(rows[0])
          })}>به‌روزرسانی</button>
          <button type="button" disabled={!recipients || busy} onClick={()=>{
            choose(); setQuery(""); requestAnimationFrame(()=>first.current?.focus())
          }}>افزودن دریافت‌کننده</button>
        </div>
      </div>
      {!recipients && !syncError && <p>در حال دریافت فهرست…</p>}
      {recipients && <div className="nc-list">
        <div className="nc-panel nc-directory">
          <label className="nc-filter"><Icon name="search" size={17}/>
            <input type="search" aria-label="جست‌وجوی دریافت‌کننده" placeholder="جست‌وجوی نام" value={query} onChange={e=>setQuery(e.target.value)}/>
          </label>
          {!matches?.length && <p>{query ? "نامی پیدا نشد." : "هنوز شخصی اضافه نشده است."}</p>}
          <div className="nc-rows">
            {matches?.map(item=>{
              const statuses = Object.values(item.channels)
              const pendingApproval = statuses.includes("pending")
              return <button type="button" key={item.id} aria-pressed={selected===item.id}
                disabled={busy} onClick={()=>choose(item)}>
                <span className="nc-initial" aria-hidden="true">{Array.from(item.name)[0]}</span>
                <span><bdi>{item.name}</bdi>
                  <small data-wait={pendingApproval}>{pendingApproval ? "منتظر تأیید شما" :
                    statuses.includes("invited") ? "دعوت در جریان" : !statuses.includes("approved") ?
                    "بدون اتصال" : item.enabled ? providers.filter(ch=>item.channels[ch]==="approved").map(ch=>channels[ch]).join(" و ") : "غیرفعال"}</small>
                </span>
              </button>
            })}
          </div>
        </div>
        <div className="nc-panel">
          {recipient && <div key={recipient.id}>
            <div className="nc-head">
              <h3><bdi>{recipient.name}</bdi></h3>
              {recipient.enabled && live && recipient.access!=="technical_only" && Object.values(recipient.channels).includes("approved") &&
                <button className="nc-sub" type="button" onClick={()=>{
                  setTargets([recipient.id]); setTargetMode("selected")
                  setTargetChannels(providers.filter(ch=>recipient.channels[ch]==="approved"))
                  setPublicationKind("MANUAL_TEXT"); setPublicationText(""); setPublicationImage(null); setMessage(""); setPage("send")
                }}>پیام به این شخص</button>}
            </div>
            <p>برای هر پیام‌رسان دعوت جدا بسازید. پس از شروع ربات توسط شخص، اتصال را اینجا تأیید کنید.</p>
            <div className="nc-two" aria-live="polite">
              {providers.map(channel=><InviteCard key={channel + recipient.invitations?.[channel]?.expires_at}
                person={recipient} channel={channel} invitation={invitations[recipient.id+channel]} now={now}
                busy={busy} live={live && !retry} action={action}/>)}
            </div>
          </div>}
          {!recipient && <><h3>دریافت‌کنندهٔ جدید</h3><p>نام شخص را ذخیره کنید تا بتوانید برای او دعوت بسازید.</p></>}
          <form onSubmit={save} key={"edit-" + selected}>
          <details open={!recipient} className="nc-edit">
            <summary>{recipient ? "تنظیمات دریافت، موضوع‌ها و زمان‌بندی" : "مشخصات شخص"}</summary>
            <div className="nc-two">
      <label>نام دریافت‌کننده<input ref={first} required maxLength={80} value={draft.name}
        onChange={event => setDraft({ ...draft, name: event.target.value })} /></label>
      <label>توضیحات دریافت‌کننده<input maxLength={500} value={draft.description ?? ""}
        onChange={event => setDraft({ ...draft, description: event.target.value })} /></label>
            </div>
            <details><summary>سطح دسترسی و موضوع‌ها</summary>
      <label>سطح دریافت<select value={draft.access ?? "receiver"} onChange={event => {
        setDraft({ ...draft, access: event.target.value as Draft["access"] })
      }}><option value="receiver">دریافت‌کننده</option><option value="technical_only">فقط اطلاع‌رسانی فنی</option></select></label>

      <fieldset><legend>موضوع‌های درخواستی</legend>
        <p>سیگنال خرید و فروش و هشدارهای SL و TP تا پذیرش گیت مربوط ارسال نمی‌شوند.</p>
        {(Object.keys(topicLabels) as Topic[]).map(topic => <div key={topic}><label>
          <input type="checkbox" checked={draft.topics?.includes(topic) ?? false} onChange={event => {
            const choices = new Set(draft.topics)
            if (event.target.checked) choices.add(topic)
            else choices.delete(topic)
            setDraft({ ...draft, topics: [...choices] })
          }} />{topicLabels[topic]}
        </label>
        {draft.topics?.includes(topic) && <label>کانال {topicLabels[topic]}
          <select value={draft.topic_channels?.[topic] ?? "both"} onChange={event => {
            const channel = event.target.value as "telegram" | "bale" | "both"
            setDraft({ ...draft, topic_channels: { ...draft.topic_channels, [topic]: channel } })
          }}>
            <option value="both">هر دو مقصد تأییدشده</option>
            <option value="telegram">تلگرام</option><option value="bale">بله</option>
          </select>
        </label>}</div>)}
      </fieldset>
            </details>
            <details><summary>زمان‌بندی گزارش‌ها</summary><div className="nc-fields">
      <label><input type="checkbox" checked={!!draft.quiet_hours} onChange={event => {
        setDraft({ ...draft, quiet_hours: event.target.checked ? { starts: "23:00", ends: "07:00" } : null })
      }}/> ساعت سکوت این گیرنده</label>
      {draft.quiet_hours && <>
        <label>شروع سکوت گیرنده (تهران)<input type="time" required value={draft.quiet_hours.starts}
          onChange={event => draft.quiet_hours && setDraft({
            ...draft, quiet_hours: { ...draft.quiet_hours, starts: event.target.value },
          })}/></label>
        <label>پایان سکوت گیرنده (تهران)<input type="time" required value={draft.quiet_hours.ends}
          onChange={event => draft.quiet_hours && setDraft({
            ...draft, quiet_hours: { ...draft.quiet_hours, ends: event.target.value },
          })}/></label>
      </>}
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
            </div></details>
            {recipient && <label><input type="checkbox" checked={draft.enabled ?? false}
              onChange={event => setDraft({ ...draft, enabled: event.target.checked })} />دریافت پیام از مقصدهای تأییدشده</label>}
            <button disabled={busy} type="submit">ذخیرهٔ دریافت‌کننده</button>
          </details>
          </form>
    {recipient && <div>
      <div className="nc-head">
      <button type="button" disabled={busy} onClick={() => void run(async () => {
        setHistory(await call<Schemas["DeliveryHistory"]>("/" + recipient.id + "/history"))
      })}>تاریخچهٔ این دریافت‌کننده</button>{" "}
      <button type="button" disabled={busy} onClick={() => {
        setPending({ prompt: "این دریافت‌کننده حذف و هر دو مقصد لغو شوند؟", submit: async () => {
          await call("/" + recipient.id, "DELETE")
          setRecipients(await call())
          choose()
        } })
      }} className="nc-danger">حذف دریافت‌کننده</button></div>
      {history && (history.records.length ? <ul>
        {history.records.map((entry, i) => <li key={i}>{channels[entry.channel]} · {entry.incident} ·{" "}
          {statusLabels[entry.state]} · {entry.attempts} تلاش{" "}
          {entry.created_at && <bdi>{new Date(entry.created_at).toLocaleString("fa-IR")}</bdi>}</li>)}
      </ul> : <p>هنوز رکوردی وجود ندارد.</p>)}
    </div>}
        </div>
      </div>}
    </div>
    {compose && !live && <p className="nc-panel">ارسال دستی در این محیط غیرفعال است.</p>}
    <div hidden={!compose}>
    {live && <form className="nc-compose" onSubmit={publish}>
      <div className="nc-panel">
        <h3>مقصد پیام</h3>
        <fieldset><legend>پیام‌رسان‌های ارسال</legend>
          {providers.map(channel=><label key={channel}><input type="checkbox" checked={targetChannels.includes(channel)} onChange={event=>
            setTargetChannels(event.target.checked ? [...targetChannels,channel] : targetChannels.filter(ch=>ch!==channel))
          }/><ChannelMark channel={channel}/>{channels[channel]}</label>)}
        </fieldset>
        <label>مخاطبان<select value={targetMode} onChange={event => setTargetMode(event.target.value as "selected" | "all")}>
          <option value="selected">انتخاب دریافت‌کنندگان</option><option value="all">همهٔ دریافت‌کنندگان مجاز</option>
        </select></label>
        <fieldset className="nc-audience"><legend>دریافت‌کنندگان پیام</legend>
          {!eligible.length && <p>{!targetChannels.length ? "یک پیام‌رسان انتخاب کنید." :
            "کسی با این نوع پیام و مسیر انتخابی سازگار نیست. اتصال، وضعیت فعال و موضوع‌های شخص را بررسی کنید."}</p>}
          {eligible.map(item=><label key={item.id}>
            <input type="checkbox" disabled={targetMode==="all"} checked={targetMode==="all" || targets.includes(item.id)}
              onChange={event=>setTargets(event.target.checked ? [...targets,item.id] : targets.filter(id=>id!==item.id))}/>
            <bdi>{item.name}</bdi><small>{targetChannels.filter(ch=>item.channels[ch]==="approved").map(ch=>channels[ch]).join(" و ")}</small>
          </label>)}
        </fieldset>
      </div>
      <div className="nc-panel">
        <h3>نوشتن پیام</h3>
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
        <div className="nc-head">
          <small>{audience.length.toLocaleString("fa")} نفر · {count.toLocaleString("fa")} ارسال
            {publicationKind!=="TEST_REPORT" && " · " + publicationText.length.toLocaleString("fa") + " از ۴۰۰ نویسه"}</small>
          <button type="submit" disabled={busy || !count || !!retry}>بازبینی و ارسال</button>
        </div>
      </div>
    </form>}
    </div>
    <dialog ref={dialog} onCancel={()=>setPending(null)} aria-label="پیش‌نمایش و تأیید">
    {pending && <>
      <h3>بازبینی و تأیید</h3>
      <p>{pending.prompt}</p>
      {pending.preview && <p className="nc-preview">{pending.preview}</p>}
      <button type="button" disabled={busy} onClick={() => {
        setPending(null)
        if (pending.preview) setRetry(pending)
        void run(pending.submit)
      }}>تأیید نهایی</button>{" "}
      <button type="button" onClick={() => setPending(null)}>لغو</button>
    </>}</dialog>
    {tracking && <div className="nc-panel">
      <p>شناسهٔ پیگیری <bdi>{tracking}</bdi></p>
      <button type="button" disabled={busy} onClick={() => void run(async () => {
        setBatch(await call<Schemas["DeliveryBatch"]>("/batches/" + tracking))
        setRetry(null)
      })}>بررسی وضعیت ارسال</button>{" "}
      {retry && <>
        <p>ثبت درخواست قبلی قطعی نیست. ابتدا وضعیت را بررسی کنید. تلاش دوباره با همان شناسه انجام می‌شود.</p>
        <button type="button" disabled={busy} onClick={() => setPending(retry)}>بازبینی همان درخواست</button>
        <button type="button" className="nc-sub" disabled={busy} onClick={()=>setRetry(null)}>پایان پیگیری</button>
      </>}
      {batch && <ul aria-label="وضعیت ارسال">
        {batch.records.map(row => <li key={row.recipient_id + row.channel}>
          {row.recipient_name} · {channels[row.channel]} · {statusLabels[row.state]} · {row.attempts} تلاش
        </li>)}
      </ul>}
    </div>}
  </section>
}
