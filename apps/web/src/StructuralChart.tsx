import { useEffect, useRef, useState } from "react"
import { CandlestickSeries, ColorType, createChart, createSeriesMarkers, LineSeries, LineStyle, type UTCTimestamp } from "lightweight-charts"
import type {components} from "./api-schema"

type Preview=components["schemas"]["StructurePreview"]
type Frame=Preview["frames"][number]
type Input=components["schemas"]["HistoricalStudy-Input"]
export type Query={id:string; params:Input}
const stamp=(v:Frame)=>v.confirmed_label as UTCTimestamp
const price=(v:number)=> (v/100).toFixed(2)
const labels={box:"باکس",mid:"میانه",bos:"BOS",choch:"CHoCH",run:"حرکت",mitigation:"بازگشت"}
const directions:Record<string,string>={UP:"صعودی",DOWN:"نزولی"}
function Tape({data,geometry,cursor}:{data:Preview;geometry:string;cursor:{current:number|undefined}}){
 const frames=data.frames
 const [count,seek]=useState(()=>cursor.current===undefined?frames.length:Math.max(1,frames.filter(f=>f.confirmed_label<=cursor.current!).length))
 useEffect(()=>{cursor.current=count===frames.length?undefined:frames[count-1]?.confirmed_label},[count,cursor,frames])
 const [playing,play]=useState(false)
 const [delay,speed]=useState(750)
 const [picked,pick]=useState<number>()
 const [layers,toggle]=useState({box:true,mid:true,bos:true,choch:true,run:true,mitigation:true})
 const [color,tint]=useState("#467df0")
 const [dark,theme]=useState(document.documentElement.dataset.theme==="dark")
 const host=useRef<HTMLDivElement>(null)
 const chartRef=useRef<ReturnType<typeof createChart>|null>(null)
 const shown=frames.slice(0,count)
 const bar=shown.find(v=>stamp(v)===picked)??shown.at(-1)!
 const box=bar.box
 const timer=playing&&count<frames.length
 useEffect(()=>{
   if(!timer){play(false);return}
   const id=setTimeout(()=>{pick(undefined);seek(i=>i+1)},delay)
   return ()=>clearTimeout(id)
 },[timer,count,delay])
 useEffect(()=>{
   const obs=new MutationObserver(()=>theme(document.documentElement.dataset.theme==="dark"))
   obs.observe(document.documentElement,{attributes:true,attributeFilter:["data-theme"]})
   return ()=>obs.disconnect()
 },[])
 useEffect(()=>{
  if(!host.current)return
  const chart=createChart(host.current,{autoSize:true,layout:{background:{type:ColorType.Solid,color:dark?"#0e1c2a":"#ffffff"},textColor:dark?"#bdd2e1":"#374b5e"},
   grid:{vertLines:{color:dark?"#203143":"#eef2f6"},horzLines:{color:dark?"#203143":"#eef2f6"}},
   timeScale:{timeVisible:true,secondsVisible:false,rightOffset:2},rightPriceScale:{scaleMargins:{top:0.18,bottom:0.18}}})
  chartRef.current=chart
  const candles=chart.addSeries(CandlestickSeries,{upColor:"#099d87",downColor:"#df5269",borderVisible:false,wickUpColor:"#099d87",wickDownColor:"#df5269"})
  const visible=frames.slice(0,count)
  candles.setData(visible.map(f=>({time:stamp(f),open:f.candle[0]/100,high:f.candle[1]/100,low:f.candle[2]/100,close:f.candle[3]/100})))
  const markers=visible.flatMap(f=>{
   const codes=f.events.filter(e=> (layers.bos&&e.includes("BOS"))||(layers.choch&&e.includes("CHOCH"))||
     (layers.run&&e.includes("RUN"))||(layers.mitigation&&e.includes("MITIGATION")))
   return codes.length?[{time:stamp(f),position:"aboveBar" as const,shape:"circle" as const,color,text:codes.join(" · ")}]:[]
  })
  createSeriesMarkers(candles,markers)
  if(layers.box)for(const edge of [0,1,2]){
    if(edge===2&&!layers.mid)continue
    chart.addSeries(LineSeries,{color,lineWidth:1,lineType:1,lineStyle:edge===2?LineStyle.Dashed:LineStyle.Solid,
      priceLineVisible:false,lastValueVisible:false,crosshairMarkerVisible:false}).setData(visible.map(f=>
      f.box?{time:stamp(f),value:(edge===2?(f.box[0]+f.box[1])/2:edge===0?f.box[0]:f.box[1])/100}:{time:stamp(f)}))
  }
  chart.subscribeClick(p=>{if(typeof p.time==="number"){play(false);pick(p.time)}})
  chart.timeScale().fitContent()
  return ()=>{chart.remove();chartRef.current=null}
 },[frames,count,color,layers,dark])
 const reset=(n:number)=>{play(false);pick(undefined);seek(n)}
 return <>
   <div className="st-layers">
    {(Object.keys(labels) as Array<keyof typeof labels>).map(k=><button key={k} type="button" aria-pressed={layers[k]} onClick={()=>toggle({...layers,[k]:!layers[k]})}>{labels[k]}</button>)}
    <input type="color" aria-label="رنگ رویداد و باکس" value={color} onChange={e=>tint(e.target.value)}/>
    <button type="button" onClick={()=>chartRef.current?.timeScale().fitContent()}>تمام بازه</button>
   </div>
   <div className="st-chart" dir="ltr" ref={host} role="img" aria-label="کندل‌های تأییدشدهٔ موتور و لایه‌های ساختار"/>
   <div className="st-transport">
    <button type="button" disabled={count<=1} onClick={()=>reset(count-1)}>قبلی</button>
    <button type="button" onClick={()=>{if(!playing&&count===frames.length){pick(undefined);seek(1)}play(!playing)}}>{playing?"مکث":"پخش"}</button>
    <button type="button" disabled={count===frames.length} onClick={()=>reset(count+1)}>بعدی</button>
    <input type="range" dir="ltr" min="1" max={frames.length} value={count} aria-label="آخرین کندل قابل مشاهده" onChange={e=>reset(Number(e.target.value))}/>
    <bdi>{count} / {frames.length}</bdi>
    <select aria-label="سرعت بازپخش" value={delay} onChange={e=>speed(Number(e.target.value))}><option value={1500}>آرام</option><option value={750}>عادی</option><option value={300}>سریع</option></select>
   </div>
   <div className="st-readout">
     <strong><bdi>{new Date(bar.confirmed_label*1000).toISOString().slice(0,16).replace("T"," ")}</bdi> · {bar.warmup?"گرم‌سازی":directions[bar.trend??""]??"بدون روند تأییدشده"}</strong>
     <bdi dir="ltr">O {price(bar.candle[0])}　H {price(bar.candle[1])}　L {price(bar.candle[2])}　C {price(bar.candle[3])}</bdi>
     <span>حرکت صعودی {bar.run_up} · نزولی {bar.run_down} · ATR {bar.atr_ticks==null?"ناکافی":price(Number(bar.atr_ticks))}</span>
     {box?<span>باکس {geometry} نسخهٔ {box[2]} · {box[4]} · {price(box[0])} تا {price(box[1])} · Discount {box[3]==="DOWN"?"نیمهٔ بالایی":"نیمهٔ پایینی"}</span>:<span>باکس فعال ندارد</span>}
     <span>{bar.events.join(" • ")||"بدون رویداد"} · شرط ورود {bar.entry} · شرط خروج {bar.exit}</span>
     {bar.missing.length>0&&<span>ورودی مفقود {bar.missing.join("، ")}</span>}
   </div>
   <small>برای جزئیات روی کندل بزنید. زمان‌ها برچسب بسته‌شدن بروکرند. شکاف ساختاری {data.gaps} · این نما اجرای معامله و مظنه را شبیه‌سازی نمی‌کند.</small>
 </>
}

