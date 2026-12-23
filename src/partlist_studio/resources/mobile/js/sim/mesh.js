// The mesh of a model made ready for drawing: normals that are smooth over bends and round holes and sharp at creases,
// the cut edges of the sheet, the direction the steel was rolled, the lines a press brake leaves beside a bend.
// Plain arrays, no WebGL: the 2D painter uses it too.

const CREASE = Math.cos((38 * Math.PI) / 180); // a bend is drawn with steps of 10-25 degrees, a cut edge has 90
const FLAT = Math.cos((0.8 * Math.PI) / 180);
const FAR = 1e5; // "no crease on this side of the triangle"
// finishes that are sheet or bar steel: their narrow side faces are laser / saw cuts
const SHEET = new Set(['mill', 'steel', 'stainless', 'alu', 'checker', 'mesh', 'rust']);
const PRESSED = new Set(['mill', 'stainless', 'alu', 'checker', 'mesh']); // folded from sheet

export const FINISHES = ['mill', 'steel', 'machined', 'zinc', 'paint', 'primer', 'olive', 'stainless', 'alu', 'checker', 'mesh',
  'weld', 'rubber', 'rust'];

const long = (x, y, z) => Math.sqrt(x * x + y * y + z * z); // Math.hypot is ten times slower

function finder(n) {
  const up = new Int32Array(n);
  for (let i = 0; i < n; i += 1) up[i] = i;
  const find = (a) => {
    let r = a;
    while (up[r] !== r) r = up[r];
    while (up[a] !== r) { const next = up[a]; up[a] = r; a = next; }
    return r;
  };
  return { find, join(a, b) { const x = find(a); const y = find(b); if (x !== y) up[y] = x; } };
}

// numbers for things seen before: `same(old)` tells whether the thing numbered `old` is this one
function table(n) {
  let size = 16;
  while (size < n * 2) size *= 2;
  const slots = new Int32Array(size).fill(-1);
  return (hash, next, same) => {
    let k = (Math.imul(hash ^ (hash >>> 15), 0x9E3779B1) >>> 0) & (size - 1);
    while (slots[k] >= 0) { if (same(slots[k])) return slots[k]; k = (k + 1) & (size - 1); }
    slots[k] = next;
    return next;
  };
}

// one part of the model: corners welded by position, zero-size triangles left out
function weld(part) {
  const src = part.v || []; const idx = part.i || [];
  const n = Math.floor(src.length / 3);
  const map = new Int32Array(n); const p = new Int32Array(n * 3);
  const number = table(n);
  let count = 0;
  for (let k = 0; k < n; k += 1) {
    const x = Math.round(src[3 * k]); const y = Math.round(src[3 * k + 1]); const z = Math.round(src[3 * k + 2]);
    const at = number(Math.imul(x, 73856093) ^ Math.imul(y, 19349663) ^ Math.imul(z, 83492791), count,
      (o) => p[3 * o] === x && p[3 * o + 1] === y && p[3 * o + 2] === z);
    if (at === count) { p[3 * at] = x; p[3 * at + 1] = y; p[3 * at + 2] = z; count += 1; }
    map[k] = at;
  }
  const pos = new Float64Array(count * 3);
  for (let k = 0; k < pos.length; k += 1) pos[k] = p[k] / 10;
  const tri = new Int32Array(idx.length); let m = 0;
  for (let k = 0; k + 2 < idx.length; k += 3) {
    const [i, j, l] = [idx[k], idx[k + 1], idx[k + 2]];
    if (!(i >= 0 && i < n && j >= 0 && j < n && l >= 0 && l < n)) continue;
    const a = map[i]; const b = map[j]; const c = map[l];
    if (a !== b && b !== c && a !== c) { tri[m] = a; tri[m + 1] = b; tri[m + 2] = c; m += 3; }
  }
  return { pos, tri: tri.subarray(0, m) };
}

