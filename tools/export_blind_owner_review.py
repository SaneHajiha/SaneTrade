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
canvas{max-width:100%;height:auto;background:#182638} table{width:100%;border-collapse:collapse}
td,th{padding:.25rem;text-align:right;border-bottom:1px solid #53667b}
fieldset{display:grid;gap:.6rem;margin-top:1rem} bdi{overflow-wrap:anywhere}
</style>
<h1>نمونه‌های خصوصی ساختار H4</h1>
<p>فقط کندل‌های بسته تا زمان تصمیم. برچسب‌ها از ساعت خام بروکر و در وضعیت
<bdi>UNVERIFIED_DST</bdi> هستند. نظر ذخیره‌شده برای تطبیق دستی است.</p>
<label for="cut">نمونه</label><select id="cut"></select>
<p id="cutoff"></p>
<canvas id="chart" width="800" height="280" role="img"
aria-label="نمودار کندل‌های پیش از تصمیم"></canvas>
<table><thead><tr><th>زمان آغاز بروکر</th><th>باز</th><th>سقف</th><th>کف</th><th>بسته</th>
</tr></thead><tbody id="bars"></tbody></table>
<p>هش نمونه <bdi id="hash"></bdi></p>
<form id="review"><fieldset><legend>یادداشت مالک</legend>
<label>نتیجهٔ بررسی <select id="assessment"><option value="UNRESOLVED">نامشخص</option>
<option value="CONFIRMED">کف قابل علامت‌گذاری</option></select></label>
<label>قیمت B <input id="level" type="number" step="0.01" min="0.01"></label>
<label>زمان وقوع B به وقت بروکر <input id="seen" type="datetime-local"></label>
<label>زمان قابل تشخیص شدن B به وقت بروکر <input id="known" type="datetime-local"></label>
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
function paint(){
  const c=model[Number(cut.value)], chart=byId('chart'), ctx=chart.getContext('2d');
  byId('cutoff').textContent='برچسب تصمیم بروکر '+format(c.decision_label);
  byId('hash').textContent=c.cut_sha256;
  const tbl=byId('bars'); tbl.replaceChildren();
  ctx.clearRect(0,0,chart.width,chart.height);
  const lo=Math.min(...c.candles.map(b=>b.low)), hi=Math.max(...c.candles.map(b=>b.high));
  const y=p=>chart.height-24-(p-lo)/(hi-lo||1)*(chart.height-48);
  for(const [i,b] of c.candles.entries()){
    const r=tbl.insertRow();
    for(const v of [format(b.time),b.open,b.high,b.low,b.close])
      r.insertCell().textContent=v;
    const x=(i+.5)*chart.width/c.candles.length;
    ctx.fillStyle=ctx.strokeStyle=b.close>=b.open?'#47d7ac':'#f18b81';
    ctx.beginPath();ctx.moveTo(x,y(b.low));ctx.lineTo(x,y(b.high));ctx.stroke();
    ctx.fillRect(x-16,Math.min(y(b.open),y(b.close)),32,Math.max(2,Math.abs(y(b.open)-y(b.close))));
  }
  byId('review').reset();
  byId('message').textContent='';
}
cut.addEventListener('change',paint);
byId('review').addEventListener('submit',event=>{
  event.preventDefault();
  const c=model[Number(cut.value)], result=byId('assessment').value;
  const level=byId('level').value, seen=byId('seen').value, known=byId('known').value;
  if(result==='CONFIRMED' && (!level||!seen||!known||seen>=known||seen<format(c.candles[0].time)
      ||known>format(c.decision_label))){
    byId('message').textContent='قیمت و هر دو زمان را به ترتیب و در بازهٔ نمونه وارد کنید.';return;
  }
  const record={cut_sha256:c.cut_sha256,version:c.version,snapshot_sha256:c.snapshot_sha256,
    input_sha256:c.input_sha256,decision_label:c.decision_label,
    recorded_utc:new Date().toISOString(),
    time_basis:c.time_basis,assessment:result,
    b_level:result==='CONFIRMED'?level:null,observed_label:result==='CONFIRMED'?seen:null,
    identified_label:result==='CONFIRMED'?known:null,note:byId('note').value};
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
    args = cli.parse_args()
    cuts = build_review_cuts(args.root)
    if len(cuts) != 10:
        raise ValueError("Ten complete review cuts are not available")
    payload = json.dumps([cut.model_dump(mode="json") for cut in cuts]).replace("<", "\\u003c")
    fd = os.open(args.output, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as file:
        file.write(HTML.replace("__DATA__", payload))
    print(
        json.dumps({"cuts": len(cuts), "version": 1, "time_basis": "UNVERIFIED_DST", "reviewed": 0})
    )


if __name__ == "__main__":
    main()
