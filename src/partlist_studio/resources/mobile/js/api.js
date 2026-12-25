// Talking to the program on the PC: token, errors, changes made while the Wi-Fi drops, live updates.
import { local, store, toast, uid, useEffect, useRef, useState, useStore } from './lib.js';

export class ApiError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

export const auth = {
  get token() { return local.get('token', ''); },
  set token(v) { local.set('token', v || null); },
};

async function call(method, path, body, { timeout = 15000, rid = '' } = {}) {
  const headers = { Accept: 'application/json' };
  if (auth.token) headers.Authorization = `Bearer ${auth.token}`;
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  if (rid) headers['X-Request-Id'] = rid;
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), timeout);
  let res;
  if (method !== 'GET') sending += 1;
  try {
    res = await fetch(`api/${path}`, {
      method, headers, body: body === undefined ? undefined : JSON.stringify(body), signal: ctrl.signal, cache: 'no-store',
    });
  } catch (e) {
    clearTimeout(timer);
    if (store.state.online) store.set({ online: false });
    throw new ApiError(0, 'เชื่อมต่อโปรแกรมบนคอมไม่ได้ – ตรวจ Wi-Fi และให้คอมเปิดโหมดมือถืออยู่');
  } finally {
    if (method !== 'GET') sending -= 1;
  }
  clearTimeout(timer);
  if (!store.state.online) store.set({ online: true });
  let data = null;
  try { data = await res.json(); } catch (e) { data = null; }
  if (res.status === 401) {
    store.set({ paired: false });
    throw new ApiError(401, (data && data.error) || 'ยังไม่ได้จับคู่เครื่องนี้');
  }
  if (!res.ok) throw new ApiError(res.status, (data && data.error) || `ผิดพลาด (${res.status})`);
  return data;
}

// A change, sent until the PC has said what became of it. 503 = the program on the PC was busy (a long job, a window being
// opened): the same request id again, so that it is done once. The PC says "busy" after 15 s: this waits longer than that.
const AGAIN = [1000, 2000, 4000];
async function send(path, body, { timeout = 20000, rid }) {
  sending += 1; // the page must not be opened again (sawBuild) between two tries
  try {
    for (let n = 0; ; n += 1) {
      try {
        return await call('POST', path, body, { timeout, rid });
      } catch (e) {
        if (e.status !== 503 || n >= AGAIN.length) throw e;
        if (n === 0) toast('โปรแกรมบนคอมกำลังทำงานอื่น – กำลังลองส่งอีกครั้ง', 'warn', 3000);
        await sleep(AGAIN[n]);
      }
    }
  } finally {
    sending -= 1;
  }
}

export const api = {
  get(path, params) {
    const qs = params ? `?${new URLSearchParams(Object.entries(params).filter(([, v]) => v !== undefined && v !== null && v !== ''))}` : '';
    return call('GET', path + (qs === '?' ? '' : qs));
  },
  post(path, body, opts) { // with a request id it may be sent again
    return opts && opts.rid ? send(path, body || {}, opts) : call('POST', path, body || {}, opts);
  },

  // changes the phone keeps and sends again when the PC answers (same request id = done once)
  async change(path, body, label) {
    const rid = uid();
    try {
      return await send(path, body, { rid });
    } catch (e) {
      if (e.status !== 0 && e.status !== 503) throw e; // still busy: kept too, never entered a second time by hand
      const queue = local.get('outbox', []);
      queue.push({ rid, path, body, label, at: new Date().toISOString() });
      local.set('outbox', queue);
      store.set({ queue: queue.length });
      toast(`เก็บไว้ในเครื่องก่อน – ส่งให้เมื่อเชื่อมต่อได้ (${label || path})`, 'warn', 3600);
      return { queued: true };
    }
  },

  async flush() {
    if (this.flushing) return 0;
    this.flushing = true;
    let sent = 0;
    try {
      for (;;) {
        const queue = local.get('outbox', []);
        if (!queue.length) break;
        const item = queue[0];
        try {
          await call('POST', item.path, item.body, { rid: item.rid, timeout: 20000 });
          sent += 1;
        } catch (e) {
          if (e.status === 0 || e.status === 503) break; // no connection, or the PC is busy: keep them all
          // refused by the PC (job closed, wrong quantity …): drop it and say so
          toast(`ส่งไม่สำเร็จ: ${item.label || item.path} – ${e.message}`, 'bad', 5000);
        }
        local.set('outbox', local.get('outbox', []).filter((q) => q.rid !== item.rid));
      }
    } finally {
      this.flushing = false;
      store.set({ queue: local.get('outbox', []).length });
    }
    if (sent) toast(`ส่งรายการที่ค้างแล้ว ${sent} รายการ`, 'ok');
    return sent;
  },

  // pictures need the token: fetched once and kept as object URLs
  blobs: new Map(),
  forgetImages() { // a new photo was taken, here or on another phone
    for (const key of this.blobs.keys()) if (key.startsWith('image?')) this.blobs.delete(key);
    store.set({ photosAt: Date.now() });
  },
  // a real picture of a part: {url, state}; state is what the PC says it is (core/photo_sharp.py): 'wait' = its clearer copy is being
  // made - fine asks for that one and comes back when it is there
  async picture(params, fine = false, signal = undefined) {
    const key = `image?${new URLSearchParams(params)}`;
    if (this.blobs.has(key)) return this.blobs.get(key);
    const res = await fetch(`api/${key}${fine ? '&fine=1' : ''}`, { headers: { Authorization: `Bearer ${auth.token}` }, signal });
    if (!res.ok) throw new ApiError(res.status, 'ไม่มีรูป');
    const pic = { url: URL.createObjectURL(await res.blob()), state: res.headers.get('X-Picture') || '' };
    if (pic.state !== 'wait') this.blobs.set(key, pic);
    return pic;
  },
};

