// The same part without WebGL2: every triangle filled row by row with a depth for each pixel, shown on a 2D canvas.
// No textures and no real light, but the shape is right on any phone.

const TONE = {
  mill: [104, 118, 126], steel: [158, 160, 160], machined: [182, 183, 182], zinc: [172, 174, 168], paint: [74, 80, 86], primer: [124, 58, 44],
  olive: [82, 84, 54], stainless: [184, 184, 180], alu: [198, 199, 200], checker: [150, 149, 146], mesh: [112, 122, 128], weld: [150, 146, 138],
  rubber: [48, 48, 50], rust: [134, 84, 54],
};
const MOST = 1.1e6; // pixels of the fine picture at most

export class Painter {
  constructor(canvas) {
    this.canvas = canvas;
    this.ctx = canvas.getContext('2d');
    this.back = document.createElement('canvas');
    this.on = this.back.getContext('2d');
    if (!this.ctx || !this.on) throw new Error('no 2d canvas');
  }

  setModel(mesh, { look = 'photo', dark = false, names = [] } = {}) {
    this.mesh = mesh; this.look = look; this.dark = dark; this.names = names;
    this.at = new Float32Array(mesh.count * 6); // x, y, 1 / distance, r, g, b of every corner
  }

  paper(dark) { this.dark = dark; }

  resize(w, h) { if (this.canvas.width !== w || this.canvas.height !== h) { this.canvas.width = w; this.canvas.height = h; } }

  draw(place) { this.place = place; this.paint(1); }

  begin() { // the part stands still: once more, finer
    if (this.place) this.paint(Math.min(2, Math.sqrt(MOST / (this.canvas.width * this.canvas.height))));
    return false;
  }

  paint(fine) {
    const { canvas, ctx, back, on } = this;
    const W = Math.max(1, Math.round(canvas.width * fine)); const H = Math.max(1, Math.round(canvas.height * fine));
    if (!this.image || this.image.width !== W || this.image.height !== H) {
      back.width = W; back.height = H;
      this.image = on.createImageData(W, H); this.pixels = new Uint32Array(this.image.data.buffer); this.depth = new Float32Array(W * H);
    }
    this.pixels.fill(0); this.depth.fill(0);
    this.corners(W, H);
    this.faces(W, H);
    if (this.look !== 'photo') this.lines(W, H, fine);
    on.putImageData(this.image, 0, 0);
    this.ground();
    ctx.imageSmoothingEnabled = true; ctx.imageSmoothingQuality = 'high';
    ctx.drawImage(back, 0, 0, canvas.width, canvas.height);
  }

  corners(W, H) {
    const { mesh, at, names } = this; const { position: p, normal: q, tag } = mesh; const [X, Y, , D] = this.place.rows; const eye = this.place.eye;
    for (let i = 0; i < mesh.count; i += 1) {
      const x = p[3 * i]; const y = p[3 * i + 1]; const z = p[3 * i + 2]; const o = 6 * i;
      const d = D[0] * x + D[1] * y + D[2] * z + D[3]; const k = d > 1 ? 1 / d : 0;
      at[o] = ((X[0] * x + X[1] * y + X[2] * z + X[3]) * k * 0.5 + 0.5) * W;
      at[o + 1] = (0.5 - (Y[0] * x + Y[1] * y + Y[2] * z + Y[3]) * k * 0.5) * H;
      at[o + 2] = k;
      // light from above and from one side, a soft window in what the steel mirrors
      let vx = eye[0] - x; let vy = eye[1] - y; let vz = eye[2] - z; const l = Math.sqrt(vx * vx + vy * vy + vz * vz) || 1; vx /= l; vy /= l; vz /= l;
      let nx = q[3 * i]; let ny = q[3 * i + 1]; let nz = q[3 * i + 2]; let nv = nx * vx + ny * vy + nz * vz;
      if (nv < 0 && !mesh.solid) { nx = -nx; ny = -ny; nz = -nz; nv = -nv; }
      const up = 2 * nv * nz - vz; const gleam = Math.max(0, 1 - Math.abs(up - 0.62) / 0.4);
      const s = 0.50 + 0.36 * Math.max(0, nz) + 0.20 * Math.max(0, -nx * 0.5 - ny * 0.8) - 0.12 * Math.max(0, -nz) + 0.22 * gleam * gleam + (tag[4 * i + 2] ? 0.2 : 0);
      const c = TONE[names[tag[4 * i]]] || TONE.mill;
      at[o + 3] = c[0] * s; at[o + 4] = c[1] * s; at[o + 5] = c[2] * s;
    }
  }

