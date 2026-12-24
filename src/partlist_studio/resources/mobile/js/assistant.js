// ผู้ช่วย: ask in plain Thai, or be led step by step - the thing to press is framed on the real screen, and the next step
// comes by itself when it is pressed. The PC answers (core/assistant.py); no question leaves the company's own computer.
import { api } from './api.js';
import { Icon } from './icons.js';
import { Button, Spinner, helper } from './ui.js';
import { SearchBox } from './voice.js';
import { closeSheet, cls, go, html, local, openSheet, parseRoute, store, useEffect, useRef, useState, useStore } from './lib.js';

const pageName = () => parseRoute().name || 'home';

export function openAssistant(first = {}) {
  openSheet(() => html`<${Assistant} first=${first} page=${pageName()} />`, { title: 'ผู้ช่วย', full: true });
}
helper.open = openAssistant;

function Assistant({ first, page }) {
  const [typed, setTyped] = useState('');
  const [stack, setStack] = useState([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const load = async (params, asked = '') => {
    setBusy(true);
    setError('');
    try {
      const a = await api.get('assistant', { page, ...params });
      setStack((s) => [...s, { ...a, asked }]);
    } catch (e) {
      setError(e.status === 0 ? 'ต้องเชื่อมต่อกับคอมก่อนจึงจะตอบได้' : e.message);
    }
    setBusy(false);
  };
  useEffect(() => { load(first); }, []);
  const ask = (e) => {
    e.preventDefault();
    const q = typed.trim();
    if (!q) return;
    setTyped('');
    load({ q }, q);
  };
  const a = stack[stack.length - 1];
  const open = (place) => { closeSheet(); setTimeout(() => go(place.route), 200); };
  return html`<div class="assist">
    <form class="assist-ask" onSubmit=${ask}>
      <${SearchBox} where="ask" value=${typed} onText=${setTyped} onSaid=${(q) => { setTyped(''); load({ q }, q); }} enterkeyhint="send" maxlength="200" placeholder="พิมพ์ถาม เช่น เบิกของยังไง" />
      <${Button} type="submit" disabled=${busy || !typed.trim()}>ถาม</${Button}></form>
    ${stack.length > 1 ? html`<button class="link" onClick=${() => setStack(stack.slice(0, -1))}>‹ ย้อนกลับ</button>` : null}
    ${error ? html`<p class="assist-err">${error}</p>` : null}
    ${busy && !a ? html`<${Spinner} />` : null}
    ${a ? html`<div class="assist-body" key=${stack.length}>
      ${a.asked ? html`<p class="assist-asked">${a.asked}</p>` : null}
      <h3>${a.title}</h3>
      ${a.say ? html`<p>${a.say}</p>` : null}
      ${a.lines.map((l) => (l.open ? html`<button class="assist-row" onClick=${() => open(l.open)}><span><b>${l.text}</b>${l.sub ? html`<small>${l.sub}</small>` : null}</span><${Icon} name="chev" size=${18} /></button>`
        : html`<p>${l.text}${l.sub ? html`<br /><small>${l.sub}</small>` : null}</p>`))}
      ${a.open ? html`<${Button} block onClick=${() => open(a.open)}>${a.open.text}</${Button}>` : null}
      ${a.steps.length ? html`<ol>${a.steps.map((s) => html`<li>${s.text}</li>`)}</ol>
        <${Button} size="xl" block onClick=${() => lead(a)}>พาทำทีละขั้น</${Button}>` : null}
      ${a.more.length ? html`<h4>${a.kind === 'topic' || a.kind === 'data' ? 'เรื่องที่เกี่ยวข้อง' : 'เลือกจากนี้'}</h4>
        ${a.more.map((m) => html`<button class="assist-row" disabled=${busy} onClick=${() => load({ topic: m.key })}><span>${m.title}</span><${Icon} name="chev" size=${18} /></button>`)}` : null}
    </div>` : null}
  </div>`;
}

// the first time on this phone: a card on the home screen, never in the way
export function FirstTime({ device }) {
  const [seen, setSeen] = useState(() => local.get('assistant_seen', false));
  if (seen || !device.role) return null;
  const done = () => { local.set('assistant_seen', true); setSeen(true); };
  return html`<div class="card first-time"><b>ใช้ครั้งแรกหรือเปล่าครับ</b>
    <p>ผมพาทำทีละขั้นได้ หรือกด ? ด้านบนเพื่อถามเมื่อไรก็ได้</p>
    <div class="first-row"><${Button} onClick=${() => { done(); openAssistant(); }}>สอนใช้งาน</${Button}>
      <button class="link" onClick=${done}>ไม่ต้อง</button></div></div>`;
}

// ---- led step by step -------------------------------------------------------------------------------------------
export function lead(topic) {
  closeSheet();
  setTimeout(() => {
    store.set({ coach: { topic, at: 0 } });
    if (topic.steps[0].route) go(topic.steps[0].route);
  }, 220);
}

const seen = (el) => { const r = el.getBoundingClientRect(); return r.width > 4 && r.height > 4; };

// the thing a step names: words on a button, or a place of the screen; what is in the open sheet comes first
export function findTarget(find) {
  if (!find) return null;
  for (const root of [document.querySelector('.sheet'), document.querySelector('.content')]) {
    if (!root) continue;
    if (find.startsWith('css:')) {
      const el = [...document.querySelectorAll(find.slice(4))].find((x) => root.contains(x) && seen(x));
      if (el) return el;
    } else {
      const hits = [...root.querySelectorAll('button, [role=button], a')].filter((x) => x.textContent.includes(find) && seen(x));
      hits.sort((x, y) => x.textContent.length - y.textContent.length);
      if (hits.length) return hits[0];
    }
  }
  return null;
}

export function Coach() {
  const coach = useStore((s) => s.coach);
  const [box, setBox] = useState(null);
  const target = useRef(null);
  const shown = useRef(null);
  const step = coach && coach.topic.steps[coach.at];
  const stop = () => store.set({ coach: null });
  const move = (at) => {
    if (!store.state.coach) return;
    if (at >= coach.topic.steps.length) { stop(); return; }
    store.set({ coach: { ...coach, at } });
    const s = coach.topic.steps[at];
    if (s.route && s.route.split('?')[0] !== pageName()) { closeSheet(); go(s.route); }
  };
  useEffect(() => {
    if (!step) { setBox(null); return undefined; }
    target.current = null;
    shown.current = null;
    const look = () => {
      const el = findTarget(step.find);
      target.current = el;
      if (el && shown.current !== el) {
        shown.current = el;
        el.scrollIntoView({ block: 'center' });
      }
      const r = el && el.getBoundingClientRect();
      setBox(r ? { x: r.left, y: r.top, w: r.width, h: r.height } : null);
    };
    const pressed = (e) => {
      // a field to type in is not done when it is touched
      if (target.current && target.current.contains(e.target) && !target.current.matches('input')) setTimeout(() => move(coach.at + 1), 350);
    };
    const first = setTimeout(look, 250);
    const timer = setInterval(look, 400);
    document.addEventListener('click', pressed, true);
    window.addEventListener('scroll', look, { passive: true });
    return () => { clearTimeout(first); clearInterval(timer); document.removeEventListener('click', pressed, true); window.removeEventListener('scroll', look); };
  }, [coach]);
  if (!step) return null;
  const n = coach.topic.steps.length;
  const low = box && box.y + box.h / 2 > window.innerHeight / 2; // the target is in the lower half: the card goes up
  return html`<div class="coach">
    ${box ? html`<div class="coach-ring" style=${`left:${box.x - 6}px;top:${box.y - 6}px;width:${box.w + 12}px;height:${box.h + 12}px`}></div>` : null}
    <div class=${cls('coach-card', low && 'top')} role="status">
      <div class="coach-top"><small>${coach.topic.title} · ขั้นที่ ${coach.at + 1} จาก ${n}</small>
        <button aria-label="เลิกพาทำ" onClick=${stop}><${Icon} name="close" size=${20} /></button></div>
      <b>${step.text}</b>
      ${step.find && !box ? html`<p>ยังไม่เห็นบนหน้าจอนี้ – อาจยังไม่มีรายการให้ทำ</p>` : null}
      <div class="coach-row"><button class="link" disabled=${coach.at === 0} onClick=${() => move(coach.at - 1)}>‹ ย้อน</button>
        <button class="btn btn-primary" onClick=${() => move(coach.at + 1)}>${coach.at === n - 1 ? 'เสร็จแล้ว' : 'ต่อไป'}</button></div>
    </div></div>`;
}
