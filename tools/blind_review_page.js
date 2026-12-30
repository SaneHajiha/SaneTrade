"use strict";

const byId = id => document.getElementById(id);
const model = JSON.parse(byId("data").textContent);
const HOUR = 3600;
const H4 = 4 * HOUR;
const format = label => new Date(label * 1000).toISOString().slice(0, 16);
const genesis = cut => cut.candles[0].time;
const storageKey = "sanetrade-cx055-v3:" + model.cuts.map(cut => cut.cut_sha256).join(":");
const empty = () => ({notes: [], drafts: {}});
let ledger = empty();
const online = Boolean(model.server_draft);
let serverRevision = model.server_draft?.revision ?? 0;
const selector = byId("cut");
const selected = () => model.cuts[Number(selector.value)];
const records = cut => ledger.notes.filter(note => note.cut_sha256 === cut.cut_sha256);
const initial = (cut, review = false, high = genesis(cut)) =>
  ({at: genesis(cut), high, mode: review ? "REVIEW" : "INITIAL", lock: null, saved: false});
const draft = cut => ledger.drafts[cut.cut_sha256] ??= initial(cut);
const notify = message => { byId("message").textContent = message; };

function paintProgress() {
  const counts = { reviewed: 0, insufficient: 0 };
  for (const [index, cut] of model.cuts.entries()) {
    const note = records(cut).at(-1);
    if (note) counts.reviewed++;
    if (note?.assessment === "INSUFFICIENT_DATA") counts.insufficient++;
    const status = !note ? "ثبت‌نشده" : note.assessment === "INSUFFICIENT_DATA" ? "شاهد ناکافی" : "ثبت‌شده";
    selector.options[index].textContent = (index + 1) + " · " + status;
  }
  byId("review-progress").textContent =
    counts.reviewed + " از " + model.cuts.length + " ثبت‌شده · " + counts.insufficient + " با شاهد ناکافی";
  byId("next-unreviewed").disabled = counts.reviewed === model.cuts.length;
}

function persist() {
  if (online) return false;
  try {
    localStorage.setItem(storageKey, JSON.stringify(ledger));
    return true;
  } catch {
    return false;
  }
}

function validStep(cut, time) {
  return Number.isInteger(time) && time >= genesis(cut) &&
    time <= cut.decision_label && (time - genesis(cut)) % HOUR === 0;
}

function prefix(cut, at) {
  return {
    h4: [...cut.h4_context, ...cut.candles].filter(bar => bar.time + H4 <= at),
    h1: cut.h1_candles.filter(bar => bar.time + HOUR <= at),
  };
}

function validPrice(raw) {
  return typeof raw === "string" && /^\d+(?:\.\d{1,2}0*)?$/.test(raw)
    && Number(raw) > 0 && Number(raw) <= 1000000;
}

function asciiPrice(raw) {
  return raw.trim().replace(/[۰-۹٠-٩]/g, digit => String(digit.charCodeAt(0) & 15))
    .replace("٫", ".");
}

function lockProblem(cut, at, locked) {
  const bar = prefix(cut, at).h1.find(item => item.time === locked.occurrence_start);
  if (!bar || locked.occurrence_end !== bar.time + HOUR || !validStep(cut, locked.identified_label) ||
      locked.occurrence_end > locked.identified_label || locked.identified_label > at) {
    return "بازهٔ وقوع کف باید از H1 بسته انتخاب شود و پیش از ثبت یا هم‌مرز آن باشد.";
  }
  if (!validPrice(locked.level) || Number(locked.level) !== bar.low) {
    return "قیمت B باید روی گام قیمت و برابر کف ثبت‌شدهٔ کندل انتخابی باشد.";
  }
  if (!validPrice(locked.reference)) return "مرجع شکست باید روی گام قیمت باشد.";
  return "";
}

