// 0-9 in every box of the phone: a Thai keyboard also has Thai digits.
import { arabic } from './lib.js';

const TYPED = new Set(['text', 'search', 'tel', 'url', 'email', '']);

function box(el) {
  return el instanceof HTMLTextAreaElement || (el instanceof HTMLInputElement && (TYPED.has(el.type) || el.type === 'number')) ? el : null;
}

// a number box takes no Thai digit at all: the key is answered with 0-9 before the box sees it
document.addEventListener('beforeinput', (e) => {
  const el = box(e.target);
  if (!el || el.type !== 'number' || !e.data || arabic(e.data) === e.data || !e.cancelable) return;
  e.preventDefault();
  document.execCommand('insertText', false, arabic(e.data));
}, true);

// every other box: changed before the screen reads the value
document.addEventListener('input', (e) => {
  const el = box(e.target);
  if (!el || el.type === 'number' || arabic(el.value) === el.value) return;
  const { selectionStart: from, selectionEnd: to } = el;
  el.value = arabic(el.value);
  try { el.setSelectionRange(from, to); } catch (err) { /* an e-mail box has no selection */ }
}, true);
