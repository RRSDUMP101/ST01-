// The picture of a part, drawn with three.js: the part under the light of the hall (light.js), its shadow on the floor,
// the floor itself. While the part is turned every picture is drawn at once; when it stands still, pictures with other
// light directions, parts of a pixel and places on the lens are added up until the shadows are soft and the edges clean.
import * as G from './glsl.js';
import { FINISHES } from './mesh.js';
import { Light, lightView } from './light.js';

let T = null;
let loading = null;
export function loadThree() { // 170 KB, only when a model is shown
  if (!loading) {
    loading = import('../../vendor/three.module.min.js').then((m) => { T = m; return m; })
      .catch((e) => { loading = null; throw e; });
  }
  return loading;
}

const COLS = 8; const ROWS = G.DIRS / COLS;
const STEP = 8; // shadow maps made new for every added picture

// finish -> mirror colour + roughness, body colour + bumps, streaks clouds specks pattern (see PART_FRAG); linear colours
const LOOKS = {
  mill: [[0.272, 0.287, 0.288, 0.385], [0.014, 0.023, 0.030, 0.5], [0.42, 0.75, 0.45, 0]],
  steel: [[0.375, 0.378, 0.372, 0.49], [0.034, 0.035, 0.035, 0.5], [0.60, 0.45, 0.25, 0]],
  machined: [[0.47, 0.468, 0.455, 0.38], [0.03, 0.03, 0.03, 0.5], [0.38, 0.25, 0.10, 0]],
  zinc: [[0.45, 0.447, 0.42, 0.38], [0.03, 0.03, 0.026, 0.4], [0.20, 0.50, 0.25, 4]],
  paint: [[0.03, 0.032, 0.034, 0.42], [0.040, 0.046, 0.052, 0.2], [0.05, 0.10, 0.10, 1]],
  primer: [[0.040, 0.036, 0.034, 0.50], [0.105, 0.030, 0.021, 0.8], [0.20, 0.90, 0.70, 0]],
  olive: [[0.046, 0.044, 0.034, 0.36], [0.036, 0.035, 0.017, 0.5], [0.15, 0.80, 0.50, 0]],
  stainless: [[0.56, 0.55, 0.53, 0.27], [0.02, 0.02, 0.02, 0.2], [0.80, 0.06, 0.05, 0]],
  alu: [[0.74, 0.745, 0.75, 0.38], [0.04, 0.04, 0.04, 0.3], [0.70, 0.20, 0.10, 0]],
  checker: [[0.255, 0.268, 0.270, 0.42], [0.020, 0.028, 0.034, 0.5], [0.20, 0.65, 0.50, 2]],
  mesh: [[0.19, 0.21, 0.22, 0.42], [0.022, 0.026, 0.029, 0.5], [0.30, 0.50, 0.40, 3]],
  weld: [[0.27, 0.262, 0.25, 0.54], [0.05, 0.046, 0.042, 1.6], [0.20, 1.10, 0.80, 0]],
  rubber: [[0.045, 0.045, 0.045, 0.52], [0.030, 0.030, 0.031, 0.9], [0.05, 0.50, 0.60, 0]],
  rust: [[0.04, 0.034, 0.03, 0.80], [0.120, 0.048, 0.022, 1.0], [0.25, 1.30, 0.80, 5]],
};
// checker plate and perforated sheet come in other metals too: read from the material and the name of the part
const OF_ALU = /\bAL\b|alu|อลู|อะลู/i; const OF_STAINLESS = /\bSUS|stainless|สแตนเลส|\b(201|304|316)\b/i;
function lookOf(finish, text) {
  const own = LOOKS[finish];
  const metal = finish !== 'checker' && finish !== 'mesh' ? null : OF_ALU.test(text) ? LOOKS.alu : OF_STAINLESS.test(text) ? LOOKS.stainless : null;
  return metal ? [metal[0], metal[1], [...metal[2].slice(0, 3), own[2][3]]] : own;
}
FINISHES.forEach((f) => { if (!LOOKS[f]) throw new Error(`no look for ${f}`); });

