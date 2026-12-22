const { chromium } = require('playwright');
const BL = !!process.env.BLEED;
const A5 = process.env.FMT === 'A5';
(async () => {
  const b = await chromium.launch(); const p = await b.newPage({ viewport: { width: 813, height: 907 } });
  await p.goto('file://' + process.cwd() + '/booklet.html'); await p.evaluate(() => document.fonts.ready);
  await p.pdf({ path: A5 ? (BL ? 'bleed-raw-A5.pdf' : 'RRS-Flatbed-Warranty-A5.pdf') : (BL ? 'bleed-raw.pdf' : 'RRS-Flatbed-Warranty-Logbook-FordSuperDuty.pdf'), width: A5 ? (BL ? '154mm' : '148mm') : (BL ? '221mm' : '215mm'), height: A5 ? (BL ? '216mm' : '210mm') : (BL ? '246mm' : '240mm'), scale: A5 ? 0.8 : 1, printBackground: true });
  const over = await p.evaluate(() => [...document.querySelectorAll('.page')].map((s, i) => { const m = s.querySelector('main'); return m ? [i + 1, Math.round(m.getBoundingClientRect().bottom - s.getBoundingClientRect().bottom + 16 * 3.78)] : null }).filter(x => x && x[1] > 0));
  console.log('overflow(px beyond footer zone):', JSON.stringify(over));
  const secs = await p.$$('.page'); for (const i of []) await secs[i].screenshot({ path: `p${i + 1}.png` });
  await b.close();
})();
