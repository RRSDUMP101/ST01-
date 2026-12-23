// รูปชิ้นส่วน: three tabs
//   แบบ 2D     the flat pattern of the DWG
//   โมเดล 3D   the part as a body: from its drawing, else worked out by the PC and marked as temporary
//   รูปจริง     a photo a phone took, else the picture of the standard Part List when the PC found it is this part; only
//             when there is none a simulated picture, always marked as not a photo - and a button to take the real one
import { api, useData } from './api.js';
import { Icon } from './icons.js';
import { Button, Empty, Seg } from './ui.js';
import { loadModel, Model3D } from './sim3d.js';
import { Part3D, PartImage } from './view3d.js';
import { feedback, html, store, toast, useEffect, useRef, useState } from './lib.js';

const MAX_SIDE = 1600;  // a photo is made smaller on the phone (the PC keeps at most 1.5 MB)

function shrink(file) {
  return new Promise((resolve, reject) => {
    const img = new Image();
    const url = URL.createObjectURL(file);
    img.onload = () => {
      URL.revokeObjectURL(url);
      const k = Math.min(1, MAX_SIDE / Math.max(img.naturalWidth, img.naturalHeight));
      const canvas = document.createElement('canvas');
      canvas.width = Math.round(img.naturalWidth * k);
      canvas.height = Math.round(img.naturalHeight * k);
      canvas.getContext('2d').drawImage(img, 0, 0, canvas.width, canvas.height);
      let data = canvas.toDataURL('image/jpeg', 0.82);
      if (data.length > 1900000) data = canvas.toDataURL('image/jpeg', 0.6);
      resolve(data);
    };
    img.onerror = () => { URL.revokeObjectURL(url); reject(new Error('เปิดรูปไม่ได้')); };
    img.src = url;
  });
}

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
      <${PartImage} code=${code} near height=${height} /><p class="muted small">${near.source}</p></div>` : null}
  </div>`;
}

export function PartTabs({ item, height = 220, onChanged }) {
  const photo = item.photo || {};
  const sim = item.sim && item.sim.has ? item.sim : null;
  const first = item.has_outline ? '2d' : photo.has || !sim ? 'real' : '3d';
  const [picked, setPicked] = useState(null); // {code, tab}: the choice is of this part, the next one opens on its own
  const setTab = (name) => setPicked({ code: item.code, tab: name });
  const tab = picked && picked.code === item.code ? picked.tab : first;
  const [busy, setBusy] = useState(false);
  const input = useRef(null);
  const canChange = ((store.state.device || {}).role || '') !== 'viewer';
  const pick = async (e) => {
    const file = e.target.files && e.target.files[0];
    e.target.value = '';
    if (!file) return;
    setBusy(true);
    try {
      const data = await shrink(file);
      await api.post('photo', { code: item.code, data });
      feedback.ok();
      toast('บันทึกรูปจริงแล้ว – ทุกเครื่องเห็นรูปนี้', 'ok');
      setTab('real');
      if (onChanged) onChanged();
    } catch (err) {
      feedback.error();
      toast(err.message || 'ส่งรูปไม่ได้', 'bad', 4200);
    } finally {
      setBusy(false);
    }
  };
  return html`<div class="part-tabs">
    <${Seg} className="small" value=${tab} onChange=${setTab}
      options=${[['2d', 'แบบ 2D'], ['3d', 'โมเดล 3D'], ['real', 'รูปจริง']]} />
    ${tab === '2d' ? (item.has_outline ? html`<${Part3D} code=${item.outline_code || item.code} height=${height} flat />`
      : html`<${Empty} icon="cube" title="ไม่มีแบบ 2D ของชิ้นนี้" text="ยังไม่ได้นำเข้ารูปคลี่จากแบบ DWG / DXF ของรหัสนี้" />`)
    : tab === '3d' ? (sim ? html`<div class="sim-tab">
        <${Model3D} code=${item.code} version=${sim.version} height=${height} look="model" />
        <${ModelFacts} code=${item.code} sim=${sim} /></div>`
      : html`<${Empty} icon="cube" title="ยังสร้างโมเดล 3D ไม่ได้" text="ชื่อชิ้นงานไม่บอกรูปทรง และยังไม่มีแบบ DWG ของรหัสนี้" />`)
    : html`<div class="real-photo">
        ${photo.has ? html`<${PartImage} code=${item.code} height=${height} version=${photo.version} />
          <p class="muted small"><${Icon} name=${photo.kind === 'taken' ? 'camera' : 'layers'} size=${14} /> ${photo.source}</p>`
        : sim ? html`<div class="sim-photo">
            <${Model3D} code=${item.code} version=${sim.version} height=${Math.round(height * 1.15)} look="photo" />
            <span class="sim-label">ภาพจำลองเสมือนจริง – ไม่ใช่รูปถ่าย</span></div>
          <p class="muted small">ยังไม่มีรูปจริงของรหัสนี้${photo.note ? ` (${photo.note})` : ''} – ถ่ายรูปจริงแล้วรูปนั้นจะแสดงแทนภาพจำลอง</p>`
        : html`<${Empty} icon="camera" title="ไม่มีรูปจริง"
            text=${photo.note || 'ไม่พบรูปใน Part List มาตรฐานที่ตรงกับชิ้นนี้ – ถ่ายรูปชิ้นงานจริงเพิ่มได้'} />`}
        ${!photo.has && photo.near ? html`<${NearPicture} code=${item.code} near=${photo.near} height=${height} />` : null}
        ${canChange ? html`<${Button} kind=${photo.has ? 'secondary' : 'primary'} block icon="camera" disabled=${busy}
            onClick=${() => input.current && input.current.click()}>
            ${busy ? 'กำลังส่งรูป…' : photo.has ? 'ถ่ายรูปใหม่ (แทนรูปเดิม)' : 'ถ่ายรูปจริง'}</${Button}>
          <input ref=${input} type="file" accept="image/*" capture="environment" hidden onChange=${pick} />` : null}
      </div>`}
  </div>`;
}

// the tabs of a code, fetched again after a new photo (a scan result or a job part is not)
export function PartTabsLive({ code, first, height = 170 }) {
  const state = useData('item', { code });
  const item = state.data ? { ...first, ...state.data } : first;
  return html`<${PartTabs} item=${item || { code }} height=${height} onChanged=${state.reload} />`;
}