const srgb = (hex) => [1, 3, 5].map((i) => { const c = parseInt(hex.slice(i, i + 2), 16) / 255; return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4; });
// the light that gives this colour after the film curve of PICTURE
function beforeFilm(y) {
  const film = (x) => {
    if (x >= 0.56) return 1 - 0.44 * Math.exp(-(x - 0.56) / 0.44);
    const k = Math.min(1, x / 0.22); const s = 1 - k * k * (3 - 2 * k);
    return 0.22 * (x / 0.22) ** 1.36 * s + x * (1 - s);
  };
  let lo = 0; let hi = 4;
  for (let i = 0; i < 40; i += 1) { const m = (lo + hi) / 2; if (film(m) < y) lo = m; else hi = m; }
  return lo;
}
const PAPER = {
  light: { top: '#F7F9FC', low: '#DFE6EF', shade: '#9AA7B8', line: '#1C2B3E' },
  dark: { top: '#1B2A40', low: '#0E1828', shade: '#040912', line: '#060B13' },
};

const halton = (i, b) => { let f = 1; let r = 0; let n = i; while (n > 0) { f /= b; r += f * (n % b); n = Math.floor(n / b); } return r; };

export const contextOf = (canvas) => (typeof WebGL2RenderingContext === 'undefined' ? null
  : canvas.getContext('webgl2', { alpha: false, antialias: true, depth: true, stencil: false, powerPreference: 'high-performance' }));

export class Stage {
  constructor(canvas, { tile = 384, strict = false } = {}) {
    const gl = contextOf(canvas);
    if (!gl) throw new Error('no webgl2');
    this.canvas = canvas;
    this.gl = gl;
    this.r = new T.WebGLRenderer({ canvas, context: gl, antialias: true, alpha: false });
    this.r.autoClear = false;
    this.r.debug.checkShaderErrors = strict;
    this.r.setPixelRatio(1);
    this.canAdd = !!(gl.getExtension('EXT_color_buffer_float') || gl.getExtension('EXT_color_buffer_half_float'));
    this.tile = tile;
    this.quick = false; // a slow phone: less light directions while the part is turned
    this.cam = new T.Camera();
    this.trash = [];
    this.make();
  }

  keep(x) { this.trash.push(x); return x; }

  material(vertexShader, fragmentShader, uniforms, more = {}) {
    return this.keep(new T.RawShaderMaterial({
      glslVersion: T.GLSL3, vertexShader, fragmentShader, uniforms, depthTest: false, depthWrite: false, ...more,
    }));
  }

  target(w, h, more = {}) {
    return new T.WebGLRenderTarget(w, h, {
      depthBuffer: false, stencilBuffer: false, generateMipmaps: false, minFilter: T.LinearFilter, magFilter: T.LinearFilter, ...more,
    });
  }

