// Fingers, mouse and wheel on the picture. One finger turns, two fingers zoom and move, a double tap goes back.
// The page is never caught: a swipe up or down scrolls the page (the browser does it, touch-action pan-y) unless the
// part was turned a moment ago - then it tilts the part, and scrolls the page when the part cannot tilt further.

const HOLD = 2200; // ms after turning in which a swipe up or down tilts the part
const same = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1]);

export function listen(el, on) { // on: grab(), turn(dx, dy) -> true at the limit, slide(dx, dy), zoom(k) -> changed, release(vx, vy), reset()
  const pointers = new Map();
  let gap = 0; let mid = null; let moved = 0; let speed = [0, 0]; let last = 0;
  let tap = -1e9; let tapAt = [0, 0]; let twice = false; let start = [0, 0]; let level = false; let timer = 0;
  el.style.touchAction = 'pan-y';
  const free = () => { el.style.touchAction = 'pan-y'; };
  const middle = () => { const [a, b] = [...pointers.values()]; return [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2]; };
  const apart = () => { const [a, b] = [...pointers.values()]; return same(a, b); };

  const down = (e) => {
    if (e.pointerType === 'mouse' && e.button !== 0 && e.button !== 1) return;
    try { el.setPointerCapture(e.pointerId); } catch (x) { /* a pointer made by a test */ }
    pointers.set(e.pointerId, [e.clientX, e.clientY]);
    if (pointers.size === 1) {
      moved = 0; start = [e.clientX, e.clientY]; level = false;
      twice = e.timeStamp - tap < 330 && same(start, tapAt) < 30;
    }
    if (pointers.size === 2) { gap = apart(); mid = middle(); moved = 99; }
    speed = [0, 0]; last = e.timeStamp;
    on.grab();
  };
  const move = (e) => {
    const p = pointers.get(e.pointerId);
    if (!p) return;
    const dx = e.clientX - p[0]; const dy = e.clientY - p[1];
    pointers.set(e.pointerId, [e.clientX, e.clientY]);
    moved += Math.hypot(dx, dy);
    if (pointers.size >= 2) {
      const g = apart(); const m = middle();
      if (gap > 8 && g > 8) on.zoom(gap / g);
      if (mid) on.slide(m[0] - mid[0], m[1] - mid[1]);
      gap = g; mid = m;
      return;
    }
    if (e.pointerType === 'mouse' && (e.shiftKey || e.buttons === 4)) { on.slide(dx, dy); return; }
    if (moved < 3) return;
    if (!level && Math.abs(e.clientX - start[0]) > Math.abs(e.clientY - start[1])) level = true;
    if (!level && e.pointerType === 'touch' && el.style.touchAction !== 'none') return; // up or down: the browser scrolls the page in a moment
    const stuck = on.turn(dx, dy);
    if (stuck && e.pointerType === 'touch' && el.style.touchAction === 'none' && Math.abs(dy) > Math.abs(dx)) window.scrollBy(0, -dy);
    const dt = Math.max(1, e.timeStamp - last); last = e.timeStamp;
    speed = [speed[0] * 0.6 + (dx / dt) * 0.4, speed[1] * 0.6 + (dy / dt) * 0.4];
  };
  const up = (e) => {
    if (!pointers.delete(e.pointerId)) return;
    if (pointers.size === 1) { mid = null; gap = 0; return; }
    if (pointers.size) return;
    const quick = e.timeStamp - last < 60 ? speed : [0, 0];
    if (e.type === 'pointercancel') { on.release(0, 0); return; } // the browser scrolls the page
    if (moved < 8) {
      if (twice) { tap = -1e9; on.reset(); return; }
      tap = e.timeStamp; tapAt = [e.clientX, e.clientY];
      on.release(0, 0);
      return;
    }
    if (level && e.pointerType !== 'mouse') { // turning: the next swipe may go up and down too, for a moment
      el.style.touchAction = 'none';
      clearTimeout(timer);
      timer = setTimeout(free, HOLD);
    }
    on.release(quick[0], quick[1]);
  };
  // two fingers belong to the picture, not to the zoom or the scrolling of the page
  const two = (e) => { if (e.touches.length > 1 && e.cancelable) e.preventDefault(); };
  const wheel = (e) => { // at the ends of the zoom the page scrolls again
    if (on.zoom(Math.exp(Math.max(-60, Math.min(60, e.deltaMode ? e.deltaY * 16 : e.deltaY)) * 0.0022))) e.preventDefault();
  };
  const stop = (e) => e.preventDefault();
  const list = [['pointerdown', down], ['pointermove', move], ['pointerup', up], ['pointercancel', up], ['touchstart', two],
    ['touchmove', two], ['wheel', wheel], ['gesturestart', stop], ['contextmenu', stop]];
  for (const [name, fn] of list) el.addEventListener(name, fn, { passive: false });
  return () => {
    clearTimeout(timer);
    for (const [name, fn] of list) el.removeEventListener(name, fn, { passive: false });
  };
}
