// The mobile app in headless Chromium with a fake camera (tools/mobile_fake_camera.py): every screen opens, the AR
// reads the labels, points to the slot, flags the wrong side and picks. Screenshots for the docs with --shots.
//
//   node tools/mobile_e2e.js --info demo.json --video shelf.mjpeg [--shots docs/screenshots/mobile]
//   (demo.json from: python tools/mobile_demo.py --token-file demo.json)
const { chromium } = require('playwright');
const fs = require('fs');
const path = require('path');

const args = Object.fromEntries(process.argv.slice(2).reduce((acc, a, i, all) => {
  if (a.startsWith('--')) acc.push([a.slice(2), all[i + 1] && !all[i + 1].startsWith('--') ? all[i + 1] : true]);
  return acc;
}, []));
const info = JSON.parse(fs.readFileSync(args.info, 'utf8'));
const shots = typeof args.shots === 'string' ? args.shots : '';
if (shots) fs.mkdirSync(shots, { recursive: true });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const failures = [];
const check = (ok, what) => { if (!ok) failures.push(what); console.log(`${ok ? 'ok  ' : 'FAIL'} ${what}`); };

async function waitFor(page, fn, ms = 12000) {
  const end = Date.now() + ms;
  for (;;) {
    const v = await page.evaluate(fn).catch(() => null);
    if (v || Date.now() > end) return v;
    await sleep(250);
  }
}

