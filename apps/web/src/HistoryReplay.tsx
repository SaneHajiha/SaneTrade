import { useState } from "react"
import { accountCall } from "./accountClient"
import type { components } from "./api-schema"

type Schema=components["schemas"]
type Report=Schema["HistoryReport"]
const action={ENTER:"ورود پژوهشی",EXIT:"خروج پژوهشی",HOLD:"ادامه",WAIT:"انتظار",MISSING:"دادهٔ ناکافی"}
const label=(seconds:number)=>new Date(seconds*1000).toISOString().slice(0,16).replace("T"," ")
const price=(ticks:number)=>(ticks/100).toFixed(2)

function Timeline({report}:{report:Report}){
  const [index,select]=useState(0)
  const {steps}=report, current=steps[index]
  const segment=steps.slice(Math.max(0,index-119),index+1)
  const prices=segment.flatMap(s=>[s.close_ticks,s.lower_ticks??s.close_ticks,s.upper_ticks??s.close_ticks])
  const low=Math.min(...prices)-1, high=Math.max(...prices)+1
  const x=(i:number)=>20+i*720/Math.max(1,segment.length-1)
  const y=(value:number)=>200-178*(value-low)/(high-low)
  const width=report.timeframe==="H4"?14400:60
  const paths=segment.map((s,i)=>(i && s.close_label_s-segment[i-1].close_label_s===width?"L":"M")+x(i)+" "+y(s.close_ticks)).join(" ")
  return <section aria-label="مرور خروجی تاریخچه">
    <p role="status">{steps.length} گام پژوهشی · {report.gap_reset_count} گسست · {report.interrupted_positions} وضعیت ناتمام در گسست</p>
    <p><bdi>UNVERIFIED_DST · {report.timeframe} · XAUUSD.p</bdi> · زمان خام بروکر · {report.quality.join("، ")}</p>
    <svg viewBox="0 0 760 220" width="100%" role="img" aria-label="قیمت بسته‌شدن و محدودهٔ باکس تا گام انتخابی" direction="ltr">
      {[22,111,200].map(h=><path key={h} d={"M20 "+h+"H740"} stroke="currentColor" opacity=".14"/>)}
      {segment.map((step,i)=>step.lower_ticks!==null && step.upper_ticks!==null &&
        <rect key={step.close_label_s} x={x(i)-2} width="4" y={y(step.upper_ticks)}
          height={y(step.lower_ticks)-y(step.upper_ticks)} fill="currentColor" opacity=".3"/>)}
      <path d={paths} fill="none" stroke="currentColor" strokeWidth="2"/>
      {segment.map((step,i)=>(i===segment.length-1 || ["ENTER","EXIT"].includes(step.action)) &&
        <circle key={i} cx={x(i)} cy={y(step.close_ticks)} r={i===segment.length-1?6:4}
          fill={step.action==="ENTER"?"#16a577":step.action==="EXIT"?"#e27438":"currentColor"}/>)}
    </svg>
    <p aria-live="polite"><bdi>{label(current.close_label_s)}</bdi> · قیمت {price(current.close_ticks)} · <strong>{action[current.action]}</strong> · {current.events.join("، ")||"بدون رویداد ساختاری"}</p>
    {current.lower_ticks!=null && current.upper_ticks!=null && <p>باکس از {price(current.lower_ticks)} تا {price(current.upper_ticks)}</p>}
    {!!current.missing.length && <p>ورودی در دسترس نیست · <bdi>{current.missing.join(", ")}</bdi></p>}
    <label>گام بازپخش {index+1} از {steps.length}
      <input type="range" dir="ltr" min="0" max={steps.length-1} value={index} onChange={e=>select(Number(e.target.value))}/>
    </label>
    <div className="chart-fields">
      <button type="button" disabled={!index} onClick={()=>select(index-1)}>گام قبل</button>
      <button type="button" disabled={index===steps.length-1} onClick={()=>select(index+1)}>گام بعد</button>
      <button type="button" onClick={()=>select(steps.length-1)}>پایان بازپخش</button>
      <button type="button" onClick={()=>{
        const link=document.createElement("a")
        link.download="research-"+report.trace_sha256.slice(0,10)+".json"
        link.href=URL.createObjectURL(new Blob([JSON.stringify(report)],{type:"application/json"}))
        link.click()
        setTimeout(()=>URL.revokeObjectURL(link.href),1000)
      }}>خروجی خصوصی رویدادها و هش‌ها</button>
    </div>
    <details><summary>هش بازپخش و منابع</summary>
      {[report.trace_sha256,...report.snapshots,...report.source_hashes].map((hash,i)=>
        <p style={{overflowWrap:"anywhere"}} dir="ltr" key={i}>{hash}</p>)}
    </details>
  </section>
}

export function HistoryReplay({versions,token}:{versions:Schema["Version"][];token:string}){
  const [minute,change]=useState(false)
  const [busy,working]=useState(false)
  const [report,set]=useState<Report>()
  const [error,warn]=useState("")
  return <details>
    <summary>بازپخش قواعد روی تاریخچهٔ خصوصی</summary>
    <p>فقط برای بررسی ساختار. زمان بروکر تأیید نشده است. آخرین کندل بدون شاهد کندل بعدی حذف می‌شود و در هر شکاف، محاسبه از نو آغاز می‌شود. اسپرد و پرشدن سفارش از این نمودار قابل استنتاج نیست.</p>
    <form onChange={()=>{set(undefined);warn("")}} onSubmit={async e=>{
      e.preventDefault()
      if(busy)return
      const form=new FormData(e.currentTarget)
      working(true);warn("");set(undefined)
      try{
        const data:Schema["HistoryRequest"]={dataset:minute?"xchief-m1-derived":"xchief-h4-native",
          start:String(form.get("day")),days:minute?1:Number(form.get("days")),preset:"A_G1_RESEARCH",run_count:Number(form.get("count"))}
        set(await accountCall<Report>("/v1/workspace/strategies/"+form.get("strategy")+"/history","POST",data,token))
      }catch{warn("بازپخش انجام نشد. دسترسی، تاریخ فایل و وجود دست‌کم دو کندل متوالی را بررسی کنید.")}
      finally{working(false)}
    }}>
      <fieldset disabled={busy} className="chart-fields">
        <legend>منبع و نسخهٔ قواعد</legend>
        <label>نسخهٔ تاریخچه<select name="strategy" required>
          {versions.map(v=><option key={v.id} value={v.id}>{v.title} · {v.id.slice(0,8)}</option>)}
        </select></label>
        <label>دادهٔ پژوهشی<select value={minute?"M1":"H4"} onChange={e=>change(e.target.value==="M1")}>
          <option value="H4">H4 بومی</option><option value="M1">M1 بازسازی‌شده</option>
        </select></label>
        <label>آغاز تاریخچه<input name="day" type="date" required/></label>
        {!minute && <label>تعداد روز تقویمی<input name="days" type="number" min={1} max={32} required/></label>}
        <label>طول حرکت پژوهشی<input name="count" type="number" min={2} max={15} required/></label>
        <label><input required type="checkbox"/>اجرای فرضیهٔ پژوهشی A و G1 با دوجی ۱۰٪، Inside سخت، حذف گپ و Mitigation با سایه</label>
        <button type="submit">{busy?"در حال بازپخش…":"اجرای تاریخچه"}</button>
      </fieldset>
    </form>
    {error&&<p role="alert">{error}</p>}
    {report&&<Timeline report={report}/>}
  </details>
}
