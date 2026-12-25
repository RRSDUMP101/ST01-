// รูปชิ้นส่วน: three tabs
//   แบบ 2D     the flat pattern of the DWG
//   โมเดล 3D   the part as a body: from its drawing, else worked out by the PC and marked as temporary
//   รูปจริง     a photo a phone took, else the picture of the standard Part List when the PC found it is this part; only
//             when there is none a simulated picture, always marked as not a photo - and a button to take the real one
import { api, useData } from './api.js';
import { openCamera } from './camera.js';
import { Icon } from './icons.js';
import { Button, Empty, Seg } from './ui.js';
import { loadModel, Model3D } from './sim3d.js';
import { Part3D, PartImage } from './view3d.js';
import { CLEARED, openZoom } from './zoom.js';
import { feedback, html, store, toast, uid, useEffect, useState, useStore } from './lib.js';

// what the model is from and what was assumed
function ModelFacts({ code, sim }) {
  const [data, setData] = useState(null);
  useEffect(() => {
    let live = true;
    setData(null);
    loadModel(code, sim.version).then((d) => live && setData(d)).catch(() => {});
    return () => { live = false; };
  }, [code, sim.version]);
  return html`<div class="sim-facts">
    <span class=${`sim-badge ${sim.confirmed ? 'real' : ''}`}><${Icon} name=${sim.confirmed ? 'check' : 'alert'} size=${14} stroke=${2.4} /> ${sim.title}</span>
    ${data ? html`<p>${data.basis}</p>
      ${data.assumed.length ? html`<details><summary>สิ่งที่สมมติไว้ ${data.assumed.length} ข้อ</summary>
        <ul>${data.assumed.map((x) => html`<li>${x}</li>`)}</ul></details>` : null}` : null}
  </div>`;
}

// the real picture of the nearest other part: only on demand and under its own code
function NearPicture({ code, near, height }) {
  const [open, setOpen] = useState(false);
  return html`<div class="near-pic">
    <button class="link" onClick=${() => setOpen(!open)}>ดูรูปจริงของชิ้นใกล้เคียง: ${near.code} ${near.name} (${near.why})</button>
    ${open ? html`<div class="near-box"><span class="near-not">ไม่ใช่รหัสนี้ · ${near.code}</span>
      <${PartImage} code=${code} near height=${height} title=${near.code} note=${`ไม่ใช่รหัส ${code} · ${near.source}`} /><p class="muted small">${near.source}</p></div>` : null}
  </div>`;
}

function Bigger({ item, sim, look }) {
  return html`<button class="zoom-chip" aria-label="ขยายเต็มจอ" onClick=${() => openZoom({ kind: 'model', code: item.code, version: sim.version, look, title: item.code })}>
    <${Icon} name="search" size=${16} stroke=${2.4} /> ขยาย</button>`;
}