// The lines where flat faces run into the outer side of a bend, two at most for a face: plane -> [nx, ny, nz, c] x 2,
// n * p + c = distance of a point of the face from that line
function foldLines({ pos, tri, fn, plane, planeArea, crease, eA, eB, eF, eG, ne }) {
  const found = new Map();
  const third = (f, e) => { for (let k = 0; k < 3; k += 1) { const v = tri[3 * f + k]; if (v !== eA[e] && v !== eB[e]) return 3 * v; } return 0; };
  for (let e = 0; e < ne; e += 1) {
    if (crease[e] || eG[e] < 0 || plane[eF[e]] === plane[eG[e]]) continue;
    const a = 3 * eA[e]; const b = 3 * eB[e];
    const ux = pos[b] - pos[a]; const uy = pos[b + 1] - pos[a + 1]; const uz = pos[b + 2] - pos[a + 2];
    const l = long(ux, uy, uz);
    for (const [f, g] of [[eF[e], eG[e]], [eG[e], eF[e]]]) {
      const P = plane[f];
      if (planeArea[P] < l * 10 || planeArea[P] < planeArea[plane[g]] * 1.5) continue; // the bend itself
      const x = fn[3 * f]; const y = fn[3 * f + 1]; const z = fn[3 * f + 2];
      const o = third(g, e);
      if ((pos[o] - pos[a]) * x + (pos[o + 1] - pos[a + 1]) * y + (pos[o + 2] - pos[a + 2]) * z > 0) continue; // inner side
      let n = [(y * uz - z * uy) / l, (z * ux - x * uz) / l, (x * uy - y * ux) / l];
      const q = third(f, e);
      if ((pos[q] - pos[a]) * n[0] + (pos[q + 1] - pos[a + 1]) * n[1] + (pos[q + 2] - pos[a + 2]) * n[2] < 0) n = n.map((v) => -v);
      const c = -(n[0] * pos[a] + n[1] * pos[a + 1] + n[2] * pos[a + 2]);
      const lines = found.get(P) || [];
      const same = lines.find((s) => s.n[0] * n[0] + s.n[1] * n[1] + s.n[2] * n[2] > 0.999 && Math.abs(s.c - c) < 0.4);
      if (same) same.l += l; else lines.push({ n, c, l });
      found.set(P, lines);
    }
  }
  const out = new Map();
  for (const [P, lines] of found) {
    const best = lines.filter((s) => s.l > 25 && planeArea[P] / s.l > 10).sort((a, b) => b.l - a.l).slice(0, 2);
    if (best.length) out.set(P, best);
  }
  return out;
}