  make() {
    const u = (value) => ({ value });
    const D = G.DIRS;
    // values shared by several shaders
    this.u = {
      uDir: u(new Float32Array(4 * D)), uTA: u(new Float32Array(4 * D)), uTB: u(new Float32Array(4 * D)),
      uMid: u([0, 0, 0, 1]), uTile: u([COLS, 1 / COLS, 1 / ROWS, this.tile]), uDirs: u([0, D]),
      uDepths: u(null), uShade: u(null), uMetal: u(null), uFloor: u(null), uGrain: u(null),
      uBox: u([0, 0, 1, 1]), uArea: u([0, 0, 1, 1]), uTurn: u([1, 0]), uGain: u(1),
      uMode: u([1, 0, 10, 0]), uEye: u([0, 0, 1]), uVP: u(new Float32Array(16)),
      uRight: u([1, 0, 0, 0]), uUp: u([0, 1, 0, 0]), uFwd: u([0, 0, -1, 0]),
      uLook: u([1, 0, 0, 1]), uSize: u([1, 1, 1, 1]), uTint: u([1, 1, 1]), uLine: u([0, 0, 0, 0]), uSheet: u([0, 0, 0, 0]), uFloorColor: u([0.3, 0.295, 0.285]),
      uF0: u(new Float32Array(4 * G.KINDS)), uKd: u(new Float32Array(4 * G.KINDS)), uHow: u(new Float32Array(4 * G.KINDS)),
      uPaper: u(new Float32Array(9)),
    };
    const pick = (names) => Object.fromEntries(names.split(' ').map((n) => [n, this.u[n]]));
    const picture = 'uLook uSize uTint';
    const hall = 'uTurn uGain';
    const maps = 'uDir uTA uTB uMid uTile uDepths';

    const tri = this.keep(new T.BufferGeometry());
    tri.setAttribute('position', new T.BufferAttribute(new Float32Array([-1, -1, 0, 3, -1, 0, -1, 3, 0]), 3));
    this.full = new T.Mesh(tri);
    this.full.frustumCulled = false;
    this.flat = new T.Scene(); this.flat.add(this.full); this.flat.matrixWorldAutoUpdate = false;

    // shadow maps of all directions in one picture; the hardware compares and blends four pixels
    const depth = new T.DepthTexture(COLS * this.tile, ROWS * this.tile, T.UnsignedShortType);
    depth.compareFunction = T.LessEqualCompare;
    depth.minFilter = T.LinearFilter; depth.magFilter = T.LinearFilter;
    this.depths = this.keep(this.target(COLS * this.tile, ROWS * this.tile, {
      format: T.RedFormat, depthBuffer: true, depthTexture: depth, minFilter: T.NearestFilter, magFilter: T.NearestFilter,
    }));
    this.depths.scissorTest = true;
    this.u.uDepths.value = depth;
    this.depthMat = this.material(G.DEPTH_VERT, G.DEPTH_FRAG, { uA: u([0, 0, 0, 0]), uB: u([0, 0, 0, 0]), uC: u([0, 0, 0, 0]) }, {
      depthTest: true, depthWrite: true, colorWrite: false, side: T.BackSide,
    });

    const add = { blending: T.CustomBlending, blendSrc: T.OneFactor, blendDst: T.OneFactor, blendEquation: T.AddEquation };
    this.shadeMat = this.material(G.FULL_VERT, G.SHADE_FRAG, { ...pick(`${maps} uBox`), uRange: u([0, D]) }, this.canAdd ? add : {});
    this.copyMat = this.material(G.FULL_VERT, G.COPY_FRAG, { uFrame: u(null) }, add);
    this.showMat = this.material(G.FULL_VERT, G.SHOW_FRAG, { uSum: u(null), uSharp: u(0), ...pick(picture) });

    this.bakers = {
      metal: this.material(G.FULL_VERT, G.METAL_FRAG, {}),
      grain: this.material(G.FULL_VERT, G.GRAIN_FRAG, {}),
      floor: this.material(G.FULL_VERT, G.FLOOR_FRAG, { uArea: this.u.uArea, uJoint: u([0, 1, 0, 0]), uWorn: u(0.3), uSeed: u([0, 0]) }),
    };
    this.partMat = this.material(G.PART_VERT, G.PART_FRAG, {
      ...pick(`uVP uEye uF0 uKd uHow uDirs uMetal uShade uBox uMode uLine uSheet uFloorColor ${maps} ${hall} ${picture}`),
    }, { depthTest: true, depthWrite: true, side: T.DoubleSide });
    this.backMat = this.material(G.BACK_VERT, G.BACK_FRAG, {
      ...pick(`uRight uUp uFwd uEye uMode uFloor uGrain uShade uArea uBox uPaper ${hall} ${picture}`),
    }, { depthTest: true, depthFunc: T.LessEqualDepth });
    this.part = new T.Mesh(new T.BufferGeometry(), this.partMat);
    this.part.frustumCulled = false; this.part.renderOrder = 0;
    this.back = new T.Mesh(tri, this.backMat);
    this.back.frustumCulled = false; this.back.renderOrder = 1; // behind the part: only the pixels it leaves free
    this.scene = new T.Scene(); this.scene.add(this.part, this.back); this.scene.matrixWorldAutoUpdate = false;
    this.caster = new T.Mesh(this.part.geometry, this.depthMat);
    this.caster.frustumCulled = false;
    this.casters = new T.Scene(); this.casters.add(this.caster); this.casters.matrixWorldAutoUpdate = false;
  }

  quad(material, target = null) {
    this.full.material = material;
    this.r.setRenderTarget(target);
    this.r.render(this.flat, this.cam);
  }

