// ค้นหาด้วยเสียง: a microphone in every search field. The browser's own speech recognition writes the Thai down, the PC
// (core/spoken.py) turns it into the code or the words that are found. Where the browser cannot (an app on the home screen of
// an iPhone often hears nothing, no internet, no permission) the person is led to the microphone of the keyboard instead.
import { api } from './api.js';
import { Icon } from './icons.js';
import { Button } from './ui.js';
import { arabic, cls, feedback, html, local, store, useEffect, useRef, useStore } from './lib.js';

const Recognition = () => window.SpeechRecognition || window.webkitSpeechRecognition;
const SILENT = 12000; // ms without any word: this browser does not hear (seen on iPhone home-screen apps)
const isApple = () => /iPhone|iPad|iPod/.test(navigator.userAgent) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
const onHomeScreen = () => navigator.standalone === true || window.matchMedia('(display-mode: standalone)').matches;
const byKeyboard = () => !Recognition() || !window.isSecureContext || local.get('voice_keyboard', isApple() && onHomeScreen());

const WHY = {
  'not-allowed': 'เบราว์เซอร์ยังไม่ได้รับอนุญาตให้ใช้ไมโครโฟน',
  'service-not-allowed': 'โทรศัพท์นี้ปิดการป้อนตามคำบอกไว้',
  'audio-capture': 'ใช้ไมโครโฟนของเครื่องนี้ไม่ได้',
  network: 'ต้องมีอินเทอร์เน็ตจึงจะแปลงเสียงเป็นตัวหนังสือได้',
  'language-not-supported': 'เบราว์เซอร์นี้ยังไม่รองรับภาษาไทย',
  silent: 'เบราว์เซอร์นี้ไม่ส่งคำพูดกลับมา',
};

let rec = null;
let timer = 0;
const put = (change) => { const v = store.state.voice; if (v) store.set({ voice: { ...v, ...change } }); };

function stop() {
  clearTimeout(timer);
  const r = rec;
  rec = null;
  if (r) { r.onresult = r.onerror = r.onend = null; try { r.abort(); } catch (e) { /* not started */ } }
}

export function closeVoice() { stop(); store.set({ voice: null }); }

// it must be started inside the tap itself: phones refuse a microphone that opens by itself
function listen() {
  stop();
  const R = Recognition();
  const r = new R();
  rec = r;
  r.lang = 'th-TH';
  r.interimResults = true;
  r.maxAlternatives = 5;
  r.continuous = false;
  let final = null;
  const quiet = () => { clearTimeout(timer); timer = setTimeout(() => trouble('silent'), SILENT); };
  r.onresult = (e) => {
    clearTimeout(timer);
    const last = e.results[e.results.length - 1];
    const words = Array.from(e.results).map((x) => arabic(x[0].transcript)).join(' ').trim();
    put({ words });
    if (last.isFinal) {
      final = e.results.length === 1 ? Array.from(last).map((x) => x.transcript) : [words, ...Array.from(last).map((x) => x.transcript)];
      answer(final);
    }
  };
  r.onerror = (e) => {
    if (e.error === 'aborted') return;
    if (e.error === 'no-speech') { stop(); put({ step: 'nothing' }); } else trouble(e.error);
  };
  r.onend = () => {
    if (final || rec !== r) return;
    const said = ((store.state.voice || {}).words || '').trim();
    if (said) answer([said]); else { stop(); put({ step: 'nothing' }); }
  };
  put({ step: 'listen', words: '' });
  quiet();
  try { r.start(); } catch (e) { trouble('silent'); }
}

function trouble(kind) {
  stop();
  // it will not be better the next time: that tap goes straight to the keyboard
  if (['service-not-allowed', 'language-not-supported'].includes(kind) || (kind === 'silent' && isApple())) local.set('voice_keyboard', true);
  put({ step: 'keyboard', why: WHY[kind] || 'ใช้การฟังเสียงของเบราว์เซอร์นี้ไม่ได้' });
}

async function answer(texts) {
  stop();
  const v = store.state.voice;
  if (!v) return;
  if (v.where === 'ask') { take(texts[0]); return; }
  put({ step: 'look', words: texts[0] });
  try {
    const a = await api.post('heard', { texts, where: v.where });
    if (store.state.voice && store.state.voice.id === v.id) {
      if (a.hits) take(a.text); else { feedback.error(); put({ step: 'none', words: a.said, text: a.text }); }
    }
  } catch (e) { // no connection: the words as they were heard
    if (store.state.voice && store.state.voice.id === v.id) take(texts[0]);
  }
}

function take(text) {
  const v = store.state.voice;
  closeVoice();
  feedback.ok();
  if (v) v.onText(text);
}

export function openVoice({ where = 'items', input = null, onText }) {
  const id = Date.now();
  if (byKeyboard()) store.set({ voice: { id, where, input, onText, step: 'keyboard', why: '' } });
  else if (!local.get('voice_ok', false)) store.set({ voice: { id, where, input, onText, step: 'ask' } });
  else { store.set({ voice: { id, where, input, onText, step: 'listen', words: '' } }); listen(); }
}

