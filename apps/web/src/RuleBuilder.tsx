import { useState } from "react"
import { accountCall } from "./accountClient"
import type { components } from "./api-schema"

type Schema=components["schemas"]
type Rules=Schema["ResearchRules"]
type Rule=Schema["Condition"]
const fields={close_ticks:"پایانی",atr_ticks:"ATR",spread_ticks:"اسپرد",box_height_ticks:"ارتفاع باکس",
  bos:"BOS",choch:"CHoCH",mitigation:"Mitigation"}

function object(value: unknown, keys: string[]): Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value) ||
      Object.keys(value).some(key => !keys.includes(key))) throw new Error("Invalid rule fields")
  return value as Record<string, unknown>
}

function oneOf<const T extends readonly string[]>(value: unknown, options: T): T[number] {
  if (typeof value !== "string" || !options.includes(value)) throw new Error("Invalid rule option")
  return value
}

function integer(value: unknown, max: number): number {
  if (typeof value !== "number" || !Number.isInteger(value) || value < 0 || value > max)
    throw new Error("Invalid rule threshold or lag")
  return value
}

export function decodeDraftRules(value: unknown): Rules | null {
  if (value === undefined || value === null) return null
  const rules = object(value, ["schema_version", "entry", "exit"])
  if (rules.schema_version !== 1) throw new Error("Invalid DSL version")
  function group(raw: unknown): Rules["entry"] {
    const data = object(raw, ["combine", "conditions"])
    if (!Array.isArray(data.conditions) || data.conditions.length < 1 || data.conditions.length > 12)
      throw new Error("Invalid rule group")
    const conditions = data.conditions.map((rawRule: unknown): Rule => {
      const rule = object(rawRule, ["kind", "lag", "metric", "op", "ticks", "flag", "expected"])
      const lag = integer(rule.lag === undefined ? 0 : rule.lag, 64)
      if (rule.kind === "numeric") {
        object(rule, ["kind", "lag", "metric", "op", "ticks"])
        return {
          kind: "numeric", lag, ticks: integer(rule.ticks, 1e12),
          metric: oneOf(rule.metric, ["close_ticks", "atr_ticks", "box_height_ticks", "spread_ticks"]),
          op: oneOf(rule.op, ["eq", "ge", "gt", "le", "lt"]),
        }
      }
      object(rule, ["kind", "lag", "flag", "expected"])
      if (rule.kind !== "structure" || typeof rule.expected !== "boolean")
        throw new Error("Invalid structural rule")
      return { kind: "structure", lag, flag: oneOf(rule.flag, ["bos", "choch", "mitigation"]),
        expected: rule.expected }
    })
    return { combine: oneOf(data.combine, ["all", "any"]), conditions }
  }
  return { schema_version: 1, entry: group(rules.entry), exit: group(rules.exit) }
}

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

function Sweep({report,submit}:{report:Schema["RuleReport"];submit:(body:object)=>Promise<void>}){
  const [submitted,set]=useState(false)
  const [busy,working]=useState(false)
  const [error,warn]=useState("")
  const [id]=useState(()=>crypto.randomUUID())
  const [seed,choose]=useState("")
  if(report.parameters.tape.bars.length>128)return <p>برای اجرای Optuna حداکثر ۱۲۸ کندل وارد کنید.</p>
  if(submitted)return <p role="status">جست‌وجوی قواعد در صف پژوهش ثبت شد. شناسهٔ درخواست <bdi>{id.slice(0,8)}</bdi></p>
  return <form className="chart-fields" onSubmit={async e=>{
    e.preventDefault()
    if(busy)return
    working(true);warn("")
    try{
      await submit({id,mode:"grid",strategy_id:report.strategy,seed:Number(seed),candidates:20,
        sampler:"optuna_rules",experiment:report.parameters})
      set(true)
    }catch(err){warn(err instanceof Error && /[آ-ی]/.test(err.message)?err.message:"ثبت تأیید نشد. صف را بررسی کنید.")}
    finally{working(false)}
  }}>
    <p>Optuna روی همین قواعد و هزینه‌ها · ۲۰ ضریب هدف ATR از ۱ تا ۲۰ در چهار دسته. امتیاز هر پرتفوی جمع R پس از تسویهٔ کامل است. این آزمون مصنوعی است.</p>
    <label>بذر جست‌وجوی قواعد<input type="number" min={0} max={2147483647} value={seed} disabled={busy} onChange={e=>choose(e.target.value)} required/></label>
    <button disabled={busy}>{busy?"در حال ثبت…":"ثبت جست‌وجوی قواعد در صف"}</button>
    {error&&<p role="alert">{error}</p>}
  </form>
}