(async () => {
  const browser = await chromium.launch({
    args: ['--use-fake-ui-for-media-stream', '--use-fake-device-for-media-stream', `--use-file-for-fake-video-capture=${args.video}`],
  });
  const errors = [];
  const open = async ({ width = 390, height = 844, dark = false, token = true, locale = 'th-TH' } = {}) => {
    const ctx = await browser.newContext({
      viewport: { width, height }, deviceScaleFactor: 2, isMobile: width < 900, hasTouch: true, ignoreHTTPSErrors: true,
      permissions: ['camera'], locale, colorScheme: dark ? 'dark' : 'light',
    });
    if (token) await ctx.addInitScript((t) => { localStorage.setItem('rrs.token', JSON.stringify(t)); }, info.token);
    const page = await ctx.newPage();
    page.on('pageerror', (e) => errors.push(e.message));
    page.on('console', (m) => { if (m.type() === 'error' && !/SSL certificate|service ?worker/i.test(m.text())) errors.push(m.text()); });
    return { ctx, page };
  };
  const shot = async (page, name) => { if (shots) await page.screenshot({ path: path.join(shots, `${name}.png`) }); };
  const go = async (page, route, wait = 1500) => { await page.evaluate((r) => { location.hash = r; }, `#/${route}`); await sleep(wait); };
  const texts = (page, sel) => page.$$eval(sel, (els) => els.map((e) => `${e.className} :: ${e.innerText.replace(/\s+/g, ' ').trim()}`));

  // a phone set to Thai digits, with a Thai keyboard: 0-9 everywhere all the same
  const thai = (s) => s.replace(/\d/g, (d) => String.fromCharCode(0x0e50 + Number(d)));
  const digits = async () => {
    const { ctx, page } = await open({ locale: 'th-TH-u-nu-thai' });
    await page.goto(`${info.app}#/stock`);
    await waitFor(page, () => document.querySelectorAll('.item-row').length > 3);
    check(await page.evaluate(() => /[\u0e50-\u0e59]/.test((1234.5).toLocaleString('th-TH-u-nu-thai'))), 'digits: this browser can write Thai digits');
    for (const route of ['home', 'stock', 'board', 'prod', 'docs', 'today', 'orders', 'pick', 'count', 'settings']) {
      await go(page, route, 700);
      check(!/[\u0e50-\u0e59]/.test(await page.innerText('body')), `digits: 0-9 on ${route}`);
    }
    await go(page, 'stock');
    await page.click('.search input');
    await page.keyboard.insertText(thai('A-033'));
    check(await page.inputValue('.search input') === 'A-033', 'digits: a Thai digit typed in a search is 0-9');
    check(await waitFor(page, () => /RRS-A-033/.test((document.querySelector('.item-row') || {}).innerText || '')), 'digits: … and finds the code');
    const typed = await page.evaluate((words) => {
      const box = Object.assign(document.createElement('input'), { type: 'number' });
      document.body.append(box);
      box.focus();
      const go2 = box.dispatchEvent(new InputEvent('beforeinput', { data: words, inputType: 'insertText', bubbles: true, cancelable: true }));
      const { value } = box;
      box.remove();
      return [go2, value];
    }, thai('25'));
    check(!typed[0] && typed[1] === '25', 'digits: a number box takes them too');
    const found = await page.evaluate((q) => fetch(`/api/items?q=${encodeURIComponent(q)}`, { headers: { Authorization: `Bearer ${JSON.parse(localStorage.getItem('rrs.token'))}` } }).then((r) => r.text()), thai('A-033'));
    check(/RRS-A-033/.test(found), 'digits: the PC reads them as 0-9 as well');
    await ctx.close();
  };

  // แดชบอร์ดสโตร์ and ค้นหาด้วยเสียง (a speech recognition of our own: what it "hears" is set by the test)
  const hear = (page, guesses, error = '') => page.evaluate(([g, e]) => { window.testSaid = { g, e }; }, [guesses, error]);
  const boardAndVoice = async () => {
    const { ctx, page } = await open();
    await ctx.addInitScript(() => {
      window.testStarts = 0;
      window.webkitSpeechRecognition = window.SpeechRecognition = class {
        start() {
          window.testStarts += 1;
          window.testLang = this.lang;
          setTimeout(() => {
            const { g = [], e = '' } = window.testSaid || {};
            if (e === 'silent') return;
            if (e) { if (this.onerror) this.onerror({ error: e }); if (this.onend) this.onend(); return; }
            const part = Object.assign([{ transcript: g[0].slice(0, 6) }], { isFinal: false });
            if (this.onresult) this.onresult({ results: [part] });
            setTimeout(() => {
              if (this.onresult) this.onresult({ results: [Object.assign(g.map((transcript) => ({ transcript })), { isFinal: true })] });
              if (this.onend) this.onend();
            }, window.testSlow || 120);
          }, 60);
        }

        abort() { this.onresult = null; }
      };
    });
    await page.goto(`${info.app}#/home`);
    check(await waitFor(page, () => !!document.querySelector('.board-link')), 'home: the way to the dashboard');
    await page.click('.board-link');
    check(await waitFor(page, () => document.querySelectorAll('.board-tile').length === 6 && document.querySelectorAll('.month').length === 12), 'dashboard: six tiles, twelve months');
    check(!/บาท|฿|มูลค่า|ราคา/.test(await page.innerText('.page')), 'dashboard: no money anywhere');
    await sleep(400);
    await shot(page, 'm28_board');
    const read = await page.innerText('.month-read');
    await page.locator('.month').nth(6).click();
    check(await page.innerText('.month-read') !== read, 'dashboard: a month tells its numbers');
    await page.evaluate(() => document.querySelector('.months').scrollIntoView({ block: 'center' }));
    await sleep(300);
    await shot(page, 'm28b_board_months');
    await page.click('.month-read');
    check(await waitFor(page, () => location.hash.startsWith('#/board/month') && document.querySelectorAll('.item-row').length > 0), 'dashboard: … and opens its list');
    await page.goBack();
    await waitFor(page, () => document.querySelectorAll('.board-tile').length === 6);
    await page.click('.board-tile[data-key=minus]');
    check(await waitFor(page, () => /ZZ-WASH-08/.test(document.body.innerText) && !/ZZ-BODY-3R|ZZ-LABOUR/.test(document.body.innerText)), 'dashboard: below 0, without what never came in');
    await page.getByRole('tab', { name: 'ไม่เคยรับเข้า' }).click();
    check(await waitFor(page, () => /ZZ-BODY-3R/.test(document.body.innerText) && !/ZZ-LABOUR/.test(document.body.innerText)), 'dashboard: … that is a list of its own, no labour in it');
    await sleep(300);
    await shot(page, 'm29_board_list');
    await go(page, 'board/used');
    await page.locator('.item-row').filter({ hasText: 'RRS-A-033' }).click();
    check(await waitFor(page, () => location.hash === '#/stock/item/RRS-A-033'), 'dashboard: a row opens its item');

    await go(page, 'stock');
    await hear(page, ['อาร์อาร์เอส ที ศูนย์สองสอง แอล', 'อาหารที่ 022']);
    await page.click('.search .mic');
    check(/บริการของโทรศัพท์/.test(await page.innerText('.voice')), 'voice: says first where the sound goes');
    check(await page.evaluate(() => window.testStarts) === 0, 'voice: does not listen before that is accepted');
    await sleep(300);
    await shot(page, 'm30_voice');
    await page.evaluate(() => { window.testSlow = 1500; });
    await page.getByRole('button', { name: 'เริ่มพูด' }).click();
    check(await waitFor(page, () => document.querySelector('.v-listen h2').innerText.startsWith('อาร์')), 'voice: shows the words while they are said');
    await shot(page, 'm31_voice_listen');
    check(await waitFor(page, () => !document.querySelector('.voice') && document.querySelectorAll('.item-row').length === 1 && /RRS-T-022-L-84/.test(document.querySelector('.item-row').innerText)), 'voice: a code said letter by letter finds its part');
    check(await page.evaluate(() => window.testLang) === 'th-TH', 'voice: listens in Thai');
    await page.evaluate(() => { window.testSlow = 0; });
    await hear(page, ['เสาหน้าแปดสิบสี่ขวา']);
    await page.click('.search .mic');
    check(await waitFor(page, () => document.querySelector('.search input').value === 'เสาหน้า 84 ขวา' && document.querySelectorAll('.item-row').length === 1), 'voice: a name with a number in words; not asked again');
    await hear(page, ['ช้างบินได้']);
    await page.click('.search .mic');
    check(await waitFor(page, () => /ไม่พบรายการ/.test((document.querySelector('.v-none') || {}).innerText || '')), 'voice: says when nothing is found');
    await page.click('.voice-close');
    check(await page.inputValue('.search input') === 'เสาหน้า 84 ขวา', 'voice: closed, the field is as it was');
    await hear(page, [], 'no-speech');
    await page.click('.search .mic');
    check(await waitFor(page, () => !!document.querySelector('.v-nothing')), 'voice: nothing said → once more');
    await hear(page, [], 'network');
    await page.getByRole('button', { name: 'พูดใหม่' }).click();
    check(await waitFor(page, () => /อินเทอร์เน็ต/.test((document.querySelector('.v-keyboard') || {}).innerText || '')), 'voice: no internet → the microphone of the keyboard');
    await sleep(200);
    await shot(page, 'm32_voice_keyboard');
    await page.getByRole('button', { name: 'เปิดแป้นพิมพ์' }).click();
    check(await page.evaluate(() => document.activeElement === document.querySelector('.search input')), 'voice: … and the field is ready to be typed or dictated in');
    await hear(page, [], 'service-not-allowed');
    await page.click('.search .mic');
    await waitFor(page, () => !!document.querySelector('.v-keyboard'));
    await page.click('.voice-close');
    const starts = await page.evaluate(() => window.testStarts);
    await page.click('.search .mic');
    check(await waitFor(page, () => !!document.querySelector('.v-keyboard')) && await page.evaluate(() => window.testStarts) === starts, 'voice: a phone that cannot is remembered');
    await hear(page, ['ปะกับ']);
    await page.getByRole('button', { name: 'ลองฟังในแอปอีกครั้ง' }).click();
    check(await waitFor(page, () => /RRS-A-127/.test((document.querySelector('.item-row') || {}).innerText || '')), 'voice: … and may be tried again');
    await page.click('.help-btn');
    await page.waitForSelector('.assist-ask .mic');
    await hear(page, ['เบิกของยังไง']);
    await page.click('.assist-ask .mic');
    check(await waitFor(page, () => document.querySelectorAll('.assist-body ol li').length === 3), 'voice: a question for the assistant is answered at once');
    await ctx.close();
    // a browser without speech recognition: only the keyboard
    const bare = await open({ dark: true });
    await bare.ctx.addInitScript(() => { delete window.webkitSpeechRecognition; delete window.SpeechRecognition; });
    await bare.page.goto(`${info.app}#/stock`);
    await bare.page.waitForSelector('.search .mic');
    await bare.page.click('.search .mic');
    check(await waitFor(bare.page, () => !!document.querySelector('.v-keyboard') && !/ลองฟัง/.test(document.querySelector('.voice').innerText)), 'voice: a browser without it → the keyboard');
    await go(bare.page, 'board');
    await shot(bare.page, 'm33_board_dark');
    await bare.ctx.close();
  };
  if (args.part === 'digits') {
    await digits();
    await browser.close();
    check(!errors.length, `no errors in the page ${[...new Set(errors)].slice(0, 5).join(' | ')}`);
    process.exit(failures.length ? 1 : 0);
  }
  if (args.part === 'board') {
    await boardAndVoice();
    await browser.close();
    check(!errors.length, `no errors in the page ${[...new Set(errors)].slice(0, 5).join(' | ')}`);
    process.exit(failures.length ? 1 : 0);
  }
  await boardAndVoice();
  await digits();

  const { ctx, page } = await open();
  await page.goto(`${info.app}#/home`);
  check(await waitFor(page, () => document.querySelectorAll('.stat').length === 4), 'home: four numbers of today');
  // ผู้ช่วย: greets once, answers a question, leads through the real buttons
  check(await waitFor(page, () => !!document.querySelector('.first-time')), 'assistant: greets a phone used for the first time');
  await page.click('.first-row .link');
  await sleep(800);
  await shot(page, 'm1_home');
  await page.click('.avatar.ask');
  check(await waitFor(page, () => document.querySelectorAll('.assist-row').length >= 3), 'assistant: what this phone does most');
  await page.fill('.assist-ask input', 'เบิกของยังไง');
  await page.keyboard.press('Enter');
  check(await waitFor(page, () => document.querySelectorAll('.assist-body ol li').length === 3), 'assistant: a question in Thai → steps');
  await sleep(400);
  await shot(page, 'm20_assistant');
  await page.getByRole('button', { name: 'พาทำทีละขั้น' }).click();
  check(await waitFor(page, () => location.hash.startsWith('#/docs') && !!document.querySelector('.coach-ring')), 'assistant: frames the button of step 1');
  await sleep(600);
  await shot(page, 'm21_coach');
  await page.getByRole('button', { name: 'เบิกไปผลิต' }).first().click();
  check(await waitFor(page, () => /ขั้นที่ 2 จาก 3/.test(document.querySelector('.coach').innerText)), 'assistant: pressed → the next step by itself');
  await page.click('.coach-top button');
  const lost = await page.evaluate(async () => {
    const { lead, findTarget } = await import('/js/assistant.js');
    const { api } = await import('/js/api.js');
    const out = [];
    for (const key of ['record', 'scrap', 'find_item', 'voice', 'board', 'issue', 'receive_buy', 'receive_made', 'order', 'count', 'pick', 'confirm', 'minmax', 'check', 'problem']) {
      const topic = await api.get('assistant', { topic: key });
      const at = topic.steps.findIndex((s) => s.route && s.find);
      lead({ ...topic, steps: topic.steps.slice(at, at + 1) });
      let ok = false;
      for (let i = 0; i < 24 && !ok; i += 1) {
        await new Promise((r) => setTimeout(r, 250));
        ok = !!document.querySelector('.coach-ring') && !!findTarget(topic.steps[at].find) && location.hash.startsWith(`#/${topic.steps[at].route.split('?')[0]}`);
      }
      if (!ok) out.push(`${key}: ${topic.steps[at].find}`);
      const x = document.querySelector('.coach-top button');
      if (x) x.click();
    }
    return out;
  });
  check(!lost.length, `assistant: every first step is on its screen ${lost.join(' · ')}`);
  await go(page, 'home');
  // งานวันนี้ของสโตร์: the card of the home screen, the page, confirming what another phone sent
  check(await waitFor(page, () => !!document.querySelector('.today-card')), 'home: the card of the store');
  page.on('dialog', (d) => d.accept());
  // เตือน: what is low or late, one tap away
  check(await waitFor(page, () => /ต่ำกว่า Min 1 รายการ.*PO เพิ่งเลยกำหนด 1 ใบ/.test((document.querySelector('.alert-card') || {}).innerText || '')), 'home: warns of what is low and what is late');
  await page.click('.alert-card .mini-row');
  check(await waitFor(page, () => location.hash === '#/stock/item/04-B00-012'), 'home: a warning opens its item');
  await go(page, 'home');
  await page.locator('.alert-card .mini-row').last().click();
  check(await waitFor(page, () => location.hash === '#/orders/PO6912001' && document.querySelectorAll('.doc-line').length === 2), 'home: a late PO opens with its lines');
  // ใบสั่งซื้อ: received at the door - what came, asked once more, then the PO is complete
  await page.getByRole('button', { name: 'มาครบทุกรายการ' }).click();
  await sleep(500);
  await shot(page, 'm27_receive_po');
  await page.getByRole('button', { name: 'ส่งใบรับของ 1 รายการ' }).click();
  check(await waitFor(page, () => document.querySelectorAll('.confirm-sheet .item-row').length === 1), 'PO: this phone may confirm - the sheet opens');
  await page.getByRole('button', { name: 'ยืนยัน บันทึกเอกสาร' }).click();
  check(await waitFor(page, () => /รับครบแล้ว/.test((document.querySelector('.page-body .card') || {}).innerText || '')), 'PO: all came, the PO is complete');
  await go(page, 'orders');
  check(await waitFor(page, () => document.querySelectorAll('.page-body .item-row').length === 1), 'PO: the complete one is off the list');
  await sleep(300);
  await shot(page, 'm26_orders');
  await go(page, 'stock/item/RRS-A-033');
  check(await waitFor(page, () => /สั่งแล้ว 100 · PO6912004/.test((document.querySelector('.ordered-line') || {}).innerText || '')), 'item: says what is ordered');
  // นับวันนี้: the list of the day, one item after the other
  await go(page, 'count');
  check(await waitFor(page, () => /นับวันนี้ \(0\/12\)/.test(document.body.innerText) && document.querySelectorAll('.item-row').length === 12), 'count today: twelve items');
  await sleep(300);
  await shot(page, 'm25_count_today');
  await page.getByRole('button', { name: /^เริ่มนับ/ }).click();
  check(await waitFor(page, () => /รายการที่ 1 จาก 12/.test((document.querySelector('.count-step') || {}).innerText || '')), 'count today: the first slot opens');
  await page.getByRole('button', { name: /^บันทึกยอดนับ/ }).click();
  await page.getByRole('button', { name: 'ยืนยัน บันทึกเลย' }).click();
  check(await waitFor(page, () => /รายการที่ 2 จาก 12/.test((document.querySelector('.count-step') || {}).innerText || '')), 'count today: saved, the next one opens by itself');
  await page.getByRole('button', { name: 'ข้ามไปก่อน' }).click();
  check(await waitFor(page, () => /รายการที่ 3 จาก 12/.test((document.querySelector('.count-step') || {}).innerText || '')), 'count today: one left for later');
  await page.keyboard.press('Escape');
  check(await waitFor(page, () => !document.querySelector('.sheet-wrap') && /นับวันนี้ \(1\/12\)/.test(document.body.innerText)), 'count today: 1 of 12 done');
  await go(page, 'home');
  await page.click('.today-card');
  check(await waitFor(page, () => document.querySelectorAll('.today-sec').length === 9), 'today: nine kinds of work');
  await sleep(500);
  await shot(page, 'm16_today');
  await page.click('#td-confirm .item-row');
  check(await waitFor(page, () => document.querySelectorAll('.confirm-sheet .item-row').length === 2), 'confirm: the lines with the balance before and after');
  check(/6 → 4/.test(await page.innerText('.confirm-sheet')), 'confirm: 6 → 4 of the post');
  await sleep(500);
  await shot(page, 'm17_confirm');
  await page.getByRole('button', { name: 'ยืนยัน บันทึกเอกสาร' }).click();
  check(await waitFor(page, () => document.querySelector('#td-express .item-row') && !document.querySelector('#td-confirm .item-row')), 'confirm: posted, now it waits for Express');
  // ตำแหน่งเก็บ: a part without the camera, then the slot itself
  await go(page, 'stock/item/RRS-A-127');
  await page.getByRole('button', { name: /ตั้งตำแหน่งเก็บ|ย้ายช่อง/ }).click();
  await page.fill('.place-sheet input', 'fix 5');
  check(await waitFor(page, () => (document.querySelector('.slot-list .item-row b') || {}).innerText === 'P-FIX-05'), 'slot: found by typing "fix 5"');
  await sleep(400);
  await shot(page, 'm18_place');
  await page.click('.slot-list .item-row');
  check(await waitFor(page, () => (document.querySelector('.loc-big') || {}).innerText.trim() === 'P-FIX-05'), 'slot: the item page shows its new slot');
  await sleep(500);
  await page.getByRole('button', { name: /ย้ายช่อง/ }).click();
  await page.fill('.place-sheet input', 'z-new-09');
  const direct = page.getByRole('button', { name: 'บันทึกที่ช่อง Z-NEW-09 (ช่องใหม่)' });
  await direct.click();
  check(await waitFor(page, () => (document.querySelector('.loc-big') || {}).innerText.trim() === 'Z-NEW-09'), 'slot: a name typed and saved with one button');
  // นับรายการนี้: count → confirm → the balance changes at once
  await sleep(500);
  const onHand = () => page.$eval('.six-cell b', (b) => Number(b.innerText.replace(/,/g, '')));
  const had = await onHand();
  await page.getByRole('button', { name: 'นับรายการนี้' }).click();
  await waitFor(page, () => !!document.querySelector('.sheet .count-grid'));
  await page.locator('.sheet .step-btn[aria-label="เพิ่ม"]').click();
  await page.getByRole('button', { name: /^บันทึกยอดนับ/ }).click();
  check(await waitFor(page, () => !!document.querySelector('.count-sure')) && (await onHand()) === had, 'count: asked once more, nothing saved yet');
  await sleep(400);
  await shot(page, 'm23_count_confirm');
  await page.getByRole('button', { name: 'ยืนยัน บันทึกเลย' }).click();
  await waitFor(page, () => !document.querySelector('.sheet-wrap'));
  await sleep(700);
  check((await onHand()) === had + 1, 'count: confirmed, the balance changed at once');
  await sleep(500);
  await go(page, 'scan?mode=place', 500);
  check(await waitFor(page, () => !!document.querySelector('.arc.tap'), 15000), 'slot: labels of the shelf can be chosen');
  await page.click('.arc.tap');
  check(await waitFor(page, () => /P-POST/.test((document.querySelector('.place-head b') || {}).innerText || '')), 'slot: the slot of the label is chosen');
  await page.getByRole('button', { name: /เลือกจากรายการ/ }).click();
  await page.fill('.place-sheet input', 'ตะขอ ฝาท้าย');
  check(await waitFor(page, () => (document.querySelector('.slot-list .item-row b') || {}).innerText === 'RRS-A-033'), 'slot: a part found by words');
  await page.click('.slot-list .item-row');
  check(await waitFor(page, () => !!document.querySelector('.ar-panel .placed .mini-row')), 'slot: the part is in the list of the slot');
  await page.click('.sheet-head .icon-btn');
  await sleep(500);
  await shot(page, 'm19_place_scan');
  await page.locator('.ar-panel .placed .link').click();
  check(await waitFor(page, () => !document.querySelector('.ar-panel .placed .mini-row')), 'slot: taken back');
  await go(page, 'prod');
  check(await waitFor(page, () => document.querySelectorAll('.queue-card').length > 0), 'production: queue of the station');
  await shot(page, 'm2_queue');
  await page.click('.queue-card');
  check(await waitFor(page, () => !!document.querySelector('.sheet .stepper')), 'production: record sheet opens with a stepper');
  check(await waitFor(page, () => !!document.querySelector('.sheet .part-tabs canvas, .sheet .part-tabs img'), 15000), 'production: the picture of the part is open');
  await sleep(500);
  await shot(page, 'm3_record');
  await page.keyboard.press('Escape');
  await sleep(400);
  await go(page, 'prod/job/SO6910-016');
  check(await waitFor(page, () => document.querySelectorAll('.part-card').length > 0), 'job: parts with their steps');
  await shot(page, 'm4_job');
  await page.click('.part-card');
  check(await waitFor(page, () => { const p = document.querySelector('.part-tabs canvas, .part-tabs img'); return p && p.getBoundingClientRect().bottom < innerHeight; }, 15000), 'part of a job: its picture is open at the top');
  await sleep(800);
  await shot(page, 'm22_part');
  await go(page, 'stock/item/RRS-T-022-L-84', 2500);
  check(await waitFor(page, () => !!document.querySelector('.view3d canvas') && document.querySelectorAll('.six-cell').length === 6),
    'item: 3D model and the six numbers');
  await shot(page, 'm5_item3d');
  // three tabs: the drawing, the 3D model, the real picture - a simulated one only when there is none, with its label
  const tabs = () => page.$$eval('.part-tabs .seg-btn', (els) => els.map((e) => `${e.innerText.trim()}${e.className.includes('on') ? '*' : ''}`).join('|'));
  const tab = (name) => page.getByRole('tab', { name }).click();
  check((await tabs()) === 'แบบ 2D*|โมเดล 3D|รูปจริง', 'item with a drawing: opens on แบบ 2D');
  await tab('โมเดล 3D');
  check(await waitFor(page, () => (document.querySelector('.sim-facts p') || {}).innerText && !!document.querySelector('.sim-tab canvas'), 20000), '3D model of the drawing with what it is from');
  check(/ชั่วคราว/.test(await page.innerText('.sim-badge')), '3D model: bends are assumed, so it is marked temporary');
  await go(page, 'stock/item/RRS-T-023-L-84', 1500);
  check(await waitFor(page, () => !!document.querySelector('.sim-tab canvas') && !!document.querySelector('.sim-facts p'), 20000), 'item without a drawing or a picture: opens on the 3D model');
  check((await tabs()) === 'แบบ 2D|โมเดล 3D*|รูปจริง', 'tabs of an item without a drawing');
  await sleep(1500);
  await shot(page, 'm14_model3d');
  await tab('รูปจริง');
  check(await waitFor(page, () => !!document.querySelector('.sim-photo canvas'), 20000), 'no real picture: a simulated one');
  check((await page.innerText('.sim-photo .sim-label')).includes('ไม่ใช่รูปถ่าย'), 'the simulated picture says that it is not a photo');
  await sleep(6000);
  await shot(page, 'm15_simulated');
  await go(page, 'stock/item/RRS-A-127', 1500);
  check(await waitFor(page, () => !!document.querySelector('.real-photo .part-img img'), 12000) && (await tabs()) === 'แบบ 2D|โมเดล 3D|รูปจริง*', 'item with a picture in the standard Part List: opens on it');
  check(!(await page.$('.sim-photo')) && !(await page.$('.sim-label')), 'a part with a real picture gets no simulated one');
  // a new real photo, although there is a picture already: shoot, look, take again, save
  await page.getByRole('button', { name: 'ถ่ายรูปจริงใหม่' }).click();
  await page.click('.shutter:not([disabled])', { timeout: 15000 });
  await page.getByRole('button', { name: 'ถ่ายใหม่' }).click();
  await page.waitForSelector('.shutter:not([disabled])', { timeout: 15000 });
  await sleep(500);
  await shot(page, 'm24_camera');
  await page.click('.shutter');
  await page.waitForSelector('.cam-view img');
  await page.getByRole('button', { name: 'บันทึกรูปนี้' }).click();
  check(await waitFor(page, () => !document.querySelector('.cam') && !!document.querySelector('.real-photo .part-img img') && /ถ่ายโดย/.test(document.querySelector('.real-photo').innerText)),
    'real photo: taken in the app and shown at once');
  check(await page.getByRole('button', { name: 'ถ่ายรูปใหม่ (แทนรูปเดิม)' }).count() === 1, 'real photo: can be taken again');
  await go(page, 'pick/job/SO6910-015');
  check(await waitFor(page, () => document.querySelectorAll('.pick-row').length > 0), 'picking: lines in shelf order');
  await shot(page, 'm6_picklist');

  // ---- AR ------------------------------------------------------------------------------------------
  await go(page, 'scan?mode=info', 500);
  const info1 = await waitFor(page, () => (document.querySelectorAll('.arc.item').length >= 2 ? document.querySelectorAll('.arc').length : 0), 15000);
  const arcs = await texts(page, '.arc');
  console.log(JSON.stringify(arcs));
  check(info1 >= 3 && arcs.some((a) => a.includes('RRS-T-022-L-84') && a.includes('P-POST-04')), 'AR info: labels read, stock on each card');
  await sleep(600);
  await shot(page, 'm7_ar_info');
  await go(page, 'scan?mode=count', 500);
  check(await waitFor(page, () => [...document.querySelectorAll('.arc')].some((a) => a.innerText.includes('แตะเพื่อนับ')), 12000), 'AR count: tap a label to count');
  await page.click('.arc.tap');
  check(await waitFor(page, () => !!document.querySelector('.sheet .count-grid')), 'AR count: count sheet with the system quantity');
  await shot(page, 'm8_ar_count');
  await page.keyboard.press('Escape');
  if (!(await waitFor(page, () => !document.querySelector('.sheet-wrap'), 2000))) {
    await page.mouse.click(5, 5); // the backdrop above the sheet: closes it as a person would
    await waitFor(page, () => !document.querySelector('.sheet-wrap'), 3000);
  }
  await sleep(200);
  await go(page, 'pick/job/SO6910-015');
  await page.getByRole('button', { name: /เริ่มหยิบด้วย AR|หยิบต่อด้วย AR/ }).click();
  check(await waitFor(page, () => [...document.querySelectorAll('.arc.near')].length >= 2, 15000), 'AR pick: arrows from the labels to the slot');
  const near = await texts(page, '.arc.near');
  console.log(JSON.stringify(near));
  check(near.some((t) => t.includes('ซ้าย 3 ช่อง')), 'AR pick: P-POST-04 → P-POST-01 is 3 slots to the left');
  await sleep(500);
  await shot(page, 'm9_ar_arrows');
  for (let k = 0; k < 2; k += 1) { await page.getByRole('button', { name: 'ข้าม' }).click(); await sleep(400); }
  check(await waitFor(page, () => !!document.querySelector('.arc.target') && !!document.querySelector('.arc.bad'), 15000),
    'AR pick: the slot lights up, the right-hand post is flagged');
  check(await waitFor(page, () => (document.querySelector('.pp-state.ok') || {}).innerText), 'AR pick: label of the part verified');
  await sleep(900);
  await shot(page, 'm10_ar_target');
  await page.click('.arc.bad');
  check(await waitFor(page, () => (document.querySelector('.ar-alarm') || {}).innerText), 'AR pick: wrong part alarm');
  await sleep(300);
  await shot(page, 'm11_ar_alarm');
  await sleep(3600);
  await page.getByRole('button', { name: /หยิบแล้ว/ }).click();
  check(await waitFor(page, () => (document.querySelector('.pp-code') || {}).innerText === 'RRS-T-022-R-84'), 'AR pick: next part after picking');
  await ctx.close();

  if (shots) {
    const tab = await open({ width: 1024, height: 1366 });
    await tab.page.goto(`${info.app}#/home`);
    await sleep(2200);
    await shot(tab.page, 'm12_ipad_home');
    await tab.ctx.close();
    const dark = await open({ dark: true });
    await dark.page.goto(`${info.app}#/prod`);
    await sleep(2000);
    await shot(dark.page, 'm13_dark_queue');
    await dark.ctx.close();
  }
  const pair = await open({ token: false });
  await pair.page.goto(`${info.app}#pair=${info.code}`);
  check(await waitFor(pair.page, () => (document.querySelector('.code-input') || {}).value), 'pairing page with the code of the QR');
  await sleep(500);
  await shot(pair.page, 'm0_pair');
  await pair.ctx.close();
  await browser.close();
  check(!errors.length, `no errors in the page${errors.length ? `: ${[...new Set(errors)].slice(0, 5).join(' | ')}` : ''}`);
  if (failures.length) {
    console.log(`\n${failures.length} failed`);
    process.exit(1);
  }
  console.log('\nall passed');
})().catch((e) => { console.error(e); process.exit(2); });
