// Where the camera stands: framing of a part (all of it in the picture, long thin parts across the corner of the
// picture as people photograph them), turning, zooming, moving. Millimetres, Z up; no WebGL here.

export const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
const along = (p, d, k) => [p[0] + d[0] * k, p[1] + d[1] * k, p[2] + d[2] * k];
const RAD = Math.PI / 180;

// the axes of the picture for a camera that stands at `yaw` around the part and `pitch` above the floor
export function axesOf(yaw, pitch) {
  const cp = Math.cos(pitch); const sp = Math.sin(pitch); const cy = Math.cos(yaw); const sy = Math.sin(yaw);
  return { fwd: [-cp * cy, -cp * sy, -sp], right: [-sy, cy, 0], up: [-sp * cy, -sp * sy, cp] };
}

// the nearest place in this direction that sees every point; kx, ky = half size of the picture at a distance of 1
export function fit(points, axes, kx, ky) {
  let a = -Infinity; let b = -Infinity; let c = -Infinity; let d = -Infinity;
  for (const p of points) {
    const x = dot(p, axes.right); const y = dot(p, axes.up); const z = dot(p, axes.fwd);
    a = Math.max(a, x - kx * z); b = Math.max(b, -x - kx * z);
    c = Math.max(c, y - ky * z); d = Math.max(d, -y - ky * z);
  }
  const back = Math.min(-(a + b) / (2 * kx), -(c + d) / (2 * ky));
  return [(a - b) / 2, (c - d) / 2, back]; // right, up, forward
}

function hullArea(pts) {
  const p = pts.slice().sort((a, b) => a[0] - b[0] || a[1] - b[1]);
  const turn = (o, a, b) => (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0]);
  const half = (list) => {
    const h = [];
    for (const q of list) { while (h.length > 1 && turn(h[h.length - 2], h[h.length - 1], q) <= 0) h.pop(); h.push(q); }
    h.pop();
    return h;
  };
  const h = half(p).concat(half(p.reverse()));
  let s = 0;
  for (let i = 0; i < h.length; i += 1) { const q = h[(i + 1) % h.length]; s += h[i][0] * q[1] - q[0] * h[i][1]; }
  return Math.abs(s) / 2;
}

// the first look at a part: the direction that fills the picture best, not steeper or flatter than people hold a phone
export function homeView(mesh, aspect, look, fov, points = mesh.points) {
  const photo = look === 'photo';
  const [l, w, h] = mesh.size;
  const tall = h / Math.max(1, Math.min(l, w)); // a box or a bracket is seen from lower down than a plate
  const steep = photo ? (tall > 0.9 ? 33 : tall > 0.35 ? 39 : 46) : (tall > 0.9 ? 27 : tall > 0.35 ? 32 : 38);
  const ky = Math.tan(fov * RAD * 0.5); const kx = ky * aspect;
  let best = null;
  for (let yaw = 12; yaw <= 58; yaw += 4) {
    for (const lift of [-5, 0, 5]) {
      const pitch = (steep + lift) * RAD; const y = (-90 - yaw) * RAD;
      const axes = axesOf(y, pitch);
      const at = fit(points, axes, kx * 0.9, ky * 0.9);
      const flat = mesh.points.map((p) => {
        const z = dot(p, axes.fwd) - at[2];
        return [(dot(p, axes.right) - at[0]) / (z * kx), (dot(p, axes.up) - at[1]) / (z * ky)];
      });
      const share = hullArea(flat) / 4; // of the picture
      const score = Math.sqrt(share) * (1 - Math.abs(yaw - 30) * 0.0035 - Math.abs(lift) * 0.004);
      if (!best || score > best.score) best = { score, yaw: y, pitch, share };
    }
  }
  return best;
}

// how far the dimension lines stand away from the part
export const lineGap = (mesh) => Math.max(...mesh.size, 1) * 0.045 + 6;

export class Camera {
  constructor(look, { dims = false } = {}) { // dims: leave room for the dimension lines
    this.look = look; this.dims = dims;
    this.fov = 28;
    this.margin = dims ? 0.90 : 0.84;
    this.foot = 0; // part of the height kept free at the bottom (the line with the sizes)
    this.home = { yaw: -2, pitch: 0.7 };
    this.yaw = -2; this.pitch = 0.7; this.zoom = 1; this.pan = [0, 0, 0];
    this.held = 0; this.eased = null;
  }