export function PartTabs({ item, height = 220, onChanged }) {
  const [shot, setShot] = useState(null); // {code, photo}: taken here just now, shown at once
  const photo = (shot && shot.code === item.code && shot.photo) || item.photo || {};
  const sim = item.sim && item.sim.has ? item.sim : null;
  const first = item.has_outline ? '2d' : photo.has || !sim ? 'real' : '3d';
  const [picked, setPicked] = useState(null); // {code, tab}: the choice is of this part, the next one opens on its own
  const setTab = (name) => setPicked({ code: item.code, tab: name });
  const tab = picked && picked.code === item.code ? picked.tab : first;
  const [clear, setClear] = useState('');
  const zoomed = useStore((s) => s.zoom); // the model in the big view: the one here gives its place in the graphics to it
  const big = !!(zoomed && zoomed.kind === 'model' && zoomed.code === item.code);
  const canChange = ((store.state.device || {}).role || '') !== 'viewer';
  const take = () => {
    const { code } = item;
    const rid = uid();
    openCamera({
      title: `รูปจริง · ${code}`,
      save: async (data) => {
        const ans = await api.post('photo', { code, data }, { rid: `${rid}-${data.length}`, timeout: 60000 });
        api.forgetImages();
        setShot({ code, photo: ans.photo });
        setPicked({ code, tab: 'real' });
        feedback.ok();
        toast('บันทึกรูปจริงแล้ว – ทุกเครื่องเห็นรูปนี้', 'ok');
        if (onChanged) onChanged();
      },
    });
  };
  return html`<div class="part-tabs">
    <${Seg} className="small" value=${tab} onChange=${setTab}
      options=${[['2d', 'แบบ 2D'], ['3d', 'โมเดล 3D'], ['real', 'รูปจริง']]} />
    ${tab === '2d' ? (item.has_outline ? html`<${Part3D} code=${item.outline_code || item.code} height=${height} flat />`
      : html`<${Empty} icon="cube" title="ไม่มีแบบ 2D ของชิ้นนี้" text="ยังไม่ได้นำเข้ารูปคลี่จากแบบ DWG / DXF ของรหัสนี้" />`)
    : tab === '3d' ? (sim ? html`<div class="sim-tab">
        <div class="sim-photo">${big ? html`<div class="view3d" style=${`height:${height}px`}></div>` : html`<${Model3D} code=${item.code} version=${sim.version} height=${height} look="model" />`}
          <${Bigger} item=${item} sim=${sim} look="model" /></div>
        <${ModelFacts} code=${item.code} sim=${sim} /></div>`
      : html`<${Empty} icon="cube" title="ยังสร้างโมเดล 3D ไม่ได้" text="ชื่อชิ้นงานไม่บอกรูปทรง และยังไม่มีแบบ DWG ของรหัสนี้" />`)
    : html`<div class="real-photo">
        ${photo.has ? html`<${PartImage} code=${item.code} height=${height} version=${photo.version} note=${photo.source} onState=${setClear} />
          <p class="muted small"><${Icon} name=${photo.kind === 'taken' ? 'camera' : 'layers'} size=${14} /> ${[photo.source, CLEARED[clear]].filter(Boolean).join(' · ')}</p>`
        : sim ? html`<div class="sim-photo">
            ${big ? html`<div class="view3d" style=${`height:${Math.round(height * 1.15)}px`}></div>` : html`<${Model3D} code=${item.code} version=${sim.version} height=${Math.round(height * 1.15)} look="photo" />`}
            <${Bigger} item=${item} sim=${sim} look="photo" />
            <span class="sim-label">ภาพจำลองเสมือนจริง – ไม่ใช่รูปถ่าย</span></div>
          <p class="muted small">ยังไม่มีรูปจริงของรหัสนี้${photo.note ? ` (${photo.note})` : ''} – ถ่ายรูปจริงแล้วรูปนั้นจะแสดงแทนภาพจำลอง</p>`
        : html`<${Empty} icon="camera" title="ไม่มีรูปจริง"
            text=${photo.note || 'ไม่พบรูปใน Part List มาตรฐานที่ตรงกับชิ้นนี้ – ถ่ายรูปชิ้นงานจริงเพิ่มได้'} />`}
        ${!photo.has && photo.near ? html`<${NearPicture} code=${item.code} near=${photo.near} height=${height} />` : null}
      </div>`}
    ${canChange ? html`<${Button} kind=${tab === 'real' && !photo.has ? 'primary' : 'secondary'} block icon="camera" onClick=${take}>
      ${photo.kind === 'taken' ? 'ถ่ายรูปใหม่ (แทนรูปเดิม)' : photo.has ? 'ถ่ายรูปจริงใหม่' : 'ถ่ายรูปจริง'}</${Button}>` : null}
  </div>`;
}

// the tabs of a code, fetched again after a new photo (a scan result or a job part is not)
export function PartTabsLive({ code, first, height = 170 }) {
  const state = useData('item', { code });
  const item = state.data ? { ...first, ...state.data } : first;
  return html`<${PartTabs} item=${item || { code }} height=${height} onChanged=${state.reload} />`;
}
