import { useState } from "react"
import { accountCall } from "./accountClient"
import type { components } from "./api-schema"

type Schema=components["schemas"]
type RecordRow=Schema["PaperRecord"]
const price=(v:string|number|null|undefined)=>v==null?"—":new Intl.NumberFormat("fa-IR",{maximumFractionDigits:4}).format(Number(v))

export function PaperBook({token,id,active}:{token:string;id:string;active:boolean}){
  const [book,set]=useState<RecordRow[]>()
  const [busy,working]=useState(false)
  const [error,warn]=useState("")
  const [pending, setPending] = useState<Schema["PaperInput"] | null>(null)
  const latest=book?.[0]
  const url="/v1/workspace/signals/"+id+"/paper"
  async function load(edit = false){
    if(busy)return
    working(true);warn("")
    try {
      const current = await accountCall<RecordRow[]>(url, "GET", undefined, token)
      set(current)
      if (edit || (pending && (current[0]?.position ?? 0) > pending.prior_position)) setPending(null)
    }
    catch{warn("خواندن دفتر ممکن نشد. دسترسی مالک و اتصال را بررسی کنید.")}
    finally{working(false)}
  }
  async function add(form:HTMLFormElement){
    if(busy || !book || pending)return
    const f=new FormData(form)
    const n=(name:string)=>Number(f.get(name))
    if(n("ask")<n("bid")){warn("Ask باید بزرگ‌تر از Bid یا برابر آن باشد.");return}
    const data:Schema["PaperInput"]={request_id:crypto.randomUUID(),provenance:"SYNTHETIC",
      prior_position:latest?.position??0,bid:n("bid"),ask:n("ask"),terms:latest?null:{
        decision:f.get("decision") as Schema["Terms"]["decision"],atr_ticks:n("atr"),max_deviation:n("limit"),slip_ticks:n("slip"),fee_hundredths:n("fee")}}
    if (await send(data)) form.reset()
  }
  async function send(data: Schema["PaperInput"]) {
    if (busy) return false
    working(true)
    setPending(data)
    warn("")
    try {
      const row = await accountCall<RecordRow>(url, "POST", data, token)
      set(current => [...(current ?? []).filter(item => item.position !== row.position), row]
        .sort((left, right) => right.position - left.position).slice(0, 50))
      setPending(null)
      return true
    } catch {
      warn("پاسخ ثبت دریافت نشد. دفتر را بازخوانی کنید یا همان درخواست را دوباره بفرستید.")
      return false
    } finally { working(false) }
  }
  return <details onToggle={e=>{if(e.currentTarget.open && !book)void load()}}>
    <summary>دفتر شبیه‌سازی گام‌به‌گام</summary>
    <p>فقط نمونهٔ مصنوعی · دفتر خصوصی مالک · بدون ارتباط با بروکر. شروع با نخستین مظنهٔ بعد از سیگنال است. این فرضیه، فاصله‌های ۲۰ و ۴۰ تیک و یک و دو ATR را از قیمت ورود فرضی می‌سنجد. حدود دستی سیگنال مبنای این دو آزمایش نیستند.</p>
    <p>قیمت‌ها بر حسب تیک، ارزش یک تیک برابر یک واحد فرضی و مقیاس ریسک ۲۰ واحد است. هر دفتر حداکثر ۵۱۲ مشاهده تا پایان روز UTC می‌پذیرد. تاریخچهٔ زیر آخرین ۵۰ مشاهده را نشان می‌دهد.</p>
    <button type="button" disabled={busy} onClick={()=>void load()}>بازخوانی دفتر</button>
    {pending && <button type="button" disabled={busy} onClick={() => void send(pending)}>تلاش دوباره برای همان گام</button>}
    {pending && <button type="button" disabled={busy} onClick={() => void load(true)}>ویرایش پس از بازخوانی دفتر</button>}
    {busy&&<p role="status">در حال پردازش دفتر…</p>}
    {error&&<p role="alert">{error}</p>}
    {book&&!latest&&!active&&<p>با سیگنال منقضی یا جایگزین‌شده نمی‌توان آزمایش تازه شروع کرد.</p>}
    {latest && !latest.closed && latest.position>=512 && <p>سقف مشاهده رسید. خروج ثبت نشده است.</p>}
    {book && !pending && (latest?!latest.closed&&latest.position<512:active)&&<form onSubmit={e=>{e.preventDefault();void add(e.currentTarget)}}>
      <fieldset disabled={busy} className="chart-fields"><legend>افزودن مظنهٔ مصنوعی</legend>
        <label>Bid مصنوعی<input required name="bid" type="number" min={1} max={1e9}/></label>
        <label>Ask مصنوعی<input required name="ask" type="number" min={1} max={1e9}/></label>
        {!latest&&<>
          <label>تصمیم فرضی<select name="decision" required defaultValue="">
            <option value="">انتخاب کنید</option><option value="TRACK">پیگیری</option>
            <option value="REJECT">رد</option><option value="IGNORE">نادیده گرفته شد</option>
          </select></label>
          <p>برای مقایسه، نتیجهٔ فرضی هر سه تصمیم در دفتر سایه محاسبه می‌شود.</p>
          <label>ATR ورود به تیک<input required name="atr" type="number" min={1} max={1e6}/></label>
          <label>انحراف مجاز ورود<input required name="limit" type="number" min={0} max={1e6}/></label>
          <label>لغزش هر سمت<input required name="slip" type="number" min={0} max={10000}/></label>
          <label>کارمزد هر سمت به صدم<input required name="fee" type="number" min={0} max={100000}/></label>
        </>}
        <button>ثبت گام مصنوعی</button>
      </fieldset>
    </form>}
    {latest&&<>
      <p role="status">گام {latest.position} · {latest.closed?"پایان آزمایش":"در حال مشاهده"} · <bdi>{latest.fingerprint.slice(0,16)}</bdi></p>
      <p>تصمیم فرضی · {({TRACK:"پیگیری",REJECT:"رد",IGNORE:"نادیده گرفته شد"})[latest.terms.decision]}</p>
      <p>ATR {latest.terms.atr_ticks} · لغزش {latest.terms.slip_ticks} · کارمزد {price(latest.terms.fee_hundredths/100)} · انحراف مجاز {latest.terms.max_deviation}</p>
      <div className="scroll-table"><table>
        <caption>دفتر دو پرتفوی مصنوعی</caption>
        <thead><tr>{["گام","زمان UTC","Bid / Ask","پرتفوی","وضعیت","ورود","خروج","هزینه","خالص","MFE / MAE"].map(c=><th key={c} scope="col">{c}</th>)}</tr></thead>
        <tbody>{book?.flatMap(row=>row.trades.map(t=><tr key={row.position+t.portfolio}>
          <th scope="row">{row.position}</th><td><bdi>{new Date(row.observed_at).toISOString().slice(11,23)}</bdi></td>
          <td><bdi>{row.bid} / {row.ask}</bdi></td><td>{t.portfolio}</td><td>{t.rejection??t.reason}</td>
          <td>{price(t.fill_ticks)}</td><td>{price(t.exit_ticks)}</td><td>{price(t.total_cost_cash)}</td><td>{price(t.net_cash)}</td>
          <td><bdi>{price(t.mfe_ticks)} / {price(t.mae_ticks)}</bdi></td>
        </tr>))}</tbody>
      </table></div>
    </>}
  </details>
}
