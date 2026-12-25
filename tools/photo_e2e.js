// รูปขยาย of the mobile app in headless Chromium: the clear picture takes the place of the first one, a tap makes it as big as the
// screen, fingers zoom and move it, the first picture is a button away; a simulated one opens with its label.
//   node tools/photo_e2e.js --info info.json [--shots folder]      (info: app, token, code, pictures; see tests/test_photo_sharp.py)
const { chromium } = require('playwright');
const fs = require('fs');
const path = require('path');

const arg = (name) => { const i = process.argv.indexOf(`--${name}`); return i > 0 ? process.argv[i + 1] : ''; };
const info = JSON.parse(fs.readFileSync(arg('info'), 'utf8'));
const shots = arg('shots');
const sleep = (ms) => new Promise((r) => { setTimeout(r, ms); });
const failures = [];
const check = (ok, what) => { if (!ok) failures.push(what); console.log(`${ok ? 'ok  ' : 'FAIL'} ${what}`); };

(async () => {
  const browser = await chromium.launch();
  const ctx = await browser.newContext({ viewport: { width: 390, height: 844 }, deviceScaleFactor: 3, isMobile: true, hasTouch: true, ignoreHTTPSErrors: true, locale: 'th-TH' });
  await ctx.addInitScript((t) => { localStorage.setItem('rrs.token', JSON.stringify(t)); }, info.token);
  const page = await ctx.newPage();
  page.on('pageerror', (e) => failures.push(e.message));
  const shot = async (name) => { if (shots) await page.screenshot({ path: path.join(shots, `${name}.png`) }); };
  const view = () => page.evaluate(() => ({ ...document.querySelector('.zoom-box').view.current }));
  await page.goto(info.app);
  await page.waitForSelector('.tabbar, nav');
  await page.evaluate((c) => { location.hash = `#/stock/item/${encodeURIComponent(c)}`; }, info.code);
  await page.waitForSelector('.part-img[data-clear]', { timeout: 20000 });
  await page.waitForSelector('.part-img[data-clear=made]', { timeout: 60000 });
  check(/ปรับให้คมชัด/.test(await page.innerText('.real-photo')), 'the picture says that it was made clear');
  const wide = () => page.evaluate(() => document.querySelector('.zoom-box img, .part-img img').naturalWidth);
  check(await wide() > 1000, 'the clear picture is bigger than the first');
  await shot('m33_photo');
  await page.click('.part-img');
  await page.waitForSelector('.zoom-box img');
  await sleep(500);
  const box = await page.locator('.zoom-box').boundingBox();
  const fits = await page.locator('.zoom-box img').boundingBox();
  check(Math.abs(fits.width - box.width) < 1.5 && fits.height < box.height, 'big: all of the picture');
  await shot('m34_photo_big');
  const [x, y] = [box.x + box.width / 2 + 60, box.y + box.height / 2 - 20];
  const under = async () => { const b = await page.locator('.zoom-box img').boundingBox(); return [(x - b.x) / b.width, (y - b.y) / b.height]; };
  const before = await under();
  await page.touchscreen.tap(x, y); await sleep(60); await page.touchscreen.tap(x, y);
  await sleep(200);
  const after = await under();
  check((await view()).k === 3 && Math.abs(before[0] - after[0]) < 0.01, 'two taps: three times as big, the place stays under the finger');
  const cdp = await ctx.newCDPSession(page);
  const touch = (type, points) => cdp.send('Input.dispatchTouchEvent', { type, touchPoints: points.map(([px, py], id) => ({ x: px, y: py, id })) });
  await touch('touchStart', [[150, 400], [240, 400]]);
  for (let i = 1; i <= 8; i += 1) await touch('touchMove', [[150 - 5 * i, 400], [240 + 5 * i, 400]]);
  await touch('touchEnd', []);
  const pinched = (await view()).k;
  check(pinched > 4.5 && pinched <= 8, `two fingers apart: bigger still (${pinched.toFixed(1)})`);
  const x0 = (await view()).x;
  await touch('touchStart', [[200, 400]]); for (let i = 1; i <= 5; i += 1) await touch('touchMove', [[200 - 20 * i, 400]]); await touch('touchEnd', []);
  check(Math.abs((await view()).x - x0 + 100) < 25, 'one finger moves it');
  const clear = await wide();
  await page.click('.zoom-orig');
  await page.waitForFunction((w) => document.querySelector('.zoom-box img').naturalWidth < w, clear, { timeout: 10000 });
  check(/รูปเดิม/.test(await page.innerText('.zoom-foot p')) && Math.abs((await view()).k - pinched) < 0.01, 'the first picture, at the same place');
  await page.click('.zoom .ar-btn');
  check(await page.locator('.zoom').count() === 0 && /stock\/item/.test(page.url()), 'closed: the part again');
  // simulated: the model itself, with its label
  await page.evaluate(() => { location.hash = '#/stock/item/RRS-T-023-L-84'; });
  await page.getByRole('tab', { name: 'รูปจริง' }).click();
  await page.click('.sim-photo .zoom-chip');
  await page.waitForSelector('.zoom canvas', { timeout: 30000 });
  check((await page.innerText('.zoom .sim-label')).includes('ไม่ใช่รูปถ่าย'), 'a simulated picture says so when it is big');
  await page.keyboard.press('Escape');
  await page.waitForSelector('.sim-photo canvas', { timeout: 30000 });
  check(await page.locator('.zoom').count() === 0, 'closed with Escape, the model is in its place again');
  // the measure of the camera is that of the PC
  const seen = await page.evaluate(async (list) => {
    const { sharpness, isBlurred } = await import('./js/sharpness.js');
    const out = [];
    for (const { data } of list) { const im = new Image(); im.src = `data:image/png;base64,${data}`; await im.decode(); out.push([sharpness(im, im.naturalWidth, im.naturalHeight), isBlurred(im, im.naturalWidth, im.naturalHeight)]); }
    return out;
  }, info.pictures);
  check(info.pictures.every((p, i) => (p.blur === null ? seen[i][0] === null : Math.abs(p.blur - seen[i][0]) < 0.03) && p.blurred === seen[i][1]), `blurred photos: as on the PC (${JSON.stringify(seen)})`);
  await browser.close();
  console.log(failures.length ? `${failures.length} failed: ${failures.join(' | ')}` : 'all passed');
  process.exit(failures.length ? 1 : 0);
})().catch((e) => { console.log('FAILED', e.message); process.exit(1); });