  // compiles all shaders at once, beside the page where the browser can do that
  ready() {
    if (!this.compiled) {
      const all = new T.Scene();
      for (const m of this.trash) if (m.isMaterial) all.add(new T.Mesh(this.full.geometry, m));
      if (this.gl.getExtension('KHR_parallel_shader_compile')) this.compiled = this.r.compileAsync(all, this.cam);
      else { this.r.compile(all, this.cam); this.compiled = Promise.resolve(); }
    }
    return this.compiled;
  }

  // a texture computed once
  bake(name, size, more = {}) {
    if (this[name]) this[name].dispose();
    const t = this.target(size, size, {
      generateMipmaps: true, minFilter: T.LinearMipmapLinearFilter, wrapS: T.RepeatWrapping, wrapT: T.RepeatWrapping,
      anisotropy: Math.min(4, this.r.capabilities.getMaxAnisotropy()), ...more,
    });
    this.quad(this.bakers[name], t);
    this[name] = t;
    return t.texture;
  }

  // a new part; look 'photo' | 'model'; seed: its own place on the floor; yaw, share: where the camera stands at first
  // and how much of the picture the part fills there; text: material and name;
  // small: a picture of a card, coarser textures do
  setModel(mesh, { look = 'photo', dark = false, seed = 1, yaw = -2, share = 0.2, text = '', small = false } = {}) {
    const U = this.u; const photo = look === 'photo';
    this.mesh = mesh; this.look = look;
    const g = new T.BufferGeometry();
    g.setAttribute('position', new T.BufferAttribute(mesh.position, 3));
    g.setAttribute('normal', new T.BufferAttribute(mesh.normal, 3));
    g.setAttribute('rim', new T.BufferAttribute(photo ? mesh.rim : mesh.line, 3));
    const kinds = mesh.finishes.slice(0, G.KINDS); const looks = kinds.map((f) => lookOf(f, text));
    const tag = mesh.tag.slice();
    const of = FINISHES.map((f) => Math.max(0, kinds.indexOf(f)));
    for (let i = 0; i < tag.length; i += 4) tag[i] = of[tag[i]];
    g.setAttribute('tag', new T.BufferAttribute(tag, 4));
    g.setAttribute('fold', new T.BufferAttribute(mesh.fold, 2));
    this.part.geometry.dispose();
    this.part.geometry = g; this.caster.geometry = g;
    kinds.forEach((f, i) => {
      const [a, b, c] = looks[i];
      U.uF0.value.set(a, 4 * i); U.uKd.value.set(b, 4 * i); U.uHow.value.set(c, 4 * i);
      if (!photo) { // lighter and duller: the form counts, not the steel
        for (let q = 0; q < 3; q += 1) { U.uF0.value[4 * i + q] = a[q] * 0.9 + (a[1] > 0.12 ? 0.13 : 0.02); U.uKd.value[4 * i + q] = b[q] * 1.15 + (a[1] > 0.12 ? 0.05 : 0.012); }
        U.uF0.value[4 * i + 3] = Math.max(0.48, a[3]);
      }
      // a sheet with its holes really cut needs no drawn holes
      if (f === 'mesh' && mesh.tris > 400) U.uHow.value[4 * i + 3] = 0;
    });
    this.depthMat.side = mesh.solid ? T.BackSide : T.DoubleSide;

    const [l, w, h] = mesh.size; const big = Math.max(l, w, h, 1);
    const thick = mesh.t || 3; const wide = Math.sqrt(l * w); // of a sheet
    const large = photo ? Math.max(0, Math.min(1, (wide - 450) / 900)) : 0;
    U.uSheet.value = [
      Math.max(4, Math.min(24, thick * 2.6)), large,
      photo ? 0.011 * Math.min(1, wide / 1200) * Math.max(0.25, Math.min(1.6, 2.5 / thick)) : 0,
      photo && kinds.includes('mill') && w > 900 && h < 60 ? w / 2 : 0,
    ];
    this.axis = l >= w && l >= h ? 0 : w >= h ? 1 : 2;
    const mid = [0, 1, 2].map((i) => (mesh.min[i] + mesh.max[i]) / 2);
    U.uMid.value = [...mid, 1 / (Math.hypot(l, w, h) * 1.02 + 4)];
    const turn = -Math.PI / 2 - yaw; // the hall is turned so that the part is seen against its bright side
    this.light = new Light(turn);
    U.uTurn.value = [Math.cos(turn), Math.sin(turn)];
    U.uGain.value = this.light.gain;

    // the floor's own light: a piece around the part, wide enough for its shadow
    const pad = Math.min(1500, h * 2.4 + 24 + Math.min(l, w) * 0.12);
    const bx = l / 2 + pad; const by = w / 2 + pad;
    U.uBox.value = [mid[0], mid[1], bx, by];
    const k = Math.sqrt((512 * 384) / (bx * by));
    const size = [bx * k, by * k].map((v) => Math.max(128, Math.min(1024, Math.round(v / 16) * 16)));
    if (this.shade) this.shade.dispose();
    this.shade = this.target(size[0], size[1], { format: T.RGFormat, type: this.canAdd ? T.HalfFloatType : T.UnsignedByteType });
    U.uShade.value = this.shade.texture;

    U.uMode.value[3] = photo ? 0 : 1;
    if (!U.uMetal.value) U.uMetal.value = this.bake('metal', 512);
    if (photo) {
      // the phone sets the exposure by what fills the picture: bright metal makes the floor darker
      const glow = Math.max(...looks.map(([a, b]) => a[1] + b[1]));
      const mean = 0.29 * (1 - share) + share * Math.max(0.29, glow);
      U.uLook.value = [1.06 * (0.29 / mean) ** 0.7, 0.34, 0.016, 0.94]; U.uTint.value = [1.0, 0.995, 0.985]; U.uLine.value = [0, 0, 0, 0];
      const half = Math.max(300, big * 1.55);
      U.uArea.value = [mid[0], mid[1], half, 280];
      if (!U.uGrain.value) U.uGrain.value = this.bake('grain', small ? 512 : 1024);
      const away = [-Math.cos(yaw - 0.16), -Math.sin(yaw - 0.16)];
      const reach = Math.abs(away[0]) * l * 0.5 + Math.abs(away[1]) * w * 0.5;
      const joint = big > 700 && seed % 3 !== 0 ? [...away, reach + big * (0.10 + (seed % 7) * 0.02), 1] : [0, 1, 0, 0];
      const f = this.bakers.floor.uniforms;
      f.uJoint.value = joint; f.uWorn.value = 0.16 + 0.24 * Math.min(1, big / 1500);
      f.uSeed.value = [(seed % 8191) * 7.31 - 30000, ((seed >> 5) % 8191) * 6.17 - 25000];
      U.uFloor.value = this.bake('floor', small ? 512 : 1024, { wrapS: T.MirroredRepeatWrapping, wrapT: T.MirroredRepeatWrapping });
    } else {
      this.paper(dark);
    }
    this.lightUp();
  }

