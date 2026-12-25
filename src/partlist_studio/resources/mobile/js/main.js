// App shell: start, pairing, routes, the tab bar (phone) / the side rail (tablet, iPad).
import { api, auth, sayUpdated, startEvents } from './api.js';
import { Coach } from './assistant.js';
import { CameraHost } from './camera.js';
import './digits.js';
import { ZoomHost } from './zoom.js';
import { Icon } from './icons.js';
import { CountScreen } from './screens/count.js';
import { BoardListScreen, BoardScreen } from './screens/board.js';
import { HomeScreen } from './screens/home.js';
import { PairScreen } from './screens/pair.js';
import { PickJobScreen, PickListsScreen } from './screens/pick.js';
import { JobScreen, PartScreen, ProductionScreen } from './screens/production.js';
import { DocScreen, DocsScreen } from './screens/docs.js';
import { OrderScreen, OrdersScreen } from './screens/orders.js';
import { ScanScreen } from './screens/scan.js';
import { SettingsScreen } from './screens/settings.js';
import { ItemScreen, StockScreen } from './screens/stock.js';
import { TodayScreen } from './screens/today.js';
import { countSession, pickSession } from './sessions.js';
import { SheetHost, Spinner, ToastHost } from './ui.js';
import { VoiceHost } from './voice.js';
import {
  cls, go, html, local, render, store, unlockAudio, useEffect, useRoute, useStore,
} from './lib.js';

const TABS = [
  ['home', 'home', 'หน้าหลัก'],
  ['prod', 'factory', 'งานผลิต'],
  ['scan', 'scan', 'สแกน AR'],
  ['stock', 'box', 'สต็อก'],
  ['pick', 'pick', 'หยิบของ'],
];

function screenFor(route) {
  const [a, b] = route.parts;
  switch (route.name) {
    case 'prod': return b === 'job' ? html`<${JobScreen} route=${route} />` : b === 'part' ? html`<${PartScreen} route=${route} key=${route.path} />`
      : html`<${ProductionScreen} route=${route} />`;
    case 'docs': return b ? html`<${DocScreen} route=${route} key=${route.path} />` : html`<${DocsScreen} route=${route} />`;
    case 'stock': return b === 'item' ? html`<${ItemScreen} route=${route} />` : html`<${StockScreen} route=${route} />`;
    case 'pick': return b === 'job' ? html`<${PickJobScreen} route=${route} />` : html`<${PickListsScreen} route=${route} />`;
    case 'orders': return a && b ? html`<${OrderScreen} route=${route} key=${route.path} />` : html`<${OrdersScreen} route=${route} />`;
    case 'today': return html`<${TodayScreen} route=${route} />`;
    case 'board': return b ? html`<${BoardListScreen} route=${route} key=${route.path + (route.params.which || '')} />` : html`<${BoardScreen} />`;
    case 'count': return html`<${CountScreen} />`;
    case 'scan': return html`<${ScanScreen} route=${route} key=${route.params.mode + (route.params.code || '') + (route.params.loc || '')} />`;
    case 'settings': return html`<${SettingsScreen} />`;
    case 'pair': return html`<${PairScreen} />`;
    default: return a === 'home' || !a ? html`<${HomeScreen} />` : html`<${HomeScreen} />`;
  }
}

function TabBar({ current }) {
  const pickJob = useStore((s) => s.pickJob);
  const countN = useStore((s) => s.countN);
  return html`<nav class="tabbar" aria-label="เมนูหลัก">
    ${TABS.map(([key, icon, label]) => {
      const badge = key === 'pick' && pickJob ? '•' : key === 'stock' && countN ? countN : '';
      return html`<button class=${cls('tab', key === 'scan' && 'tab-scan', current === key && 'on')} aria-current=${current === key ? 'page' : undefined}
        onClick=${() => go(key === 'scan' ? 'scan?mode=info' : key)}>
        <span class="tab-ic"><${Icon} name=${icon} size=${key === 'scan' ? 28 : 23} />${badge ? html`<span class="tab-badge">${badge}</span>` : null}</span>
        <span class="tab-label">${label}</span></button>`;
    })}
  </nav>`;
}

function App() {
  const route = useRoute();
  const paired = useStore((s) => s.paired);
  const booted = useStore((s) => s.booted);
  useEffect(() => {
    if (booted && paired === false && route.name !== 'pair' && !(route.name === 'scan' && route.params.mode === 'pair')) go('pair', true);
  }, [booted, paired, route.name]);
  useEffect(() => { window.scrollTo(0, 0); }, [route.path]);
  if (!booted) return html`<div class="boot"><div class="boot-logo"></div><${Spinner} text="กำลังเชื่อมต่อโปรแกรมบนคอม…" /></div>`;
  const full = route.name === 'scan' || route.name === 'pair';
  const tab = route.name === 'count' || route.name === 'docs' ? 'stock' : ['today', 'orders', 'board'].includes(route.name) ? 'home' : route.name;
  return html`<div class=${cls('app', full && 'app-full')}>
    ${!full ? html`<${TabBar} current=${tab} />` : null}
    <main class="content">${screenFor(route)}</main>
    <${SheetHost} /><${Coach} /><${ZoomHost} /><${CameraHost} /><${VoiceHost} /><${ToastHost} />
  </div>`;
}

async function boot() {
  document.addEventListener('pointerdown', unlockAudio, { once: true });
  store.set({ countN: countSession.get().lines.length, pickJob: (pickSession.get() || {}).job_no || '', queue: local.get('outbox', []).length });
  if (!auth.token) {
    store.set({ paired: false, booted: true });
  } else {
    try {
      const hello = await api.get('hello');
      local.set('hello', hello);
      store.set({ hello, device: hello.device, paired: true, booted: true });
    } catch (e) {
      const cached = local.get('hello', null);
      if (e.status === 401) store.set({ paired: false, booted: true });
      else store.set({ hello: cached, device: cached && cached.device, paired: true, booted: true, offlineBoot: true });
    }
  }
  startEvents();
  sayUpdated();
  if ('serviceWorker' in navigator && window.isSecureContext) {
    navigator.serviceWorker.register('sw.js').catch(() => { /* certificate not trusted yet: works without it */ });
  }
}

// ใช้นอกโรงงาน: the app on the Wi-Fi opens the online link with #auth=TOKEN - this phone, already paired, goes on
// with the same token there (the fragment never leaves the phone; it is taken out of the address at once)
if (/^#auth=/.test(location.hash)) {
  const token = decodeURIComponent(location.hash.slice(6));
  if (/^[A-Za-z0-9_-]{20,}$/.test(token)) auth.token = token;
  history.replaceState(null, '', `${location.pathname}#/home`);
}
// the QR of the PC opens https://…/#pair=CODE: start on the pairing screen with the code
if (/[#?&]pair=/.test(location.href) && !location.hash.startsWith('#/pair')) {
  const code = (location.href.match(/pair=([A-Za-z0-9-]+)/) || [])[1] || '';
  history.replaceState(null, '', `${location.pathname}#/pair?code=${code}`);
}
render(html`<${App} />`, document.getElementById('app'));
boot();
