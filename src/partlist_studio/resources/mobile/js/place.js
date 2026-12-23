// ตำแหน่งเก็บ: put parts in a slot from the phone. From a part: choose or scan its slot. From a slot: choose or scan
// the parts in it, one after the other. Every change is saved at once and can be taken back.
import { api, useData } from './api.js';
import { Icon } from './icons.js';
import { Button, Chip, Loader } from './ui.js';
import { closeSheet, cls, feedback, go, html, norm, num, openSheet, store, toast, useEffect, useState } from './lib.js';

export function canPlace() { return !!(store.state.device || {}).can_place; }

const later = (fn) => { closeSheet(); setTimeout(fn, 200); };

// one item into a slot ('' = none any more). Asks when it has another place, and when the slot is a new one.
// → {code, name, before, location} or null (not done)
export async function placeItem(item, location, { ask = true, fresh = false } = {}) {
  const was = item.moved_to || item.location || '';
  if (location && norm(was) === norm(location)) {
    toast(`${item.code} อยู่ที่ ${was} อยู่แล้ว`, 'info');
    return null;
  }
  if (ask && was && !confirm(location ? `${item.code} อยู่ที่ ${was}\nย้ายมาที่ ${location} หรือไม่?` : `เอา ${item.code} ออกจากช่อง ${was} หรือไม่?`)) return null;
  const save = (extra = {}) => api.change('location', { location, codes: [item.code], ...extra }, `ตำแหน่ง ${item.code}`);
  try {
    let ans;
    try {
      ans = await save(fresh ? { new_ok: true } : {});
    } catch (e) {
      if (e.status !== 409) throw e;
      if (!confirm(`${e.message}\nใช้ ${location} เป็นช่องใหม่หรือไม่?`)) return null;
      ans = await save({ new_ok: true });
    }
    const done = ans.queued ? { code: item.code, name: item.name, before: was, location } : ans.items[0];
    feedback.ok();
    if (!ans.queued) toast(location ? `${item.code} → ${done.location}` : `เอา ${item.code} ออกจากช่องแล้ว`, 'ok');
    return done;
  } catch (e) {
    feedback.error();
    toast(e.message, 'bad', 4200);
    return null;
  }
}

function useTyped() {
  const [typed, setTyped] = useState('');
  const [q, setQ] = useState('');
  useEffect(() => { const t = setTimeout(() => setQ(typed.trim()), 250); return () => clearTimeout(t); }, [typed]);
  return [typed, setTyped, q];
}

// ---- a part: which slot is it in ----------------------------------------------------------------------------------
export function openPlace(item, onDone) {
  openSheet((close) => html`<${PlaceSheet} item=${item} close=${close} onDone=${onDone} />`, { title: `ตำแหน่งเก็บ · ${item.code}` });
}

function PlaceSheet({ item, close, onDone }) {
  const [typed, setTyped, q] = useTyped();
  const [busy, setBusy] = useState(false);
  const slots = useData('locations', { q, limit: 30 });
  const set = async (loc, opts) => {
    setBusy(true);
    const done = await placeItem(item, loc, opts);
    setBusy(false);
    if (!done) return;
    close();
    if (onDone) onDone(done);
  };
  const rows = slots.data || [];
  const want = typed.trim().toUpperCase();
  const settled = !!slots.data && !slots.loading && q === typed.trim(); // the list answers what is typed now
  const known = settled && rows.some((r) => norm(r.location) === norm(want));
  const fresh = settled && !known && /^[0-9A-Z\u0e00-\u0e7f][0-9A-Z\u0e00-\u0e7f./-]*$/.test(want); // a name, not words to search with
  return html`<div class="rec place-sheet">
    <div class="rec-head"><div><div class="rec-name">${item.name || item.code}</div>
      <div class="rec-sub">${item.location ? `ตอนนี้อยู่ที่ ${item.location}` : 'ยังไม่ได้ตั้งตำแหน่ง'}</div></div></div>
    <${Button} size="xl" block icon="scan" onClick=${() => later(() => go(`scan?mode=place&code=${encodeURIComponent(item.code)}`))}>สแกนป้ายช่อง</${Button}>
    <div class="search"><${Icon} name="search" size=${20} />
      <input type="search" placeholder="หรือพิมพ์ชื่อช่อง เช่น P-POST-04" value=${typed} onInput=${(e) => setTyped(e.target.value)} /></div>
    ${known ? html`<${Button} size="xl" block icon="check" disabled=${busy} onClick=${() => set(want, { ask: false })}>บันทึกที่ช่อง ${want}</${Button}>` : null}
    <${Loader} state=${slots} rows=${3}>${(list) => (list.length ? html`<div class="list slot-list">${list.map((r) => html`
      <button class=${cls('item-row', norm(r.location) === norm(item.location) && 'on')} disabled=${busy} onClick=${() => set(r.location)}>
        <span class="ir-main"><b>${r.location}</b><small>${r.where || r.name || ''}</small></span>
        <${Chip} tone=${r.items ? 'navy' : 'ok'}>${r.items ? `${r.items} รายการ` : 'ว่าง'}</${Chip}></button>`)}</div>`
    : !q ? html`<p class="muted small">ยังไม่มีช่องในผังสโตร์ – สแกนป้าย หรือพิมพ์ชื่อช่องที่ติดไว้หน้าชั้น</p>` : null)}</${Loader}>
    ${fresh ? html`<${Button} kind=${rows.length ? 'secondary' : 'primary'} block icon="check" disabled=${busy} onClick=${() => set(want, { ask: false, fresh })}>บันทึกที่ช่อง ${want} (ช่องใหม่)</${Button}>` : null}
    ${item.location ? html`<button class="link danger" disabled=${busy} onClick=${() => set('')}>เอาออกจากช่องนี้</button>` : null}
  </div>`;
}

