import { useEffect, useState } from "react"
import type { components } from "./api-schema"
import "./quoteTape.css"

type Capture = components["schemas"]["CaptureStatus"]
const price = (ticks: number) => (ticks/100).toFixed(2)
const label = (n: number) => new Date(n).toISOString().slice(11,16)
const clock = (zone:string) => new Intl.DateTimeFormat("en-GB",{timeZone:zone, hour12:false, hour:"2-digit",minute:"2-digit",second:"2-digit"})
const tehran=clock("Asia/Tehran"), utc=clock("UTC")

export function QuoteTape({capture}:{capture:Capture|null}) {
  const [now,setNow]=useState(Date.now)
  const [hover,setHover]=useState<number>()
  useEffect(()=>{
    const timer=setInterval(()=>setNow(Date.now()),1000)
    return ()=>clearInterval(timer)
  },[])
  const q=capture?.quote
  if (!q?.bars.length) return null
  const age=Math.floor((now-Date.parse(q.receipt_utc))/1000)
  const recent=capture?.recent_quote && age>=0 && age<=90
  const high=Math.max(...q.bars.map(b=>b[2])),low=Math.min(...q.bars.map(b=>b[3]))
  const start=q.bars[0][1]
  const change=q.bid_ticks-start
  const end=q.bars[q.bars.length-1][0]
  const visible=q.bars.filter(b=>b[0]>end-72*300000)
  const top=Math.max(...visible.map(b=>b[2])),bottom=Math.min(...visible.map(b=>b[3]))
  const y=(n:number)=>16+152*(top-n)/Math.max(1,top-bottom)
  const selected=visible.find(b=>b[0]===hover)??visible[visible.length-1]
  const stats=[["Bid",price(q.bid_ticks)],["Ask",price(q.ask_ticks)],["اسپرد",price(q.ask_ticks-q.bid_ticks)],["اولین Bid",price(start)],["بیشینه",price(high)],["کمینه",price(low)],["تغییر",(change>0?"+":"")+price(change)]]
  return <section className="quote-tape" aria-label="قیمت مشاهده‌شدهٔ طلا">
    <div className="qt-top"><h2><bdi>XAUUSD.p</bdi> · مظنه‌های xChief</h2>
      <strong data-recent={!!recent}>{recent?"دریافت اخیر":"آخرین مشاهده · قیمت لحظه‌ای تأیید نشده"}</strong>
    </div>
    <dl>{stats.map(([name,value])=><div key={name}><dt>{name}</dt><dd dir="ltr">{value}</dd></div>)}</dl>
    {capture?.status==="unavailable" && <p role="status">ارتباط با سرویس قطع است. مظنهٔ قبلی تا اتصال مجدد نمایش داده می‌شود.</p>}
    <p>دامنه و تغییر فقط از اولین مشاهدهٔ روز در آرشیو است. پوشش کل روز تأیید نشده است.</p>
    <figure dir="ltr">
      <svg viewBox="0 0 806 200" role="img" aria-label="کندل‌های پنج‌دقیقه‌ای Bid با فاصلهٔ واقعی برچسب‌های زمانی بروکر"
        onPointerLeave={()=>setHover(undefined)}>
        {[top,Math.round((top+bottom)/2),bottom].filter((v,i,a)=>a.indexOf(v)===i).map(n=>
          <g key={n}><path d={"M4 "+y(n)+"H723"} stroke="var(--line)"/><text x="730" y={y(n)+4}>{price(n)}</text></g>)}
        {visible.map(([t,o,h,l,c])=>{
          const x=716-10*(end-t)/300000
          return <g key={t} className={c>=o?"qt-up":"qt-down"} onPointerEnter={()=>setHover(t)}>
            <line x1={x} x2={x} y1={y(h)} y2={y(l)} stroke="currentColor"/>
            <rect x={x-3} y={Math.min(y(o),y(c))} width="6" height={Math.max(1,Math.abs(y(c)-y(o)))} fill="currentColor"/>
            <rect x={x-5} width="10" height="178" fill="transparent"/>
          </g>
        })}
        {[360,240,120,0].map(minutes=><text key={minutes} x={minutes===360?4:692-minutes*2} y="193">{label(end-minutes*60000)}</text>)}
      </svg>
      <figcaption>{label(selected[0])} · M5 · O {price(selected[1])} · H {price(selected[2])} · L {price(selected[3])} · C {price(selected[4])}</figcaption>
    </figure>
    <p>برچسب آخرین تیک بروکر <bdi>{new Date(q.label_ms).toISOString().slice(0,23).replace("T"," ")}</bdi> · <bdi>UNVERIFIED_DST</bdi></p>
    <p>دریافت دسته در ویندوز <bdi>{new Date(q.receipt_utc).toISOString()}</bdi> · {age<0?"ساعت دستگاه را بررسی کنید":age.toLocaleString("fa-IR")+" ثانیه قبل"}</p>
    <p>ساعت دستگاه به وقت تهران <bdi>{tehran.format(now)}</bdi> · UTC <bdi>{utc.format(now)}</bdi> · تأخیر شبکهٔ بروکر تا تأیید ساعت قابل محاسبه نیست.</p>
  </section>
}
