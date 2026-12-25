// รูปขยาย: a picture of a part as big as the screen - two fingers, a double tap or the wheel make it bigger where they are,
// a finger moves it. A real picture is shown in its clearer copy, the one that was taken is a button away; the simulated one is
// the model itself, to be turned and zoomed.
import { api } from './api.js';
import { Icon } from './icons.js';
import { Model3D } from './sim3d.js';
import { cls, html, store, useEffect, useRef, useState, useStore } from './lib.js';

export const CLEARED = { made: 'ปรับให้คมชัดโดยโปรแกรม', full: 'รูปขนาดเต็มจากไฟล์ต้นฉบับ' };
export function openZoom(zoom) { store.set({ zoom }); }
export function closeZoom() { store.set({ zoom: null }); }

// {url, state} of a real picture: at once what there is, then the clearer copy as soon as the PC has made it (state 'wait' until then)
export function usePicture({ code, version = '', near = false, side = 0, orig = false, skip = false }) {
  const at = useStore((s) => s.photosAt);
  const [pic, setPic] = useState(null);
  const mark = version || at || ''; // a new photo: not the picture kept before
  useEffect(() => {
    if (skip || !code) return undefined;
    const stop = new AbortController();
    setPic(null);
    const q = { code, ...(mark && { v: mark }), ...(near && { near: 1 }), ...(side && { s: side }), ...(orig && { orig: 1 }) };
    (async () => {
      let p = await api.picture(q, false, stop.signal);
      setPic(p);
      for (let i = 0; p.state === 'wait' && i < 8; i += 1) {
        p = await api.picture(q, true, stop.signal);
        if (stop.signal.aborted) return;
        setPic(p);
      }
    })().catch(() => {});
    return () => stop.abort(); // the next part does not wait for this one
  }, [code, version, near, side, orig, skip, version ? '' : at]);
  return pic;
}

const MOST = 8;

// the picture in the middle of the box, `k` times as big as it fits; x, y: how far it was moved
function place(box, img, v) {
  const W = box.clientWidth; const H = box.clientHeight;
  const fit = Math.min(W / (img.naturalWidth || 1), H / (img.naturalHeight || 1));
  const w = img.naturalWidth * fit * v.k; const h = img.naturalHeight * fit * v.k;
  const wide = Math.max(0, (w - W) / 2); const high = Math.max(0, (h - H) / 2);
  v.x = Math.max(-wide, Math.min(wide, v.x)); v.y = Math.max(-high, Math.min(high, v.y));
  // its real size, not a scaled layer: the phone then draws it from all its pixels
  img.style.cssText = `position:absolute;left:${(W - w) / 2 + v.x}px;top:${(H - h) / 2 + v.y}px;width:${w}px;height:${h}px;max-width:none;max-height:none`;
}

function Photo({ url }) {
  const box = useRef(null);
  const img = useRef(null);
  const view = useRef({ k: 1, x: 0, y: 0 });
  useEffect(() => {
    const el = box.current;
    const v = view.current;
    const fingers = new Map();
    let tap = { t: 0, x: 0, y: 0 }; let moved = 0; let was = null;
    const show = () => { if (img.current && img.current.naturalWidth) place(el, img.current, v); };
    const zoom = (k, cx, cy) => { // the point under the fingers stays there
      const r = el.getBoundingClientRect();
      const px = cx - r.left - r.width / 2; const py = cy - r.top - r.height / 2;
      const to = Math.max(1, Math.min(MOST, k)); const f = to / v.k;
      v.x = px - (px - v.x) * f; v.y = py - (py - v.y) * f; v.k = to;
      show();
    };
    const pair = () => { const [a, b] = [...fingers.values()]; return { d: Math.hypot(a[0] - b[0], a[1] - b[1]), x: (a[0] + b[0]) / 2, y: (a[1] + b[1]) / 2 }; };
    const down = (e) => { el.setPointerCapture(e.pointerId); if (!fingers.size) moved = 0; fingers.set(e.pointerId, [e.clientX, e.clientY]); was = fingers.size === 2 ? pair() : null; };
    const move = (e) => {
      const from = fingers.get(e.pointerId);
      if (!from) return;
      fingers.set(e.pointerId, [e.clientX, e.clientY]);
      moved += Math.hypot(e.clientX - from[0], e.clientY - from[1]);
      if (fingers.size === 2) {
        const now = pair();
        if (was && was.d) { v.x += now.x - was.x; v.y += now.y - was.y; zoom(v.k * (now.d / was.d), now.x, now.y); }
        was = now;
      } else if (fingers.size === 1) { v.x += e.clientX - from[0]; v.y += e.clientY - from[1]; show(); }
    };
    const up = (e) => {
      if (!fingers.delete(e.pointerId)) return;
      was = null;
      if (e.type !== 'pointerup' || fingers.size || moved > 12) return;
      const now = { t: performance.now(), x: e.clientX, y: e.clientY };
      if (now.t - tap.t < 330 && Math.hypot(now.x - tap.x, now.y - tap.y) < 40) { zoom(v.k > 1.05 ? 1 : 3, now.x, now.y); now.t = 0; }
      tap = now;
    };
    const wheel = (e) => { e.preventDefault(); zoom(v.k * (e.deltaY > 0 ? 0.87 : 1.15), e.clientX, e.clientY); };
    const list = { pointerdown: down, pointermove: move, pointerup: up, pointercancel: up };
    for (const [n, f] of Object.entries(list)) el.addEventListener(n, f);
    el.addEventListener('wheel', wheel, { passive: false });
    const size = new ResizeObserver(show); size.observe(el);
    el.view = view; // for tests
    return () => { for (const [n, f] of Object.entries(list)) el.removeEventListener(n, f); el.removeEventListener('wheel', wheel); size.disconnect(); };
  }, []);
  return html`<div class="zoom-box" ref=${box}>${url ? html`<img ref=${img} src=${url} alt="รูปชิ้นงาน" draggable=${false}
    onLoad=${() => place(box.current, img.current, view.current)} />` : html`<span class="spinner"></span>`}</div>`;
}

