// แดชบอร์ดสโตร์: how the store is doing - the same numbers as on the PC (core/store_board.py). A tile, a bar or a month opens
// the list behind it. Numbers of items and pieces only, no money anywhere.
import { useData } from '../api.js';
import { Icon } from '../icons.js';
import { Card, Chip, Empty, Loader, Page, Section, Seg } from '../ui.js';
import { SearchBox } from '../voice.js';
import { cls, go, html, num, toast, useEffect, useState } from '../lib.js';

const list = (kind, which = '') => go(`board/${kind}${which ? `?which=${which}` : ''}`);
const PLACES = { low: 'today?show=low', count: 'count', po: 'today?show=po' };

export function BoardScreen() {
  const state = useData('board');
  return html`<${Page} title="แดชบอร์ดสโตร์" sub="แตะตัวเลขหรือแท่งกราฟ เพื่อดูรายการ" backTo="home">
    <${Loader} state=${state} rows=${6}>${(d) => (d.has_stock ? html`
      <div class="board-tiles">${d.tiles.map((t) => html`<button class=${`board-tile t-${t.tone}`} data-key=${t.key}
        onClick=${() => (t.go === 'list' ? list(t.key) : go(PLACES[t.go]))}><b>${typeof t.value === 'number' ? num(t.value) : t.value}</b><span>${t.title}</span><small>${t.sub}</small></button>`)}</div>
      <div class="board-cols">
      <${Section} title="เคลื่อนไหวครั้งสุดท้ายเมื่อไร"><${Card}>${d.dated ? html`<${Still} rows=${d.still} />` : html`<p class="muted small">ยังไม่มีวันที่เคลื่อนไหว</p>`}</${Card}></${Section}>
      <${Section} title="ของเข้า / ออก แต่ละเดือน"><${Card}>${d.moved ? html`<${Months} rows=${d.months} />` : html`<p class="muted small">ยังไม่มีการรับหรือเบิกใน 12 เดือนนี้</p>`}</${Card}></${Section}>
      </div>
      <${Section} title="ของที่ใช้บ่อย" action=${d.used.length ? html`<button class="link" onClick=${() => list('used')}>ดูทั้งหมด</button>` : null}>
        ${d.used.length ? html`<div class="list">${d.used.map((r) => html`<${ItemRow} kind="used" r=${r} />`)}</div>` : html`<p class="muted small">ยังไม่มีการเบิกให้นับ</p>`}</${Section}>
      <p class="muted small">${d.source}</p>`
    : html`<${Empty} icon="box" title="ยังไม่มีข้อมูลสต็อก" text="นำเข้าไฟล์สต็อกที่คอมก่อน: สโตร์ → นำเข้าไฟล์สต็อก" />`)}</${Loader}>
  </${Page}>`;
}

// how many items, by the time since their last movement; one hue, the number at the end of each bar
function Still({ rows }) {
  const most = Math.max(1, ...rows.map((r) => r.count));
  return html`<div class="hbars">${rows.map((r) => html`<button class="hbar" disabled=${!r.count} onClick=${() => list('still', r.key)} aria-label=${`${r.title} ${num(r.count)} รายการ`}>
    <span class="hb-name">${r.title}</span><span class="hb-track"><i style=${`width:${(100 * r.count) / most}%`}></i><b>${num(r.count)}</b></span></button>`)}</div>`;
}

function top(value) { // a round number for the line at the top
  const p = 10 ** Math.floor(Math.log10(Math.max(1, value)));
  return [1, 2, 4, 5, 6, 8, 10].map((k) => k * p).find((x) => x >= value);
}

// items whose balance went up / down in each month: tap a month to read it, and to open its list
function Months({ rows }) {
  const [at, setAt] = useState(rows.length - 1);
  const high = top(Math.max(1, ...rows.map((m) => Math.max(m.plus, m.less))));
  const m = rows[Math.min(at, rows.length - 1)];
  const h = (v) => `height:${v ? Math.max(1.5, (100 * v) / high) : 0}%`;
  return html`<div class="legend"><span><i class="plus"></i>ยอดเพิ่ม</span><span><i class="less"></i>ยอดลด</span><small>รายการ</small></div>
    <div class="months"><span class="grid hi"><small>${num(high)}</small></span><span class="grid"><small>${num(high / 2)}</small></span>
      ${rows.map((x, i) => html`<button class=${cls('month', i === at && 'on')} aria-pressed=${i === at} aria-label=${`${x.title} เพิ่ม ${x.plus} ลด ${x.less}`} onClick=${() => setAt(i)}>
        <span class="cols"><i class="plus" style=${h(x.plus)}></i><i class="less" style=${h(x.less)}></i></span><small>${x.label.replace(/\./g, '')}</small></button>`)}</div>
    <button class="month-read" disabled=${!(m.plus || m.less)} onClick=${() => list('month', m.month)}><span><b>${m.title}</b> เพิ่ม ${num(m.plus)} · ลด ${num(m.less)} รายการ</span>
      ${m.plus || m.less ? html`<span class="link">ดูรายการ</span>` : null}</button>`;
}

