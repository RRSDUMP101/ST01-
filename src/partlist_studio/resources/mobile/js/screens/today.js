// งานวันนี้ของสโตร์: all that waits for the store on one page, and confirming what other phones sent (only a phone that
// was given that right on the PC).
import { api, useData } from '../api.js';
import { Icon } from '../icons.js';
import { Button, Card, Chip, Loader, Page, Section, StatusChip } from '../ui.js';
import { canPlace, openPlace } from '../place.js';
import { BoardLink } from './board.js';
import { cls, feedback, go, html, num, openSheet, pct, store, timeAgo, toast, uid, useEffect, useState, useStore } from '../lib.js';
import { openCount } from '../sheets.js';

const ICONS = { confirm: 'check', pick: 'pick', receive: 'box', count: 'count', draft: 'edit', low: 'alert', po: 'cart', place: 'tag', express: 'send' };
const SHORT = { confirm: 'รอยืนยัน', pick: 'รอหยิบ', receive: 'รอรับเข้า', count: 'นับวันนี้', draft: 'ร่าง', low: 'ขาด / สั่งซื้อ', po: 'รอของมา', place: 'ไม่มีช่อง', express: 'รอคีย์' };
const FEW = 5;
const ALL = { count: 'count', po: 'orders' }; // these have a page of their own

export function TodayScreen({ route }) {
  const state = useData('today');
  const device = useStore((s) => s.device) || {};
  const [open, setOpen] = useState(() => new Set(route.params.show ? [route.params.show] : []));
  const jump = (key) => {
    const el = document.getElementById(`td-${key}`);
    if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
  };
  useEffect(() => { if (state.data && route.params.show) setTimeout(() => jump(route.params.show), 60); }, [!!state.data, route.params.show]);
  return html`<${Page} title="งานวันนี้ของสโตร์" sub=${device.can_confirm ? 'เครื่องนี้ยืนยันใบเบิก / รับได้' : 'ของที่รอสโตร์ทำ'} backTo="home">
    <${Loader} state=${state} rows=${6}>${(d) => html`
      <div class="today-tiles">${d.sections.map((s) => html`<button class=${cls('today-tile', s.count ? `t-${s.tone}` : 'none')} onClick=${() => jump(s.key)}>
        <b>${num(s.count)}</b><span>${SHORT[s.key]}</span></button>`)}</div>
      ${d.sections.map((s) => {
        const all = open.has(s.key);
        const rows = all ? s.rows : s.rows.slice(0, FEW);
        return html`<div id=${`td-${s.key}`} class="today-sec"><${Section} title=${`${s.title} (${num(s.count)})`}
          action=${ALL[s.key] && s.count ? html`<button class="link" onClick=${() => go(ALL[s.key])}>${s.key === 'count' ? 'เริ่มนับ' : 'ดูทั้งหมด'}</button>` : s.rows.length > FEW ? html`<button class="link" onClick=${() => setOpen((o) => { const n = new Set(o); if (all) n.delete(s.key); else n.add(s.key); return n; })}>${all ? 'ย่อ' : 'ดูทั้งหมด'}</button>` : null}>
          ${rows.length ? html`<div class="list">${rows.map((r) => html`<${Row} kind=${s.key} r=${r} reload=${state.reload} />`)}</div>`
        : html`<p class="muted small today-none"><${Icon} name="check" size=${16} /> ${s.empty}</p>`}
          ${all && s.count > s.rows.length ? html`<p class="muted small">แสดง ${s.rows.length} จาก ${num(s.count)} รายการ – ดูทั้งหมดที่คอม</p>` : null}
        </${Section}></div>`;
      })}
      <${BoardLink} />`}</${Loader}>
  </${Page}>`;
}

