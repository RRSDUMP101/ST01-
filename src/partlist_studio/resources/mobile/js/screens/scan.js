// The AR camera screen. Modes:
//   info   ส่องป้าย → the part, stock numbers, where it is kept; a job ticket → record the step
//   count  นับสต็อก: tap a label to count it, or count the pieces on a still picture
//   pick   หยิบของ: the slot of the part lights up, arrows from the labels around it, a wrong part sounds the alarm
//   find   นำทางไปที่ตำแหน่งของรหัสหนึ่ง (from the item page)
//   place  ตั้งตำแหน่งเก็บ: a slot, then the parts in it one after the other (or one part, then its slot)
//   pair   reads the pairing QR shown on the PC
import { api } from '../api.js';
import { countOnPicture, pick } from '../ar/autocount.js';
import { ARScanner } from '../ar/engine.js';
import { Icon } from '../icons.js';
import { countSession, lookAlike, pickSession } from '../sessions.js';
import { Added, canPlace, openFill, openPlace, placeItem } from '../place.js';
import { openCount, openRecord } from '../sheets.js';
import { Button, Chip, Seg, Stepper } from '../ui.js';
import { PartTabs, PartTabsLive } from '../photos.js';
import { hasVisual, loadOutline, PartVisual } from '../view3d.js';
import { codeFromText } from './pair.js';
import { StoreMap } from './pick.js';
import {
  back, cls, feedback, go, html, local, norm, num, openSheet, toast, unlockAudio, useEffect, useRef, useState, useStore,
} from '../lib.js';

const C = { ok: '#22C55E', bad: '#EF4444', warn: '#F59E0B', info: '#38BDF8', dim: '#94A3B8', navy: '#60A5FA' };

function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

