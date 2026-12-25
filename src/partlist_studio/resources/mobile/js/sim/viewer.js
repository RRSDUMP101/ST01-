// One turnable picture on the page: canvas, camera, fingers and the loop that draws only while something changes.
import { FINISHES, buildMesh } from './mesh.js';
import { Camera } from './view.js';
import { drawDims } from './dims.js';
import { Painter } from './painter.js';
import { Stage, contextOf, loadThree } from './stage.js';
import { listen } from './touch.js';

const SAMPLES = 64; // pictures added up when the part stands still
const LEAST = 24; const LONGEST = 5000; // a slow phone stops after this many ms, but not before this many pictures
const FIRST = 7; // the sum is shown from here on: before that the moving picture looks better
const WAIT = 130; // ms without a change before adding starts
const LENS = 1.5; // mm, opening of a phone camera

// how this phone copes with drawing while the part is turned; learned once for all pictures
const tempo = { quick: false, slow: 1, fixed: false, top: 3 }; // top: pixels of the picture per pixel of the page

export function seedOf(text) {
  let h = 2166136261;
  for (const c of String(text)) h = Math.imul(h ^ c.charCodeAt(0), 16777619);
  return (h >>> 0) % 1000003;
}

// A stage (WebGL context, shaders, textures) let go is kept for a moment: the next picture - the other tab, the next
// part - takes it over and is there at once. Nobody comes: everything is given back.
let spare = null;
export async function takeStage(options = {}) {
  if (spare) {
    clearTimeout(spare.timer);
    const { stage } = spare;
    spare = null;
    if (!stage.gl.isContextLost()) return stage;
    stage.dispose();
  }
  const canvas = document.createElement('canvas');
  if (!contextOf(canvas)) return null; // no WebGL2 here (old phone, blocked driver, too many pictures open)
  await loadThree();
  try {
    return new Stage(canvas, options);
  } catch (e) {
    return null;
  }
}

export function giveStage(stage, ms = 900) {
  stage.canvas.remove();
  if (spare || stage.gl.isContextLost()) { stage.dispose(); return; }
  spare = { stage, timer: setTimeout(() => { spare = null; stage.dispose(); }, ms) };
}

export class Viewer {
  constructor(host, { look = 'model', dims = look === 'model', samples = SAMPLES, longest = LONGEST, onState = () => {}, strict = false } = {}) {
    Object.assign(this, { host, look, withDims: dims, samples, longest, strict });
    this.report = (state) => { if (state !== this.state) { this.state = state; onState(state); } };
    this.stats = { frames: 0, moveMs: [], first: 0 };
    this.dead = false; this.seen = true; this.moving = false; this.last = 0; this.changed = 0; this.count = -1;
    this.spin = [0, 0]; this.homing = 0; this.raf = 0; this.lost = 0; this.load = []; this.before = null;
    this.ratio = 0; // set when the first picture is drawn; lowered on slow phones
    this.dark = matchMedia('(prefers-color-scheme: dark)');
    this.tick = this.tick.bind(this);
  }

  async show(model) {
    const t0 = performance.now();
    this.model = model;
    this.report('load');
    this.mesh = buildMesh(model);
    if (!this.mesh.tris) throw new Error('แบบ 3 มิติไม่มีรูปทรง');
    await this.stand();
    if (this.dead) return;
    this.watch();
    this.stats.first = performance.now() - t0;
  }

