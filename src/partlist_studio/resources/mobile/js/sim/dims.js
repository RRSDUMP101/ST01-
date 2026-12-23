// L x W x H of the part as dimension lines over the picture (a 2D canvas on top, so the numbers stay sharp).
import { lineGap, project } from './view.js';

const fmt = (v) => Math.round(v).toLocaleString('en-US');

// the three measured edges of the box around the part, always on the sides the camera sees free
function edges(mesh, place) {
  const { min, max } = mesh; const e = place.eye; const off = lineGap(mesh);
  const y = e[1] < (min[1] + max[1]) / 2 ? min[1] : max[1]; const sy = y === min[1] ? -1 : 1;
  const x = e[0] < (min[0] + max[0]) / 2 ? min[0] : max[0]; const sx = x === min[0] ? -1 : 1;
  const z = e[2] >= min[2] ? min[2] : max[2];
  const far = x === min[0] ? max[0] : min[0];
  // height: the upright edge that stands at the side of the picture
  const side = (px, py) => project(place, [px, py, z], 1, 1)[0];
  const a = side(far, y); const b = side(x, -sy < 0 ? min[1] : max[1]);
  const left = a < b ? [far, y, 0, sy] : [x, sy > 0 ? min[1] : max[1], sx, 0];
  return [
    { value: 'l', from: [min[0], y, z], to: [max[0], y, z], out: [0, sy * off, 0] },
    { value: 'w', from: [x, min[1], z], to: [x, max[1], z], out: [sx * off, 0, 0] },
    { value: 'h', from: [left[0], left[1], min[2]], to: [left[0], left[1], max[2]], out: [left[2] * off, left[3] * off, 0] },
  ];
}

export function drawDims(ctx, mesh, dims, place, w, h, dark) {
  ctx.clearRect(0, 0, w, h);
  const ink = dark ? '#9FC2F5' : '#1F4E79'; const paper = dark ? 'rgba(14,24,40,.86)' : 'rgba(250,252,255,.88)';
  ctx.lineWidth = 1.1; ctx.font = '700 11.5px system-ui, -apple-system, "Segoe UI", "Noto Sans Thai", sans-serif';
  ctx.textAlign = 'center'; ctx.textBaseline = 'middle'; ctx.lineCap = 'round';
  const real = { l: Number(dims.l) || mesh.size[0], w: Number(dims.w) || mesh.size[1], h: Number(dims.h) || mesh.size[2] };
  const taken = [];
  for (const e of edges(mesh, place)) {
    if (!(real[e.value] > 0)) continue;
    const at = (p, k) => project(place, p.map((v, i) => v + e.out[i] * k), w, h);
    const a0 = at(e.from, 0.18); const a1 = at(e.from, 1.25); const b0 = at(e.to, 0.18); const b1 = at(e.to, 1.25);
    const a = at(e.from, 1); const b = at(e.to, 1);
    if ([a, b, a0, b0].some((p) => p[2] <= 0)) continue;
    const long = Math.hypot(b[0] - a[0], b[1] - a[1]);
    if (long < 5) continue; // seen from its end
    const line = (p, q) => { ctx.beginPath(); ctx.moveTo(p[0], p[1]); ctx.lineTo(q[0], q[1]); ctx.stroke(); };
    ctx.strokeStyle = ink; ctx.globalAlpha = 0.45; line(a0, a1); line(b0, b1);
    ctx.globalAlpha = 0.95; line(a, b);
    const ux = (b[0] - a[0]) / long; const uy = (b[1] - a[1]) / long;
    ctx.fillStyle = ink;
    if (long > 16) {
      for (const [p, s] of [[a, 1], [b, -1]]) {
        ctx.beginPath(); ctx.moveTo(p[0], p[1]);
        ctx.lineTo(p[0] + s * ux * 7 - uy * 2.6, p[1] + s * uy * 7 + ux * 2.6);
        ctx.lineTo(p[0] + s * ux * 7 + uy * 2.6, p[1] + s * uy * 7 - ux * 2.6);
        ctx.closePath(); ctx.fill();
      }
    }
    const text = fmt(real[e.value]); const tw = ctx.measureText(text).width + 9;
    let mx = (a[0] + b[0]) / 2; let my = (a[1] + b[1]) / 2;
    if (long < tw + 20) { // no room on the line: beside it, away from the part
      const o = at(e.from, 2.2); const dx = o[0] - a[0]; const dy = o[1] - a[1]; const l = Math.hypot(dx, dy) || 1;
      mx += (dx / l) * (tw / 2 + 4); my += (dy / l) * 12;
    }
    // not over another number: step aside until it is free
    const free = (x, y) => x > tw / 2 + 1 && x < w - tw / 2 - 1 && y > 9 && y < h - 9
      && !taken.some((r) => Math.abs(r[0] - x) < (r[2] + tw) / 2 + 1 && Math.abs(r[1] - y) < 18);
    const inX = Math.max(tw / 2 + 2, Math.min(w - tw / 2 - 2, mx)); const inY = Math.max(10, Math.min(h - 10, my));
    const steps = [[0, 0], [0, -18], [0, 18], [-tw - 2, 0], [tw + 2, 0], [0, -36], [0, 36], [-tw - 2, -18], [tw + 2, 18]];
    const step = steps.find(([x, y]) => free(inX + x, inY + y)) || [0, 0];
    mx = inX + step[0]; my = inY + step[1];
    taken.push([mx, my, tw]);
    ctx.fillStyle = paper; ctx.beginPath();
    if (ctx.roundRect) ctx.roundRect(mx - tw / 2, my - 8.5, tw, 17, 5); else ctx.rect(mx - tw / 2, my - 8.5, tw, 17);
    ctx.fill();
    ctx.fillStyle = ink; ctx.fillText(text, mx, my + 0.5);
  }
  ctx.globalAlpha = 1;
}