  paper(dark) {
    const c = dark ? PAPER.dark : PAPER.light; const U = this.u;
    U.uLook.value = [1, 0, 0.004, 1]; U.uTint.value = [1, 1, 1];
    U.uPaper.value.set([c.top, c.low, c.shade].flatMap((x) => srgb(x).map(beforeFilm)));
    U.uLine.value = [...srgb(c.line), 0.8];
  }

  // shadow map number i seen from the next direction of the light
  aim(i) {
    const U = this.u; const t = this.tile;
    const s = this.light.sample();
    const v = lightView(s, { min: this.mesh.min, max: this.mesh.max, axis: this.axis }, t);
    U.uDir.value.set([s[0], s[1], s[2], s[3] / G.DIRS], 4 * i);
    U.uTA.value.set(v.a, 4 * i); U.uTB.value.set(v.b, 4 * i);
    const [mx, my, mz, k] = U.uMid.value;
    const d = this.depthMat.uniforms;
    d.uA.value = v.a; d.uB.value = v.b;
    d.uC.value = [-s[0] * k, -s[1] * k, -s[2] * k, 0.5 + (mx * s[0] + my * s[1] + mz * s[2]) * k];
    const x = (i % COLS) * t; const y = Math.floor(i / COLS) * t;
    this.depths.viewport.set(x, y, t, t); this.depths.scissor.set(x, y, t, t);
    this.r.setRenderTarget(this.depths);
    this.r.clear(false, true, false);
    this.r.render(this.casters, this.cam);
  }

