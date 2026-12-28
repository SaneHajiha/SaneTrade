import { useState } from "react"
import type { components } from "./api-schema"

type Schema = components["schemas"]
type Channel = Schema["Channel"]
export const channels = { telegram: "تلگرام", bale: "بله" } as const
export const providers = Object.keys(channels) as Channel[]
const labels = { approved: "متصل", pending: "نیاز به تأیید شما", invited: "در انتظار شروع" }

export function ChannelMark({ channel }: {channel: Channel}) {
  return <span aria-hidden="true" className={"nc-mark nc-" + channel}>
    <svg viewBox="0 0 24 24" width="21" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinejoin="round" strokeLinecap="round">
      {channel === "telegram" ? <path d="M2 10 22 3l-5 18-7-6 7-7-9 5z"/> :
        <path d="M5 17a9 9 0 1 1 4 3L3 21z M8 12l3 3 5-6"/>}
    </svg>
  </span>
}

type Props = {
  person: Schema["Recipient"]; channel: Channel; invitation?: Schema["Invitation"]
  busy: boolean; live: boolean; now: number
  action: (channel: Channel, operation: "invite" | "approve" | "unlink" | "test") => void
}

export function InviteCard({ person, channel, invitation, busy, live, action, now }: Props) {
  const [note, setNote] = useState("")
  const meta = person.invitations?.[channel]
  const expired = !!meta && Date.parse(meta.expires_at) <= now
  const state = person.channels[channel]
  const title = channels[channel]
  const code = invitation?.command.match(/^\/start ([a-f0-9]{36})$/)?.[1]
  const name = meta?.bot_username
  const link = name && /^[a-zA-Z0-9_]{3,64}$/.test(name) && code ?
    "https://" + (channel === "telegram" ? "t.me" : "ble.ir") + "/" + name + "?start=" + code : null
  const stale = meta?.polled_at ? now - Date.parse(meta.polled_at) > 90000 :
    !!meta && Date.parse(meta.expires_at) - now < 19 * 60000

  async function share(text: string, native = false) {
    if (!meta || Date.now() >= Date.parse(meta.expires_at)) {
      setNote("دعوت منقضی شده است. دعوت تازه بسازید.")
      return
    }
    try {
      if (native && navigator.share) {
        await navigator.share({text:"برای دریافت اعلان‌های SaneTrade لینک را باز کنید و «شروع» را بزنید.", url:text})
        setNote("وضعیت اتصال پس از شروع ربات به‌روز می‌شود.")
      } else {
        await navigator.clipboard.writeText(text)
        setNote(link === text ? "لینک کپی شد. برای همین شخص بفرستید." : "فرمان کپی شد. برای همین شخص بفرستید.")
      }
    } catch (error) {
      if (!(error instanceof DOMException && error.name === "AbortError"))
        setNote("اشتراک ممکن نشد. از بخش روش دستی کپی کنید.")
    }
  }

  return <section className="nc-channel" aria-label={"اتصال " + title}>
    <div className="nc-row"><ChannelMark channel={channel}/><strong>{title}</strong>
      <span className="nc-pill" data-ok={state === "approved"} data-wait={state === "pending"}>
        {expired ? "منقضی" : state ? labels[state] : "بدون اتصال"}
      </span>
    </div>
    {!state || expired ? <>
      <p>{expired ? "زمان استفاده از این دعوت تمام شده است." : "برای این شخص دعوت خصوصی بسازید."}</p>
      <button disabled={busy} onClick={()=>action(channel,"invite")}>دعوت {title}</button>
    </> : <>
      {state === "invited" && <>
        {meta && <p>معتبر تا <bdi>{new Date(meta.expires_at).toLocaleTimeString("fa-IR",{hour:"2-digit",minute:"2-digit"})}</bdi> به وقت دستگاه</p>}
        {meta?.feedback && <p role="alert">{meta.feedback === "owner" ?
          "حساب مالک نمی‌تواند این دعوت را بپذیرد. دعوت را برای خود شخص بفرستید." :
          "این حساب قبلاً به دریافت‌کننده‌ای وصل شده است. اتصال قبلی را بررسی کنید."}</p>}
        {!meta?.polled_at && !stale && <p>در حال بررسی ربات برای ساخت لینک… تا آن زمان می‌توانید فرمان را کپی کنید.</p>}
        {stale && <p className="nc-warn">هنوز بررسی تازه‌ای از ربات ثبت نشده است. اگر ادامه داشت، اتصال سرویس اعلان را بررسی کنید.</p>}
        {invitation && code && meta ? <>
          {link ? <div className="nc-row">
            {typeof navigator.share === "function" && <button onClick={()=>void share(link,true)}>اشتراک دعوت {title}</button>}
            <button onClick={()=>void share(link)}>کپی لینک {title}</button>
          </div> : <button onClick={()=>void share(invitation.command)}>کپی فرمان {title}</button>}
          <p>فقط برای <bdi>{person.name}</bdi> بفرستید. او باید {link ? "لینک را باز کند و «شروع» را بزند" : "فرمان را در گفت‌وگوی خصوصی با ربات بفرستد"}. منتظر پیام ربات نمانید. تأیید همین‌جا ظاهر می‌شود.</p>
          {note && <p role="status">{note}</p>}
          <details><summary>روش دستی</summary>
            {link && <code dir="ltr">{link}</code>}
            <p>اگر لینک کار نکرد، شخص این فرمان را به ربات {title} بفرستد.</p>
            <code dir="ltr">{invitation.command}</code>
            {link && <button className="nc-sub" onClick={()=>void share(invitation.command)}>کپی فرمان {title}</button>}
          </details>
        </> : <p>برای حفظ حریم خصوصی، دعوت قبلی قابل نمایش نیست. اگر آن را نفرستاده‌اید، دعوت تازه بسازید.</p>}
        <button className="nc-sub" disabled={busy} onClick={()=>action(channel,"invite")}>جایگزینی دعوت {title}</button>
      </>}
      {state === "pending" && <>
        <p>فرمان دریافت شد. پیش از تأیید، از خود شخص بپرسید که او دکمهٔ شروع را زده است.</p>
        <button disabled={busy || !person.pending_links?.[channel]} onClick={()=>action(channel,"approve")}>
          {person.enabled ? "تأیید " : "تأیید و فعال‌سازی "}{title}
        </button>
      </>}
      {state === "approved" && <>
        <p>{!person.enabled ? "دریافت پیام را از تنظیمات این شخص فعال کنید." : live ? "آمادهٔ دریافت پیام" : "ارسال در این محیط غیرفعال است."}</p>
        <button className="nc-sub" disabled={busy || !live || !person.enabled} onClick={()=>action(channel,"test")}>آزمون {title}</button>
      </>}
      <button className="nc-danger" disabled={busy} onClick={()=>action(channel,"unlink")}>
        {state==="approved" ? "قطع اتصال " : "لغو دعوت "}{title}
      </button>
    </>}
  </section>
}
