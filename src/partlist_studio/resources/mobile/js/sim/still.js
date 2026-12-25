// Small pictures of models for lists and cards: drawn one after the other by one shared stage, kept as image files.
import { FINISHES, buildMesh } from './mesh.js';
import { Camera } from './view.js';
import { Painter } from './painter.js';
import { giveStage, seedOf, takeStage } from './viewer.js';

const made = new Map(); // key -> promise of the address of the picture
const queue = [];
let busy = false;
const pause = () => new Promise((r) => { setTimeout(r, 0); });
const blobOf = (canvas) => new Promise((resolve, reject) => {
  canvas.toBlob((b) => (b ? resolve(b) : reject(new Error('no picture'))), 'image/jpeg', 0.92);
});

async function take(stage, { model, look, w, h, dark, samples }) {
  const mesh = buildMesh(model);
  if (!mesh.tris) throw new Error('empty');
  const camera = new Camera(look);
  camera.setModel(mesh, w, h);
  stage.resize(w, h);
  stage.setModel(mesh, {
    look, dark, seed: seedOf(model.code), text: `${model.material} ${model.name}`, yaw: camera.home.yaw, share: camera.home.share,
    names: FINISHES, small: true,
  });
  if (!stage.begin()) {
    stage.draw(camera.place(w, h));
    return blobOf(stage.canvas);
  }
  for (let i = 0; i < samples; i += 1) {
    stage.add((shift) => camera.place(w, h, { shift }));
    if (i % 4 === 3) await pause(); // the page stays quick
  }
  stage.show();
  return blobOf(stage.canvas);
}

async function work() {
  if (busy) return;
  busy = true;
  let stage = null;
  try {
    while (queue.length) {
      const job = queue.shift();
      try {
        if (!stage || (stage.gl && stage.gl.isContextLost())) stage = (await takeStage()) || new Painter(document.createElement('canvas'));
        if (stage.ready) await stage.ready();
        job.done(URL.createObjectURL(await take(stage, job)));
      } catch (e) {
        made.delete(job.key);
        job.fail(e);
      }
      await pause();
    }
  } finally {
    busy = false;
    if (stage && stage.gl) giveStage(stage, 3000);
    if (queue.length) work();
  }
}

export function pictureOf(model, { look = 'photo', w = 192, h = 144, dark = false, samples = 26, version = '' } = {}) {
  const key = [model.code, version || model.version, look, w, h, look === 'photo' ? '' : dark].join('|');
  if (!made.has(key)) {
    if (made.size > 240) { const old = made.keys().next().value; made.get(old).then((u) => URL.revokeObjectURL(u)).catch(() => {}); made.delete(old); }
    made.set(key, new Promise((done, fail) => { queue.push({ key, model, look, w, h, dark, samples, done, fail }); }));
    work();
  }
  return made.get(key);
}