  faces(W, H) {
    const { mesh, at, pixels, depth } = this;
    for (let f = 0; f < mesh.tris; f += 1) {
      const a = 18 * f; const b = a + 6; const c = a + 12;
      const za = at[a + 2]; const zb = at[b + 2]; const zc = at[c + 2];
      if (!za || !zb || !zc) continue; // beside or behind the camera
      const xa = at[a]; const ya = at[a + 1]; const xb = at[b]; const yb = at[b + 1]; const xc = at[c]; const yc = at[c + 1];
      const x1 = xb - xa; const y1 = yb - ya; const x2 = xc - xa; const y2 = yc - ya; const det = x1 * y2 - x2 * y1;
      if (Math.abs(det) < 1e-7 || (det > 0 && mesh.solid)) continue; // seen from its edge or from behind
      const from = Math.max(0, Math.ceil(Math.min(ya, yb, yc) - 0.5)); const to = Math.min(H - 1, Math.ceil(Math.max(ya, yb, yc) - 0.5) - 1);
      const gx = (o) => ((at[b + o] - at[a + o]) * y2 - (at[c + o] - at[a + o]) * y1) / det;
      const gy = (o) => ((at[c + o] - at[a + o]) * x1 - (at[b + o] - at[a + o]) * x2) / det;
      const zx = gx(2); const zy = gy(2); const rx = gx(3); const ry = gy(3); const ux = gx(4); const uy = gy(4); const wx = gx(5); const wy = gy(5);
      for (let y = from; y <= to; y += 1) {
        const Y = y + 0.5; let lo = Infinity; let hi = -Infinity;
        if ((ya <= Y) !== (yb <= Y)) { const x = xa + ((Y - ya) * x1) / y1; lo = Math.min(lo, x); hi = Math.max(hi, x); }
        if ((ya <= Y) !== (yc <= Y)) { const x = xa + ((Y - ya) * x2) / y2; lo = Math.min(lo, x); hi = Math.max(hi, x); }
        if ((yb <= Y) !== (yc <= Y)) { const x = xb + ((Y - yb) * (xc - xb)) / (yc - yb); lo = Math.min(lo, x); hi = Math.max(hi, x); }
        const left = Math.max(0, Math.ceil(lo - 0.5)); const right = Math.min(W - 1, Math.ceil(hi - 0.5) - 1);
        const dx = left + 0.5 - xa; const dy = Y - ya;
        let z = za + zx * dx + zy * dy; let r = at[a + 3] + rx * dx + ry * dy; let g = at[a + 4] + ux * dx + uy * dy; let u = at[a + 5] + wx * dx + wy * dy;
        for (let x = left, k = y * W + left; x <= right; x += 1, k += 1) {
          if (z > depth[k]) {
            depth[k] = z;
            const R = r < 0 ? 0 : r > 255 ? 255 : r | 0; const G = g < 0 ? 0 : g > 255 ? 255 : g | 0; const B = u < 0 ? 0 : u > 255 ? 255 : u | 0;
            pixels[k] = 0xFF000000 | (B << 16) | (G << 8) | R;
          }
          z += zx; r += rx; g += ux; u += wx;
        }
      }
    }
  }