const HEAD = { // title, what to do with it
  stock: ['มีของในสต็อก', 'ค้างนานที่สุดก่อน'], still: ['ไม่เคลื่อนไหว', 'ใช้กับงานอื่น คืนร้าน หรือเลิกสั่ง'], minus: ['ยอดติดลบ', 'นับของจริง แล้วปรับยอด'],
  used: ['ของที่ใช้บ่อย', 'วางใกล้มือ และตั้ง Min ให้พอ'], month: ['ยอดเปลี่ยนรายเดือน', 'รับเท่ากับเบิกในเดือนเดียวกัน จะไม่ขึ้น'],
};

export function BoardListScreen({ route }) {
  const kind = route.parts[1] || 'stock';
  const [which, setWhich] = useState(route.params.which || (kind === 'minus' ? 'real' : ''));
  const [typed, setTyped] = useState('');
  const [q, setQ] = useState('');
  useEffect(() => { const t = setTimeout(() => setQ(typed.trim()), 250); return () => clearTimeout(t); }, [typed]);
  const state = useData('boardlist', { kind, which, q });
  return html`<${Page} title=${(HEAD[kind] || HEAD.stock)[0]} sub=${(HEAD[kind] || HEAD.stock)[1]} backTo="board">
    <${SearchBox} value=${typed} onText=${setTyped} placeholder="รหัส / ชื่อ / ช่องเก็บ" />
    ${kind === 'minus' ? html`<${Seg} options=${[['real', 'เคยรับเข้า – ควรนับ'], ['never', 'ไม่เคยรับเข้า']]} value=${which} onChange=${setWhich} className="small" />` : null}
    <${Loader} state=${state} rows=${6}>${(d) => (d.rows.length ? html`<p class="muted small">${d.title} · ${num(d.count)} รายการ</p>
      <div class="list">${d.rows.map((r) => html`<${ItemRow} kind=${kind} r=${r} />`)}</div>
      ${d.count > d.rows.length ? html`<p class="muted small">แสดง ${d.rows.length} จาก ${num(d.count)} รายการ – ค้นหา หรือดูทั้งหมดที่คอม</p>` : null}`
    : html`<${Empty} icon="search" title=${q ? 'ไม่พบรายการ' : 'ไม่มีรายการ'} />`)}</${Loader}>
  </${Page}>`;
}

const ago = (r) => (r.days === null ? 'ไม่มีวันที่เคลื่อนไหว' : r.days < 1 ? 'เคลื่อนไหววันนี้' : `เคลื่อนไหวล่าสุด ${r.last} · ${num(r.days)} วัน`);

function ItemRow({ kind, r }) {
  const small = {
    used: `เบิก ${r.used_months} จาก 12 เดือน · เดือนละ ${num(r.per_month)}`,
    minus: r.minus,
    month: [r.plus ? `เพิ่ม ${num(r.plus)}` : '', r.less ? `ลด ${num(r.less)}` : ''].filter(Boolean).join(' · '),
  }[kind] || ago(r);
  const open = () => (r.known ? go(`stock/item/${encodeURIComponent(r.code)}`) : toast('รหัสนี้อยู่ใน Express แต่ยังไม่มีในสต็อกของโปรแกรม', 'info', 3600));
  return html`<button class="item-row" onClick=${open}><span class="ir-main"><b>${r.code}</b><span>${r.name}</span>
      <small>${[r.location ? `📍 ${r.location}` : '', small].filter(Boolean).join(' · ')}</small></span>
    <span class="ir-qty"><b class=${r.on_hand < 0 ? 'bad' : ''}>${num(r.on_hand)}</b><small>${r.unit || ''}</small>
      ${kind === 'used' && r.cover !== null && r.cover < 1 ? html`<${Chip} tone="warn">ไม่ถึงเดือน</${Chip}>` : null}</span></button>`;
}

export function BoardLink() {
  return html`<button class="board-link" onClick=${() => go('board')}><span class="td-ic"><${Icon} name="chart" size=${20} /></span>
    <span class="grow"><b>แดชบอร์ดสโตร์</b><small>ของเข้า/ออก · ของค้างนาน · ใช้บ่อย · ยอดติดลบ</small></span><${Icon} name="chev" className="chev" /></button>`;
}