function annotationProblem(cut, note) {
  const lock = note.locked_b;
  if (lock) {
    const problem = lockProblem(cut, note.as_of_label, lock);
    if (problem) return problem;
  }
  const closed = prefix(cut, note.as_of_label);
  const h4Count = prefix(cut, lock?.identified_label ?? note.as_of_label).h4.length;
  const highs = new Map(closed.h1.map(bar => [bar.time + HOUR, bar]));
  const followup = lock ? [...highs.keys()].filter(time => time > lock.identified_label) : [];
  const firstCross = followup.find(time => highs.has(time - HOUR) &&
    highs.get(time - HOUR).close <= Number(lock.reference) &&
    Number(lock.reference) < highs.get(time).close);
  const through = note.assessment === "CONFIRMED" ? firstCross ?? note.as_of_label : note.as_of_label;
  let gap = false;
  for (let time = lock?.occurrence_end ?? genesis(cut) + HOUR; time <= through; time += HOUR) {
    if (!highs.has(time)) gap = true;
  }
  const finished = note.as_of_label === cut.decision_label;
  if (note.assessment === "INSUFFICIENT_DATA") {
    const reasons = {
      H4_CONTEXT: h4Count < 5,
      H1_GAP: gap,
      NO_FOLLOWUP: finished && Boolean(lock) && !followup.length,
      OTHER: Boolean(note.note.trim()),
    };
    return note.bos_h1_close_label === null && reasons[note.shortfall]
      ? "" : "برای کمبود داده دلیل منطبق را انتخاب کنید.";
  }
  if (h4Count < 5 || gap || note.shortfall !== null) {
    return "برای این نتیجه پنج کندل بستهٔ H4 و پوشش پیوستهٔ H1 لازم است.";
  }
  if (note.assessment === "CONFIRMED") {
    return firstCross !== undefined && note.bos_h1_close_label === firstCross
      ? "" : "اولین کلوز H1 که پس از ثبت B از مرجع عبور کرده را انتخاب کنید.";
  }
  if (note.bos_h1_close_label === null && finished) {
    if (note.assessment === "B_NOT_FORMED" && !lock) return "";
    if (note.assessment === "NO_FRESH_BOS" && lock && followup.length && firstCross === undefined) {
      return "";
    }
  }
  return "نتیجه با ثبت B یا پوشش پیگیری سازگار نیست.";
}

function validateBatch(batch) {
  if (batch.schema_version !== 3 || batch.data_class !== model.data_class || !Array.isArray(batch.notes)) {
    throw new Error("نسخه یا منشأ دفتر با این پرونده یکسان نیست.");
  }
  const latest = new Map();
  const used = new Set();
  for (const [identity, time] of Object.entries(batch.seen_until)) {
    const cut = model.cuts.find(item => item.cut_sha256 === identity);
    if (!cut || !validStep(cut, time)) throw new Error("مرز مشاهده‌شده معتبر نیست.");
  }
  for (const note of batch.notes) {
    const cut = model.cuts.find(item => item.cut_sha256 === note.cut_sha256);
    const previous = latest.get(note.cut_sha256);
    const revision = previous
      ? note.mode === "REVIEW" && note.supersedes === previous.record_id &&
        note.revision === previous.revision + 1 &&
        note.revealed_until_label >= previous.revealed_until_label &&
        note.recorded_utc >= previous.recorded_utc
      : note.revision === 1 && note.supersedes === null;
    if (!cut || cut.version !== note.cut_version || !revision ||
        typeof note.record_id !== "string" ||
        !/^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i.test(note.record_id) ||
        used.has(note.record_id) || !["INITIAL", "REVIEW"].includes(note.mode) ||
        !validStep(cut, note.as_of_label) || !validStep(cut, note.revealed_until_label) ||
        note.as_of_label > note.revealed_until_label ||
        !(batch.seen_until[note.cut_sha256] >= note.revealed_until_label) ||
        (note.mode === "INITIAL" && note.as_of_label !== note.revealed_until_label) ||
        typeof note.note !== "string" || note.note.length > 500 ||
        !/^\d{4}-\d\d-\d\dT.*Z$/.test(note.recorded_utc) ||
        !Number.isFinite(Date.parse(note.recorded_utc))) {
      throw new Error("شناسه، زمان یا زنجیرهٔ نسخه‌های دفتر معتبر نیست.");
    }
    const problem = annotationProblem(cut, note);
    if (problem) throw new Error(problem);
    latest.set(note.cut_sha256, note);
    used.add(note.record_id);
  }
}