function meshPart(part, finish, t, out) {
  const { pos, tri } = weld(part);
  const nv = pos.length / 3;
  let nf = tri.length / 3;
  const fn = new Float64Array(nf * 3);
  const area = new Float64Array(nf);
  let keep = 0;
  for (let f = 0; f < nf; f += 1) {
    const a = tri[3 * f] * 3; const b = tri[3 * f + 1] * 3; const c = tri[3 * f + 2] * 3;
    const ux = pos[b] - pos[a]; const uy = pos[b + 1] - pos[a + 1]; const uz = pos[b + 2] - pos[a + 2];
    const vx = pos[c] - pos[a]; const vy = pos[c + 1] - pos[a + 1]; const vz = pos[c + 2] - pos[a + 2];
    const x = uy * vz - uz * vy; const y = uz * vx - ux * vz; const z = ux * vy - uy * vx;
    const l = long(x, y, z);
    if (l < 1e-5) continue; // a sliver without a direction
    tri[3 * keep] = tri[3 * f]; tri[3 * keep + 1] = tri[3 * f + 1]; tri[3 * keep + 2] = tri[3 * f + 2];
    fn[3 * keep] = x / l; fn[3 * keep + 1] = y / l; fn[3 * keep + 2] = z / l;
    area[keep] = l / 2;
    keep += 1;
  }
  nf = keep;
  const dot = (f, g) => fn[3 * f] * fn[3 * g] + fn[3 * f + 1] * fn[3 * g + 1] + fn[3 * f + 2] * fn[3 * g + 2];

  // edges and the faces beside them
  const eA = new Int32Array(nf * 3); const eB = new Int32Array(nf * 3);
  const eF = new Int32Array(nf * 3); const eG = new Int32Array(nf * 3).fill(-1); const eN = new Uint16Array(nf * 3);
  const faceEdge = new Int32Array(nf * 3);
  const edgeNumber = table(nf * 3);
  let ne = 0;
  for (let f = 0; f < nf; f += 1) {
    for (let k = 0; k < 3; k += 1) {
      const p = tri[3 * f + k]; const q = tri[3 * f + ((k + 1) % 3)];
      const a = p < q ? p : q; const b = p < q ? q : p;
      const e = edgeNumber(Math.imul(a, 73856093) ^ Math.imul(b, 19349663), ne, (o) => eA[o] === a && eB[o] === b);
      if (e === ne) { eA[e] = a; eB[e] = b; eF[e] = f; ne += 1; } else if (eN[e] === 1) eG[e] = f;
      eN[e] += 1;
      faceEdge[3 * f + k] = e;
    }
  }
  const flat = finder(nf); // faces of one plane
  const soft = finder(nf); // faces of one smooth surface
  const crease = new Uint8Array(ne); // 0 smooth, 1 outer crease, 2 inner crease
  let open = 0;
  for (let e = 0; e < ne; e += 1) {
    if (eN[e] !== 2) {
      crease[e] = 1;
      if (eN[e] === 1) open += 1;
      continue;
    }
    const f = eF[e]; const g = eG[e];
    const d = dot(f, g);
    if (d > FLAT) flat.join(f, g);
    if (d > CREASE) {
      soft.join(f, g);
    } else {
      let o = 0; // the corner of g that is not on the edge: behind the plane of f = an outer edge
      for (let k = 0; k < 3; k += 1) { const v = tri[3 * g + k]; if (v !== eA[e] && v !== eB[e]) o = v; }
      const s = (pos[3 * o] - pos[3 * eA[e]]) * fn[3 * f] + (pos[3 * o + 1] - pos[3 * eA[e] + 1]) * fn[3 * f + 1]
        + (pos[3 * o + 2] - pos[3 * eA[e] + 2]) * fn[3 * f + 2];
      crease[e] = s <= 1e-6 ? 1 : 2;
    }
  }
  const planeArea = new Float64Array(nf);
  const softArea = new Float64Array(nf);
  const softLen = new Float64Array(nf);
  const plane = new Int32Array(nf);
  const group = new Int32Array(nf);
  for (let f = 0; f < nf; f += 1) {
    plane[f] = flat.find(f); group[f] = soft.find(f);
    planeArea[plane[f]] += area[f];
    softArea[group[f]] += area[f];
  }
  for (let e = 0; e < ne; e += 1) {
    if (!crease[e]) continue;
    const l = long(pos[3 * eA[e]] - pos[3 * eB[e]], pos[3 * eA[e] + 1] - pos[3 * eB[e] + 1], pos[3 * eA[e] + 2] - pos[3 * eB[e] + 2]);
    softLen[group[eF[e]]] += l;
    if (eG[e] >= 0) softLen[group[eG[e]]] += l;
  }
  const folds = PRESSED.has(finish) ? foldLines({ pos, tri, fn, plane, planeArea, crease, eA, eB, eF, eG, ne }) : new Map();

  // faces around every corner
  const at = new Int32Array(nv + 1);
  for (let k = 0; k < nf * 3; k += 1) at[tri[k] + 1] += 1;
  for (let v = 0; v < nv; v += 1) at[v + 1] += at[v];
  const fill = at.slice();
  const around = new Int32Array(nf * 3);
  for (let f = 0; f < nf; f += 1) for (let k = 0; k < 3; k += 1) { around[fill[tri[3 * f + k]]] = f; fill[tri[3 * f + k]] += 1; }

  // the longest side of the part: sheets are rolled and pressed along it
  const lo = [Infinity, Infinity, Infinity]; const hi = [-Infinity, -Infinity, -Infinity];
  for (let k = 0; k < pos.length; k += 1) { const a = k % 3; if (pos[k] < lo[a]) lo[a] = pos[k]; if (pos[k] > hi[a]) hi[a] = pos[k]; }
  const axes = [0, 1, 2].sort((a, b) => (hi[b] - lo[b]) - (hi[a] - lo[a]) || a - b);
  const isSheet = SHEET.has(finish);
  const thin = t > 0 ? t * 1.35 + 0.4 : 5;
  const fid = Math.max(0, FINISHES.indexOf(finish));
  const done = new Int32Array(nf).fill(-1); // plane -> the last corner it was counted for
  const n3 = new Float64Array(9);
  const { position, normal, tag, rim, line, fold } = out;
  for (let f = 0; f < nf; f += 1) {
    const width = softLen[group[f]] > 0 ? (2 * softArea[group[f]]) / softLen[group[f]] : Infinity;
    const cut = isSheet && width < thin ? 1 : 0;
    const fx = fn[3 * f]; const fy = fn[3 * f + 1]; const fz = fn[3 * f + 2];
    let curved = 0;
    for (let k = 0; k < 3; k += 1) {
      const v = tri[3 * f + k];
      let x = 0; let y = 0; let z = 0;
      for (let q = at[v]; q < at[v + 1]; q += 1) {
        const g = around[q]; const P = plane[g];
        if (done[P] === 3 * f + k || fx * fn[3 * g] + fy * fn[3 * g + 1] + fz * fn[3 * g + 2] < CREASE) continue;
        done[P] = 3 * f + k;
        const w = planeArea[P] * planeArea[P]; // a big flat face keeps its own direction beside a bend
        x += fn[3 * g] * w; y += fn[3 * g + 1] * w; z += fn[3 * g + 2] * w;
      }
      const l = long(x, y, z) || 1;
      n3[3 * k] = x / l; n3[3 * k + 1] = y / l; n3[3 * k + 2] = z / l;
      curved = Math.max(curved, 1 - (n3[3 * k] * fx + n3[3 * k + 1] * fy + n3[3 * k + 2] * fz));
    }
    // the axis the streaks run along: the long side; on a round surface the side its normal stays the same on;
    // on a cut edge across the sheet (the grooves of the laser)
    let axis = Math.abs(fn[3 * f + axes[0]]) < 0.75 ? axes[0] : axes[1];
    if (cut || curved > 1e-4) {
      let best = Infinity;
      for (let k = 0; k < 3; k += 1) {
        const m = (k + 1) % 3; const p = tri[3 * f + k] * 3; const q = tri[3 * f + m] * 3;
        const dx = Math.abs(pos[p] - pos[q]); const dy = Math.abs(pos[p + 1] - pos[q + 1]); const dz = Math.abs(pos[p + 2] - pos[q + 2]);
        const len = long(dx, dy, dz);
        const turn = long(n3[3 * k] - n3[3 * m], n3[3 * k + 1] - n3[3 * m + 1], n3[3 * k + 2] - n3[3 * m + 2]);
        const score = cut ? Math.abs(len - width) : turn / len + 1e-4 / len;
        if (score < best) { best = score; axis = dx >= dy && dx >= dz ? 0 : dy >= dz ? 1 : 2; }
      }
    }
    const lines = folds.get(plane[f]);
    for (let k = 0; k < 3; k += 1) {
      const o = out.corners; const p = tri[3 * f + k] * 3;
      const x = pos[p]; const y = pos[p + 1]; const z = pos[p + 2];
      position[3 * o] = x; position[3 * o + 1] = y; position[3 * o + 2] = z;
      normal[3 * o] = n3[3 * k]; normal[3 * o + 1] = n3[3 * k + 1]; normal[3 * o + 2] = n3[3 * k + 2];
      tag[4 * o] = fid; tag[4 * o + 1] = axis; tag[4 * o + 2] = cut; tag[4 * o + 3] = out.parts;
      // distance of this corner from the three sides, only for sides that are creases
      for (let s = 0; s < 3; s += 1) {
        const c = crease[faceEdge[3 * f + s]];
        let h = 0;
        if (c && k === (s + 2) % 3) {
          const a = tri[3 * f + s] * 3; const b = tri[3 * f + ((s + 1) % 3)] * 3;
          h = (2 * area[f]) / (long(pos[a] - pos[b], pos[a + 1] - pos[b + 1], pos[a + 2] - pos[b + 2]) || 1);
        }
        rim[3 * o + s] = c === 1 ? h : FAR;
        line[3 * o + s] = c ? h : FAR;
      }
      for (let s = 0; s < 2; s += 1) {
        const b = lines && lines[s];
        fold[2 * o + s] = b ? b.n[0] * x + b.n[1] * y + b.n[2] * z + b.c : FAR;
      }
      out.corners += 1;
    }
  }
  for (let e = 0; e < ne; e += 1) {
    if (crease[e]) out.edges.push(pos[3 * eA[e]], pos[3 * eA[e] + 1], pos[3 * eA[e] + 2], pos[3 * eB[e]], pos[3 * eB[e] + 1], pos[3 * eB[e] + 2]);
  }
  out.open += open;
  out.edgeCount += ne;
}