  // the edges of the technical look, where nothing is in front of them
  lines(W, H, fine) {
    const { edges } = this.mesh; const { depth, pixels } = this; const [X, Y, , D] = this.place.rows; const ink = this.dark ? 0.35 : 0.42;
    const put = (i) => {
      const x = edges[i]; const y = edges[i + 1]; const z = edges[i + 2]; const d = D[0] * x + D[1] * y + D[2] * z + D[3];
      return d > 1 ? [((X[0] * x + X[1] * y + X[2] * z + X[3]) / d * 0.5 + 0.5) * W, (0.5 - (Y[0] * x + Y[1] * y + Y[2] * z + Y[3]) / d * 0.5) * H, 1 / d] : null;
    };
    for (let e = 0; e < edges.length; e += 6) {
      const a = put(e); const b = put(e + 3);
      if (!a || !b) continue;
      const n = Math.min(4000, Math.ceil(Math.max(Math.abs(b[0] - a[0]), Math.abs(b[1] - a[1])))) || 1; const wide = Math.abs(b[0] - a[0]) > Math.abs(b[1] - a[1]) ? W : 1;
      for (let s = 0; s <= n; s += 1) {
        const x = (a[0] + ((b[0] - a[0]) * s) / n) | 0; const y = (a[1] + ((b[1] - a[1]) * s) / n) | 0; const z = (a[2] + ((b[2] - a[2]) * s) / n) * 1.004;
        if (x < 0 || y < 0 || x >= W - 1 || y >= H - 1) continue;
        for (let t = 0; t < (fine > 1.4 ? 2 : 1); t += 1) {
          const k = y * W + x + t * wide; const c = pixels[k];
          if (c && z >= depth[k]) { pixels[k] = 0xFF000000 | (((c >> 16 & 255) * ink) << 16) | (((c >> 8 & 255) * ink) << 8) | ((c & 255) * ink); depth[k] = Math.max(depth[k], z * 1.01); }
        }
      }
    }
  }

  ground() { // paper or floor with a soft shadow below the part
    const { ctx, mesh, place } = this; const { width: W, height: H } = this.canvas; const photo = this.look === 'photo';
    const g = ctx.createLinearGradient(0, 0, 0, H);
    const [top, low] = photo ? ['#77736F', '#A19B95'] : this.dark ? ['#1B2A40', '#0E1828'] : ['#F7F9FC', '#DFE6EF'];
    g.addColorStop(0, top); g.addColorStop(1, low);
    ctx.fillStyle = g; ctx.fillRect(0, 0, W, H);
    if (place.eye[2] < mesh.max[2] * 0.3) return;
    const [X, Y, , D] = place.rows; const { min, max } = mesh; const o = 2;
    const pts = [[min[0] - o, min[1] - o], [max[0] + o, min[1] - o], [max[0] + o, max[1] + o], [min[0] - o, max[1] + o]].map(([x, y]) => {
      const d = D[0] * x + D[1] * y + D[3];
      return d > 1 ? [((X[0] * x + X[1] * y + X[3]) / d * 0.5 + 0.5) * W, (0.5 - (Y[0] * x + Y[1] * y + Y[3]) / d * 0.5) * H] : null;
    });
    if (pts.some((p) => !p)) return;
    ctx.save(); // drawn outside the picture, only its blurred shadow falls into it
    ctx.shadowColor = photo ? 'rgba(18,17,16,.55)' : this.dark ? 'rgba(0,0,0,.6)' : 'rgba(40,58,82,.38)';
    ctx.shadowBlur = Math.max(6, Math.min(W * 0.08, ((mesh.size[2] * 0.5 + 6) / (place.dist * place.kx)) * W));
    ctx.shadowOffsetX = 4 * W; ctx.beginPath();
    pts.forEach(([x, y], i) => { if (i) ctx.lineTo(x - 4 * W, y); else ctx.moveTo(x - 4 * W, y); });
    ctx.fillStyle = '#000'; ctx.fill(); ctx.restore();
  }

  dispose() { for (const c of [this.canvas, this.back]) { c.width = 0; c.height = 0; } this.image = null; }
}
