"""Export an offline owner review file. The file contains private broker candles."""

import argparse
import json
import os
from pathlib import Path

from services.api.blind_review import build_review_cuts

HTML = """<!doctype html>
<html lang="fa" dir="rtl"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>نمونه‌های خصوصی ساختار xChief</title>
<style>
body{margin:2rem auto;max-width:60rem;padding:0 1rem;background:#111b28;color:#e8eff7;
font:1rem/1.7 system-ui,sans-serif}
select,input,button{padding:.5rem;font:inherit;border:1px solid #718398;border-radius:.35rem}
canvas{display:block;max-width:100%;height:auto;background:#182638}
table{width:100%;border-collapse:collapse} .rows{overflow-x:auto}
td,th{padding:.25rem;text-align:right;border-bottom:1px solid #53667b}
fieldset{display:grid;gap:.6rem;margin-top:1rem} bdi{overflow-wrap:anywhere}
</style>
<h1>نمونه‌گذاری هم‌زمان H4 و H1</h1>
<p>هر دو نمودار یک محور زمانی دارند. ساعت خام بروکر در وضعیت
<bdi>UNVERIFIED_DST</bdi> است. زمان واقعی در دسترس بودن کندل‌های آرشیوی ثبت نشده است.</p>
<label for="cut">نمونه</label><select id="cut"></select>
<p id="cutoff"></p>
<h2 dir="ltr">H4</h2>
<canvas id="chart-h4" width="800" height="200" role="img" aria-label="ساختار H4"></canvas>
<h2 dir="ltr">H1</h2>
<p id="coverage" role="status"></p>
<canvas id="chart-h1" width="800" height="200" role="img" aria-label="کندل‌های بستهٔ H1"></canvas>
<details><summary>جدول کندل‌ها و زمان بسته‌شدن</summary><div class="rows">
<table><thead><tr><th>تایم‌فریم</th><th>آغاز بروکر</th><th>بسته‌شدن بروکر</th>
<th>باز</th><th>سقف</th><th>کف</th><th>بسته</th>
</tr></thead><tbody id="bars"></tbody></table></div></details>
<p>هش نمونه <bdi id="hash"></bdi></p>
<form id="review"><fieldset><legend>یادداشت مالک</legend>
<label>نتیجهٔ بررسی <select id="assessment"><option value="UNRESOLVED">نامشخص</option>
<option value="NO_FRESH_BOS">B تأیید شد و BOS تازه مشاهده نشد</option>
<option value="CONFIRMED">B و BOS تازه علامت‌گذاری شدند</option></select></label>
<label>قیمت B <input id="level" type="number" step="0.01" min="0.01"></label>
<label>زمان وقوع B به وقت بروکر <input id="seen" type="datetime-local"></label>
<label>زمان قابل تشخیص شدن B به وقت بروکر <input id="known" type="datetime-local"></label>
<label>زمان بسته‌شدن کندل BOS تازه <select id="break"><option value="">انتخاب کنید</option>
</select></label>
<label>قیمت مرجع شکست <input id="reference" type="number" step="0.01" min="0.01"></label>
<label>توضیح <input id="note" maxlength="500"></label>
<button>ذخیرهٔ یادداشت JSON</button>
<output id="message" aria-live="polite"></output>
</fieldset></form>
<script type="application/json" id="data">__DATA__</script>
<script>
const byId=id=>document.getElementById(id);
const model=JSON.parse(byId('data').textContent);
const format=n=>new Date(n*1000).toISOString().slice(0,16);
const cut=byId('cut');
for (const [i,row] of model.entries())
  cut.add(new Option(String(i+1)+' · '+format(row.decision_label),i));
function draw(chart, bars, period, start, end, lo, hi){
  const ctx=chart.getContext('2d');
  ctx.clearRect(0,0,chart.width,chart.height);
  const y=p=>chart.height-24-(p-lo)/(hi-lo||1)*(chart.height-48);
  const span=end-start, width=Math.min(32,period/span*chart.width*.64);
  for(const b of bars){
    const x=(b.time+period/2-start)*chart.width/span;
    ctx.fillStyle=ctx.strokeStyle=b.close>=b.open?'#47d7ac':'#f18b81';
    ctx.beginPath();ctx.moveTo(x,y(b.low));ctx.lineTo(x,y(b.high));ctx.stroke();
    ctx.fillRect(x-width/2,Math.min(y(b.open),y(b.close)),width,
      Math.max(2,Math.abs(y(b.open)-y(b.close))));
  }
}
function paint(){
  const c=model[Number(cut.value)], first=c.candles[0].time, last=c.decision_label;
  byId('cutoff').textContent='بازهٔ مشترک '+format(first)+' تا '+format(last);
  byId('hash').textContent=c.cut_sha256;
  const complete=c.h1_status==='COMPLETE';
  byId('coverage').textContent=complete
    ? ({NATIVE_H1:'کندل بومی H1',NATIVE_M1_AGGREGATION:'بازسازی از M1 بومی همان فید',
        MIXED:'کندل بومی و بازسازی از M1 بومی همان فید'})[c.h1_method]
    : 'پوشش H1 ناکافی است. نتیجهٔ این نمونه نامشخص می‌ماند.';
  const tbl=byId('bars'), bos=byId('break'); tbl.replaceChildren();
  bos.replaceChildren(new Option('انتخاب کنید',''));
  const lo=Math.min(...c.candles.map(b=>b.low)), hi=Math.max(...c.candles.map(b=>b.high));
  for (const [frame,period,rows] of [['H4',14400,c.candles],['H1',3600,c.h1_candles]]){
    draw(byId('chart-'+frame.toLowerCase()),rows,period,first,last,lo,hi);
    for (const b of rows){
      const end=format(b.time+period), r=tbl.insertRow();
      for (const v of [frame,format(b.time),end,b.open,b.high,b.low,b.close])
        r.insertCell().textContent=v;
      if (frame==='H1') bos.add(new Option(end,end));
    }
  }
  byId('review').reset();
  for (const option of byId('assessment').options)
    if (option.value!=='UNRESOLVED') option.disabled=!complete;
  byId('message').textContent='';
}
cut.addEventListener('change',paint);
byId('review').addEventListener('submit',event=>{
  event.preventDefault();
  const c=model[Number(cut.value)], result=byId('assessment').value;
  const level=byId('level').value, seen=byId('seen').value, known=byId('known').value;
  const bos=byId('break').value, ref=byId('reference').value;
  const marked=result!=='UNRESOLVED';
  if(marked && (c.h1_status!=='COMPLETE'||!level||!seen||!known||seen>=known
      ||seen<format(c.candles[0].time)||known>format(c.decision_label))){
    byId('message').textContent='قیمت و هر دو زمان را به ترتیب و در بازهٔ نمونه وارد کنید.';return;
  }
  if(result==='CONFIRMED'){
    const index=c.h1_candles.findIndex(b=>format(b.time+3600)===bos);
    if(bos<=known||index<1){
      byId('message').textContent='کلوز کندل H1 شکست باید بعد از تأیید B باشد.';return;
    }
    if(!ref||Number(ref)<c.h1_candles[index-1].close||
        Number(ref)>=c.h1_candles[index].close){
      byId('message').textContent='مرجع باید بین کلوز قبلی و کلوز بالاتر کندل شکست باشد.';return;
    }
  }
  const record={cut_sha256:c.cut_sha256,version:c.version,snapshot_sha256:c.snapshot_sha256,
    input_sha256:c.input_sha256,decision_label:c.decision_label,
    h1_input_sha256:c.h1_input_sha256,h1_status:c.h1_status,h1_method:c.h1_method,
    historical_availability:c.historical_availability,
    recorded_utc:new Date().toISOString(),
    time_basis:c.time_basis,assessment:result,
    b_level:marked?level:null,observed_label:marked?seen:null,
    identified_label:marked?known:null,bos_h1_close_label:result==='CONFIRMED'?bos:null,
    bos_reference:result==='CONFIRMED'?ref:null,
    note:byId('note').value};
  const blob=new Blob([JSON.stringify(record,null,2)],{type:'application/json'});
  const url=URL.createObjectURL(blob), link=document.createElement('a');
  link.href=url;link.download=c.cut_sha256.slice(0,12)+'-owner-note.json';
  link.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
  byId('message').textContent='یادداشت برای ذخیره آماده است.';
});
if(model.length) paint();
</script></html>
"""


def main() -> None:
    cli = argparse.ArgumentParser()
    cli.add_argument("root", type=Path)
    cli.add_argument("output", type=Path)
    cli.add_argument("--h1-source", action="append", type=Path, default=[])
    args = cli.parse_args()
    cuts = build_review_cuts(args.root, history_sources=args.h1_source)
    if len(cuts) != 10:
        raise ValueError("Ten complete review cuts are not available")
    payload = json.dumps([cut.model_dump(mode="json") for cut in cuts]).replace("<", "\\u003c")
    fd = os.open(args.output, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as file:
        file.write(HTML.replace("__DATA__", payload))
    print(
        json.dumps(
            {
                "cuts": len(cuts),
                "h1_complete": sum(cut.h1_status == "COMPLETE" for cut in cuts),
                "h1_candles": sum(len(cut.h1_candles) for cut in cuts),
                "version": 2,
                "time_basis": "UNVERIFIED_DST",
                "reviewed": 0,
            }
        )
    )


if __name__ == "__main__":
    main()