// ---- a slot: which parts are in it ----------------------------------------------------------------------------------
export function openFill(location, onAdded) {
  openSheet(() => html`<${FillSheet} location=${location} onAdded=${onAdded} />`, { title: `ใส่ของในช่อง ${location}` });
}

function FillSheet({ location, onAdded }) {
  const [typed, setTyped, q] = useTyped();
  const [added, setAdded] = useState([]);
  const [busy, setBusy] = useState(false);
  const found = useData('items', q ? { q, limit: 20 } : null);
  const add = async (it) => {
    setBusy(true);
    const done = await placeItem(it, location);
    setBusy(false);
    if (!done) return;
    setAdded((l) => [done, ...l.filter((x) => x.code !== done.code)]);
    setTyped('');
    if (onAdded) onAdded(done);
  };
  return html`<div class="rec place-sheet">
    ${onAdded ? null : html`<${Button} size="xl" block icon="scan" onClick=${() => later(() => go(`scan?mode=place&loc=${encodeURIComponent(location)}`))}>สแกนป้ายสินค้า</${Button}>`}
    <div class="search"><${Icon} name="search" size=${20} />
      <input type="search" placeholder="ค้นหารหัส หรือชื่อ แล้วแตะเพื่อใส่ช่องนี้" value=${typed} onInput=${(e) => setTyped(e.target.value)} /></div>
    ${q ? html`<${Loader} state=${found} rows=${3}>${(rows) => (rows.length ? html`<div class="list slot-list">${rows.map((it) => html`
      <button class="item-row" disabled=${busy} onClick=${() => add(it)}><span class="ir-main"><b>${it.code}</b><span>${it.name}</span>
        <small>${it.location ? `ตอนนี้ 📍 ${it.location}` : 'ยังไม่มีตำแหน่ง'}</small></span>
        <${Icon} name=${norm(it.location) === norm(location) ? 'check' : 'plus'} /></button>`)}</div>`
    : html`<p class="muted small">ไม่พบ "${q}"</p>`)}</${Loader}>` : null}
    <${Added} rows=${added} onUndo=${(x) => setAdded((l) => l.filter((y) => y.code !== x.code))} />
  </div>`;
}

export function Added({ rows, onUndo }) {
  const undo = async (x) => {
    const back = await placeItem({ code: x.code, name: x.name, location: x.location }, x.before, { ask: false });
    if (back) onUndo(x);
  };
  if (!rows.length) return null;
  return html`<div class="placed"><div class="label-sm">ใส่แล้ว ${num(rows.length)} รายการ</div>
    ${rows.slice(0, 20).map((x) => html`<div class="mini-row"><span><b>${x.code}</b><small>${x.name}${x.before ? ` · ย้ายจาก ${x.before}` : ''}</small></span>
      <button class="link" onClick=${() => undo(x)}>ยกเลิก</button></div>`)}</div>`;
}
