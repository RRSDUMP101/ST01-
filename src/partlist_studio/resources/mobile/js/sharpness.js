// Is a photo blurred? The same measure as core/photo_sharp.py on the PC: how much of the finest detail is there beside the next
// coarser, where the picture has most of it - without the grain of the camera, taken where it has least.
const SOFT = 0.22;

function gray(source, w, h) {
  const c = document.createElement('canvas');
  c.width = w; c.height = h;
  const ctx = c.getContext('2d', { willReadFrequently: true });
  ctx.drawImage(source, 0, 0, w, h);
  const p = ctx.getImageData(0, 0, w, h).data;
  const a = new Float32Array(w * h);
  for (let i = 0, k = 0; i < a.length; i += 1, k += 4) a[i] = p[k] * 0.299 + p[k + 1] * 0.587 + p[k + 2] * 0.114;
  return { a, w, h };
}

function half({ a, w, h }) {
  const W = w >> 1; const H = h >> 1; const o = new Float32Array(W * H);
  for (let y = 0; y < H; y += 1) {
    for (let x = 0, i = y * 2 * w; x < W; x += 1, i += 2) o[y * W + x] = (a[i] + a[i + 1] + a[i + w] + a[i + w + 1]) / 4;
  }
  return { a: o, w: W, h: H };
}

// bicubic, twice as wide or as high
const K = [-0.0234375, 0.2265625, 0.8671875, -0.0703125];
function doubled({ a, w, h }) {
  const W = w * 2; const H = h * 2; const m = new Float32Array(W * h); const o = new Float32Array(W * H);
  const at = (v, n) => (v < 0 ? 0 : v >= n ? n - 1 : v);
  for (let x = 0; x < w; x += 1) {
    const s = [at(x - 2, w), at(x - 1, w), x, at(x + 1, w), at(x + 2, w)];
    for (let y = 0; y < h; y += 1) {
      const r = y * w;
      m[y * W + x * 2] = K[0] * a[r + s[0]] + K[1] * a[r + s[1]] + K[2] * a[r + x] + K[3] * a[r + s[3]];
      m[y * W + x * 2 + 1] = K[0] * a[r + s[4]] + K[1] * a[r + s[3]] + K[2] * a[r + x] + K[3] * a[r + s[1]];
    }
  }
  for (let y = 0; y < h; y += 1) {
    const s = [at(y - 2, h) * W, at(y - 1, h) * W, y * W, at(y + 1, h) * W, at(y + 2, h) * W];
    for (let x = 0; x < W; x += 1) {
      o[y * 2 * W + x] = K[0] * m[s[0] + x] + K[1] * m[s[1] + x] + K[2] * m[s[2] + x] + K[3] * m[s[3] + x];
      o[(y * 2 + 1) * W + x] = K[0] * m[s[4] + x] + K[1] * m[s[3] + x] + K[2] * m[s[2] + x] + K[3] * m[s[1] + x];
    }
  }
  return { a: o, w: W, h: H };
}

// mean square of what `a` has more than `b`, per field of k x k
function fields(a, b, k, nx, ny) {
  const out = new Float32Array(nx * ny);
  for (let y = 0; y < ny * k; y += 1) {
    for (let x = 0; x < nx * k; x += 1) {
      const d = a.a[y * a.w + x] - b.a[y * b.w + x];
      out[Math.floor(y / k) * nx + Math.floor(x / k)] += d * d;
    }
  }
  return out.map((v) => v / (k * k));
}

const mean = (l) => l.reduce((s, v) => s + v, 0) / l.length;
const middle = (l) => { const s = [...l].sort((p, q) => p - q); const n = s.length >> 1; return s.length % 2 ? s[n] : (s[n - 1] + s[n]) / 2; };

// null: nothing in the picture to tell it by
export function sharpness(source, width, height, side = 1400) {
  const k = Math.min(1, side / Math.max(width, height));
  const a = gray(source, Math.floor((width * k) / 4) * 4, Math.floor((height * k) / 4) * 4);
  if (Math.min(a.w, a.h) < 72) return 1;
  const b = half(a); const c = half(b);
  const nx = b.w >> 4; const ny = b.h >> 4;
  const fine = fields(a, doubled(b), 32, nx, ny); const next = fields(b, doubled(c), 16, nx, ny);
  const order = [...next.keys()].sort((p, q) => next[p] - next[q]);
  const most = order.slice(-Math.max(4, Math.floor(order.length / 12))); const least = order.slice(0, Math.max(4, Math.floor(order.length / 4)));
  const f = mean(most.map((i) => fine[i])) - 1.2 * middle(least.map((i) => fine[i]));
  const s = mean(most.map((i) => next[i])) - 1.2 * middle(least.map((i) => next[i]));
  return s > 2 ? Math.sqrt(Math.max(0, f) / s) : null;
}

export function isBlurred(source, width, height) {
  const v = sharpness(source, width, height);
  if (v !== null) return v < SOFT;
  // nothing to see at this size: a bare plate - or much too blurred, then a small copy of it shows something
  return [700, 400, 240].some((side) => sharpness(source, width, height, side) !== null);
}
