import { Icon } from "./Visuals"
import { Component, Suspense, useEffect, useRef, useState, type ReactNode } from "react"
import type { Session } from "./accountClient"

const items = [
  ["capture","نمای کلی","پایش","M3 3h7v8H3z M14 3h7v5h-7z M3 15h7v6H3z M14 12h7v9h-7z"],
  ["price-chart","نمودار و بازپخش","پایش","M6 3v18 M3 7h6v9H3z M18 3v18 M15 5h6v7h-6z"],
  ["workspace","استراتژی و اجرا","پژوهش","M4 5h6v6H4z M14 13h6v6h-6z M10 8h7v5 M7 11v5h7"],
  ["research","آزمایشگاه","پژوهش","M8 3h8 M10 3v7L4 20h16l-6-10V3 M8 14h8"],
  ["data","مرکز داده","پژوهش","M4 6q8-6 16 0v12q-8 6-16 0z M4 6q8 6 16 0 M4 12q8 6 16 0"],
  ["notification","اعلان‌ها","مدیریت","M5 10a7 7 0 0 1 14 0v4l2 3H3l2-3z M10 20h4"],
  ["sms","مدیریت پیامک","مدیریت","M3 5h18v12H9l-6 4z M7 9h10M7 13h7"],
  ["project","پیشرفت پروژه","مدیریت","M3 19V5h18v14z M6 16v-3 M11 16V9 M16 16v-6"],
  ["accounts","کاربران","مدیریت","M15 8a4 4 0 1 1-8 0 4 4 0 1 1 8 0 M3 21a8 7 0 0 1 16 0 M19 8v6 M16 11h6"],
  ["security","امنیت حساب","مدیریت","M12 2l8 3v6q0 7-8 11-8-4-8-11V5z M9 11l2 2 4-4"],
  ["help","راهنمای کار","مدیریت","M3 4h6l3 2 3-2h6v15h-6l-3 2-3-2H3z M12 6v15"],
] as const
type Key = typeof items[number][0]
export function Brand() {
  return <a className="brand" href="/" dir="ltr"><svg viewBox="0 0 32 32" width="32" aria-hidden="true">
    <path fill="currentColor" d="M3 13 13 3h17l-5 5H15l-5 5h17L13 28H1l5-5h5l5-5H3z"/>
  </svg>SaneTrade</a>
}

class Boundary extends Component<{children:ReactNode},{failed:boolean}> {
  state = {failed:false}
  static getDerivedStateFromError(){ return {failed:true} }
  render(){return this.state.failed ? <div className="pane-feedback" role="alert">
    <p>بارگیری این بخش ناموفق بود.</p>
    <button className="theme" onClick={()=>this.setState({failed:false})}>تلاش دوباره</button>
    <button className="theme" onClick={()=>location.reload()}>بازخوانی پنل</button>
  </div>:this.props.children}
}