  addShade(from, to) {
    this.shadeMat.uniforms.uRange.value = [from, to];
    this.quad(this.shadeMat, this.shade);
  }

  lightUp() {
    for (let i = 0; i < G.DIRS; i += 1) this.aim(i);
    this.r.setRenderTarget(this.shade);
    this.r.setClearColor(0x000000, 0);
    this.r.clear(true, false, false);
    this.addShade(0, G.DIRS);
    this.turnOf = 0;
  }

  resize(w, h) {
    if (this.w === w && this.h === h) return;
    this.w = w; this.h = h;
    this.r.setSize(w, h, false);
    this.u.uSize.value = [w, h, 1 / w, 1 / h];
    if (this.frame) { this.frame.dispose(); this.sum.dispose(); }
    this.frame = null; this.sum = null;
  }

  look3(place) {
    const U = this.u;
    U.uEye.value = place.eye;
    place.rows.forEach((r, i) => U.uVP.value.set(r, 4 * i));
    U.uRight.value = place.right; U.uUp.value = place.up; U.uFwd.value = place.fwd;
  }

  // one picture straight to the screen (while the part moves)
  draw(place) {
    this.look3(place);
    const m = this.u.uMode.value; m[0] = 1; m[1] = 0; m[2] = 10;
    this.u.uDirs.value = [0, this.quick ? G.DIRS / 2 : G.DIRS];
    this.r.setRenderTarget(null);
    this.r.clear(true, true, false);
    this.r.render(this.scene, this.cam);
  }

  // ---- adding up while the part stands still
  begin() {
    if (!this.canAdd) return false;
    if (!this.frame) {
      const kind = { type: T.HalfFloatType, minFilter: T.NearestFilter, magFilter: T.NearestFilter };
      this.frame = this.target(this.w, this.h, { ...kind, depthBuffer: true });
      this.sum = this.target(this.w, this.h, kind);
    }
    this.r.setRenderTarget(this.sum);
    this.r.setClearColor(0x000000, 0);
    this.r.clear(true, false, false);
    this.count = 0;
    return true;
  }

  // placeOf(shift, lens) -> the camera moved by a part of a pixel and on the opening of the lens (-1..1)
  add(placeOf) {
    const n = this.count + 1;
    for (let k = 0; k < STEP; k += 1) this.aim(this.turnOf + k);
    this.addShade(this.turnOf, this.turnOf + STEP);
    this.turnOf = (this.turnOf + STEP) % G.DIRS;
    this.u.uDirs.value = [(this.turnOf + G.DIRS - 2 * STEP) % G.DIRS, 2 * STEP]; // the new ones and those before
    // a pixel is seen a little wider than it is (tent), as film and sensors do
    const tent = (v) => (v < 0.5 ? Math.sqrt(2 * v) - 1 : 1 - Math.sqrt(2 - 2 * v));
    const a = 2 * Math.PI * halton(n, 5); const q = Math.sqrt(halton(n, 7));
    this.look3(placeOf([tent(halton(n, 2)) * 0.8, tent(halton(n, 3)) * 0.8], [q * Math.cos(a), q * Math.sin(a)]));
    const m = this.u.uMode.value; m[0] = 0; m[1] = n; m[2] = 14;
    this.r.setRenderTarget(this.frame);
    this.r.clear(true, true, false);
    this.r.render(this.scene, this.cam);
    this.copyMat.uniforms.uFrame.value = this.frame.texture;
    this.quad(this.copyMat, this.sum);
    this.count = n;
    return n;
  }

  show() {
    this.showMat.uniforms.uSum.value = this.sum.texture;
    this.showMat.uniforms.uSharp.value = this.look === 'photo' ? 0.55 : 0;
    this.quad(this.showMat, null);
  }

  dispose() {
    for (const t of [this.frame, this.sum, this.shade, this.metal, this.grain, this.floor]) if (t) t.dispose();
    this.part.geometry.dispose();
    for (const x of this.trash) x.dispose();
    this.trash = [];
    this.r.dispose();
    const lose = this.gl.getExtension('WEBGL_lose_context');
    if (lose && !this.gl.isContextLost()) lose.loseContext(); // gives the memory back at once
  }
}
