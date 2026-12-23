// The 3D model of a part: the one worked out for a code without a drawing, and the picture of it that looks like a photo.
//   Model3D    - turnable; look 'model' (technical, with dimensions) or 'photo' (steel on the floor of the workshop)
//   ModelStill - a small picture of it for cards and lists
// The shaders and three.js are fetched when the first model is shown, not with the app.
import { api } from './api.js';
import { Icon } from './icons.js';
import { cls, html, num, useEffect, useRef, useState } from './lib.js';

const models = new Map(); // code + version -> promise of the model
export function loadModel(code, version = '') {
  const key = `${code}|${version}`;
  if (models.has(key)) {
    const hit = models.get(key);
    models.delete(key); models.set(key, hit); // used last = dropped last
    return hit;
  }
  while (models.size >= 16) models.delete(models.keys().next().value);
  const ask = api.get('model3d', { code }).catch((e) => { models.delete(key); throw e; });
  models.set(key, ask);
  return ask;
}

function sizeText(model) {
  const { l, w, h, t } = model.dims || {};
  const list = [l, w, h].filter((v) => Number(v) > 0).map((v) => num(v, 0));
  return `${list.join(' × ')} มม.${Number(t) ? ` · t${num(t)}` : ''}${model.material ? ` · ${model.material}` : ''}`;
}

// dims: the line with the sizes at the lower edge (on in the technical look)
export function Model3D({ code, height = 230, look = 'model', version = '', dims = look !== 'photo', model = null }) {
  const host = useRef(null);
  const [state, setState] = useState('load');
  const [error, setError] = useState('');
  const [data, setData] = useState(null);
  useEffect(() => {
    let live = true; let viewer = null;
    setState('load'); setError(''); setData(null);
    (async () => {
      const [m, { Viewer }] = await Promise.all([model || loadModel(code, version), import('./sim/viewer.js')]);
      if (!live || !host.current) return;
      setData(m);
      viewer = new Viewer(host.current, { look, onState: (s) => { if (live) setState(s); } });
      host.current.viewer = viewer; // for tests
      await viewer.show(m);
    })().catch((e) => { if (live) { setState('error'); setError(e.message || 'แสดงแบบ 3 มิติไม่ได้'); } });
    return () => { live = false; if (viewer) viewer.destroy(); };
  }, [code, version, look, model]);
  if (error) {
    return html`<div class="view3d empty3d" data-sim="error" style=${`height:${height}px`}><${Icon} name="cube" size=${30} stroke=${1.5} /><span>${error}</span></div>`;
  }
  const busy = state === 'load' || state === 'lost';
  return html`<div class=${cls('view3d', 'sim3d', `sim3d-${look}`)} data-sim=${state} style=${`height:${height}px;touch-action:auto`}>
    <div ref=${host} class="sim3d-host" style="position:absolute;inset:0;overflow:hidden"></div>
    ${busy ? html`<div class="view3d-load"><span class="spinner"></span></div>` : null}
    ${dims && data && !busy ? html`<div class="view3d-dims">${sizeText(data)}</div>` : null}
  </div>`;
}

export function ModelStill({ code, height = 72, width = 0, look = 'photo', version = '', model = null }) {
  const box = useRef(null);
  const [url, setUrl] = useState('');
  const [bad, setBad] = useState(false);
  const w = width || Math.round((height * 4) / 3);
  useEffect(() => {
    let live = true;
    setUrl(''); setBad(false);
    const make = async () => {
      const [m, { pictureOf }] = await Promise.all([model || loadModel(code, version), import('./sim/still.js')]);
      if (!live) return;
      const k = Math.min(2, window.devicePixelRatio || 1);
      const u = await pictureOf(m, { look, w: Math.round(w * k), h: Math.round(height * k), version, dark: matchMedia('(prefers-color-scheme: dark)').matches });
      if (live) setUrl(u);
    };
    // a long list asks only for the pictures that come into sight
    const sight = new IntersectionObserver((list) => {
      if (!list.some((x) => x.isIntersecting)) return;
      sight.disconnect();
      make().catch(() => { if (live) setBad(true); });
    }, { rootMargin: '200px' });
    if (box.current) sight.observe(box.current);
    return () => { live = false; sight.disconnect(); };
  }, [code, version, look, w, height, model]);
  return html`<div ref=${box} class=${cls('sim-still', !url && 'loading')} data-sim=${bad ? 'error' : url ? 'done' : 'load'}
    style=${`width:${w}px;height:${height}px;max-width:100%;border-radius:12px;overflow:hidden;display:grid;place-items:center;background:var(--card-2);color:var(--sub)`}>
    ${url ? html`<img src=${url} alt="ภาพจำลองของชิ้นงาน" style="width:100%;height:100%;object-fit:cover;display:block" />`
    : html`<${Icon} name="cube" size=${Math.round(height * 0.36)} stroke=${1.5} />`}
  </div>`;
}