function Row({ kind, r, reload }) {
  const line = (onClick, title, sub, small, right) => html`<button class="item-row" onClick=${onClick}>
    <span class="td-ic"><${Icon} name=${ICONS[kind]} size=${20} /></span>
    <span class="ir-main"><b>${title}</b>${sub ? html`<span>${sub}</span>` : null}<small>${small}</small></span>
    <span class="ir-qty">${right}</span></button>`;
  const item = () => go(`stock/item/${encodeURIComponent(r.code)}`);
  switch (kind) {
    case 'confirm': return line(() => openConfirm(r.id, reload), r.summary, '', `${r.by} · ${timeAgo(r.created)}`,
      html`<${Chip} tone=${r.phone_ok ? 'warn' : 'muted'}>${r.phone_ok ? 'รอยืนยัน' : 'บัญชี · ที่คอม'}</${Chip}>`);
    case 'pick': return line(() => go(`pick/job/${encodeURIComponent(r.job_no)}`), r.job_no, r.title,
      [r.sub, r.due_text ? `ส่ง ${r.due_text}` : ''].filter(Boolean).join(' · '),
      html`<b>${num(r.pieces)}</b><small>ชิ้น · ${r.ready}/${r.lines} รายการ</small>${r.overdue ? html`<${Chip} tone="bad">เลยกำหนด</${Chip}>` : null}`);
    case 'receive': return line(() => openReceive(r, reload), r.job_no, r.title,
      r.codes.slice(0, 3).map((c) => c.code).join(', ') + (r.lines > 3 ? ` และอีก ${r.lines - 3}` : ''), html`<b>${num(r.pieces)}</b><small>ชิ้น · ${r.lines} รายการ</small>`);
    case 'count': return line(() => openCount(r, { onSaved: reload }), r.code, r.name,
      [r.location ? `📍 ${r.location}` : '', r.waiting ? 'ส่งยอดแล้ว รอยืนยัน' : r.why].filter(Boolean).join(' · '), html`<b>${num(r.on_hand)}</b><small>${r.unit || ''}</small>`);
    case 'po': return line(r.is_open ? () => go(`orders/${encodeURIComponent(r.no)}`) : () => toast('ใบขอซื้อนี้ยังไม่ออก PO – จัดซื้อทำต่อที่คอม', 'info', 3600), r.no, r.vendor,
      r.codes.join(', ') + (r.left > 3 ? ` และอีก ${r.left - 3}` : ''), r.is_open ? html`<b>${pct(r.came)}</b><small>มาแล้ว</small>
        <${Chip} tone=${r.late ? 'bad' : 'info'}>${r.late ? `เลยกำหนด · ${r.days} วัน` : r.expected ? `ภายใน ${r.expected}` : `${r.days} วัน`}</${Chip}>` : html`<${Chip} tone="warn">รอออก PO</${Chip}>`);
    case 'low': return line(item, r.code, r.name, (r.why === 'งานขาด' ? `${r.jobs.join(', ')}` : `Min ${num(r.min)}`) + (r.ordered ? ` · ${r.ordered}` : ''),
      html`<${Chip} tone=${r.why === 'งานขาด' ? 'bad' : 'warn'}>${r.why === 'งานขาด' ? `ขาด ${num(r.need)}` : `สั่ง ${num(r.need)}`}</${Chip}><small>${r.free === r.on_hand ? 'เหลือ' : 'ใช้ได้'} ${num(r.free)} ${r.unit || ''}</small>`);
    case 'place': return line(canPlace() ? () => openPlace(r, reload) : item, r.code, r.name, canPlace() ? 'แตะเพื่อตั้งตำแหน่ง' : 'ยังไม่มีตำแหน่ง',
      html`<b>${num(r.on_hand)}</b><small>${r.unit || ''}</small>`);
    default: return line(() => go(`docs/${encodeURIComponent(r.doc_no)}`), r.doc_no, `${r.type_name}${r.job ? ` · ${r.job}` : ''}`,
      `${r.date} · ${r.lines} รายการ`, kind === 'draft' ? html`<${StatusChip} status="ร่าง" />` : html`<${Chip}>รอคีย์</${Chip}>`);
  }
}

// ---- finished pieces: ask to receive them (FR) -----------------------------------------------------------------------
function openReceive(r, onDone) {
  openSheet((close) => html`<${ReceiveSheet} r=${r} close=${close} onDone=${onDone} />`, { title: `รับชิ้นงานเข้า · ${r.job_no}` });
}