  setModel(mesh, w, h) {
    this.mesh = mesh;
    this.big = Math.max(mesh.size[0], mesh.size[1], mesh.size[2], 1);
    this.mid = [(mesh.min[0] + mesh.max[0]) / 2, (mesh.min[1] + mesh.max[1]) / 2, (mesh.min[2] + mesh.max[2]) / 2];
    if (this.look === 'photo') { // small parts are photographed from the same distance as big ones, only closer cut
      const k = Math.max(0, Math.min(1, Math.log(this.big / 110) / Math.log(1100 / 110)));
      this.fov = 24 + 21 * k;
    }
    this.points = mesh.points;
    if (this.dims) {
      const o = lineGap(mesh) * 1.1; const { min, max } = mesh;
      this.points = mesh.points.concat([0, 1, 2, 3, 4, 5, 6, 7].map((i) => [i & 1 ? max[0] + o : min[0] - o, i & 2 ? max[1] + o : min[1] - o, i & 4 ? max[2] : min[2]]));
    }
    this.home = homeView(mesh, w / h, this.look, this.fov, this.points);
    // a compact part does not fill the picture: people leave some floor around it
    if (this.look === 'photo') this.margin = Math.max(0.68, Math.min(0.90, 0.90 * Math.sqrt(0.27 / Math.max(0.05, this.home.share))));
    this.reset();
  }

  reset() {
    this.yaw = this.home.yaw; this.pitch = this.home.pitch; this.zoom = 1; this.pan = [0, 0, 0]; this.eased = null;
  }

  limit() {
    const low = this.look === 'photo' ? 7 : -80; // the photo has a floor
    const p = Math.max(low * RAD, Math.min(88 * RAD, this.pitch));
    const free = p !== this.pitch;
    this.pitch = p;
    this.zoom = Math.max(0.1, Math.min(2.2, this.zoom));
    return free;
  }

  // everything the shaders need; ease 0..1 = how fast the framing follows a turn; shift = part of a pixel, lens = place
  // on the opening of the lens (mm) for the blur of near and far things
  place(w, h, { ease = 1, shift = [0, 0], lens = [0, 0] } = {}) {
    const ky = Math.tan(this.fov * RAD * 0.5); const kx = (ky * w) / h;
    const ax = axesOf(this.yaw, this.pitch);
    const at = fit(this.points, ax, kx * this.margin, ky * this.margin * (1 - this.foot));
    const zc = dot(this.mid, ax.fwd);
    let dist = Math.max(zc - at[2], this.big * 0.15);
    // zoomed in: turning does not move the camera to and fro any more
    const loose = Math.max(0, Math.min(1, (this.zoom - 0.5) / 0.4));
    if (loose === 1 || !this.held) this.held = dist;
    dist = dist ** loose * this.held ** (1 - loose);
    const now = [at[0], at[1], dist];
    if (!this.eased || ease >= 1) this.eased = now;
    else this.eased = this.eased.map((v, i) => v + (now[i] - v) * ease);
    this.settled = this.eased.every((v, i) => Math.abs(v - now[i]) < this.big * 0.0008);
    const [ex, ey, ed] = this.eased;
    const focus = along(along(along([0, 0, 0], ax.right, ex), ax.up, ey), ax.fwd, zc);
    const aim = [focus[0] + this.pan[0], focus[1] + this.pan[1], focus[2] + this.pan[2]];
    const D = Math.max(ed * this.zoom, this.big * 0.05, 12);
    let eye = along(aim, ax.fwd, -D);
    if (this.look === 'photo') eye[2] = Math.max(eye[2], this.big * 0.02 + 8);
    eye = along(along(eye, ax.right, lens[0]), ax.up, lens[1]);
    const sx = (2 * shift[0]) / w + lens[0] / (D * kx); const sy = (2 * shift[1]) / h + lens[1] / (D * ky) + this.foot;
    const near = Math.max(1, D * 0.04); const far = D + this.big * 4 + 200;
    const row = (v, k, s) => {
      const r = [0, 1, 2].map((i) => v[i] / k + ax.fwd[i] * s);
      return [...r, -dot(r, eye)];
    };
    const W = [...ax.fwd, -dot(ax.fwd, eye)];
    const za = (far + near) / (far - near); const zb = (-2 * far * near) / (far - near);
    return {
      eye, dist: D, kx, ky, w, h, axes: ax,
      rows: [row(ax.right, kx, sx), row(ax.up, ky, sy), [W[0] * za, W[1] * za, W[2] * za, W[3] * za + zb], W],
      right: [...ax.right.map((v) => v * kx), -sx], up: [...ax.up.map((v) => v * ky), -sy], fwd: [...ax.fwd, 0],
    };
  }

  turn(dx, dy) {
    this.yaw -= dx * 0.0095;
    this.pitch += dy * 0.0085;
    return this.limit(); // true: it cannot tilt further
  }

  slide(dx, dy, h) { // two fingers: the part follows them
    const ax = axesOf(this.yaw, this.pitch);
    const k = (2 * Math.tan(this.fov * RAD * 0.5) * (this.eased ? this.eased[2] : this.big) * this.zoom) / h;
    const far = this.big * 0.9;
    this.pan = this.pan.map((v, i) => Math.max(-far, Math.min(far, v - ax.right[i] * dx * k + ax.up[i] * dy * k)));
  }
}

// a point of the part in the picture (css pixels of a w x h picture)
export function project(place, p, w, h) {
  const [a, b, , d] = place.rows.map((r) => r[0] * p[0] + r[1] * p[1] + r[2] * p[2] + r[3]);
  return [(a / d * 0.5 + 0.5) * w, (0.5 - b / d * 0.5) * h, d];
}
