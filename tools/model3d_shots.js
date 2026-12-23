// Pictures of the 3D models as the phone app draws them, for judging the look (js/sim3d.js in headless Chromium).
//
//   node tools/model3d_shots.js --json a.json b.json --look photo --out shots --size 640x480
//   node tools/model3d_shots.js --server https://localhost:8443 --token TOKEN --codes A,B --look model --out shots
//
//   --json files      answers of GET /api/model3d kept as files      --codes A,B   codes asked from a running server
//   --look            photo | model | both (photo)                   --size WxH    css pixels (640x480)
//   --dpr 1           pixels per css pixel                           --samples 64  pictures added up for the still
//   --moving          the picture drawn while turning, not the still --dark        dark theme
//   --yaw --pitch     turn from the first look, degrees              --zoom 0.5    closer (1 = whole part)
//   --still 96x72     the small picture of the cards                 --probe       prints timings instead of only names
const http = require('http');
const https = require('https');
const fs = require('fs');
const path = require('path');
const { chromium } = require('playwright');

const args = {};
process.argv.slice(2).reduce((key, a) => {
  if (a.startsWith('--')) { args[a.slice(2)] = args[a.slice(2)] || []; return a.slice(2); }
  if (key) args[key].push(a);
  return key;
}, '');
const one = (name, fallback) => (args[name] ? (args[name].length ? args[name][0] : true) : fallback);
const ROOT = path.join(__dirname, '..', 'src', 'partlist_studio', 'resources', 'mobile');
const TYPES = { '.js': 'text/javascript', '.html': 'text/html; charset=utf-8', '.css': 'text/css', '.png': 'image/png', '.json': 'application/json', '.wasm': 'application/wasm' };
// the same rules as core/mobile_server.py
const CSP = "default-src 'self'; script-src 'self' 'unsafe-eval' 'wasm-unsafe-eval'; style-src 'self' 'unsafe-inline'; img-src 'self' blob: data:; media-src 'self' blob: mediastream:; connect-src 'self'; worker-src 'self' blob:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'";
const PAGE = '<!doctype html><html lang="th"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><link rel="stylesheet" href="app.css"></head><body style="margin:0"><div id="shot"></div><script type="module" src="__shots.js"></script></body></html>';
const SCRIPT = `
import { html, render } from './js/lib.js';
import { Model3D, ModelStill } from './js/sim3d.js';
const at = document.getElementById('shot');
window.mount = (p) => { render(null, at); at.style.width = p.width + 'px';
  render(p.still ? html\`<\${ModelStill} ...\${p} key=\${p.code + p.look} />\` : html\`<\${Model3D} ...\${p} key=\${p.code + p.look} />\`, at); };
window.unmount = () => render(null, at);
window.ready = true;`;

const models = new Map();
for (const f of args.json || []) { const m = JSON.parse(fs.readFileSync(f, 'utf8')); m.code = m.code || path.basename(f, '.json'); models.set(m.code, { file: path.basename(f, '.json'), text: JSON.stringify(m) }); }
const codes = [...models.keys(), ...(args.codes || []).flatMap((c) => c.split(',')).filter(Boolean)];

function forward(req, res) { // a code of a running server
  const base = String(one('server', '')); const url = new URL(req.url, base);
  (url.protocol === 'https:' ? https : http).get(url, { rejectUnauthorized: false, headers: { Authorization: `Bearer ${one('token', '')}` } }, (r) => {
    res.writeHead(r.statusCode, { 'Content-Type': r.headers['content-type'] || 'application/json' }); r.pipe(res);
  }).on('error', (e) => { res.writeHead(502); res.end(JSON.stringify({ error: e.message })); });
}

const sent = { bytes: 0, zipped: 0 };
const server = http.createServer((req, res) => {
  const url = new URL(req.url, 'http://x'); const name = decodeURIComponent(url.pathname);
  if (name === '/api/model3d') {
    const m = models.get(url.searchParams.get('code'));
    if (m) { res.writeHead(200, { 'Content-Type': 'application/json' }); res.end(m.text); return; }
    if (one('server')) { forward(req, res); return; }
  }
  if (name === '/' || name === '/__shots.html') { res.writeHead(200, { 'Content-Type': TYPES['.html'], 'Content-Security-Policy': CSP }); res.end(PAGE); return; }
  if (name === '/__shots.js') { res.writeHead(200, { 'Content-Type': TYPES['.js'] }); res.end(SCRIPT); return; }
  const file = path.join(ROOT, name);
  if (!file.startsWith(ROOT) || !fs.existsSync(file) || !fs.statSync(file).isFile()) { res.writeHead(404, { 'Content-Type': 'application/json' }); res.end('{"error":"ไม่พบ"}'); return; }
  const data = fs.readFileSync(file); sent.bytes += data.length; sent.zipped += require('zlib').gzipSync(data).length;
  res.writeHead(200, { 'Content-Type': TYPES[path.extname(file)] || 'application/octet-stream' }); res.end(data);
});

