import { useState } from "react"
import type {components} from "./api-schema"

type Controls=components["schemas"]["ResearchControls-Input"]
type Key=Exclude<keyof Controls,"version"|"side"|"mitigation">
type Range=readonly [string,string,string,number,number,number,number|null,string]
const fields={
 box_age:["حداکثر عمر باکس","Box age","کندل H4",1,500,1,null,"پس از عبور از سقف، باکس منقضی می‌شود."],
 min_height:["کف ارتفاع باکس","Minimum box height","ATR",0,100,0.01,null,"تا آماده شدن ATR باکس تشکیل نمی‌شود."],
 max_height:["سقف ارتفاع باکس","Maximum box height","ATR",0,100,0.01,null,"ارتفاع با ATR بسته‌شده مقایسه می‌شود."],
 atr_period:["دورهٔ ATR","ATR period","کندل H4",2,100,1,14,"یک کندل بستهٔ دیگر برای قیمت مرجع لازم است."],
 stop_atr:["ضریب حد ضرر","Stop multiple","ATR",0.1,20,0.01,1,"فاصله از ورود در A، از BOS فروش در B"],
 target_atr:["ضریب هدف","Target multiple","ATR",0.1,50,0.01,2,"فاصله از ورود هر دو پرتفوی ATR"],
 spread_limit:["سقف اسپرد ورود","Max spread","تیک",0,10000,1,null,"روی اولین مظنهٔ مجاز بررسی می‌شود."],
 start_hour:["شروع ورود","Start hour","UTC",0,23,1,0,"ساعت شروع مجاز است."],
 end_hour:["پایان ورود","End hour","UTC",1,24,1,24,"خود ساعت پایان مجاز نیست."],
 cooldown:["توقف بعد از SL","Cooldown","دقیقه",0,10080,1,0,"مستقل برای هر پرتفوی"],
 daily_count:["سقف تعداد ورود","Daily trades","در روز UTC",1,100,1,null,"مستقل برای هر پرتفوی و روز UTC"],
 initial_risk_cap:["سقف ریسک اولیه","Initial risk cap","٪ سرمایهٔ اولیه",0.01,100,0.01,null,"زیان تا حد ضرر، پیش از هزینه و شکاف"]
} as const satisfies Record<Key,Range>
const keys=Object.keys(fields) as Key[]
const methods={wick:"نفوذ سایه",touch:"لمس میانه",close:"بسته‌شدن در نیمهٔ برگشت"}
const directions={BOTH:"هر دو جهت",LONG:"فقط خرید",SHORT:"فقط فروش"}
type Snapshot=Record<Key,string>&{mitigation:Controls["mitigation"];side:Controls["side"]}
const initial={mitigation:"wick",side:"BOTH",...Object.fromEntries(keys.map(k=>[k,String(fields[k][6]??"")]))} as Snapshot
export function limits(form:FormData): Controls {
 const num=(key:Key)=>Number(form.get(key))
 const optional=(key:Key)=>form.get(key)?num(key):null
 return {mitigation:form.get("mitigation") as Controls["mitigation"],box_age:optional("box_age"),min_height:optional("min_height"),max_height:optional("max_height"),version:"STUDIO_1",side:form.get("side") as Controls["side"],atr_period:num("atr_period"),
    target_atr:String(form.get("target_atr")),stop_atr:String(form.get("stop_atr")),
    spread_limit:form.get("spread_limit")?num("spread_limit"):null,
    start_hour:num("start_hour"),end_hour:num("end_hour"),cooldown:num("cooldown"),
    daily_count:num("daily_count")||null,initial_risk_cap:num("initial_risk_cap")||null}
}
export function StudyControls({refresh}:{refresh:()=>void}){
 const [state,set]=useState({past:[] as Snapshot[],current:initial,next:[] as Snapshot[]})
 const {past,current,next}=state
 function update(value:Snapshot){
   set({past:[...past.slice(-49),current],current:value,next:[]})
   refresh()
 }
 return <details className="st-controls"><summary>باکس، ورود، ریسک و ATR · نسخهٔ ۱</summary>
   <p>فقط سناریوی پژوهشی. فیلد اختیاری خالی یعنی این فیلتر اعمال نمی‌شود. شاهد B همچنان الزامی است.</p>
   <div className="st-layers">
    <button type="button" disabled={!past.length} onClick={()=>{set({past:past.slice(0,-1),current:past.at(-1)!,next:[current,...next]});refresh()}}>واگرد</button>
    <button type="button" disabled={!next.length} onClick={()=>{set({past:[...past,current],current:next[0],next:next.slice(1)});refresh()}}>ازنو</button>
    <button type="button" onClick={()=>update(initial)}>بازنشانی این بخش</button>
   </div>
   <label>روش Mitigation<select name="mitigation" value={current.mitigation} onChange={e=>update({...current,mitigation:e.target.value as Controls["mitigation"]})}>
   {Object.entries(methods).map(([v,name])=><option key={v} value={v}>{name}</option>)}</select></label>
   <label>جهت مجاز<select name="side" value={current.side} onChange={e=>update({...current,side:e.target.value as Controls["side"]})}>
   {Object.entries(directions).map(([v,name])=><option key={v} value={v}>{name}</option>)}</select></label>
   {keys.map(k=>{
    const [label,en,unit,min,max,step,v,note]=fields[k]
    return <div key={k}><label>{label} · {unit}<small lang="en" dir="ltr">{en}</small>
     <input type="number" dir="ltr" name={k} min={min} max={max} step={step} required={v!==null}
      placeholder={v===null?"اختیاری":undefined} value={current[k]} onChange={e=>update({...current,[k]:e.target.value})}/></label>
     <small>{note} · {min} تا {max}، گام {step}</small>
     {current[k]!==initial[k]&&<button type="button" onClick={()=>update({...current,[k]:initial[k]})}>بازنشانی {label}</button>}
    </div>
   })}
   {+current.start_hour>=+current.end_hour&&<p role="alert">شروع باید پیش از پایان باشد.</p>}
 </details>
}
export function ControlsSummary({controls:c}:{controls:components["schemas"]["ResearchControls-Output"]}){
 return <details className="st-controls"><summary>پارامترهای پژوهش · {c.version} · {directions[c.side]} · {methods[c.mitigation]}</summary>
  <dl>{keys.map(k=><div key={k}><dt>{fields[k][0]}</dt><dd>{c[k]==null?"بدون فیلتر":String(c[k])+" "+fields[k][2]}</dd></div>)}</dl></details>
}