function seenRows(drafts = ledger.drafts) {
  return Object.fromEntries(Object.entries(drafts).map(([identity, state]) => [identity, state.high]));
}

function batch(notes, seen = seenRows()) {
  return {schema_version: 3, data_class: model.data_class, seen_until: seen, notes};
}

function draw(canvas, bars, period, start, at, low, high) {
  const chart = canvas.getContext("2d");
  chart.clearRect(0, 0, canvas.width, canvas.height);
  const y = price => canvas.height - 14 - (price - low) / (high - low || 1) * (canvas.height - 28);
  const scale = canvas.width / Math.max(HOUR, at - start);
  const width = Math.min(24, period * scale * .64);
  for (const bar of bars) {
    const x = (bar.time + period / 2 - start) * scale;
    chart.fillStyle = chart.strokeStyle = bar.close >= bar.open ? "#47d7ac" : "#f18b81";
    chart.beginPath();
    chart.moveTo(x, y(bar.low));
    chart.lineTo(x, y(bar.high));
    chart.stroke();
    chart.fillRect(x - width / 2, Math.min(y(bar.open), y(bar.close)), width,
      Math.max(2, Math.abs(y(bar.open) - y(bar.close))));
  }
  chart.fillStyle = "#ffdd91";
  for (let index = 1; index < bars.length; index++) {
    if (bars[index].time - bars[index - 1].time > period) {
      chart.fillText("//", (bars[index - 1].time + period - start) * scale, 14);
    }
  }
}

function setChoices(field, choices) {
  const control = byId(field);
  const previous = control.value;
  control.replaceChildren(new Option("انتخاب کنید", ""), ...choices);
  if ([...control.options].some(option => option.value === previous)) control.value = previous;
}

function paint() {
  paintProgress();
  const cut = selected();
  const state = draft(cut);
  const {h4, h1} = prefix(cut, state.at);
  const visible = [...h4, ...h1];
  const start = Math.min(genesis(cut), ...visible.map(bar => bar.time));
  const low = Math.min(...visible.map(bar => bar.low));
  const high = Math.max(...visible.map(bar => bar.high));
  byId("cutoff").textContent = "آخرین گام بروکر " + format(state.at) +
    (state.mode === "REVIEW" ? " · بازبینی" : " · ثبت اولیه");
  byId("context").textContent = h4.length + " کندل بستهٔ H4 و " + h1.length + " کندل بستهٔ H1";
  byId("hash").textContent = state.saved ? cut.cut_sha256 : "";
  const table = byId("bars");
  table.replaceChildren();
  for (const [frame, period, rows] of [["H4", H4, h4], ["H1", HOUR, h1]]) {
    draw(byId("chart-" + frame.toLowerCase()), rows, period, start, state.at, low, high);
    for (const bar of rows) {
      const tr = table.insertRow();
      for (const value of [frame, format(bar.time), format(bar.time + period),
        bar.open, bar.high, bar.low, bar.close]) tr.insertCell().textContent = value;
    }
  }
  setChoices("occurrence", h1.map(bar =>
    new Option(format(bar.time) + " تا " + format(bar.time + HOUR), bar.time)));
  setChoices("break", state.lock ? h1.filter(bar => bar.time + HOUR > state.lock.identified_label)
    .map(bar => new Option(format(bar.time + HOUR), bar.time + HOUR)) : []);
  const locked = state.lock;
  if (locked) {
    byId("occurrence").value = locked.occurrence_start;
    byId("level").value = locked.level;
    byId("reference").value = locked.reference;
  }
  for (const field of ["occurrence", "level", "reference", "lock"]) byId(field).disabled = !!locked || state.saved;
  for (const field of ["assessment", "break", "shortfall", "note", "save"]) byId(field).disabled = state.saved;
  byId("lock-summary").textContent = locked ? "زمان شناسایی و قفل مرجع " + format(locked.identified_label) : "";
  byId("next").disabled = state.at === cut.decision_label || state.saved;
  byId("download").disabled = !ledger.notes.length &&
    !model.cuts.some(item => (ledger.drafts[item.cut_sha256]?.high ?? 0) > genesis(item));
}

