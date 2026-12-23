// ใบสั่งซื้อที่ของยังมาไม่ครบ (PO of Express): what is coming, what is late, and receiving at the door what really came.
// No prices here. The receipt is an RR request that names the PO - confirmed like every other one.
import { api, useData } from '../api.js';
import { Icon } from '../icons.js';
import { openConfirm } from './today.js';
import { Bar, Button, Card, Chip, Empty, KV, Loader, Page, Section, Seg, Stepper } from '../ui.js';
import { feedback, go, html, num, pct, store, toast, useEffect, useState } from '../lib.js';

export const sees = () => ['store', 'planner'].includes((store.state.device || {}).role);
const when = (o) => (o.late ? `เลยกำหนด · ค้างมา ${o.days} วัน` : o.old ? `ค้างมา ${num(o.days)} วัน` : o.expected ? `ภายใน ${o.expected}` : `สั่งมา ${o.days} วัน`);

export function OrderRow({ o }) {
  return html`<button class="item-row" onClick=${() => go(`orders/${encodeURIComponent(o.no)}`)}>
    <span class="td-ic"><${Icon} name="cart" size=${20} /></span>
    <span class="ir-main"><b>${o.no}</b><span>${o.vendor}</span>
      <small>${o.codes.join(', ')}${o.left > 3 ? ` และอีก ${o.left - 3}` : ''}</small></span>
    <span class="ir-qty">${o.is_open ? html`<b>${pct(o.came)}</b><small>มาแล้ว</small>` : null}
      <${Chip} tone=${!o.is_open ? 'muted' : o.late ? 'bad' : o.old ? 'muted' : 'info'}>${o.is_open ? when(o) : o.status}</${Chip}></span></button>`;
}

export function OrdersScreen({ route }) {
  const [typed, setTyped] = useState(route.params.q || '');
  const [q, setQ] = useState(typed);
  const [old, setOld] = useState(route.params.old || '');
  useEffect(() => { const t = setTimeout(() => setQ(typed.trim()), 250); return () => clearTimeout(t); }, [typed]);
  const state = useData('orders', { q, old });
  return html`<${Page} title="ใบสั่งซื้อ (PO)" sub="ของที่สั่งไว้ ยังมาไม่ครบ" backTo="today">
    <div class="search"><${Icon} name="search" size=${20} />
      <input type="search" placeholder="เลขที่ PO / ร้าน / รหัส / ชื่อสินค้า" value=${typed} onInput=${(e) => setTyped(e.target.value)} /></div>
    <${Loader} state=${state} rows=${6}>${(d) => html`
      <${Seg} options=${[['', 'กำลังมา'], ['1', 'ค้างนานเกิน 90 วัน', d.old]]} value=${old} onChange=${setOld} className="small" />
      ${d.orders.length ? html`<p class="muted small">${num(d.count)} ใบ${d.late ? ` · เลยกำหนด ${num(d.late)}` : ''}${d.asked && !old ? ` · ขอซื้อ รอออก PO ${num(d.asked)}` : ''}</p>
        <div class="list">${d.orders.map((o) => html`<${OrderRow} o=${o} />`)}</div>
        ${d.count > d.orders.length ? html`<p class="muted small">แสดง ${d.orders.length} จาก ${num(d.count)} ใบ – พิมพ์ค้นหาเพื่อหาใบที่ต้องการ</p>` : null}`
      : html`<${Empty} icon="cart" title=${q ? 'ไม่พบใบที่ค้นหา' : 'ไม่มีของค้างรับ'} text=${d.source ? '' : 'ยังไม่ได้ตั้งโฟลเดอร์ข้อมูล Express ที่คอม: สโตร์ → ใบสั่งซื้อ (PO)'} />`}
      ${old ? html`<p class="muted small">ใบเก่าที่ Express ยังไม่ปิด – ส่วนใหญ่รับหรือยกเลิกไปแล้ว ปิดใบได้ที่ Express</p>` : null}
      ${d.source ? html`<p class="muted small">${d.source}</p>` : null}`}</${Loader}>
  </${Page}>`;
}