function ReceiveSheet({ r, close, onDone }) {
  const [busy, setBusy] = useState(false);
  const job = useData('job', { no: r.job_no });
  const viewer = (store.state.device || {}).role === 'viewer';
  const send = async (lines) => {
    setBusy(true);
    try {
      const ans = await api.change('stockdoc', { doc_type: 'FR', job_no: r.job_no, note: 'รับชิ้นงานที่ผลิตเสร็จ', lines }, `รับชิ้นงาน ${r.job_no}`);
      feedback.ok();
      if (!ans.queued) toast('ส่งใบรับเข้าแล้ว – รอยืนยัน', 'ok');
      close();
      if (onDone) onDone();
      if (!ans.queued && (store.state.device || {}).can_confirm) setTimeout(() => openConfirm(ans.id, onDone), 220);
    } catch (e) {
      feedback.error();
      toast(e.message, 'bad', 4200);
    } finally {
      setBusy(false);
    }
  };
  return html`<div class="rec"><${Loader} state=${job} rows=${3}>${(j) => {
    const left = j.parts.filter((p) => p.finished - p.received > 0).map((p) => ({ code: p.code, name: p.name, unit: p.unit, qty: p.finished - p.received }));
    return html`<div class="list">${left.map((p) => html`<div class="item-row"><span class="ir-main"><b>${p.code}</b><span>${p.name}</span></span>
        <span class="ir-qty"><b>${num(p.qty)}</b><small>${p.unit || 'ชิ้น'}</small></span></div>`)}</div>
      ${r.waiting ? html`<p class="warn-box">มีใบรับเข้าของงานนี้รอยืนยันอยู่แล้ว</p>` : null}
      <${Button} size="xl" block icon="box" disabled=${busy || viewer || !left.length || r.waiting} onClick=${() => send(left.map(({ code, qty }) => ({ code, qty })))}>รับเข้า ${left.length} รายการ</${Button}>`;
  }}</${Loader}></div>`;
}

// ---- one thing to confirm ----------------------------------------------------------------------------------------------
export function openConfirm(id, onDone) {
  openSheet((close) => html`<${ConfirmSheet} id=${id} close=${close} onDone=${onDone} />`, { title: 'ตรวจและยืนยัน' });
}

function ConfirmSheet({ id, close, onDone }) {
  const state = useData('inbox', { id });
  const [busy, setBusy] = useState(false);
  const [shortOk, setShortOk] = useState(false);
  const [refuse, setRefuse] = useState(false);
  const [reason, setReason] = useState('');
  const [rid] = useState(uid);
  const reasons = (store.state.hello || {}).reject_reasons || [];
  // not kept for later when the Wi-Fi is gone (api.change): stock changes only while the person looks at it
  const send = async (path, body, done) => {
    setBusy(true);
    try {
      const ans = await api.post(path, { id, ...body }, { rid: `${rid}-${path}-${shortOk ? 1 : 0}` });
      feedback.ok();
      toast(done(ans), 'ok', 3400);
      close();
      if (onDone) onDone();
    } catch (e) {
      feedback.error();
      toast(e.message, 'bad', 4600);
      state.reload();
    } finally {
      setBusy(false);
    }
  };
  return html`<div class="rec confirm-sheet"><${Loader} state=${state} rows=${4}>${(s) => html`
    <div class="rec-head"><div><div class="rec-name">${s.summary}</div>
      <div class="rec-sub">${s.by} · ${timeAgo(s.created)}${s.text ? ` · ${s.text}` : ''}</div></div><${StatusChip} status=${s.status} /></div>
    <div class="list">${s.items.map((r) => html`<div class=${cls('item-row', r.short && 'short')}>
      <span class="ir-main"><b>${r.code}</b><span>${r.name}</span>
        <small>${[r.location ? `📍 ${r.location}` : '', r.verified === true ? 'สแกนยืนยันแล้ว' : r.verified === false ? 'ไม่ได้สแกน' : '', r.note].filter(Boolean).join(' · ')}</small></span>
      <span class="ir-qty"><b class=${r.sign < 0 ? 'out' : 'in'}>${r.sign < 0 ? '−' : '+'}${num(r.qty)}</b>
        <small>${r.found ? `${num(r.now)} → ${num(r.after)}` : 'ไม่พบในสต็อก'} ${r.unit || ''}</small></span></div>`)}</div>
    ${!s.is_open ? html`<p class="muted">รายการนี้ปิดแล้ว${s.doc_no ? ` · เอกสาร ${s.doc_no}` : ''}${s.reason ? ` · ${s.reason}` : ''}</p>`
    : s.blocked ? html`<p class="warn-box"><${Icon} name="info" size=${18} /> ${s.blocked}</p>`
      : !s.can_confirm ? html`<p class="warn-box"><${Icon} name="info" size=${18} /> เครื่องนี้ดูได้อย่างเดียว – ให้ผู้ดูแลเปิดสิทธิ์ยืนยันที่คอม: มือถือ & AR → อุปกรณ์</p>`
        : refuse ? html`<div class="label-sm">เหตุผลที่ไม่ใช้</div>
          <div class="chips-row">${reasons.map((x) => html`<${Chip} active=${reason === x} tone="bad" onClick=${() => setReason(x)}>${x}</${Chip}>`)}</div>
          <input class="input" placeholder="หรือพิมพ์เหตุผล" value=${reasons.includes(reason) ? '' : reason} onInput=${(e) => setReason(e.target.value)} />
          <${Button} size="xl" block kind="danger" icon="close" disabled=${busy || !reason.trim()} onClick=${() => send('reject', { reason }, () => 'ปิดรายการแล้ว ไม่ทำเอกสาร')}>ไม่ใช้รายการนี้</${Button}>
          <button class="link" onClick=${() => setRefuse(false)}>กลับ</button>`
          : html`${s.short ? html`<label class="warn-box check"><input type="checkbox" checked=${shortOk} onChange=${(e) => setShortOk(e.target.checked)} />
              <span>คงเหลือไม่พอ ${s.short} รายการ ยอดจะติดลบ – ตรวจแล้ว ยืนยันต่อ</span></label>` : null}
          <${Button} size="xl" block kind="ok" icon="check" disabled=${busy || (s.short > 0 && !shortOk)}
            onClick=${() => send('confirm', { short_ok: shortOk }, (a) => `บันทึก ${a.doc_no} แล้ว – ยอดสต็อกเปลี่ยนแล้ว`)}>ยืนยัน บันทึกเอกสาร</${Button}>
          <button class="link danger" onClick=${() => setRefuse(true)}>ไม่ใช้รายการนี้…</button>`}`}</${Loader}></div>`;
}

