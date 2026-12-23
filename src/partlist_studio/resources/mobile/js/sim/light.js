// The light of the workshop on the CPU: from which directions it comes (for the small shadow maps) and how bright the
// hall is altogether. hall() is the same hall as in glsl.js - change both together.

const inside = (x, c, h, b) => Math.min(1, Math.max(0, (Math.min(x + b, c + h) - Math.max(x - b, c - h)) / (2 * b)));
const win = (x, c, h, b) => 0.5 * inside(x, c, h, b) + 0.5 * inside(x, c, h, b * 0.5);
const mix = (a, b, k) => a + (b - a) * k;

// brightness seen from p (metres, room axes) in the direction d, blurred by s
export function hall(p, d, s) {
  const up = Math.max(d[2], 0.02); const t = (6.4 - p[2]) / up;
  const cx = p[0] + d[0] * t; const cy = p[1] + d[1] * t;
  const w = 0.015 + t * s; const lx = d[0] / up; const ly = d[1] / up;
  const cr = cy * 0.956 + cx * 0.292; const al = cx * 0.956 - cy * 0.292;
  const la = ly * 0.956 + lx * 0.292; const lb = lx * 0.956 - ly * 0.292;
  const bc = w * Math.sqrt(1 + la * la); const ba = w * Math.sqrt(1 + lb * lb);
  let sky = win(cr, 7.6, 0.95, bc) * 1.25 + win(cr, 1.9, 0.8, bc) * 0.95 + win(cr, -3.8, 0.8, bc) * 0.8 + win(cr, 13.3, 0.8, bc) * 0.9;
  let rib = al / 1.35; rib = Math.abs(rib - Math.floor(rib + 0.5)) * 1.35;
  const k = Math.min(1, Math.max(0, (ba - 0.3) / 0.4));
  sky *= 1 - 0.8 * mix(win(rib, 0, 0.06, Math.max(ba, 0.02)), 0.09, k * k * (3 - 2 * k));
  const roof = 0.347 + sky * 5.18;
  const isRoof = win(cx, 0, 12, w * Math.sqrt(1 + lx * lx)) * win(cy, 3, 14, w * Math.sqrt(1 + ly * ly));
  const ox = p[0]; const oy = p[1] - 3;
  const A = Math.max(d[0] * d[0] + d[1] * d[1], 1e-4); const B = ox * d[0] + oy * d[1];
  const tw = (Math.sqrt(Math.max(B * B - A * (ox * ox + oy * oy - 169), 0)) - B) / A;
  const hx = ox + d[0] * tw; const hy = oy + d[1] * tw;
  const z = p[2] + d[2] * tw; const az = Math.atan2(hx, hy); const bz = 0.03 + tw * s; const by = 0.004 + (tw * s) / 13;
  const door1 = win(az, 0.8, 0.2, by) * win(z, 1.9, 2.1, bz);
  const door2 = win(az, -1.42, 0.26, by) * win(z, 1.8, 2.0, bz);
  const louvre = win(z, 5.0, 0.7, bz) * (0.35 + 0.65 * win(az, 0.1, 1.3, by));
  const gear = win(z, 0.4, 1.1, bz) * (0.6 + 0.4 * win(az, -0.35, 0.3, by));
  let wall = 0.293 * (1 - 0.55 * gear) + (door1 * 5.4 + door2 * 5.8) * 1.02 + louvre * 1.31;
  wall = mix(wall, 0.255, win(z, -6, 6, bz));
  return mix(wall, roof, d[2] > 0 ? isRoof : 0);
}

const ROWS = 14; const COLS = 44;

// Directions in the order they are used: brighter areas of the hall more often, spread evenly (R2 sequence).
export class Light {
  constructor(turn) { // the hall is turned by this angle against the axes of the part
    this.cos = Math.cos(turn); this.sin = Math.sin(turn);
    this.next = 0;
    const lum = []; let sum = 0; let down = 0;
    for (let r = 0; r < ROWS; r += 1) {
      const z = (r + 0.5) / ROWS; const c = Math.sqrt(1 - z * z);
      for (let q = 0; q < COLS; q += 1) {
        const a = ((q + 0.5) / COLS) * 2 * Math.PI;
        const l = hall([0, 0, 0.05], [c * Math.cos(a), c * Math.sin(a), z], 0.09);
        lum.push(l); sum += l; down += l * z;
      }
    }
    const n = lum.length; const omega = (2 * Math.PI) / n;
    this.gain = Math.PI / (down * omega); // the hall times this: a white floor has a brightness of 1
    this.share = lum.map((l) => (0.74 * l) / sum + 0.26 / n);
    this.weight = lum.map((l, i) => l / (this.share[i] * n * (down / n)));
    this.rows = [];
    for (let r = 0; r < ROWS; r += 1) this.rows.push(this.share.slice(r * COLS, (r + 1) * COLS).reduce((x, y) => x + y, 0));
  }

  // the next direction: [x, y, z, weight] in the axes of the part; the weights of n of them must be divided by n
  sample() {
    this.next += 1;
    let v = (0.5 + this.next * 0.5698402909980532) % 1; let u = (0.5 + this.next * 0.7548776662466927) % 1;
    let r = 0;
    while (r < ROWS - 1 && v >= this.rows[r]) { v -= this.rows[r]; r += 1; }
    v = Math.min(0.999, v / this.rows[r]);
    u *= this.rows[r];
    let q = 0;
    while (q < COLS - 1 && u >= this.share[r * COLS + q]) { u -= this.share[r * COLS + q]; q += 1; }
    u = Math.min(0.999, u / this.share[r * COLS + q]);
    const z = Math.max(0.03, (r + v) / ROWS); const c = Math.sqrt(1 - z * z); const a = ((q + u) / COLS) * 2 * Math.PI;
    const x = c * Math.cos(a); const y = c * Math.sin(a);
    return [this.cos * x + this.sin * y, this.cos * y - this.sin * x, z, this.weight[r * COLS + q]];
  }
}

// how the part is seen from the direction d of the light: rows of a matrix that put it into 0..1 across and up
// (the long side of the part along the tile, so a long thin part uses the whole tile) and its depth
export function lightView(d, box, pixels) {
  const { min, max, axis } = box;
  let a = [axis === 0 ? 1 : 0, axis === 1 ? 1 : 0, axis === 2 ? 1 : 0];
  let k = a[0] * d[0] + a[1] * d[1] + a[2] * d[2];
  if (Math.abs(k) > 0.97) { a = axis === 2 ? [1, 0, 0] : [0, 0, 1]; k = a[0] * d[0] + a[2] * d[2]; }
  a = a.map((v, i) => v - d[i] * k);
  const l = Math.hypot(...a); a = a.map((v) => v / l);
  const b = [d[1] * a[2] - d[2] * a[1], d[2] * a[0] - d[0] * a[2], d[0] * a[1] - d[1] * a[0]];
  const row = (v) => {
    let lo = 0; let hi = 0;
    for (let i = 0; i < 3; i += 1) { lo += Math.min(v[i] * min[i], v[i] * max[i]); hi += Math.max(v[i] * min[i], v[i] * max[i]); }
    const pad = ((hi - lo) * 1.6) / pixels + 0.4;
    lo -= pad; hi += pad;
    return [v[0] / (hi - lo), v[1] / (hi - lo), v[2] / (hi - lo), -lo / (hi - lo)];
  };
  return { a: row(a), b: row(b) };
}