  // canvas and stage in the page, the part on it, the first picture
  async stand() {
    const stage = this.lost < 3 ? await takeStage({ strict: this.strict }) : null;
    if (this.dead) { if (stage) giveStage(stage); return; }
    if (stage) await stage.ready();
    if (this.dead) { if (stage) giveStage(stage); return; }
    this.stage = stage || new Painter(document.createElement('canvas'));
    this.flat = !stage; // the 2D painter
    this.stage.quick = tempo.quick;
    const c = this.canvas = this.stage.canvas;
    c.style.cssText = 'position:absolute;inset:0;width:100%;height:100%;display:block;touch-action:pan-y;cursor:grab;outline:none';
    c.setAttribute('role', 'img');
    c.setAttribute('aria-label', 'ภาพ 3 มิติของชิ้นงาน (ลากเพื่อหมุน)');
    this.host.prepend(c);
    if (this.withDims && !this.over) {
      this.over = document.createElement('canvas');
      this.over.style.cssText = 'position:absolute;inset:0;width:100%;height:100%;display:block;pointer-events:none';
      this.host.append(this.over);
    }
    this.onLost = (e) => { e.preventDefault(); this.again(); };
    c.addEventListener('webglcontextlost', this.onLost);
    this.unlisten = listen(c, {
      grab: () => { this.spin = [0, 0]; this.homing = 0; this.held = true; c.style.cursor = 'grabbing'; this.touch(); },
      turn: (dx, dy) => { const stuck = this.camera.turn(dx, dy); this.touch(); return stuck; },
      slide: (dx, dy) => { this.camera.slide(dx, dy, this.host.clientHeight || 1); this.touch(); },
      zoom: (k) => { const z = this.camera.zoom; this.camera.zoom = z * k; this.camera.limit(); this.touch(); return Math.abs(this.camera.zoom - z) > 1e-4; },
      release: (vx, vy) => { this.held = false; this.spin = [vx, vy]; c.style.cursor = 'grab'; this.touch(); },
      reset: () => { this.held = false; this.spin = [0, 0]; this.homing = 1; c.style.cursor = 'grab'; this.touch(); },
    });
    this.measure();
    if (!this.camera) {
      this.camera = new Camera(this.look, { dims: this.withDims });
      this.camera.foot = this.withDims ? Math.min(0.2, 32 / this.height) : 0;
      this.camera.setModel(this.mesh, this.width, this.height);
    }
    this.stage.setModel(this.mesh, {
      look: this.look, dark: this.dark.matches, seed: seedOf(this.model.code), text: `${this.model.material} ${this.model.name}`,
      yaw: this.camera.home.yaw, share: this.camera.home.share, names: FINISHES,
    });
    this.touch();
    this.paint(1);
  }

  measure() {
    this.width = Math.max(1, this.host.clientWidth); this.height = Math.max(1, this.host.clientHeight);
    if (!this.ratio) this.ratio = Math.min(tempo.top, window.devicePixelRatio || 1);
    if (this.camera) this.camera.foot = this.withDims ? Math.min(0.2, 32 / this.height) : 0;
  }

  watch() {
    const size = () => {
      const { width, height } = this;
      this.measure();
      if (width !== this.width || height !== this.height) this.touch();
    };
    this.sizes = new ResizeObserver(size); this.sizes.observe(this.host);
    this.sight = new IntersectionObserver((list) => { this.seen = list[list.length - 1].isIntersecting; if (this.seen) this.wake(); });
    this.sight.observe(this.host);
    this.onShow = () => { if (!document.hidden) this.wake(); };
    document.addEventListener('visibilitychange', this.onShow);
    this.onDark = () => { this.stage.paper(this.dark.matches); this.touch(); };
    if (this.look !== 'photo') this.dark.addEventListener('change', this.onDark);
  }

  touch() { this.changed = performance.now(); this.count = -1; this.wake(); }

  wake() { if (!this.raf && !this.dead) { this.last = 0; this.raf = requestAnimationFrame(this.tick); } }

  place(ratio, more) {
    const w = Math.max(1, Math.round(this.width * ratio)); const h = Math.max(1, Math.round(this.height * ratio));
    this.stage.resize(w, h);
    return this.camera.place(w, h, more);
  }

  paint(ease) {
    const p = this.place(this.flat ? Math.min(1.5, this.ratio) : this.ratio * (this.slow || tempo.slow), { ease });
    this.stage.draw(p);
    this.numbers(p);
    this.stats.frames += 1;
    this.report('moving');
  }

  numbers(p) {
    if (!this.over) return;
    const k = Math.min(3, window.devicePixelRatio || 1); const w = Math.round(this.width * k); const h = Math.round(this.height * k);
    if (this.over.width !== w || this.over.height !== h) { this.over.width = w; this.over.height = h; }
    const ctx = this.over.getContext('2d');
    ctx.setTransform(k, 0, 0, k, 0, 0);
    drawDims(ctx, this.mesh, this.model.dims || {}, p, this.width, this.height, this.dark.matches);
  }

  // turning on after the finger left, the way back to the first look
  move(dt) {
    const c = this.camera; let on = false;
    if (this.homing > 0) {
      const k = 1 - Math.exp(-dt * 9);
      let turn = (c.home.yaw - c.yaw) % (2 * Math.PI);
      if (turn > Math.PI) turn -= 2 * Math.PI; if (turn < -Math.PI) turn += 2 * Math.PI;
      c.yaw += turn * k; c.pitch += (c.home.pitch - c.pitch) * k; c.zoom += (1 - c.zoom) * k; c.pan = c.pan.map((v) => v * (1 - k));
      if (Math.abs(turn) + Math.abs(c.home.pitch - c.pitch) + Math.abs(1 - c.zoom) < 0.004) { c.reset(); this.homing = 0; }
      on = true;
    } else if (!this.held && Math.hypot(...this.spin) > 0.02) {
      c.turn(this.spin[0] * dt * 1000, this.spin[1] * dt * 1000);
      const k = Math.exp(-dt * 7);
      this.spin = [this.spin[0] * k, this.spin[1] * k];
      on = true;
    }
    return on;
  }