export function ScanScreen({ route }) {
  const initial = route.params.mode || 'info';
  const [mode, setMode] = useState(initial);
  const [status, setStatus] = useState({ ready: false, error: '' });
  const [seen, setSeen] = useState([]); // resolved labels in view, newest first
  const [torch, setTorch] = useState(false);
  const [still, setStill] = useState(null);
  const [alarm, setAlarm] = useState(null);
  const [mapOpen, setMapOpen] = useState(false);
  const [run, setRun] = useState(0);
  const [map, setMap] = useState(null);
  const pickJob = useStore((s) => s.pickJob);
  const countN = useStore((s) => s.countN);
  const video = useRef(null);
  const canvas = useRef(null);
  const layer = useRef(null);
  const engine = useRef(null);
  const resolved = useRef(new Map());
  const pending = useRef(new Set());
  const modeRef = useRef(mode);
  const target = useRef(null); // pick / find: the line to go to
  const outlines = useRef(new Map());
  const verified = useRef(0);
  const warned = useRef(new Map());
  const [, force] = useState(0);
  const [placeLoc, setPlaceLoc] = useState(route.params.loc || ''); // place: the slot being filled
  const [placed, setPlaced] = useState([]);
  const placing = useRef({ loc: '', item: null, busy: false });
  placing.current.loc = placeLoc;
  modeRef.current = mode;

  // ---- what we are looking for -----------------------------------------------------------------------------
  const refreshTarget = async () => {
    if (modeRef.current === 'pick') {
      const line = pickSession.current();
      target.current = line ? { ...line, qty: line.pick_now } : null;
    } else if (modeRef.current === 'find' && route.params.code) {
      try {
        const it = await api.get('item', { code: route.params.code });
        target.current = { ...it, qty: 0, find: true };
      } catch (e) { toast(e.message, 'bad'); }
    } else {
      target.current = null;
      if (modeRef.current === 'place' && route.params.code && !placing.current.item) {
        try { placing.current.item = await api.get('item', { code: route.params.code }); } catch (e) { toast(e.message, 'bad'); }
      }
    }
    verified.current = 0;
    const t = target.current;
    if (t && t.has_outline && !outlines.current.has(t.key)) {
      loadOutline(t.outline_code || t.code).then((o) => { outlines.current.set(t.key, o.loops); }).catch(() => {});
    }
    force((n) => n + 1);
  };
  useEffect(() => { refreshTarget(); }, [mode, pickJob]);
  useEffect(() => { api.get('map').then(setMap).catch(() => {}); }, []);

  // ---- labels: ask the PC what each QR is (a few at a time) ----------------------------------------------------
  const resolveSoon = useRef(0);
  const askPC = () => {
    clearTimeout(resolveSoon.current);
    resolveSoon.current = setTimeout(async () => {
      const texts = [...pending.current].filter((t) => !resolved.current.has(t)).slice(0, 30);
      if (!texts.length) return;
      try {
        const ans = await api.post('resolve', { texts });
        for (const r of ans) {
          resolved.current.set(r.text, r);
          pending.current.delete(r.text);
        }
        updateSeen();
      } catch (e) {
        for (const t of texts) pending.current.delete(t);
      }
    }, 120);
  };

  const updateSeen = () => {
    const eng = engine.current;
    if (!eng) return;
    const list = [...eng.tracks.values()].map((t) => resolved.current.get(t.text)).filter(Boolean);
    setSeen(list);
  };

  const onChange = (tracks) => {
    for (const t of tracks) {
      if (modeRef.current === 'pair') {
        const code = codeFromText(t.text);
        if (code) {
          feedback.ok();
          engine.current && engine.current.stop();
          go(`pair?code=${encodeURIComponent(code)}`, true);
          return;
        }
      }
      if (modeRef.current !== 'pair' && !resolved.current.has(t.text) && !pending.current.has(t.text)) {
        pending.current.add(t.text);
        askPC();
      }
    }
    updateSeen();
  };

  // ---- per label: how it looks and the card beside it -----------------------------------------------------------
  const judge = (res) => {
    const t = target.current;
    if (!t || !res || !res.found) return null;
    const tkey = t.key;
    if (res.key && res.key === tkey) return { kind: 'target' };
    if (res.kind === 'location' && t.location && norm(res.location) === norm(t.location)) return { kind: 'target', place: true };
    if (res.key && res.key !== tkey) {
      const like = lookAlike(t.code, res.code);
      if (like) return { kind: 'alike', why: like };
    }
    const here = res.slot; const there = t.slot;
    if (here && there && here.rack && here.rack === there.rack && (here.column || here.level)) {
      let dx = there.column && here.column ? there.column - here.column : 0;
      const dy = there.level && here.level ? there.level - here.level : 0;
      if (!there.slots && there.on_map === false) dx = there.number && here.number ? there.number - here.number : dx;
      const words = [];
      if (dx) words.push(`${dx > 0 ? 'ขวา' : 'ซ้าย'} ${Math.abs(dx)} ช่อง`);
      if (dy) words.push(`${dy > 0 ? 'ขึ้น' : 'ลง'} ${Math.abs(dy)} ชั้น`);
      if (dx || dy) return { kind: 'near', dx, dy, text: words.join(' · ') };
    }
    return { kind: 'other' };
  };

  const look = (track) => {
    const res = resolved.current.get(track.text);
    const m = modeRef.current;
    if (!res) return { color: C.dim, dim: true };
    if (!res.found) return { color: C.dim, dim: true };
    if (m === 'pick' || m === 'find') {
      const j = judge(res);
      if (!j) return { color: C.dim, dim: true };
      if (j.kind === 'target') {
        verified.current = Date.now();
        const loops = outlines.current.get(target.current.key);
        return { color: C.ok, glow: true, pulse: true, target: true, loops: j.place ? null : loops };
      }
      if (j.kind === 'alike') return { color: C.bad, cross: true };
      if (j.kind === 'near') return { color: C.warn, arrow: { dx: j.dx, dy: j.dy } };
      return { color: C.dim, dim: true };
    }
    if (m === 'count') {
      const line = res.key ? countSession.find(res.key) || res.saved : null;
      return { color: line ? (line.counted === line.system ? C.ok : C.warn) : C.info, glow: !!line };
    }
    if (m === 'place') {
      const here = placing.current.loc;
      if (res.location && here && norm(res.location) === norm(here) && res.kind === 'location') return { color: C.ok, glow: true };
      if (res.kind === 'job') return { color: C.dim, dim: true };
      return { color: res.kind === 'location' ? C.info : here ? C.navy : C.dim, glow: res.kind === 'location' && !here, dim: res.kind !== 'location' && !here };
    }
    const st = (res.item || {}).status || (res.part || {}).status || '';
    if (res.kind === 'job') return { color: C.navy };
    if (res.kind === 'location') return { color: C.info, dim: true };
    return { color: /ขาด|หมด/.test(st) ? C.bad : /Min|ระหว่าง/.test(st) ? C.warn : C.ok };
  };

  const card = (track) => {
    const res = resolved.current.get(track.text);
    const m = modeRef.current;
    if (!res) return { html: '<span class="arc-wait">กำลังอ่าน…</span>', className: 'wait' };
    if (!res.found) return { html: `<span class="arc-sub">${esc(res.message || 'ไม่รู้จัก QR นี้')}</span>`, className: 'unknown' };
    if (m === 'pick' || m === 'find') {
      const j = judge(res);
      const t = target.current;
      if (!j) return null;
      if (j.kind === 'target') {
        const qty = t && t.qty ? `<b class="arc-big">หยิบ ${num(t.qty)} ${esc(t.unit || 'ชิ้น')}</b>` : '<b class="arc-big">อยู่ที่นี่</b>';
        return { html: `${qty}<span class="arc-title">${esc(t.code)}</span><span class="arc-sub">${esc(t.name || '')}</span>`, className: 'target' };
      }
      if (j.kind === 'alike') return { html: `<b class="arc-title">✖ ไม่ใช่ชิ้นนี้</b><span class="arc-sub">${esc(res.code)} – ${esc(j.why)}</span>`, className: 'bad' };
      if (j.kind === 'near') return { html: `<b class="arc-title">${esc(j.text)}</b><span class="arc-sub">ไปช่อง ${esc(t.location)}</span>`, className: 'near' };
      return { html: `<span class="arc-sub">${esc(res.location || res.code)}</span>`, className: 'dimmed' };
    }
    if (m === 'count') {
      if (res.kind === 'job') return { html: `<span class="arc-sub">ใบงาน ${esc(res.code)} – ใช้โหมดข้อมูล</span>`, className: 'dimmed' };
      if (res.kind === 'location') return { html: `<span class="arc-title">📍 ${esc(res.location)}</span><span class="arc-sub">${res.items.length} รายการในช่องนี้</span>`, className: 'dimmed' };
      const it = res.item || {};
      const line = countSession.find(res.key) || res.saved;
      const d = line ? line.counted - line.system : 0;
      return {
        html: `<span class="arc-title">${esc(res.code)}</span><span class="arc-sub">ระบบ ${num(it.on_hand)} ${esc(it.unit || '')}</span>${line
          ? `<b class="arc-count ${d ? 'diff' : 'same'}">${res.saved === line ? 'บันทึกแล้ว' : 'นับแล้ว'} ${num(line.counted)}${d ? ` (${d > 0 ? '+' : ''}${num(d)})` : ' ✓'}</b>`
          : '<span class="arc-cta">แตะเพื่อนับ</span>'}`,
        className: line ? 'counted' : 'tap',
      };
    }
    if (m === 'place') {
      const { loc, item } = placing.current;
      if (res.kind === 'location') {
        const on = loc && norm(loc) === norm(res.location);
        return { html: `<span class="arc-title">📍 ${esc(res.location)}</span><span class="arc-sub">${res.count ? `${res.count} รายการในช่องนี้` : 'ช่องว่าง'}</span>${on ? '' : `<span class="arc-cta">${item ? `แตะเพื่อวาง ${esc(item.code)}` : 'แตะเพื่อเลือกช่องนี้'}</span>`}`, className: on ? 'target' : 'loc tap' };
      }
      if (res.kind === 'job') return { html: '<span class="arc-sub">ใบงาน – ไม่ใช่ป้ายช่อง</span>', className: 'dimmed' };
      const now = (res.item || {}).moved_to || res.location || '';
      if (!loc || item) return { html: `<span class="arc-title">${esc(res.code)}</span>${now ? `<span class="arc-sub">📍 ${esc(now)}</span><span class="arc-cta">แตะเพื่อใช้ช่องนี้</span>` : '<span class="arc-sub">ป้ายนี้ไม่มีช่อง</span>'}`, className: now ? 'tap' : 'dimmed' };
      const done = norm(now) === norm(loc) || placedRef.current.has(res.key);
      return { html: `<span class="arc-title">${esc(res.code)}</span><span class="arc-sub">${esc(res.name)}</span>${done ? '<b class="arc-count same">อยู่ช่องนี้แล้ว ✓</b>' : `<span class="arc-cta">แตะเพื่อใส่ ${esc(loc)}</span>`}`, className: done ? 'counted' : 'tap' };
    }
    if (res.kind === 'job') {
      const p = res.part || {};
      return {
        html: `<span class="arc-title">${esc(res.job.job_no)} · ${esc(p.code)}</span><span class="arc-sub">${esc(p.name)}</span>
          <b class="arc-step">${esc(p.status_text)}</b><span class="arc-cta">แตะเพื่อบันทึก${p.next_step ? esc(p.next_step) : ''}</span>`,
        className: 'job tap',
      };
    }
    if (res.kind === 'location') {
      const s = res.slot || {};
      return { html: `<span class="arc-title">📍 ${esc(res.location)}</span><span class="arc-sub">${esc(s.where || s.rack || '')}${res.items.length ? ` · ${res.items.length} รายการ` : ''}</span>`, className: 'loc tap' };
    }
    const it = res.item || {};
    return {
      html: `<span class="arc-title">${esc(res.code)}</span><span class="arc-sub">${esc(res.name)}</span>
        <span class="arc-nums"><b>${num(it.on_hand)}</b> ${esc(it.unit || '')} · ใช้ได้ ${num(it.free)}${it.short ? ` · <em>ขาด ${num(it.short)}</em>` : ''}</span>
        ${res.location ? `<span class="arc-loc">📍 ${esc(res.location)}</span>` : ''}`,
      className: `item tap ${/ขาด|หมด/.test(it.status || '') ? 'bad' : ''}`,
    };
  };

  // ---- place: a slot, then the parts -------------------------------------------------------------------------------
  const placedRef = useRef(new Set());
  const addPlaced = (x) => {
    placedRef.current.add(norm(x.code));
    setPlaced((l) => [x, ...l.filter((y) => y.code !== x.code)]);
  };
  const tapPlace = async (res) => {
    const p = placing.current;
    if (p.busy || res.kind === 'job') return;
    const slot = res.kind === 'location' ? res.location : (!p.loc || p.item) ? ((res.item || {}).moved_to || res.location || '') : '';
    p.busy = true;
    try {
      if (p.item) { // one part from its own page: this is its slot
        if (!slot) return;
        const done = await placeItem(p.item, slot);
        if (done) go(`stock/item/${encodeURIComponent(p.item.code)}`, true);
      } else if (slot) {
        feedback.found();
        setPlaceLoc(slot);
      } else if (res.kind === 'item' && p.loc) {
        const done = await placeItem({ ...res.item, location: placedRef.current.has(res.key) ? p.loc : (res.item.moved_to || res.location) }, p.loc);
        if (done) addPlaced(done);
      }
    } finally {
      p.busy = false;
    }
  };

  // a count saved at once: its label shows the new balance
  const saved = (key) => (after) => {
    for (const r of resolved.current.values()) {
      if (r.key === key) { if (r.item) r.item.on_hand = after; r.saved = { counted: after, system: after }; }
    }
  };

  // ---- tapping a card -------------------------------------------------------------------------------------------
  const onTap = (track) => {
    unlockAudio();
    const res = resolved.current.get(track.text);
    const m = modeRef.current;
    if (res && !res.found && m === 'info' && res.sim) openSheet(() => html`<${UnknownSheet} res=${res} />`, { title: res.code });
    if (!res || !res.found) return;
    if (m === 'place') { tapPlace(res); return; }
    if (m === 'pick' || m === 'find') {
      const j = judge(res);
      if (j && j.kind === 'target') confirmPick(true);
      else if (j && j.kind === 'alike') raise(res, j.why);
      return;
    }
    if (m === 'count') {
      if (res.kind === 'item') openCount(res.item, { location: res.location, method: 'ar', onTapCount: () => freeze(res), visual: false, onSaved: saved(res.key) });
      return;
    }
    if (res.kind === 'job') openRecord({ ...res.part, job_title: res.job.title });
    else if (res.kind === 'item') openSheet(() => html`<${InfoSheet} res=${res} />`, { title: res.code });
    else if (res.kind === 'location') openSheet(() => html`<${LocationSheet} res=${res} />`, { title: `ตำแหน่ง ${res.location}` });
  };

  const raise = (res, why) => {
    feedback.error();
    setAlarm({ code: res.code, why, want: target.current ? target.current.code : '' });
    setTimeout(() => setAlarm(null), 3800);
  };

  // ---- pick: confirm, skip, next ------------------------------------------------------------------------------------
  const [qty, setQtyState] = useState(0);
  const qtyRef = useRef(0);
  const setQty = (v) => { qtyRef.current = v; setQtyState(v); };
  useEffect(() => { setQty(target.current && target.current.qty ? target.current.qty : 0); }, [target.current && target.current.index, target.current && target.current.key]);
  const inView = seen.some((r) => { const j = judge(r); return j && j.kind === 'target'; });
  const wrongInView = seen.find((r) => { const j = judge(r); return j && j.kind === 'alike'; });
  useEffect(() => {
    if (inView) feedback.found();
  }, [inView, target.current && target.current.index]);
  useEffect(() => {
    if (!wrongInView || inView) return;
    const last = warned.current.get(wrongInView.text) || 0;
    if (Date.now() - last > 6000) {
      warned.current.set(wrongInView.text, Date.now());
      feedback.warn();
    }
  }, [wrongInView && wrongInView.text, inView]);

  const confirmPick = (byScan) => {
    const t = target.current;
    if (!t) return;
    if (modeRef.current === 'find') {
      feedback.ok();
      toast(`พบ ${t.code} ที่ ${t.location}`, 'ok');
      return;
    }
    const ok = byScan || Date.now() - verified.current < 4000;
    if (!ok && !confirm('ยังไม่ได้สแกนยืนยันป้ายของชิ้นนี้ – บันทึกว่าหยิบแล้วหรือไม่?')) return;
    const n = qtyRef.current || t.qty;
    pickSession.pick(t.index, n, ok);
    feedback.ok();
    toast(`หยิบ ${t.code} ${num(n)} ${t.unit || 'ชิ้น'} ✓`, 'ok');
    refreshTarget();
  };
  const skip = () => {
    const t = target.current;
    if (!t) return;
    pickSession.skip(t.index);
    refreshTarget();
  };

  // ---- count by tapping a still picture ----------------------------------------------------------------------------
  const freeze = (res) => {
    if (!engine.current) return;
    const shot = engine.current.still();
    const items = [...resolved.current.values()].filter((r) => r.kind === 'item' && r.found && shot.tracks.some((t) => t.text === r.text))
      .map((r) => ({ ...r.item, location: r.location || r.item.location }));
    setStill({ ...shot, res, items });
  };

  // ---- camera on / off (off while a photo is taken: a phone gives the camera to one at a time) --------------------------
  const photo = useStore((s) => !!s.camera);
  useEffect(() => {
    if (photo) return undefined;
    let eng = null;
    let cancelled = false;
    const start = async () => {
      eng = new ARScanner({
        video: video.current, canvas: canvas.current, layer: layer.current, engine: local.get('engine', 'auto'),
        hd: !!local.get('hd', false), look, card, onTap, onChange,
        onStatus: (s) => setStatus((old) => ({ ...old, ...s })),
      });
      engine.current = eng;
      try {
        await eng.start();
        if (cancelled) eng.stop();
      } catch (e) {
        setStatus({ ready: false, error: e.message });
      }
    };
    start();
    const vis = () => { if (document.hidden && eng) { eng.stop(); setStatus({ ready: false, error: '', paused: true }); } };
    setStatus({ ready: false, error: '' });
    document.addEventListener('visibilitychange', vis);
    return () => {
      cancelled = true;
      document.removeEventListener('visibilitychange', vis);
      if (eng) eng.stop();
      engine.current = null;
    };
  }, [run, photo]);

  const t = target.current;
  const progress = mode === 'pick' ? (() => {
    const s = pickSession.get();
    if (!s) return null;
    const pos = t ? s.lines.findIndex((l) => l.index === t.index) + 1 : 0;
    return { done: Object.keys(s.picked).length, total: s.lines.length, pos };
  })() : null;
  const modes = [['info', 'ข้อมูล'], ['count', 'นับ', countN || ''], ['pick', 'หยิบ']];
  const changeMode = (m) => {
    if (m === 'pick' && !pickSession.get()) { toast('เลือกงานที่จะหยิบก่อน', 'info'); go('pick'); return; }
    setMode(m);
    history.replaceState(null, '', `#/scan?mode=${m}`);
  };
  const hereRack = (seen.find((r) => r.slot && r.slot.rack) || {}).slot;

  return html`<section class=${cls('ar-screen', `mode-${mode}`)}>
    <video ref=${video} class="ar-video" playsinline muted autoplay></video>
    <canvas ref=${canvas} class="ar-canvas"></canvas>
    <div ref=${layer} class="ar-layer"></div>
    <div class="ar-top">
      <button class="ar-btn" aria-label="กลับ" onClick=${() => back('home')}><${Icon} name="back" /></button>
      ${mode === 'pair' || mode === 'find' || mode === 'place' ? html`<div class="ar-title">${{ pair: 'สแกน QR จับคู่บนจอคอม', find: 'นำทางไปตำแหน่งเก็บ', place: 'ตั้งตำแหน่งเก็บ' }[mode]}</div>`
    : html`<${Seg} options=${modes} value=${mode} onChange=${changeMode} className="ar-seg" />`}
      ${engine.current && engine.current.canTorch ? html`<button class=${cls('ar-btn', torch && 'on')} aria-label="ไฟฉาย"
        onClick=${async () => { const ok = await engine.current.setTorch(!torch); if (ok) setTorch(!torch); }}><${Icon} name="torch" /></button>`
    : html`<button class="ar-btn" aria-label="ผังสโตร์" onClick=${() => setMapOpen(!mapOpen)}><${Icon} name="map" /></button>`}
    </div>
    ${status.error ? html`<div class="ar-error"><${Icon} name="camera" size=${40} stroke=${1.5} /><h3>เปิดกล้องไม่ได้</h3><p>${status.error}</p>
      <${Button} kind="secondary" onClick=${() => setRun((n) => n + 1)}>ลองอีกครั้ง</${Button}></div>` : null}
    ${status.paused ? html`<div class="ar-error"><${Icon} name="camera" size=${40} stroke=${1.5} /><h3>หยุดกล้องชั่วคราว</h3>
      <${Button} onClick=${() => setRun((n) => n + 1)}>เปิดกล้องอีกครั้ง</${Button}></div>` : null}
    ${!status.error && !seen.length ? html`<div class="ar-hint"><span class="reticle"></span>
      <p>${{ info: 'ส่องกล้องไปที่ป้าย QR ชั้นวาง หรือใบงาน', count: 'ส่องป้าย QR ที่ชั้นวาง แล้วแตะการ์ดเพื่อนับ', pick: 'ส่องป้าย QR ที่ชั้นวาง ระบบจะชี้ไปยังช่องที่ต้องหยิบ', find: 'ส่องป้าย QR ที่ชั้นวาง ระบบจะชี้ไปยังช่องนั้น', pair: 'ส่อง QR ที่หน้า มือถือ & AR บนคอม', place: placeLoc ? 'ส่องป้ายสินค้าที่จะใส่ช่องนี้ แล้วแตะการ์ด' : 'ส่องป้าย QR ของช่อง แล้วแตะการ์ด' }[mode]}</p>
      ${status.ready ? null : html`<small>กำลังเตรียมตัวอ่าน QR…</small>`}</div>` : null}
    ${alarm ? html`<div class="ar-alarm" role="alert"><${Icon} name="alert" size=${42} stroke=${2.4} /><b>ผิดรุ่น! อย่าหยิบชิ้นนี้</b>
      <span>สแกนได้ <em>${alarm.code}</em> – ${alarm.why}</span><span>ต้องการ <em>${alarm.want}</em></span></div>` : null}
    ${mapOpen ? html`<div class="ar-map" onClick=${() => setMapOpen(false)}><div class="ar-map-card" onClick=${(e) => e.stopPropagation()}>
      <div class="row-between"><b>ผังสโตร์</b><button class="icon-btn" onClick=${() => setMapOpen(false)}><${Icon} name="close" /></button></div>
      <${StoreMap} map=${map} here=${hereRack ? hereRack.rack : ''} target=${t && t.slot ? t.slot.rack : ''} />
      ${t && t.slot ? html`<p class="muted small">${t.slot.where || `ชั้นวาง ${t.slot.rack}`}${t.slot.level ? ` · ชั้นที่ ${t.slot.level} จากล่าง` : ''}</p>` : null}</div></div>` : null}

    ${(mode === 'pick' || mode === 'find') ? html`<div class="ar-panel pick-panel">
      ${t ? html`
        ${progress ? html`<div class="pp-progress"><span>รายการที่ ${progress.pos}/${progress.total} · หยิบแล้ว ${progress.done}</span><div class="bar thin t-ok"><span style=${`width:${(progress.done / Math.max(1, progress.total)) * 100}%`}></span></div></div>` : null}
        <div class="pp-main">
          <div class="pp-visual">${hasVisual(t) ? html`<${PartVisual} item=${t} height=${72} width=${92} compact />` : html`<${Icon} name="box" size=${32} stroke=${1.4} />`}</div>
          <div class="pp-text"><b class="pp-code">${t.code}</b><span>${t.name}</span>
            <div class="chips-row tight">${t.side ? html`<${Chip} tone=${t.side === 'ซ้าย' ? 'info' : 'violet'}>${t.side}</${Chip}>` : null}
              <${Chip} icon="tag" tone=${t.location ? 'navy' : 'muted'}>${t.location || 'ไม่มีตำแหน่ง'}</${Chip}></div></div>
        </div>
        <div class=${cls('pp-state', inView ? 'ok' : wrongInView ? 'bad' : '')}>
          ${inView ? html`<${Icon} name="check" size=${18} stroke=${3} /> เจอแล้ว – ป้ายตรงกับชิ้นที่ต้องหยิบ`
    : wrongInView ? html`<${Icon} name="alert" size=${18} /> ป้ายที่เห็นไม่ใช่ชิ้นนี้ (${wrongInView.code})`
      : html`<${Icon} name="target" size=${18} /> ${t.slot && t.slot.where ? `ไป ${t.slot.where}` : t.location ? `ไปช่อง ${t.location}` : 'ส่องป้ายของชิ้นเพื่อยืนยัน'}`}</div>
        ${mode === 'pick' ? html`<div class="pp-actions">
          <${Stepper} value=${qty} onChange=${setQty} min=${1} max=${Math.max(1, t.need || t.qty || 1)} />
          <${Button} size="lg" kind=${inView ? 'ok' : 'secondary'} icon="check" onClick=${() => confirmPick(false)}>หยิบแล้ว</${Button}>
          <button class="link" onClick=${skip}>ข้าม</button></div>` : null}`
    : html`<div class="pp-done"><${Icon} name="check" size=${30} stroke=${2.6} /><b>${mode === 'find' ? 'ไม่พบรายการ' : 'หยิบครบทุกรายการแล้ว'}</b>
          ${mode === 'pick' ? html`<${Button} kind="ok" icon="send" onClick=${() => go(`pick/job/${encodeURIComponent(pickJob)}`)}>ตรวจและส่งรายการหยิบ</${Button}>` : null}</div>`}
    </div>` : null}

    ${mode === 'count' ? html`<div class="ar-panel">
      <div class="row-between"><span><b>นับแล้ว ${countN || 0} รายการ</b><small class="muted"> · แตะการ์ดบนป้ายเพื่อนับ</small></span>
        <${Button} size="sm" kind="secondary" icon="list" onClick=${() => go('count')}>รายการนับ</${Button}></div>
      <div class="btn-row"><${Button} kind="secondary" icon="hand" disabled=${!engine.current} onClick=${() => freeze(seen.find((r) => r.kind === 'item') || null)}>นับจากภาพ (แตะชิ้นตัวอย่าง 1 ชิ้น)</${Button}></div>
    </div>` : null}

    ${mode === 'place' ? html`<div class="ar-panel">
      ${placing.current.item ? html`<div class="place-head"><${Icon} name="tag" /><span class="grow"><b>${placing.current.item.code}</b><br /><small>${placing.current.item.name}</small></span></div>
        <div class="btn-row"><${Button} kind="secondary" icon="search" onClick=${() => openPlace(placing.current.item, () => go(`stock/item/${encodeURIComponent(placing.current.item.code)}`, true))}>เลือกช่องจากรายการ</${Button}></div>`
    : placeLoc ? html`<div class="place-head"><${Icon} name="tag" /><span class="grow">ช่อง <b>${placeLoc}</b></span>
          <button class="link" onClick=${() => { setPlaceLoc(''); setPlaced([]); placedRef.current.clear(); }}>เปลี่ยนช่อง</button></div>
        <div class="btn-row"><${Button} kind="secondary" icon="search" onClick=${() => openFill(placeLoc, addPlaced)}>เลือกจากรายการ (ไม่ต้องสแกน)</${Button}></div>
        <${Added} rows=${placed} onUndo=${(x) => { placedRef.current.delete(norm(x.code)); setPlaced((l) => l.filter((y) => y.code !== x.code)); }} />`
      : html`<div class="place-head"><${Icon} name="tag" /><span class="grow"><b>1. เลือกช่อง</b><br /><small>สแกนป้ายช่อง แล้วใส่ของทีละชิ้น</small></span></div>`}
    </div>` : null}

    ${mode === 'info' && seen.length ? html`<div class="ar-panel">
      <div class="seen-strip">${seen.slice(0, 8).map((r) => html`<button class="seen" onClick=${() => onTap({ text: r.text })}>
        <b>${r.kind === 'job' ? `${r.job.job_no}` : r.kind === 'location' ? `📍 ${r.location}` : r.code || 'QR'}</b>
        <small>${r.found ? (r.kind === 'job' ? r.part.status_text : r.name || '') : r.sim ? 'ไม่มีในสต็อก · ดูโมเดล 3D' : 'ไม่รู้จัก'}</small></button>`)}</div></div>` : null}

    ${still ? html`<${TapCount} shot=${still} onClose=${() => setStill(null)} onSaved=${saved} />` : null}
  </section>`;
}