// ---- the search field of every screen ----------------------------------------------------------------------------------
// onSaid: what to do with spoken words (else they are typed into the field)
export function SearchBox({ value, onText, onSaid, placeholder, where = 'items', children, ...more }) {
  const input = useRef(null);
  return html`<div class="search"><${Icon} name="search" size=${20} />
    <input type="search" ref=${input} placeholder=${placeholder} value=${value} onInput=${(e) => onText(e.target.value)} ...${more} />
    <button type="button" class="icon-btn mic" aria-label="พูดเพื่อค้นหา" onClick=${() => openVoice({ where, input: input.current, onText: onSaid || onText })}><${Icon} name="mic" /></button>
    ${children}</div>`;
}

const EXAMPLE = { items: '“เสาหน้า หกสิบ ขวา” หรือ “อาร์อาร์เอส ที ศูนย์สองสอง”', orders: 'ชื่อร้าน เลขที่ PO หรือชื่อสินค้า', locations: 'ชื่อช่อง เช่น “พี โพสต์ ศูนย์สี่”', ask: '“เบิกของยังไง”' };

export function VoiceHost() {
  const v = useStore((s) => s.voice);
  useEffect(() => {
    const away = () => { if (document.hidden) closeVoice(); };
    document.addEventListener('visibilitychange', away);
    window.addEventListener('hashchange', closeVoice);
    return () => { document.removeEventListener('visibilitychange', away); window.removeEventListener('hashchange', closeVoice); };
  }, []);
  if (!v) return null;
  const type = () => { const { input } = v; closeVoice(); if (input) input.focus(); }; // inside the tap: the keyboard comes up
  const begin = () => { local.set('voice_ok', true); listen(); };
  const again = () => { local.set('voice_keyboard', false); if (local.get('voice_ok', false)) listen(); else put({ step: 'ask' }); };
  const body = {
    ask: () => html`<h2>ค้นหาด้วยเสียง</h2>
      <p>พูดรหัส หรือชื่อของ เช่น ${EXAMPLE[v.where]}</p>
      <p class="muted small">เสียงจะถูกส่งไปแปลงเป็นตัวหนังสือที่บริการของโทรศัพท์ (Google หรือ Apple) ต้องมีอินเทอร์เน็ต ส่วนการค้นหาทำที่คอมของบริษัท โปรแกรมนี้ไม่เก็บเสียง</p>
      <${Button} size="xl" block icon="mic" onClick=${begin}>เริ่มพูด</${Button}>
      <button class="link center" onClick=${type}>ไม่ใช้ – พิมพ์เอง</button>`,
    listen: () => html`<span class="mic-big"><${Icon} name="mic" size=${40} /></span>
      <h2 aria-live="polite">${v.words || 'กำลังฟัง…'}</h2>
      <p class="muted small">พูด ${EXAMPLE[v.where]}</p>
      <button class="link center" onClick=${closeVoice}>ยกเลิก</button>`,
    look: () => html`<span class="mic-big still"><${Icon} name="search" size=${36} /></span><h2>${v.words}</h2><p class="muted small">กำลังค้นหา…</p>`,
    nothing: () => html`<h2>ไม่ได้ยินคำพูด</h2><p class="muted">ถือโทรศัพท์ใกล้ปาก แล้วพูดอีกครั้ง</p>
      <${Button} size="xl" block icon="mic" onClick=${listen}>พูดใหม่</${Button}><button class="link center" onClick=${type}>พิมพ์เอง</button>`,
    none: () => html`<h2>“${v.words}”</h2><p class="muted">ไม่พบรายการที่ตรงกับคำนี้</p>
      <${Button} size="xl" block icon="mic" onClick=${listen}>พูดใหม่</${Button}>
      <button class="link center" onClick=${() => take(v.text)}>ใช้คำนี้ค้นหา แล้วแก้เอง</button>`,
    keyboard: () => html`<h2>พูดผ่านแป้นพิมพ์</h2>
      ${v.why ? html`<p class="warn-box"><${Icon} name="info" size=${18} /><span>${v.why}</span></p>` : null}
      <ol class="voice-steps"><li>กด <b>เปิดแป้นพิมพ์</b></li><li>กดรูปไมโครโฟน <${Icon} name="mic" size=${18} /> บนแป้นพิมพ์</li><li>พูดรหัส หรือชื่อของ</li></ol>
      <p class="muted small">ไม่มีรูปไมโครโฟน: ${isApple() ? 'ตั้งค่า → ทั่วไป → แป้นพิมพ์ → เปิดใช้การป้อนตามคำบอก' : 'ตั้งค่าของแป้นพิมพ์ (Gboard) → การพิมพ์ด้วยเสียง'}</p>
      <${Button} size="xl" block onClick=${type}>เปิดแป้นพิมพ์</${Button}>
      ${Recognition() && window.isSecureContext ? html`<button class="link center" onClick=${again}>ลองฟังในแอปอีกครั้ง</button>` : null}`,
  }[v.step];
  return html`<div class="voice-back" onClick=${(e) => { if (e.target === e.currentTarget) closeVoice(); }}>
    <div class=${cls('voice', `v-${v.step}`)} role="dialog" aria-label="ค้นหาด้วยเสียง">
      <button class="icon-btn voice-close" aria-label="ปิด" onClick=${closeVoice}><${Icon} name="close" /></button>${body()}</div></div>`;
}