// what to know first: parts a job lacks, items below their Min, orders that are late - tap one to go to it
export function AlertCard({ a }) {
  if (!a || !a.text) return null;
  const items = a.items.slice(0, 3);
  const late = a.late_orders.slice(0, items.length ? 2 : 4);
  return html`<div class="card alert-card">
    <button class="row-between" onClick=${() => go(`today?show=${a.short || a.low ? 'low' : 'po'}`)}>
      <b><${Icon} name="alert" size=${20} /><span>${a.text}</span></b><${Icon} name="chev" className="chev" /></button>
    ${items.map((r) => html`<button class="mini-row" onClick=${() => go(`stock/item/${encodeURIComponent(r.code)}`)}>
      <span><b>${r.code}</b><small>${r.name}${r.ordered ? ` · ${r.ordered}` : ''}</small></span>
      <${Chip} tone=${r.why === 'งานขาด' ? 'bad' : 'warn'}>${r.why === 'งานขาด' ? `งานขาด ${num(r.need)}` : `${r.free === r.on_hand ? 'เหลือ' : 'ใช้ได้'} ${num(r.free)} / Min ${num(r.min)}`}</${Chip}></button>`)}
    ${late.map((o) => html`<button class="mini-row" onClick=${() => go(`orders/${encodeURIComponent(o.no)}`)}>
      <span><b>${o.no}</b><small>${o.vendor} · ${o.codes.join(', ')}</small></span><${Chip} tone="bad">เลยกำหนด · ${o.days} วัน</${Chip}></button>`)}
  </div>`;
}

// the card on the home screen of the store
export function TodayCard() {
  const state = useData('today');
  const d = state.data;
  if (!d) return null;
  const n = Object.fromEntries(d.sections.map((s) => [s.key, s]));
  return html`<${Card} className="today-card" onClick=${() => go('today')}>
    <div class="row-between"><b>งานวันนี้ของสโตร์</b><${Icon} name="chev" className="chev" /></div>
    <div class="today-tiles four">${['confirm', 'pick', 'receive', 'count'].map((k) => html`<span class=${cls('today-tile', n[k].count ? `t-${n[k].tone}` : 'none')}>
      <b>${num(n[k].count)}</b><span>${SHORT[k]}</span></span>`)}</div></${Card}>`;
}
