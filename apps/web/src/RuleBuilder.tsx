import { useState } from "react"
import { accountCall } from "./accountClient"
import type { components } from "./api-schema"

type Schema=components["schemas"]
type Rules=Schema["ResearchRules"]
type Rule=Schema["Condition"]
const fields={close_ticks:"پایانی",atr_ticks:"ATR",spread_ticks:"اسپرد",box_height_ticks:"ارتفاع باکس",
  bos:"BOS",choch:"CHoCH",mitigation:"Mitigation"}
function condition(key:string,lag=0):Rule{
  return key==="bos"||key==="choch"||key==="mitigation"
    ? {kind:"structure",flag:key,expected:true,lag}
    : {kind:"numeric",metric:key as Schema["Metric"],op:"gt",ticks:0,lag}
}
export function Builder({initial}:{initial?:Rules|null}){
  const [model,set]=useState<Rules|null>(initial??null)
  function change(side:"entry"|"exit",conditions:Rule[]){
    if(model)set({...model,[side]:{...model[side],conditions}})
  }
  return <details className="builder">
    <summary>قواعد ورود و خروج · سازندهٔ بصری</summary>
    <p>فاصلهٔ صفر یعنی کندل بستهٔ جاری. عدد بزرگ‌تر به کندل‌های قبل اشاره می‌کند. این قواعد فقط برای بازپخش پژوهشی هستند.</p>
    {!model?<button type="button" onClick={()=>set({schema_version:1,entry:{combine:"all",conditions:[condition("bos")]},
      exit:{combine:"any",conditions:[condition("choch")]}})}>افزودن قواعد پژوهشی</button>:<>
      {(["entry","exit"] as const).map(side=>{
        const group=model[side]
        const name=side==="entry"?"ورود":"خروج"
        return <fieldset key={side}><legend>شرط {name}</legend>
          <label>ترکیب شروط {name} <select value={group.combine} onChange={e=>set({...model,[side]:{...group,combine:e.target.value}})}>
            <option value="all">همه · AND</option><option value="any">حداقل یکی · OR</option>
          </select></label>
          {group.conditions.map((c,i)=>{
            const patch=(r:Rule)=>change(side,group.conditions.map((x,j)=>i===j?r:x))
            return <div key={i} className="chart-fields">
              <label>متغیر {name}<select value={c.kind==="numeric"?c.metric:c.flag} onChange={e=>patch(condition(e.target.value,c.lag))}>
                {Object.entries(fields).map(([v,f])=><option key={v} value={v}>{f}</option>)}
              </select></label>
              <label>تعداد کندل قبل<input type="number" min={0} max={64} required value={c.lag??0}
                onChange={e=>patch({...c,lag:Number(e.target.value)})}/></label>
              {c.kind==="structure"?<label>وضعیت<select value={String(c.expected)} onChange={e=>patch({...c,expected:e.target.value==="true"})}>
                <option value="true">رخ داده</option><option value="false">رخ نداده</option></select></label>:<>
                <label>مقایسه<select value={c.op} onChange={e=>patch({...c,op:e.target.value as Schema["NumericCondition"]["op"]})}>
                  {Object.entries({gt:">",lt:"<",ge:"≥",le:"≤",eq:"="}).map(([v,l])=><option key={v} value={v}>{l}</option>)}
                </select></label>
                <label>آستانهٔ تیک<input type="number" min={0} max={1e12} required value={c.ticks} onChange={e=>patch({...c,ticks:Number(e.target.value)})}/></label>
              </>}
              <button type="button" className="theme" disabled={group.conditions.length===1}
                onClick={()=>change(side,group.conditions.filter((_,j)=>i!==j))}>حذف شرط</button>
            </div>
          })}
          <button type="button" className="theme" disabled={group.conditions.length>=12}
            onClick={()=>change(side,[...group.conditions,condition("close_ticks")])}>شرط تازه</button>
        </fieldset>
      })}
      <button type="button" className="theme" onClick={()=>set(null)}>حذف قواعد این پیش‌نویس</button>
    </>}
    <input type="hidden" name="rules" value={model?JSON.stringify(model):""}/>
    {model && <details><summary>نمایش DSL</summary><pre dir="ltr">{JSON.stringify(model,null,2)}</pre></details>}
  </details>
}

export function Tape({token,id}:{token:string;id:string}){
  const [result,set]=useState<Schema["RuleTapeResult"]>()
  const [error,warn]=useState("")
  const [busy,working]=useState(false)
  const [values,edit]=useState("")
  async function run(){
    set(undefined);warn("");working(true)
    try{
      const bars=values.trim().split(/\r?\n/).map((line,i)=>{
        const parts=line.trim().split(",").map(x=>x.trim())
        if(parts.length>7 || !/^\d+$/.test(parts[0]) || parts.slice(1,4).some(v=>v&&!/^\d+$/.test(v))
          || parts.slice(4).some(v=>v&&v!=="0"&&v!=="1")) throw new Error("ستون‌های سطر "+(i+1)+" معتبر نیستند.")
        const num=(i:number)=>parts[i]?Number(parts[i]):null
        const flag=(i:number)=>parts[i]?parts[i]==="1":null
        const time=new Date(Date.UTC(2000,0,1,0,i)).toISOString()
        return {closed_at:time,available_at:time,provenance:"SYNTHETIC",metrics:{close_ticks:num(0),atr_ticks:num(1),spread_ticks:num(2),box_height_ticks:num(3)},
          structure:{bos:flag(4),choch:flag(5),mitigation:flag(6)}}
      })
      set(await accountCall("/v1/workspace/strategies/"+id+"/replay","POST",{bars,through:bars.at(-1)!.available_at},token))
    }catch(e){warn(e instanceof Error && /[آ-ی]/.test(e.message)?e.message:"بازپخش کامل نشد. ورودی و اتصال را بررسی کنید.")}
    finally{working(false)}
  }
  return <details><summary>بازپخش چندکندلی</summary>
    <p>دنبالهٔ مصنوعی تا ۵۱۲ ردیف، هر کندل یک سطر. ستون‌های اختیاری را می‌توانید خالی بگذارید. پرچم‌ها صفر یا یک هستند.</p>
    <label>دنبالهٔ کندل‌ها<textarea dir="ltr" disabled={busy} placeholder="Close, ATR, Spread, Box, BOS, CHoCH, Mitigation"
      maxLength={36000} value={values} onChange={e=>{edit(e.target.value);set(undefined)}}/></label>
    <button type="button" disabled={busy||!values.trim()} onClick={()=>void run()}>اجرای قواعد</button>
    {error && <p role="alert">{error}</p>}
    {result && <><p>{result.provenance} · فقط گذار قاعده، بدون سفارش و محاسبهٔ بازده</p>
      <ol>{result.steps.map((v,i)=><li key={i}><bdi>{v.event}</bdi> {v.missing.join(", ")}</li>)}</ol></>}
  </details>
}
