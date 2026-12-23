// The stock count of this phone: counted lines, how far each is from the system, send for the store to confirm.
import { api, useData } from '../api.js';
import { Icon } from '../icons.js';
import { countSession } from '../sessions.js';
import { openCount } from '../sheets.js';
import { Bar, Button, Card, Chip, Empty, Page, Section, StatusChip } from '../ui.js';
import { cls, feedback, go, html, num, pct, timeAgo, toast, useState, useStore } from '../lib.js';

// ---- นับวันนี้: a few items a day, chosen by the PC, in the order of the slots -------------------------------------------
const open = (r) => !r.done && !r.waiting && !countSession.find(r.key);

function walk(rows, at, passed, reload) { // one item after the other; the next one opens by itself
  const next = (from) => {
    const i = rows.findIndex((r, k) => k >= from && !passed.has(r.key) && open(r));
    if (i < 0) {
      feedback.ok();
      toast('นับครบตามรายการแล้ว', 'ok', 3200);
      reload();
      return;
    }
    walk(rows, i, passed, reload);
  };
  const r = rows[at];
  const on = () => { passed.add(r.key); reload(); setTimeout(() => next(at + 1), 260); };
  openCount(r, { step: { at: at + 1, of: rows.length, skip: on }, onDone: on });
}

function CountToday() {
  const state = useData('counttoday');
  const d = state.data;
  if (!d || !d.total) return null;
  const left = d.rows.filter(open);
  const rows = [...d.rows.filter((r) => !r.done), ...d.rows.filter((r) => r.done)];
  const start = (r) => walk(d.rows, d.rows.indexOf(r), new Set(), state.reload);
  return html`<${Section} title=${`นับวันนี้ (${d.done}/${d.today})`}>
    <${Card} className="count-today"><${Bar} value=${d.today ? d.done / d.today : 0} tone="ok" />
      <p class="muted small">ทั้งสโตร์นับแล้ว ${num(d.counted)} จาก ${num(d.total)} รายการ (${pct(d.counted / d.total)})${d.checked ? ` · ยอดตรง ${pct(d.right / d.checked)}` : ''}${d.days_left ? ` · ครบทุกรายการในอีก ~${num(d.days_left)} วัน` : ''}</p>
      ${left.length ? html`<${Button} size="xl" block icon="count" onClick=${() => start(left[0])}>${d.done ? 'นับต่อ' : 'เริ่มนับ'} – เดินตามช่อง (${left.length})</${Button}>`
    : html`<p class="done-line"><${Icon} name="check" size=${18} /> วันนี้ครบแล้ว</p>`}</${Card}>
    <div class="list">${rows.map((r) => html`<button class=${cls('item-row', r.done && 'counted')} onClick=${() => start(r)}>
      <span class="ir-main"><b>${r.code}</b><span>${r.name}</span>
        <small>${[r.location ? `📍 ${r.location}` : 'ไม่มีช่อง', r.done ? `โดย ${r.by || 'คอม'}` : r.why].filter(Boolean).join(' · ')}</small></span>
      <span class="ir-qty">${r.done ? html`<b>${num(r.counted)}</b><${Chip} tone=${r.diff ? (r.diff > 0 ? 'info' : 'bad') : 'ok'}>${r.diff ? `${r.diff > 0 ? '+' : ''}${num(r.diff)}` : 'ตรง'}</${Chip}>`
    : r.waiting ? html`<${Chip} tone="warn">รอยืนยัน</${Chip}>` : countSession.find(r.key) ? html`<${Chip} tone="info">ยังไม่ส่ง</${Chip}>`
      : html`<b>${num(r.on_hand)}</b><small>${r.unit || ''}</small>`}</span></button>`)}</div>
  </${Section}>`;
}