export function OrderScreen({ route }) {
  const no = decodeURIComponent(route.parts[1] || '');
  const state = useData('order', { no });
  return html`<${Page} title=${no} sub="ใบสั่งซื้อ" backTo="orders">
    <${Loader} state=${state} rows=${6}>${(o) => html`
      <${Card}><div class="row-between"><b>${o.vendor}</b><${Chip} tone=${!o.is_open ? 'ok' : o.late ? 'bad' : 'info'}>${o.status}</${Chip}></div>
        <${KV} items=${[['วันที่สั่ง', o.date], ['ใบขอซื้อ', o.pr_no], ['อ้างอิง', o.ref], ['กำหนด', o.is_open ? when(o) : ''],
          ['ร้านนี้ปกติ', o.is_open && o.usual ? `${num(o.usual)} วัน` : '']]} />
        ${o.express || o.came ? html`<${Bar} value=${o.came} tone=${o.late ? 'bad' : 'ok'} />` : null}</${Card}>
      ${o.waiting.length ? html`<p class="warn-box"><${Icon} name="info" size=${18} /><span>มีใบรับของใบนี้รอยืนยันอยู่แล้ว: ${o.waiting.join(', ')}</span></p>` : null}
      <${Receive} o=${o} key=${o.items.map((x) => x.left).join('/')} reload=${state.reload} />`}</${Loader}>
  </${Page}>`;
}

function Receive({ o, reload }) {
  const [qty, setQty] = useState({});
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const may = o.is_open && (store.state.device || {}).role !== 'viewer';
  const open = o.items.filter((x) => x.left > 0);
  const full = open.filter((x) => x.code);
  const lines = o.items.filter((x) => qty[x.index] > 0).map((x) => ({ index: x.index, code: x.code, qty: qty[x.index] }));
  const more = o.items.filter((x) => qty[x.index] > x.left).length;
  const send = async () => {
    setBusy(true);
    try {
      const ans = await api.change('receivepo', { no: o.no, lines, note }, `รับของ ${o.no}`);
      feedback.ok();
      if (!ans.queued) toast('ส่งใบรับของแล้ว – รอยืนยัน', 'ok');
      setQty({});
      reload();
      if (!ans.queued && (store.state.device || {}).can_confirm) openConfirm(ans.id, reload);
    } catch (e) {
      feedback.error();
      toast(e.message, 'bad', 4600);
      reload();
    } finally {
      setBusy(false);
    }
  };
  return html`<${Section} title=${`รายการ (${o.items.length})`}
      action=${may && full.length ? html`<button class="link" onClick=${() => { feedback.tick(); setQty(Object.fromEntries(full.map((x) => [x.index, x.left]))); }}>มาครบทุกรายการ</button>` : null}>
    ${o.items.map((x) => html`<${Card} className="doc-line">
      <div class="row-between"><div><b>${x.code || 'ไม่มีรหัสสินค้า'}</b><div class="muted small">${x.name}</div></div>
        <div class="ir-qty">${x.left > 0 ? html`<b>${num(x.left)}</b><small>ค้างรับ ${x.unit || ''}</small>` : html`<${Chip} tone="ok" icon="check">ครบแล้ว</${Chip}>`}</div></div>
      <p class="muted small">สั่ง ${num(x.ordered)} · รับแล้ว ${num(x.received)}${x.known ? '' : ' · ยังไม่มีในสต็อก'}</p>
      ${may && x.left > 0 ? x.code ? html`<div class="po-qty"><${Stepper} value=${qty[x.index] || 0} onChange=${(v) => setQty({ ...qty, [x.index]: v })} />
          <button class="chip tap" onClick=${() => { feedback.tick(); setQty({ ...qty, [x.index]: x.left }); }}>ครบ</button></div>`
    : html`<p class="muted small">บรรทัดนี้ไม่มีรหัส – รับที่คอม</p>` : null}</${Card}>`)}
    ${may ? html`${more ? html`<p class="warn-box"><${Icon} name="alert" size=${18} /><span>มี ${more} รายการที่มามากกว่าที่ค้าง – ระบบจะหมายเหตุให้ว่าเกิน PO</span></p>` : null}
      <textarea class="input" rows="2" placeholder="หมายเหตุ เช่น เลขที่ใบส่งของ / ของชำรุด" value=${note} onInput=${(e) => setNote(e.target.value)}></textarea>
      <${Button} size="xl" block icon="box" disabled=${busy || !lines.length} onClick=${send}>${lines.length ? `ส่งใบรับของ ${lines.length} รายการ` : 'ใส่จำนวนที่นับได้จริงก่อน'}</${Button}>` : null}
  </${Section}>`;
}