try {
  if (online) {
    const restored = model.server_draft.batch;
    validateBatch(restored);
    ledger.notes = restored.notes;
    for (const cut of model.cuts) {
      const seen = restored.seen_until[cut.cut_sha256];
      if (seen !== undefined) {
        ledger.drafts[cut.cut_sha256] = {...initial(cut, true, seen), saved: records(cut).length > 0};
      }
    }
    if (localStorage.getItem("sanetrade-theme") === "light") {
      document.documentElement.dataset.theme = "light";
    }
  } else {
    const raw = localStorage.getItem(storageKey);
    if (raw) {
      const restored = JSON.parse(raw);
      validateBatch(batch(restored.notes, seenRows(restored.drafts)));
      ledger = restored;
    }
  }
} catch {
  notify("دفتر بازخوانی نشد. در صورت وجود، فایل JSON قبلی را بازخوانی کنید.");
}
for (const [index] of model.cuts.entries()) selector.add(new Option(String(index + 1), index));

selector.addEventListener("change", () => { byId("review").reset(); paint(); });
byId("next-unreviewed").addEventListener("click", () => {
  const start = Number(selector.value);
  for (let offset = 1; offset <= model.cuts.length; offset++) {
    const index = (start + offset) % model.cuts.length;
    if (records(model.cuts[index]).length) continue;
    selector.value = String(index);
    byId("review").reset();
    paint();
    return;
  }
});
byId("next").addEventListener("click", () => {
  const state = draft(selected());
  state.at += HOUR;
  state.high = Math.max(state.high, state.at);
  if (!persist() && !online) notify("ذخیرهٔ مرورگر در دسترس نیست. پیش از بستن صفحه خروجی بگیرید.");
  paint();
});
byId("revision").addEventListener("click", () => {
  const cut = selected();
  const high = draft(cut).high;
  ledger.drafts[cut.cut_sha256] = initial(cut, true, high);
  persist();
  byId("review").reset();
  notify("بازبینی جداگانه شروع شد. نسخهٔ قبلی در دفتر می‌ماند.");
  paint();
});
byId("lock").addEventListener("click", () => {
  const cut = selected();
  const state = draft(cut);
  const occurrence = Number(byId("occurrence").value);
  const locked = {occurrence_start: occurrence, occurrence_end: occurrence + HOUR,
    identified_label: state.at, level: byId("level").value, reference: asciiPrice(byId("reference").value)};
  const problem = lockProblem(cut, state.at, locked);
  if (problem) { notify(problem); return; }
  state.lock = locked;
  notify(persist() ? "B و مرجع ثبت شدند." : "B و مرجع در همین صفحه ثبت شدند.");
  paint();
});
byId("review").addEventListener("submit", event => {
  event.preventDefault();
  const cut = selected();
  const state = draft(cut);
  if (state.saved) return;
  const last = records(cut).at(-1);
  const result = byId("assessment").value;
  if (!result) { notify("نتیجهٔ نمونه را وارد کنید."); return; }
  const note = {
    record_id: crypto.randomUUID(), cut_sha256: cut.cut_sha256, cut_version: cut.version,
    revision: (last?.revision ?? 0) + 1, supersedes: last?.record_id ?? null,
    mode: state.mode, recorded_utc: new Date().toISOString(), as_of_label: state.at,
    revealed_until_label: state.high, assessment: result, locked_b: state.lock,
    bos_h1_close_label: Number(byId("break").value) || null, shortfall: byId("shortfall").value || null,
    note: byId("note").value,
  };
  try { validateBatch(batch([...ledger.notes, note])); }
  catch (error) { notify(error.message); return; }
  ledger.notes.push(note);
  state.saved = true;
  const saved = persist();
  notify(online ? "نتیجه در صفحه ثبت شد. دفتر را روی Core ذخیره کنید." :
    saved ? "نتیجه در دفتر ثبت شد." : "نتیجه ثبت شد. پیش از بستن صفحه خروجی بگیرید.");
  paint();
});
const saveServer = byId("save-server");
if (online && saveServer) {
  saveServer.addEventListener("click", async () => {
    saveServer.disabled = true;
    try {
      const response = await fetch("/v1/workspace/owner-workshop/draft", {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        cache: "no-store",
        signal: AbortSignal.timeout(8000),
        body: JSON.stringify({revision: serverRevision, batch: batch(ledger.notes)}),
      });
      if (!response.ok) {
        notify(response.status === 409
          ? "نسخهٔ دفتر تغییر کرده است. خروجی بگیرید و صفحه را دوباره باز کنید."
          : "دفتر روی Core ذخیره نشد. دوباره تلاش کنید یا خروجی بگیرید.");
        return;
      }
      serverRevision = (await response.json()).revision;
      notify("نسخهٔ " + new Intl.NumberFormat("fa-IR").format(serverRevision) + " دفتر روی Core ذخیره شد.");
    } catch {
      notify("پاسخ ذخیره‌سازی در دسترس نیست. می‌توانید خروجی JSON بگیرید.");
    } finally { saveServer.disabled = false; }
  });
}
byId("download").addEventListener("click", () => {
  const url = URL.createObjectURL(new Blob([JSON.stringify(batch(ledger.notes), null, 2)],
    {type: "application/json"}));
  const link = document.createElement("a");
  link.href = url;
  link.download = "CX055-notes-v3.json";
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
});
byId("import").addEventListener("change", async event => {
  const file = event.target.files[0];
  if (!file) return;
  try {
    if (file.size > 250000) throw new Error("حجم دفتر نمونه بیش از حد مجاز است.");
    const incoming = JSON.parse(await file.text());
    validateBatch(incoming);
    const existing = new Map(ledger.notes.map(note => [note.record_id, note]));
    for (const note of incoming.notes) {
      const old = existing.get(note.record_id);
      if (old && JSON.stringify(old) !== JSON.stringify(note)) throw new Error("نسخهٔ ثبت‌شده متفاوت است.");
    }
    const additions = incoming.notes.filter(note => !existing.has(note.record_id));
    const merged = [...ledger.notes, ...additions];
    const seen = seenRows();
    for (const [identity, time] of Object.entries(incoming.seen_until)) {
      seen[identity] = Math.max(seen[identity] ?? time, time);
    }
    validateBatch(batch(merged, seen));
    for (const [identity, time] of Object.entries(incoming.seen_until)) {
      const cut = model.cuts.find(item => item.cut_sha256 === identity);
      if (time > draft(cut).high) ledger.drafts[identity] = initial(cut, true, time);
    }
    for (const note of additions) {
      const cut = model.cuts.find(item => item.cut_sha256 === note.cut_sha256);
      const high = Math.max(draft(cut).high, note.revealed_until_label);
      ledger.drafts[cut.cut_sha256] = {...initial(cut, true, high), saved: true};
    }
    ledger.notes = merged;
    persist();
    notify(ledger.notes.length + " نسخه در دفتر موجود است.");
    paint();
  } catch (error) {
    notify(error.message);
  } finally { event.target.value = ""; }
});

paint();