export function StructuralChart({query,token}:{query?:Query;token:string}){
 const [result,set]=useState<{key:string;value:Preview}>()
 const cursor=useRef<number|undefined>(undefined)
 const [error,warn]=useState("")
 const period=query?query.params.start+"/"+query.params.end:""
 useEffect(()=>{if(period)cursor.current=undefined},[period])
 const key=query?JSON.stringify(query):""
 useEffect(()=>{
   warn("")
   if(!key)return
   const q=JSON.parse(key) as Query
   const controller=new AbortController()
   const handle=setTimeout(async()=>{
     try{
       const r=await fetch("/v1/workspace/strategies/"+q.id+"/studio",{method:"POST",
        headers:{"Content-Type":"application/json",...(token?{Authorization:"Bearer "+token}:{})},
        body:JSON.stringify(q.params),signal:AbortSignal.any([controller.signal,AbortSignal.timeout(15000)])})
       if(!r.ok)throw Error(r.status===404?"برای این نسخه و بازه دادهٔ H4 در دسترس نیست.":r.status===422?"پارامترها یا پیوستگی آرشیو برای پیش‌نمایش کافی نیست.":r.status===403?"اجازهٔ پژوهش تاریخی لازم است.":"خواندن آرشیو موفق نبود.")
       const value=await r.json() as Preview
       if(!controller.signal.aborted)set({key,value})
     }catch(e){if(!controller.signal.aborted)warn(e instanceof Error&&e.name==="Error"?e.message:"مهلت پیش‌نمایش پایان یافت.")}
   },450)
   return ()=>{clearTimeout(handle);controller.abort()}
 },[key,token])
 return <section className="st-market" aria-label="پیش‌نمایش ساختار">
   <div className="st-title"><strong><bdi>XAUUSD.p　/　H4</bdi></strong><small>پژوهشی · UNVERIFIED_DST</small></div>
   {!query?<p>پس از انتخاب نسخه و بازه، پارامترهای الزامی را وارد کنید یا از نمونهٔ هدایت‌شده استفاده کنید.</p>:
    error?<p role="alert">{error}</p>:result?.key===key&&!result.value.frames.length?<p role="alert">کندل بسته‌شده‌ای در بازه پیدا نشد.</p>:result?.key===key&&result.value.frames.length?
    <Tape key={key} cursor={cursor} data={result.value} geometry={query.params.geometry??"G1"}/>:<p role="status">در حال پردازش ساختار H4…</p>}
 </section>
}