function InfoSheet({ res }) {
  const it = res.item || {};
  return html`<div class="rec">
    <div class="rec-head"><div><div class="rec-name">${it.name}</div><div class="rec-sub">${it.group_name || it.type_name || ''}</div></div></div>
    <${PartTabsLive} code=${it.code} first=${it} />
    <div class="six compact">
      <div class="six-cell"><span>พร้อมประกอบ</span><b>${num(it.on_hand)}</b></div>
      <div class="six-cell"><span>ใช้ได้</span><b>${num(it.free)}</b></div>
      <div class=${`six-cell ${it.short ? 'bad' : ''}`}><span>ขาด</span><b>${num(it.short)}</b></div>
    </div>
    ${it.moved_to ? html`<p class="warn-box"><${Icon} name="info" size=${18} /> ป้ายนี้เก่าแล้ว – ของย้ายไปช่อง ${it.moved_to}</p>` : null}
    ${it.wip_text ? html`<p class="muted small">ระหว่างผลิต: ${it.wip_text}</p>` : null}
    <div class="btn-row">
      <${Button} kind="secondary" icon="count" onClick=${() => openCount(it, { location: res.location, method: 'ar' })}>นับรายการนี้</${Button}>
      <${Button} icon="info" onClick=${() => go(`stock/item/${encodeURIComponent(it.code)}`)}>ดูรายละเอียด</${Button}>
      ${canPlace() ? html`<${Button} kind="secondary" icon="tag" onClick=${() => openPlace({ ...it, location: it.moved_to || res.location || '' })}>${res.location ? 'ย้ายช่อง' : 'ตั้งตำแหน่ง'}</${Button}>` : null}
    </div></div>`;
}

