// The program on the PC was updated while phones have the app open: the app takes its new files by itself, but not while
// somebody types or changes are waiting to be sent.   node tools/app_reload_e2e.js <info.json>
const fs = require('fs');
const { chromium } = require('playwright');

(async () => {
  const info = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
  const browser = await chromium.launch();
  const ctx = await browser.newContext({ ignoreHTTPSErrors: true, serviceWorkers: 'block', viewport: { width: 390, height: 800 } });
  const page = await ctx.newPage();
  let loads = 0;
  let build = '';
  page.on('load', () => { loads += 1; });
  // the answers of the long poll, with the build of our choice
  await page.route('**/api/events**', async (route) => {
    await new Promise((r) => setTimeout(r, 300));
    const since = Number(new URL(route.request().url()).searchParams.get('since') || 0);
    await route.fulfill({ json: { version: since || 1, build } }).catch(() => {});
  });
  await page.route('**/api/nowhere', (route) => route.abort()); // a change that cannot be sent yet
  await page.addInitScript((t) => { if (!localStorage.getItem('rrs.token')) localStorage.setItem('rrs.token', JSON.stringify(t)); }, info.token);
  const check = (ok, what) => { if (!ok) { console.log(`FAILED: ${what}`); process.exit(1); } console.log(`ok: ${what}`); };
  const quiet = () => page.evaluate(() => { const real = Date.now; Date.now = () => real() + 60000; }); // a minute without a touch
  await page.goto(`${info.app}#/orders/PO-1`);
  await page.waitForSelector('.tabbar');
  build = await page.getAttribute('meta[name="build"]', 'content');
  check(/^[0-9a-f]{12}$/.test(build), 'the app knows its own build');
  await quiet();
  await page.waitForTimeout(3000);
  check(loads === 1, 'the same build: nothing happens');
  build = 'two';
  await page.waitForTimeout(3000);
  check(loads === 1, 'not where goods are being received');
  await page.evaluate(() => { location.hash = '#/stock'; });
  await page.waitForSelector('input');
  await page.locator('input').first().focus();
  await page.waitForTimeout(5000);
  check(loads === 1, 'not while somebody is in a field');
  await page.evaluate(() => { localStorage.setItem('rrs.outbox', '[{"rid":"x","path":"nowhere","body":{}}]'); document.activeElement.blur(); });
  await page.waitForTimeout(5000);
  check(loads === 1, 'not while something waits to be sent');
  await page.evaluate(() => localStorage.setItem('rrs.outbox', '[]'));
  await page.waitForSelector('text=อัปเดตแอปเป็นรุ่นล่าสุดแล้ว', { timeout: 10000 });
  check(loads === 2, 'then it opens again by itself and says so');
  await quiet();
  await page.waitForTimeout(5000);
  check(loads === 2, 'once');
  console.log('all passed');
  await browser.close();
})().catch((e) => { console.log(e); process.exit(1); });