// ---- the program on the PC was updated: this app takes its new files -----------------------------------------
// The PC says with every answer of the long poll which build of the app it holds. When that changes the page is opened
// again by itself - but only when nobody is in the middle of something: nothing being typed or counted, no sheet or
// camera open, nothing being sent or waiting for it, and the screen not touched for a while (or the phone put away).
const build = (document.querySelector('meta[name="build"]') || {}).content || ''; // of the files that are running now
let sending = 0;
let waiting = false;
let touchedAt = Date.now();
window.addEventListener('pointerdown', () => { touchedAt = Date.now(); }, { passive: true, capture: true });
window.addEventListener('input', () => { touchedAt = Date.now(); }, { passive: true, capture: true });

function mayReload() {
  const field = document.activeElement;
  if (field && /^(INPUT|TEXTAREA|SELECT)$/.test(field.tagName)) return false;
  if (sending || !store.state.online || store.state.sheet || store.state.camera || store.state.voice) return false;
  if (/^#\/(scan|pair|orders\/.|count|settings)/.test(location.hash)) return false; // what was entered there is only on the screen
  if (document.querySelector('video, .zoom')) return false;
  if (local.get('outbox', []).length) return false;
  return document.hidden || Date.now() - touchedAt > 15000;
}

export function sawBuild(id) {
  if (!id || !build || id === build || waiting) return;
  try { if (sessionStorage.getItem('rrs-build') === id) return; } catch (e) { return; } // once for each version, never round and round
  waiting = true;
  const timer = setInterval(() => {
    if (!mayReload()) return;
    clearInterval(timer);
    try { sessionStorage.setItem('rrs-updated', '1'); sessionStorage.setItem('rrs-build', id); } catch (e) { /* private window: only the message is missing */ }
    location.reload();
  }, 2000);
}

export function sayUpdated() {
  try {
    if (sessionStorage.getItem('rrs-updated')) toast('อัปเดตแอปเป็นรุ่นล่าสุดแล้ว', 'ok');
    sessionStorage.removeItem('rrs-updated');
  } catch (e) { /* private window */ }
}

// ---- live updates: long poll /api/events, then the screens fetch again --------------------------------------
let polling = false;
export function startEvents() {
  if (polling) return;
  polling = true;
  let since = 0;
  const loop = async () => {
    while (polling) {
      if (!auth.token || store.state.paired === false) { await sleep(2000); continue; }
      try {
        const ans = await call('GET', `events?since=${since}`, undefined, { timeout: 30000 });
        if (ans) sawBuild(ans.build);
        if (ans && ans.version !== since) {
          const first = since === 0;
          since = ans.version;
          if (!first && (ans.kinds || []).includes('photo')) api.forgetImages();
          if (!first) store.set({ version: ans.version, kinds: ans.kinds });
          if (!first && (ans.kinds || []).includes('device')) { // the role or a right of this phone may have changed on the PC
            const hello = await call('GET', 'hello');
            local.set('hello', hello);
            store.set({ hello, device: hello.device });
          }
        }
        if (local.get('outbox', []).length) await api.flush();
      } catch (e) {
        await sleep(e.status === 0 ? 4000 : 6000);
      }
    }
  };
  loop();
  window.addEventListener('online', () => api.flush());
}

function sleep(ms) { return new Promise((r) => setTimeout(r, ms)); }

// ---- data of a screen: fetched again when the PC says something changed ---------------------------------------
export function useData(path, params, deps = []) {
  const version = useStore((s) => s.version);
  const [state, setState] = useState({ data: null, error: null, loading: true });
  const key = `${path}?${JSON.stringify(params || {})}`;
  const last = useRef('');
  const load = async (quiet = false) => {
    if (!path) return;
    if (!quiet) setState((s) => ({ ...s, loading: true }));
    try {
      const data = await api.get(path, params);
      last.current = key;
      setState({ data, error: null, loading: false });
    } catch (e) {
      setState((s) => ({ data: last.current === key ? s.data : null, error: e, loading: false }));
    }
  };
  useEffect(() => { load(last.current === key); }, [key, version, ...deps]);
  return { ...state, reload: () => load(true) };
}
