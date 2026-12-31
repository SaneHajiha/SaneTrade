import { memo } from "react"

const glyphs = {
  user:"M12 12a4 4 0 1 1 0-8 4 4 0 0 1 0 8Zm-8 9v-1a6 6 0 0 1 6-5h4a6 6 0 0 1 6 5v1",
  lock:"M7 10V7a5 5 0 0 1 10 0v3M5 10h14v11H5zM12 14v3",
  shield:"M12 2 3 6v5q1 7 9 11 8-4 9-11V6zM8 12l3 3 5-6",
  eye:"M2 12Q12 -3 22 12 12 27 2 12ZM9 12a3 3 0 1 0 6 0 3 3 0 0 0-6 0",
  hide:"M3 3l18 18M10 5q7-1 12 7l-3 4M6 6q-2 2-4 6 5 8 14 6",
  left:"M21 12H3m7-7-7 7 7 7",
  moon:"M21 14A9 9 0 0 1 10 3a9 9 0 1 0 11 11Z",
  sun:"M17 12a5 5 0 1 1-10 0 5 5 0 1 1 10 0ZM12 1v2m0 18v2M1 12h2m18 0h2M4 4l1.5 1.5m13 13L20 20M4 20l1.5-1.5m13-13L20 4",
  menu:"M3 5h18M3 12h18M3 19h12", close:"M5 5l14 14m0-14L5 19",
  search:"M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0ZM15 15l6 6",
  activity:"M2 12h5l3-9 4 18 3-9h5",
  chart:"M6 3v18M3 7h6v9H3zM18 3v18M15 5h6v7h-6z",
  test:"M8 3h8M10 3v7L4 20h16l-6-10V3M8 14h8",
  storage:"M4 6q8-6 16 0v12q-8 6-16 0ZM4 6q8 6 16 0M4 12q8 6 16 0",
  stack:"M2 7l10-5 10 5-10 5zM2 12l10 5 10-5M2 17l10 5 10-5",
  warning:"M12 3 2 21h20ZM12 10v4m0 3v.2",
  time:"M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0ZM12 6v6l4 2",
  logout:"M10 3H4v18h6m-1-9h12m-5-5 5 5-5 5",
  refresh:"M20 5v6h-6M4 19v-6h6M5 8a8 8 0 0 1 15 3M4 13a8 8 0 0 0 15 3",
}
export type Glyph = keyof typeof glyphs
export function Icon({name,size=19}:{name:Glyph;size?:number}) {
  return <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor"
    strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={glyphs[name]}/></svg>
}

// Decorative engraving only. No prices, axes, quotes or inferred market state.
export const MarketArt = memo(function MarketArt() {
  const pattern=[290,271,286,267,223,246,218,191,209,220,184,158,168,139,112,148,126,87,76,108,66,46,71,34]
  return <svg className="market-art" aria-hidden="true" viewBox="0 0 640 440" preserveAspectRatio="xMidYMax slice">
    <defs>
      <radialGradient id="halo">
        <stop stopColor="var(--art-glow,#31e8ce)" stopOpacity=".36"/><stop offset="1" stopColor="#0d9385" stopOpacity="0"/>
      </radialGradient>
      <pattern id="grid" width="48" height="48" patternUnits="userSpaceOnUse">
        <path d="M48 0H0V48" fill="none" stroke="var(--art-grid,#87ffea)" opacity=".14"/>
        <path d="M0 3V0h3" stroke="#bcfff9" opacity=".45"/>
      </pattern>
      <linearGradient id="ridge" x1="0" x2="0" y1="0" y2="1">
        <stop stopColor="var(--art-ridge,#126363)"/><stop offset=".76" stopColor="var(--art-front,#061b29)"/>
      </linearGradient>
    </defs>
    <rect width="640" height="440" fill="url(#grid)"/>
    <circle cx="414" cy="228" r="290" fill="url(#halo)"/>
    {[83,119,166].map(r=><circle key={r} cx="415" cy="210" r={r} strokeDasharray="2 5" fill="none" stroke="#a2fbef" opacity=".22"/>)}
    <path d="M-20 311C163 274 116 247 249 250S435 135 536 139Q610 131 655 57"
      stroke="#f7cf91" opacity=".65" fill="none" strokeWidth="1.7"/>
    {pattern.map((v,i)=>{
      const prev=pattern[i-1]??310
      const color=v<prev?"var(--art-rise,#73f7d9)":"var(--art-fall,#f2ae91)"
      return <g key={i} transform={`translate(${52+i*23} ${Math.min(v,prev)})`} fill={color}>
        <path d={`M0 -${7+i%4*4}V${Math.abs(prev-v)+11+i%3*3}`} stroke={color} strokeWidth="1.5"/>
        <rect x="-5.5" y="1" width="11" height={Math.abs(prev-v)-2} rx="1.6"/>
      </g>
    })}
    {["M-5 251C121 172 208 427 394 285S561 272 651 192",
      "M-5 366C187 340 187 237 356 308S581 340 651 298",
      "M-5 312C167 259 245 487 409 344S590 232 651 271"].map((curve,k)=>
      <g key={k}>
        <path d={curve+"V450H-5Z"} fill={k===2?"var(--art-front,#081d2a)":"url(#ridge)"}/>
        {Array.from({length:34},(_,i)=><path key={i} d={curve} transform={`translate(0 ${i*4.9})`}
          fill="none" stroke={k===1?"#79b3ff":"#56eed4"} opacity={.55*Math.exp(-i/12)} strokeWidth=".95"/>)}
      </g>)}
  </svg>
})