(async () => {
  if (!codes.length) { console.log('nothing to draw: --json files or --server with --codes'); process.exit(2); }
  await new Promise((r) => { server.listen(0, '127.0.0.1', r); });
  const [w, h] = String(one('size', '640x480')).split('x').map(Number);
  const out = String(one('out', 'model3d_shots')); fs.mkdirSync(out, { recursive: true });
  const looks = one('look', 'photo') === 'both' ? ['photo', 'model'] : [one('look', 'photo')];
  const small = one('still') ? String(one('still') === true ? '96x72' : one('still')).split('x').map(Number) : null;
  const browser = await chromium.launch();
  let failed = 0;
  try {
    const ctx = await browser.newContext({ viewport: { width: Math.max(w, 320), height: Math.max(h, 240) + 20 }, deviceScaleFactor: Number(one('dpr', 1)), colorScheme: one('dark') ? 'dark' : 'light', locale: 'th-TH' });
    const page = await ctx.newPage();
    page.on('pageerror', (e) => { failed += 1; console.log('page error:', e.message); });
    page.on('console', (m) => { if (/error|warn/.test(m.type())) console.log(`${m.type()}: ${m.text().slice(0, 1500)}`); });
    await page.goto(`http://127.0.0.1:${server.address().port}/`);
    await page.waitForFunction('window.ready');
    for (const code of codes) {
      for (const look of looks) {
        const t0 = Date.now();
        const base = (models.get(code) || {}).file || code.replace(/[^\w.-]+/g, '_');
        await page.evaluate((p) => window.mount(p), small ? { code, look, still: true, width: small[0], height: small[1] } : { code, look, width: w, height: h });
        await page.waitForFunction((moving) => { const e = document.querySelector('[data-sim]'); return e && (moving ? !/load/.test(e.dataset.sim) : /done|error/.test(e.dataset.sim)); }, !small, { timeout: 60000 });
        const first = Date.now() - t0;
        if (await page.$('[data-sim=error]')) { failed += 1; console.log(`${base} ${look}: ${await page.innerText('[data-sim=error]')}`); continue; }
        if (!small) {
          await page.evaluate(({ yaw, pitch, zoom, samples, moving }) => {
            const v = document.querySelector('.sim3d-host').viewer; const k = Math.PI / 180;
            v.camera.yaw += yaw * k; v.camera.pitch += pitch * k; v.camera.zoom = zoom; v.camera.limit(); v.camera.eased = null;
            v.samples = moving ? 1e9 : samples; v.longest = Infinity; v.slow = 1; v.stage.quick = false; v.ratio = Math.min(2, window.devicePixelRatio);
            v.touch();
            if (moving) { v.paint(1); v.tick = () => {}; }
          }, { yaw: Number(one('yaw', 0)), pitch: Number(one('pitch', 0)), zoom: Number(one('zoom', 1)), samples: Number(one('samples', 64)), moving: !!one('moving') });
          if (!one('moving')) {
            await page.waitForTimeout(60);
            await page.waitForFunction(() => document.querySelector('[data-sim]').dataset.sim === 'done', null, { timeout: 170000 });
          }
        }
        const file = path.join(out, `${base}_${small ? 'still' : look}${one('dark') ? '_dark' : ''}.png`);
        await (await page.$('[data-sim]')).screenshot({ path: file });
        console.log(one('probe') ? `${file}  first ${first} ms, finished ${Date.now() - t0} ms` : file);
      }
    }
    if (one('probe')) console.log(`files of the app: ${Math.round(sent.bytes / 1024)} KB, ${Math.round(sent.zipped / 1024)} KB zipped`);
  } finally {
    await browser.close(); server.close();
  }
  process.exit(failed ? 1 : 0);
})().catch((e) => { console.error(e); process.exit(1); });