export function CountScreen() {
  useStore((s) => s.countN);
  const session = countSession.get();
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const mine = useData('mine');
  const lines = session.lines;
  const diff = lines.filter((l) => l.counted !== l.system).length;
  const send = async () => {
    setBusy(true);
    try {
      const ans = await api.change('count', { lines: lines.map(({ code, counted, location, method }) => ({ code, counted, location, method })), note }, 'ผลนับสต็อก');
      countSession.clear();
      feedback.ok();
      toast(ans.queued ? 'เก็บผลนับไว้ ส่งให้เมื่อเชื่อมต่อได้' : 'ส่งผลนับแล้ว – รอสโตร์ยืนยันที่คอม', 'ok', 3600);
      mine.reload();
    } catch (e) {
      feedback.error();
      toast(e.message, 'bad', 4500);
    } finally {
      setBusy(false);
    }
  };
  return html`<${Page} title="นับสต็อก" sub="ส่องป้ายด้วย AR · แตะนับจากภาพ · ส่งให้สโตร์ยืนยัน" backTo="stock">
    <${CountToday} />
    <div class="count-actions">
      <${Button} size="lg" icon="scan" onClick=${() => go('scan?mode=count')}>สแกนนับด้วย AR</${Button}>
      <${Button} size="lg" kind="secondary" icon="search" onClick=${() => go('stock')}>ค้นหารายการ</${Button}>
    </div>
    <${Section} title=${`รายการที่นับไว้ ยังไม่ส่ง (${lines.length})`} action=${lines.length ? html`<button class="link danger" onClick=${() => { if (confirm('ล้างรายการนับทั้งหมด?')) countSession.clear(); }}>ล้าง</button>` : null}>
      ${lines.length ? html`<div class="list">${lines.map((l) => {
        const d = l.counted - l.system;
        return html`<div class="count-row">
          <button class="cr-main" onClick=${() => openCount({ key: l.key, code: l.code, name: l.name, unit: l.unit, on_hand: l.system, location: l.location }, { value: l.counted })}>
            <b>${l.code}</b><span>${l.name}</span><small>${l.location ? `📍 ${l.location} · ` : ''}${l.method === 'tap' ? 'นับจากภาพ' : l.method === 'auto' ? 'นับอัตโนมัติ' : l.method === 'ar' ? 'AR' : 'กรอกเอง'} · ${timeAgo(l.at)}</small></button>
          <div class="cr-qty"><b>${num(l.counted)}</b><small>ระบบ ${num(l.system)}</small>
            <${Chip} tone=${d ? (d > 0 ? 'info' : 'bad') : 'ok'}>${d ? `${d > 0 ? '+' : ''}${num(d)}` : 'ตรง'}</${Chip}></div>
          <button class="icon-btn" aria-label="ลบ" onClick=${() => countSession.remove(l.key)}><${Icon} name="trash" size=${18} /></button>
        </div>`;
      })}</div>
      <textarea class="input" rows="2" placeholder="หมายเหตุ เช่น นับชั้นวาง P-POST ทั้งแถว" value=${note} onInput=${(e) => setNote(e.target.value)}></textarea>
      <${Button} size="xl" block icon="send" disabled=${busy} onClick=${send}>ส่งผลนับ ${lines.length} รายการ${diff ? ` (ไม่ตรง ${diff})` : ''}</${Button}>`
    : html`<${Empty} icon="count" title="ยังไม่มีรายการนับ" text="กด สแกนนับด้วย AR แล้วส่องป้าย QR ที่ชั้นวาง แตะการ์ดของป้ายเพื่อใส่จำนวน – ยืนยันแล้วบันทึกทันที หรือเก็บไว้ในรายการนี้แล้วส่งพร้อมกัน" />`}
    </${Section}>
    ${mine.data && mine.data.length ? html`<${Section} title="ที่ส่งไปแล้ว">${mine.data.slice(0, 10).map((s) => html`<${Card} className="mini-card">
      <${Icon} name=${s.kind === 'pick' ? 'pick' : s.kind === 'count' ? 'count' : 'alert'} size=${18} />
      <span class="grow"><b>${s.kind_name}</b> ${s.summary}<small class="muted">${timeAgo(s.created)}${s.doc_no ? ` · ${s.doc_no}` : ''}</small></span>
      <${StatusChip} status=${s.status} /></${Card}>`)}</${Section}>` : null}
  </${Page}>`;
}