export function Terminal({session,views,themeButton,health,logout,installApp}:{
  session:Session;views:Partial<Record<Key,ReactNode>>;themeButton:ReactNode;health:ReactNode;logout:ReactNode;installApp:ReactNode
}) {
  const links = items.filter(([id])=>!!views[id])
  const [route,setRoute]=useState(location.hash.slice(1).split("/")[0])
  const selected=links.find(([id])=>id===route) ?? links[0]
  const [visited,visit]=useState<string[]>([])
  const [compact,shrink]=useState(false)
  const [mobile,open]=useState(false)
  const [narrow,setNarrow]=useState(()=>matchMedia("(max-width: 930px)").matches)
  useEffect(()=>{
    const size = matchMedia("(max-width: 930px)")
    function resize(){
      setNarrow(size.matches)
      open(false)
    }
    size.addEventListener("change",resize)
    return ()=>size.removeEventListener("change",resize)
  },[])
  const [query,search]=useState("")
  const searchBox=useRef<HTMLInputElement>(null)
  const title=useRef<HTMLHeadingElement>(null)
  const active=selected[0]
  function go(id:string) {
    location.hash=id
    setRoute(id)
    search("")
    open(false)
    window.scrollTo(0,0)
    requestAnimationFrame(()=>title.current?.focus())
  }
  useEffect(()=>{
    visit(ids=>ids.includes(active)?ids:[...ids,active])
  },[active])
  useEffect(()=>{
    if (mobile) document.querySelector<HTMLButtonElement>(".rail-close")?.focus()
    function navigate(){setRoute(location.hash.slice(1).split("/")[0]);open(false);search("");window.scrollTo(0,0)}
    function command(e:KeyboardEvent){
      if(e.key==="Escape"){search("");open(false);if(mobile)requestAnimationFrame(()=>document.getElementById("nav-toggle")?.focus())}
      if(!mobile&&(e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==="k"){
        e.preventDefault()
        searchBox.current?.focus()
      }
    }
    window.addEventListener("hashchange",navigate)
    window.addEventListener("keydown",command)
    return ()=>{window.removeEventListener("hashchange",navigate);window.removeEventListener("keydown",command)}
  },[mobile])
  const matches=links.filter(([,name])=>name.includes(query.trim()))
  const chooser=(list:typeof links)=>list.map(([id,label,group,path],i)=><div key={id}>
    {group!==list[i-1]?.[2] && <small>{group}</small>}
    <button aria-current={id===active?"page":undefined} data-page={list===links?id:undefined} title={label}
      aria-label={label} onClick={()=>go(id)}>
      <svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinejoin="round" strokeLinecap="round"><path d={path}/></svg>
      <span>{label}</span>
    </button>
  </div>)
  useEffect(()=>{
    document.title=selected[1]+" | SaneTrade"
    return ()=>{document.title="SaneTrade"}
  },[selected])
  return <div className={"terminal"+(compact?" compact":"")+(mobile?" opened":"")}>
    <a className="skip" href="#content" onClick={e=>{e.preventDefault();title.current?.focus()}}>رفتن به محتوا</a>
    <aside id="rail"><Brand/>
      {mobile && <button className="rail-close" aria-label="بستن منو" onClick={()=>{open(false);requestAnimationFrame(()=>document.getElementById("nav-toggle")?.focus())}}><Icon name="close"/></button>}<nav aria-label="بخش‌های پنل">{chooser(links)}</nav>
      {installApp}
      <div className="rail-foot"><Icon name="shield" size={16}/><span>حالت فقط خواندنی</span><bdi>xChief</bdi></div>
    </aside>
    {mobile && <button className="scrim" onClick={()=>open(false)} aria-label="بستن فهرست"/>}
    <div className="desk" inert={mobile}>
      <header className="bar">
        <button id="nav-toggle" aria-label="فهرست بخش‌ها" aria-controls="rail" aria-expanded={narrow?mobile:!compact}
          onClick={()=>narrow?open(!mobile):shrink(!compact)}><Icon name={mobile?"close":"menu"}/></button>
        <div className="finder" onBlur={e=>{if(!e.currentTarget.contains(e.relatedTarget))search("")}}>
          <Icon name="search" size={17}/><input ref={searchBox} type="search" value={query} aria-label="جست‌وجوی بخش‌ها" placeholder="جست‌وجوی بخش‌ها" onChange={e=>search(e.target.value)}
            onKeyDown={e=>{if(e.key==="Enter"&&matches.length)go(matches[0][0])}}/>
          <kbd dir="ltr">Ctrl K</kbd>
          {query && <div className="matches">{matches.length?chooser(matches):"بخشی پیدا نشد."}</div>}
        </div>
        {health}
        {views.notification && <button aria-label="مرکز پیام" onClick={()=>go("notification")}><svg width="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7"><path d={items[5][3]}/></svg></button>}
        {themeButton}
        <button className="role" onClick={()=>go("security")}><Icon name="user" size={16}/><bdi>{session.role}</bdi></button>
        {logout}
      </header>
      <main id="content">
        {items.some(([id])=>id===route) && !links.some(([id])=>id===route) &&
          <p className="pane-feedback" role="status">این بخش برای نقش فعلی در دسترس نیست.</p>}
        <div className="trail"><span>{selected[2]}</span><Icon name="left" size={15}/><h1 id="page-title" tabIndex={-1} ref={title}>{selected[1]}</h1></div>
        {links.map(([id])=>(id===active||visited.includes(id)||id==="capture") &&
          <div className="pane" key={id} hidden={id!==active}>
            <Boundary><Suspense fallback={<p className="pane-feedback" role="status">در حال بارگیری…</p>}>
              {views[id]}</Suspense></Boundary>
          </div>)}
      </main>
    </div>
  </div>
}