// a part code that is not in the stock: the shape of its part number
function UnknownSheet({ res }) {
  return html`<div class="rec">
    <div class="rec-head"><div><div class="rec-name">ไม่พบรหัสนี้ในสต็อก</div>
      <div class="rec-sub">${res.near_name ? `เลขชิ้นส่วนเดียวกับ ${res.near_name}` : 'มีแบบของรหัสนี้ในโปรแกรม'}</div></div></div>
    <${PartTabs} item=${{ code: res.code, sim: res.sim, photo: {} }} height=${190} />
  </div>`;
}

function LocationSheet({ res }) {
  return html`<div class="rec">
    <p class="muted">${(res.slot || {}).where || (res.slot || {}).rack || ''}</p>
    ${res.items.length ? res.items.map((i) => html`<button class="mini-row" onClick=${() => go(`stock/item/${encodeURIComponent(i.code)}`)}>
      <span><b>${i.code}</b><small>${i.name}</small></span><b>${num(i.on_hand)}</b></button>`) : html`<p class="muted">ยังไม่มีรายการที่ตั้งตำแหน่งนี้</p>`}
    ${res.count > res.items.length ? html`<p class="muted small">และอีก ${res.count - res.items.length} รายการ</p>` : null}
    ${canPlace() ? html`<${Button} size="xl" block icon="plus" onClick=${() => openFill(res.location)}>ใส่ของในช่องนี้</${Button}>` : null}
  </div>`;
}