export function Tape({token,id,sweep}:{token:string;id:string;sweep?:(body:object)=>Promise<void>}){
  const [result,set]=useState<Schema["RuleTapeResult"]>()
  const [error,warn]=useState("")
  const [busy,working]=useState(false)
  const [values,edit]=useState("")
  const [report,show]=useState<Schema["RuleReport"]>()
  async function run(options?:FormData){
    show(undefined)
    set(undefined);warn("");working(true)
    try{
      const bars=values.trim().split(/\r?\n/).map((line,i)=>{
        const parts=line.trim().split(",").map(x=>x.trim())
        if(parts.length>7 || !/^\d+$/.test(parts[0]) || parts.slice(1,4).some(v=>v&&!/^\d+$/.test(v))
          || parts.slice(4).some(v=>v&&v!=="0"&&v!=="1")) throw new Error("ستون‌های سطر "+(i+1)+" معتبر نیستند.")
        const num=(i:number)=>parts[i]?Number(parts[i]):null
        const flag=(i:number)=>parts[i]?parts[i]==="1":null
        const time=new Date(Date.UTC(2000,0,1,0,i)).toISOString()
        return {closed_at:time,available_at:time,provenance:"SYNTHETIC" as const,metrics:{close_ticks:num(0),atr_ticks:num(1),spread_ticks:num(2),box_height_ticks:num(3)},
          structure:{bos:flag(4),choch:flag(5),mitigation:flag(6)}}
      })
      const tape={bars,through:bars[bars.length-1].available_at}
      const url="/v1/workspace/strategies/"+id
      if(options){
        if(bars.some(b=>!b.metrics.close_ticks || !b.metrics.atr_ticks || b.metrics.spread_ticks==null))
          throw new Error("برای هر سطر Bid، ATR مثبت و اسپرد را وارد کنید.")
        const input={tape,side:options.get("side")==="SHORT"?"SHORT":"LONG",
          slip_each:Number(options.get("slip")),fee_hundredths_each:Number(options.get("fee")),
          reward_atr:Number(options.get("reward")),max_deviation:Number(options.get("deviation"))} satisfies Schema["RuleExperiment"]
        show(await accountCall(url+"/experiment","POST",input,token))
      } else set(await accountCall(url+"/replay","POST",tape,token))
    }catch(e){warn(e instanceof Error && /[آ-ی]/.test(e.message)?e.message:"بازپخش کامل نشد. ورودی و اتصال را بررسی کنید.")}
    finally{working(false)}
  }
  return <details><summary>بازپخش چندکندلی</summary>
    <p>دنبالهٔ مصنوعی تا ۵۱۲ ردیف، هر کندل یک سطر. ستون‌های اختیاری را می‌توانید خالی بگذارید. پرچم‌ها صفر یا یک هستند.</p>
    <label>دنبالهٔ کندل‌ها<textarea dir="ltr" disabled={busy} placeholder="Close, ATR, Spread, Box, BOS, CHoCH, Mitigation"
      maxLength={36000} value={values} onChange={e=>{edit(e.target.value);set(undefined);show(undefined)}}/></label>
    <button type="button" disabled={busy||!values.trim()} onClick={()=>void run()}>اجرای قواعد</button>
    <details><summary>بک‌تست قواعد · Fixed و ATR</summary>
      <p>آزمایش مصنوعی یک‌روزه با قیمت پایانی Bid، اسپرد و ATR هر سطر به تیک. اجرا روی مشاهدهٔ بعدی و اولویت با حد ضرر و هدف است. موقعیت قاعده تا شرط خروج دوباره وارد نمی‌شود.</p>
      <p>واحد فرضی هر تیک و حجم هر دو یک، گام و پیپ ۰٫۰۱، توقف و هدف ثابت ۲۰ و ۴۰ پیپ. بدون سواپ یا تخمین قیمت بین سطرها.</p>
      <form className="chart-fields" onChange={()=>show(undefined)} onSubmit={e=>{e.preventDefault();void run(new FormData(e.currentTarget))}}>
        <label>جهت آزمایش<select name="side" required disabled={busy}><option value="">انتخاب کنید</option>
          <option value="LONG">خرید</option><option value="SHORT">فروش</option></select></label>
        {([["slip","لغزش هر سمت به تیک",0,500],["fee","کارمزد هر سمت به صدم واحد",0,10000],
          ["deviation","حداکثر انحراف به تیک",0,10000],["reward","ضریب هدف ATR",1,20]] as const).map(([name,label,min,max])=>
          <label key={name}>{label}<input required disabled={busy} type="number" step={1} name={name} min={min} max={max}/></label>)}
        <button disabled={busy||!values.trim()}>مقایسهٔ دو پرتفوی</button>
      </form>
      {report && <div>
        <p dir="ltr">SYNTHETIC · {report.fingerprint.slice(0,16)}</p>
        {sweep && <Sweep key={report.fingerprint} report={report} submit={sweep}/>}
        <p>قواعد فاقد داده {report.missing_rules} · ورود منتظر قیمت {report.pending_entries} · خروج منتظر قیمت {report.awaiting_exit_quotes}</p>
        <p>خالص تجمعی بر حسب تعداد خروج‌ها، به واحد فرضی. افت از قله فقط برای معاملات بسته محاسبه می‌شود.</p>
        <div className="lab-charts">
        {report.ledgers.map(l=>{
          const values=l.cumulative_cash.map(Number)
          const min=Math.min(...values,0),max=Math.max(...values,0)
          const y=(v:number)=>84-74*(v-min)/(max-min||1)
          const fmt=(v:string|null)=>v==null?"—":new Intl.NumberFormat("fa-IR",{maximumFractionDigits:3}).format(Number(v))
          return <section key={l.portfolio} aria-label={"خالص تجمعی "+l.portfolio}>
            <strong>{l.portfolio} · {fmt(l.cumulative_cash[l.cumulative_cash.length-1]??null)}</strong>
            <p>بسته {l.settled} · تسویه‌نشده {l.not_settled}</p>
            {values.length>0&&<svg viewBox="0 0 300 94" role="img" aria-label={"نمودار خالص "+l.portfolio}>
              <path d={"M4 "+y(0)+"H296"} stroke="var(--line)" strokeWidth="2"/>
              <polyline fill="none" stroke="var(--accent)" strokeWidth="2" points={values.map((v,i)=>[4+i*292/(values.length-1),y(v)].join(",")).join(" ")}/>
            </svg>}
            <p>افت {fmt(l.drawdown_cash)} · امید ریاضی {fmt(l.expectancy_cash)} · ضریب سود {fmt(l.profit_factor)}</p>
            {l.missing_reason&&<small>{l.missing_reason==="NO_SETTLEMENT"?"خروج تسویه‌شده وجود ندارد.":"بدون زیان تسویه‌شده، ضریب سود تعریف نمی‌شود."}</small>}
          </section>
        })}
        </div>
        {report.trades.length?<div className="scroll-table"><table aria-label="نتیجهٔ بک‌تست قواعد"><thead><tr>
          {["قاعده","پرتفوی","نتیجه","ورود","خروج","هزینه","خالص","MFE","MAE"].map(c=><th key={c}>{c}</th>)}
        </tr></thead><tbody>{report.trades.map(t=><tr key={t.breakout_id+t.portfolio}>
          {[t.breakout_id,t.portfolio,t.rejection||t.reason,t.fill_ticks,t.exit_ticks,t.total_cost_cash,t.net_cash,t.mfe_ticks,t.mae_ticks].map((v,i)=>
            <td key={i}><bdi>{v??"—"}</bdi></td>)}
        </tr>)}</tbody></table></div>:<p>ورود قابل اجرا در این دنباله وجود ندارد.</p>}
        <button type="button" onClick={()=>{
          const link=document.createElement("a")
          link.href=URL.createObjectURL(new Blob([JSON.stringify(report,null,2)],{type:"application/json"}))
          link.download="synthetic-"+report.fingerprint+".json";link.click();setTimeout(()=>URL.revokeObjectURL(link.href),1000)
        }}>ذخیرهٔ گزارش آزمایش</button>
      </div>}
    </details>
    {busy && <p role="status">در حال محاسبه…</p>}
    {error && <p role="alert">{error}</p>}
    {result && <><p>{result.provenance} · فقط گذار قاعده، بدون سفارش و محاسبهٔ بازده</p>
      <ol>{result.steps.map((v,i)=><li key={i}><bdi>{v.event}</bdi> {v.missing.join(", ")}</li>)}</ol></>}
  </details>
}