function RealZoom({ zoom }) {
  const [orig, setOrig] = useState(false);
  const best = usePicture(zoom);
  const first = usePicture({ ...zoom, orig: true, skip: !orig });
  const state = best ? best.state : '';
  const pic = (orig && first) || best;
  const text = [zoom.note, orig ? 'รูปเดิม' : CLEARED[state]].filter(Boolean).join(' · ');
  return html`<${Photo} url=${pic ? pic.url : zoom.url} />
    <div class="zoom-foot"><p>${text}${state === 'wait' ? html`<span class="clearing"><span class="spinner"></span> กำลังปรับรูปให้คมชัด…</span>` : null}</p>
      ${CLEARED[state] ? html`<button class=${cls('zoom-orig', orig && 'on')} aria-pressed=${orig} onClick=${() => setOrig(!orig)}><${Icon} name="eye" size=${18} /> ${orig ? 'ดูรูปคมชัด' : 'ดูรูปเดิม'}</button>` : null}
      <small>จีบนิ้วหรือแตะสองครั้งเพื่อซูม · ลากเพื่อเลื่อนดู</small></div>`;
}

function ModelZoom({ zoom }) {
  const box = useRef(null);
  const [height, setHeight] = useState(0);
  useEffect(() => {
    const size = new ResizeObserver(() => setHeight(box.current ? box.current.clientHeight : 0));
    size.observe(box.current);
    return () => size.disconnect();
  }, []);
  return html`<div class="zoom-box" ref=${box}>${height ? html`<${Model3D} code=${zoom.code} version=${zoom.version} look=${zoom.look} height=${height} />` : null}
      ${zoom.look === 'photo' ? html`<span class="sim-label">ภาพจำลองเสมือนจริง – ไม่ใช่รูปถ่าย</span>` : null}</div>
    <div class="zoom-foot"><small>ลากเพื่อหมุนดูรอบ ๆ · จีบนิ้วเพื่อซูม · แตะสองครั้งกลับมุมแรก</small></div>`;
}

export function ZoomHost() {
  const zoom = useStore((s) => s.zoom);
  useEffect(() => {
    if (!zoom) return undefined;
    const key = (e) => { if (e.key === 'Escape') { e.stopImmediatePropagation(); closeZoom(); } };
    window.addEventListener('keydown', key, true); // before the sheet under it
    window.addEventListener('hashchange', closeZoom);
    return () => { window.removeEventListener('keydown', key, true); window.removeEventListener('hashchange', closeZoom); };
  }, [zoom]);
  if (!zoom) return null;
  return html`<div class="zoom" role="dialog" aria-modal="true" aria-label=${`รูปขยาย ${zoom.title || zoom.code}`}>
    <div class="cam-top"><button class="ar-btn" aria-label="ปิดรูปขยาย" onClick=${closeZoom}><${Icon} name="close" /></button><b>${zoom.title || zoom.code}</b><span class="cam-space"></span></div>
    ${zoom.kind === 'model' ? html`<${ModelZoom} zoom=${zoom} />` : html`<${RealZoom} zoom=${zoom} />`}
  </div>`;
}