// นับจากภาพ: the picture stops; tap ONE piece and the pieces that look like it get a dot (green = sure, yellow =
// check it). Tap a dot to take it away, tap a place to add one; the slider gives fewer / more. นับเอง: only taps.
function TapCount({ shot, onClose, onSaved }) {
  const items = shot.items || [];
  const [item, setItem] = useState(shot.res && shot.res.item ? shot.res.item : (items.length === 1 ? items[0] : null));
  const [manual, setManual] = useState(false); // นับเอง: every tap is a piece
  const [result, setResult] = useState(null); // the auto count of the sample (all the peaks, with their scores)
  const [sens, setSens] = useState(0.5);
  const [removed, setRemoved] = useState(() => new Set()); // auto dots taken away (index of the peak)
  const [added, setAdded] = useState([]); // dots added by hand {x, y} (fractions)
  const [busy, setBusy] = useState(false);
  const img = useRef(null);
  const [src] = useState(() => shot.canvas.toDataURL('image/jpeg', 0.85));
  const W = shot.canvas.width; const H = shot.canvas.height;
  const peaks = result ? pick(result, sens) : [];
  // in reading order (rows top to bottom, left to right), so the numbers are easy to check
  const row = result ? Math.max(4, result.r) : 1;
  const auto = peaks.filter((p) => !removed.has(p.i))
    .sort((a, b) => (Math.round(a.y / row) - Math.round(b.y / row)) || (a.x - b.x));
  const total = auto.length + added.length;
  // the picture is fitted into the space between the top and the buttons by size in px, and the dots, the ring and
  // the taps all use that one box: sized by CSS alone, the box and the picture came apart when the buttons below
  // grew (a portrait photo on a short screen) and the ring was drawn away from the finger
  const stage = useRef(null);
  const [fit, setFit] = useState(null);
  useEffect(() => {
    const el = stage.current;
    if (!el) return undefined;
    const measure = () => {
      const r = el.getBoundingClientRect();
      const k = Math.min(r.width / W, r.height / H);
      if (k > 0) setFit((old) => (old && old.w === Math.floor(W * k) && old.h === Math.floor(H * k) ? old : { w: Math.floor(W * k), h: Math.floor(H * k) }));
    };
    measure();
    const ro = typeof ResizeObserver !== 'undefined' ? new ResizeObserver(measure) : null;
    if (ro) ro.observe(el);
    window.addEventListener('resize', measure);
    return () => { if (ro) ro.disconnect(); window.removeEventListener('resize', measure); };
  }, []);
  const at = (e) => {
    const r = img.current.getBoundingClientRect();
    return [(e.clientX - r.left) / r.width, (e.clientY - r.top) / r.height];
  };
  const run = async (x, y, r = 0) => {
    setBusy(true);
    try {
      const res = await countOnPicture(shot.canvas, x * W, y * H, r);
      setResult(res);
      setRemoved(new Set());
      setAdded([]);
      setSens(0.5);
      const n = pick(res, 0.5).length;
      feedback.found();
      // many tiny dots: the grain or stains of the floor were taken for pieces - say so, do not pretend
      const odd = n > 40 && res.r < Math.min(W, H) * 0.025;
      toast(odd ? `นับได้ ${n} – มากผิดปกติ อาจนับลายพื้น/คราบ: แตะกลางชิ้นงานใหม่ หรือกด “ชิ้นใหญ่กว่านี้”`
        : n > 1 ? `นับได้ ${n} ชิ้น – ตรวจจุดสีเหลือง แตะจุดที่ผิดเพื่อเอาออก แตะที่ว่างเพื่อเพิ่ม`
          : 'พบชิ้นเดียว – ลองแตะชิ้นตัวอย่างอื่น หรือเลื่อน “มากขึ้น”', odd || n <= 1 ? 'warn' : 'ok', odd ? 6000 : 3800);
    } catch (e) {
      toast(`นับไม่ได้: ${e.message}`, 'bad');
    } finally {
      setBusy(false);
    }
  };
  const tap = (e) => {
    if (busy) return;
    const [x, y] = at(e);
    if (x < 0 || y < 0 || x > 1 || y > 1) return;
    feedback.tick();
    if (!manual && !result) { run(x, y); return; }
    setAdded((a) => [...a, { x, y }]);
  };
  const resize = (f) => { if (result) run(result.sample.x / W, result.sample.y / H, result.r * f); };
  const use = () => {
    if (!item) { toast('เลือกรายการที่นับก่อน', 'warn'); return; }
    onClose();
    openCount(item, { value: total, method: result ? 'auto' : 'tap', location: item.location, visual: false, onSaved: onSaved && onSaved(item.key) });
  };
  const sendSample = async () => { // the picture to the PC, to check the counting with a real photo
    const real = window.prompt('จำนวนจริงในรูปนี้กี่ชิ้น? (ส่งรูปให้คอมเพื่อปรับปรุงการนับ)', String(total));
    if (real === null) return;
    try {
      await api.post('countsample', { data: shot.canvas.toDataURL('image/jpeg', 0.85), info: {
        tap: result ? [result.sample.x, result.sample.y] : null, found: result ? pick(result, sens).length : 0,
        real: Number(real) || real, method: result ? result.method : 'tap', r: result ? result.r : 0,
        item: item ? item.code : '', dots: auto.map((p) => [Math.round(p.x), Math.round(p.y)]) } });
      toast('ส่งรูปให้คอมแล้ว – ขอบคุณ ใช้ปรับปรุงการนับอัตโนมัติ', 'ok');
    } catch (e) {
      toast(`ส่งไม่ได้: ${e.message}`, 'bad');
    }
  };
  const ratio = H / W;
  const hint = busy ? 'กำลังนับ…' : manual ? 'แตะบนชิ้นงานทีละชิ้น' : !result ? '① แตะชิ้นงาน 1 ชิ้น – ระบบนับชิ้นที่เหมือนกันให้'
    : '② ตรวจจุด: แตะจุดที่ผิด = เอาออก · แตะที่ว่าง = เพิ่ม';
  return html`<div class="tapcount">
    <div class="tc-top"><button class="ar-btn" onClick=${onClose} aria-label="ปิด"><${Icon} name="close" /></button>
      <div class="tc-count"><b>${total}</b><span>ชิ้น</span></div>
      <button class="ar-btn" aria-label="ย้อน" onClick=${() => (added.length ? setAdded((a) => a.slice(0, -1)) : setResult(null))}><${Icon} name="back" /></button></div>
    <p class="tc-hint">${hint}</p>
    <div class="tc-stage" ref=${stage}><div ref=${img} class=${`tc-img ${busy ? 'busy' : ''} ${fit ? 'fit' : ''}`} onClick=${tap}
      style=${fit ? `width:${fit.w}px;height:${fit.h}px` : ''}>
      <img src=${src} alt="ภาพที่หยุดไว้" draggable="false" />
      ${result && result.sample ? html`<span class="tc-sample" style=${`left:${(result.sample.x / W) * 100}%;top:${(result.sample.y / H) * 100}%;width:${(result.r / W) * 200}%;height:${(result.r / W) * 200 / ratio}%`}></span>` : null}
      ${auto.map((p, n) => html`<button class=${`tc-dot auto ${p.unsure ? 'unsure' : ''}`} style=${`left:${(p.x / W) * 100}%;top:${(p.y / H) * 100}%`}
        onClick=${(e) => { e.stopPropagation(); feedback.tick(); setRemoved((s) => new Set([...s, p.i])); }}>${n + 1}</button>`)}
      ${added.map((d, k) => html`<button class="tc-dot" style=${`left:${d.x * 100}%;top:${d.y * 100}%`}
        onClick=${(e) => { e.stopPropagation(); feedback.tick(); setAdded((a) => a.filter((_, j) => j !== k)); }}>${auto.length + k + 1}</button>`)}
      ${busy ? html`<div class="tc-busy"><span class="spinner"></span></div>` : null}
    </div></div>
    <div class="tc-bottom">
      ${items.length > 1 ? html`<div class="chips-row tight">${items.map((it) => html`<button class=${`chip tap ${item && item.key === it.key ? 'active' : ''}`}
        onClick=${() => setItem(it)}>${it.code}</button>`)}</div>` : html`<p>${item ? html`นับ <b>${item.code}</b> ${item.name || ''}` : ''}</p>`}
      ${manual ? null : html`<div class=${`tc-tools ${result ? '' : 'off'}`} aria-hidden=${result ? 'false' : 'true'}>
        <label class="tc-slider"><span>น้อยลง</span><input type="range" min="0" max="1" step="0.05" value=${sens} disabled=${!result}
          onInput=${(e) => setSens(Number(e.target.value))} /><span>มากขึ้น</span></label>
        <div class="btn-row tight"><${Button} size="sm" kind="secondary" disabled=${!result} onClick=${() => resize(0.8)}>ชิ้นเล็กกว่านี้</${Button}>
          <${Button} size="sm" kind="secondary" disabled=${!result} onClick=${() => resize(1.25)}>ชิ้นใหญ่กว่านี้</${Button}>
          <${Button} size="sm" kind="secondary" icon="target" disabled=${!result} onClick=${() => { setResult(null); setAdded([]); }}>ตัวอย่างใหม่</${Button}></div>
        <button class="link small" disabled=${!result} onClick=${sendSample}>นับผิด? ส่งรูปนี้ให้คอมตรวจ</button></div>`}
      <div class="btn-row">
        <${Button} kind="secondary" icon="hand" onClick=${() => { setManual(!manual); setResult(null); setAdded([]); }}>${manual ? 'นับอัตโนมัติ' : 'นับเอง'}</${Button}>
        <${Button} kind="ok" icon="check" disabled=${!total || busy} onClick=${use}>ใช้จำนวน ${total}</${Button}></div>
    </div></div>`;
}
