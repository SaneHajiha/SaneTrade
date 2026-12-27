import { useEffect, useRef, useState } from "react"
import { createPortal } from "react-dom"

type InstallPrompt = Event & { prompt(): Promise<unknown> }
const standalone = window.matchMedia("(display-mode: standalone)")

function InstallHelp() {
  const agent = navigator.userAgent
  const ios = /iPad|iPhone|iPod/.test(agent) || (/Macintosh/.test(agent) && navigator.maxTouchPoints > 1)
  if (ios) return <ol>
    <li>در Safari گزینهٔ اشتراک‌گذاری <bdi>(Share)</bdi> را بزنید.</li>
    <li>گزینهٔ <bdi>Add to Home Screen</bdi> را انتخاب کنید.</li>
    <li>اگر <bdi>Open as Web App</bdi> را می‌بینید، آن را روشن کنید. سپس <bdi>Add</bdi> را بزنید.</li>
  </ol>
  if (/Android/.test(agent)) return <ol>
    <li>این صفحه را در Chrome باز کنید و منوی سه‌نقطه را بزنید.</li>
    <li>«افزودن به صفحهٔ اصلی» و سپس «نصب برنامه» را انتخاب کنید.</li>
  </ol>
  if (/Macintosh/.test(agent) && /Safari/.test(agent) && !/Chrom|Edg/.test(agent))
    return <p>در Safari از منوی File گزینهٔ <bdi>Add to Dock</bdi> را بزنید و افزودن را تأیید کنید.</p>
  return <ol>
    <li>این صفحه را در Chrome یا Edge باز کنید.</li>
    <li>روی نماد نصب کنار نوار آدرس بزنید یا گزینهٔ نصب برنامه را از منوی مرورگر انتخاب کنید.</li>
    <li>اگر گزینهٔ نصب را نمی‌بینید، فهرست برنامه‌های نصب‌شده را بررسی کنید.</li>
  </ol>
}

// Keep the one-shot browser event across the transition from login to the terminal.
export function useInstallApp() {
  const deferred = useRef<InstallPrompt | null>(null)
  const help = useRef<HTMLDialogElement>(null)
  const [installed, setInstalled] = useState(() => standalone.matches ||
    (navigator as Navigator & { standalone?: boolean }).standalone === true)

  useEffect(() => {
    function ready(event: Event) {
      if (!("prompt" in event) || typeof event.prompt !== "function") return
      event.preventDefault()
      deferred.current = event as InstallPrompt
    }
    function done() {
      deferred.current = null
      setInstalled(true)
    }
    function displayChanged() { if (standalone.matches) done() }
    window.addEventListener("beforeinstallprompt", ready)
    window.addEventListener("appinstalled", done)
    standalone.addEventListener("change", displayChanged)
    return () => {
      window.removeEventListener("beforeinstallprompt", ready)
      window.removeEventListener("appinstalled", done)
      standalone.removeEventListener("change", displayChanged)
    }
  }, [])

  async function install() {
    const event = deferred.current
    deferred.current = null
    if (event) {
      try {
        await event.prompt()
        return
      } catch {
        // An expired or rejected prompt still has a browser-menu alternative.
      }
    }
    help.current?.showModal()
  }

  if (installed || !window.isSecureContext) return null
  return <>
    <button type="button" className="install-app" aria-label="نصب برنامه" title="نصب برنامه" onClick={install}>
      <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor"
        strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        <path d="M12 3v12m-5-5 5 5 5-5M4 15v4a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-4"/>
      </svg>
      <span>نصب برنامه</span>
    </button>
    {createPortal(<dialog className="install-help" ref={help} aria-labelledby="install-title">
      <div><img src="/icons/sanetrade-192.png" width="48" height="48" alt=""/>
        <h2 id="install-title">نصب <bdi>SaneTrade</bdi></h2></div>
      <InstallHelp/>
      <p>برای ورود و دریافت اطلاعات به اینترنت نیاز دارید.</p>
      <form method="dialog"><button>بستن</button></form>
    </dialog>, document.body)}
  </>
}