// points that touch the box around the mesh from many sides: enough to frame it
function outline(position) {
  const picks = new Set();
  const n = 90;
  for (let k = 0; k < n; k += 1) {
    const z = 1 - (2 * k + 1) / n; const r = Math.sqrt(1 - z * z); const a = k * 2.399963;
    const x = r * Math.cos(a); const y = r * Math.sin(a);
    let best = -Infinity; let at = 0;
    for (let i = 0; i < position.length; i += 3) {
      const d = position[i] * x + position[i + 1] * y + position[i + 2] * z;
      if (d > best) { best = d; at = i; }
    }
    picks.add(at);
  }
  return [...picks].map((i) => [position[i], position[i + 1], position[i + 2]]);
}

export function buildMesh(model) {
  const parts = model.parts || [];
  const room = 3 * parts.reduce((s, p) => s + Math.floor((p.i || []).length / 3), 0); // corners at most
  const out = {
    position: new Float32Array(3 * room), normal: new Float32Array(3 * room), tag: new Uint8Array(4 * room),
    rim: new Float32Array(3 * room), line: new Float32Array(3 * room), fold: new Float32Array(2 * room),
    edges: [], parts: 0, open: 0, edgeCount: 0, corners: 0,
  };
  const t = Number((model.dims || {}).t) || 0;
  const finishes = [];
  for (const part of parts) {
    const finish = FINISHES.includes(part.finish) ? part.finish : 'mill';
    if (!finishes.includes(finish)) finishes.push(finish);
    meshPart(part, finish, t, out);
    out.parts = (out.parts + 1) % 250;
  }
  const n = out.corners;
  const position = out.position.subarray(0, 3 * n);
  const lo = [Infinity, Infinity, Infinity]; const hi = [-Infinity, -Infinity, -Infinity];
  for (let k = 0; k < position.length; k += 1) { const a = k % 3; if (position[k] < lo[a]) lo[a] = position[k]; if (position[k] > hi[a]) hi[a] = position[k]; }
  if (!n) { lo.fill(0); hi.fill(0); }
  return {
    count: n,
    tris: n / 3,
    position,
    normal: out.normal.subarray(0, 3 * n),
    tag: out.tag.subarray(0, 4 * n),
    rim: out.rim.subarray(0, 3 * n), // distance from the outer creases (worn edges)
    line: out.line.subarray(0, 3 * n), // distance from every crease (drawn edges)
    fold: out.fold.subarray(0, 2 * n), // distance from the bends beside a flat face (marks of the press brake)
    edges: new Float32Array(out.edges),
    solid: out.open <= out.edgeCount * 0.03, // closed enough to cast shadows with its far faces
    finishes,
    min: lo,
    max: hi,
    size: [hi[0] - lo[0], hi[1] - lo[1], hi[2] - lo[2]],
    points: n ? outline(position) : [],
    t,
  };
}