  tick(now) {
    this.raf = 0;
    if (this.dead || !this.stage || !this.seen || document.hidden) return;
    const dt = this.last ? Math.min(0.1, (now - this.last) / 1000) : 0.016;
    if (this.last && this.moving) this.pace(now - this.last); else this.load = [];
    this.last = now;
    if (this.move(dt)) this.changed = performance.now();
    const quiet = performance.now() - this.changed;
    if (quiet < WAIT || !this.camera.settled || this.held) {
      const fresh = quiet < WAIT || !this.camera.settled;
      if (fresh) this.paint(1 - Math.exp(-dt * 11)); // a finger that only rests draws nothing
      this.moving = fresh; this.count = -1;
      this.raf = requestAnimationFrame(this.tick);
      return;
    }
    this.moving = false;
    if (this.count < 0) {
      if (!this.still()) { this.report('done'); return; }
      this.begun = performance.now();
    }
    this.count = this.stage.add((shift, lens) => this.camera.place(this.stage.w, this.stage.h, {
      shift, lens: this.look === 'photo' ? [lens[0] * LENS, lens[1] * LENS] : [0, 0],
    }));
    if (this.count === 4) this.fourth = performance.now(); // the first ones only wait in line
    if (this.count === 12 && this.ratio > 2 && performance.now() - this.fourth > 8 * 50) { // too many pixels for this phone
      tempo.top = 2; this.ratio = 2; this.count = -1;
      this.raf = requestAnimationFrame(this.tick);
      return;
    }
    if (this.count >= Math.min(FIRST, this.samples)) { this.stage.show(); this.report('draft'); }
    if (this.count >= this.samples || (this.count >= LEAST && performance.now() - this.begun > this.longest)) { this.report('done'); return; }
    this.raf = requestAnimationFrame(this.tick);
  }

  still() { // the full number of pixels again when they were lowered for turning
    if (!this.flat && this.stage.w !== Math.round(this.width * this.ratio)) this.stage.draw(this.place(this.ratio, { ease: 1 }));
    return this.stage.begin();
  }

  // slow phones: fewer light directions and pixels while turning, so the part follows the finger
  pace(ms) {
    const list = this.stats.moveMs;
    list.push(ms);
    if (list.length > 400) list.splice(0, 200);
    this.load.push(ms);
    const n = this.load.length;
    if (this.flat || tempo.fixed || n < 5 || (n < 10 && this.load.reduce((a, b) => a + b, 0) < 400)) return;
    const mean = this.load.sort((a, b) => a - b)[n >> 1]; // the middle one: a single hitch says nothing
    const { stage } = this;
    this.load = [];
    if (mean < 30) { this.before = null; return; }
    if (this.before && mean > this.before.mean * 0.93) { // no quicker than before: the screen sets the pace, not the drawing
      Object.assign(tempo, this.before, { fixed: true });
    } else {
      this.before = { mean, quick: tempo.quick, slow: tempo.slow };
      if (tempo.quick || mean > 90) {
        if (tempo.slow <= 0.5) { tempo.fixed = true; if (mean > 45) this.ratio = Math.min(1.5, this.ratio); }
        tempo.slow = Math.max(0.5, tempo.slow * Math.max(0.5, Math.sqrt(24 / mean)));
      }
      tempo.quick = true;
    }
    stage.quick = tempo.quick;
  }

  again() { // the browser took the graphics away: a new canvas, and after the third time the 2D painter
    if (this.dead) return;
    this.lost += 1;
    this.report('lost');
    this.clear(false);
    setTimeout(() => { if (!this.dead) this.stand().catch(() => this.report('error')); }, 200);
  }

  clear(keep) {
    cancelAnimationFrame(this.raf); this.raf = 0;
    if (this.unlisten) this.unlisten();
    this.unlisten = null;
    if (!this.stage) return;
    this.canvas.removeEventListener('webglcontextlost', this.onLost);
    if (keep && !this.flat) giveStage(this.stage); else { this.stage.dispose(); this.canvas.remove(); }
    this.stage = null; this.count = -1; this.held = false;
  }

  destroy() {
    if (this.dead) return;
    this.dead = true;
    this.clear(true);
    if (this.sizes) this.sizes.disconnect();
    if (this.sight) this.sight.disconnect();
    if (this.onShow) document.removeEventListener('visibilitychange', this.onShow);
    if (this.onDark) this.dark.removeEventListener('change', this.onDark);
    if (this.over) this.over.remove();
  }
}
