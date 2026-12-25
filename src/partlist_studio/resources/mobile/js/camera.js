// ถ่ายรูป inside the app: the camera of the phone, one shot, look at it, then save - or take it again. The camera app of
// the phone is only the way out when the browser may not use the camera (it can close the app on phones with little memory).
import { Icon } from './icons.js';
import { isBlurred } from './sharpness.js';
import { cls, feedback, html, store, useEffect, useRef, useState, useStore } from './lib.js';

const MAX_SIDE = 2400; // a photo is made smaller on the phone (the PC keeps at most 4 MB)
const MOST = 2200000; // letters of the text it is sent as: about 1.6 MB
const TOO_LONG = 4500; // ms for a photo with all pixels of the camera

// {data, soft}: the photo to send, and whether it looks blurred
function toJpeg(source, w, h) {
  const k = Math.min(1, MAX_SIDE / Math.max(w, h));
  const canvas = document.createElement('canvas');
  canvas.width = Math.round(w * k);
  canvas.height = Math.round(h * k);
  const ctx = canvas.getContext('2d');
  ctx.imageSmoothingQuality = 'high';
  ctx.drawImage(source, 0, 0, canvas.width, canvas.height);
  let data = '';
  for (const q of [0.9, 0.8, 0.65]) {
    data = canvas.toDataURL('image/jpeg', q);
    if (data.length <= MOST) break;
  }
  return { data, soft: isBlurred(canvas, canvas.width, canvas.height), side: Math.max(canvas.width, canvas.height) };
}

export function fileToJpeg(file) {
  return new Promise((resolve, reject) => {
    const img = new Image();
    const url = URL.createObjectURL(file);
    img.onload = () => { URL.revokeObjectURL(url); resolve(toJpeg(img, img.naturalWidth, img.naturalHeight)); };
    img.onerror = () => { URL.revokeObjectURL(url); reject(new Error('เปิดรูปนี้ไม่ได้ – ใช้รูป JPEG หรือ PNG')); };
    img.src = url;
  });
}

// The moving picture has 2 million pixels, a photo of the same camera many more: where the browser can take one (Android) it is
// taken. Nothing comes, or nothing better: null, and the picture that was on the screen is used.
async function photoOf(track) {
  if (!('ImageCapture' in window)) return null;
  try {
    const shot = new window.ImageCapture(track).takePhoto();
    const blob = await Promise.race([shot, new Promise((_ok, no) => { setTimeout(() => no(new Error('slow')), TOO_LONG); })]);
    return await fileToJpeg(blob);
  } catch (e) {
    return null;
  }
}

// save(data): a promise; the camera closes when it is done, and stays with the picture when it fails
export function openCamera({ title, save }) { store.set({ camera: { title, save } }); }
export function closeCamera() { store.set({ camera: null }); }

export function CameraHost() {
  const cam = useStore((s) => s.camera);
  return cam ? html`<${Camera} title=${cam.title} save=${cam.save} />` : null;
}

function Camera({ title, save }) {
  const video = useRef(null);
  const stream = useRef(null);
  const file = useRef(null);
  const native = useRef(null);
  const [ready, setReady] = useState(false);
  const [problem, setProblem] = useState('');
  const [torch, setTorch] = useState(null); // null: this camera has none
  const [shot, setShot] = useState(null); // {data, soft}
  const [shooting, setShooting] = useState(false);
  const picture = shot ? shot.data : '';
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    if (picture) return undefined;
    let live = true;
    const stop = () => {
      if (stream.current) stream.current.getTracks().forEach((t) => t.stop());
      stream.current = null;
      setReady(false);
    };
    const start = async () => {
      if (!window.isSecureContext || !navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
        setProblem('เบราว์เซอร์นี้เปิดกล้องในแอปไม่ได้');
        return;
      }
      try {
        const s = await navigator.mediaDevices.getUserMedia({
          // an iPhone cannot take a photo from here: its moving picture has to be the photo
          audio: false, video: { facingMode: { ideal: 'environment' }, ...('ImageCapture' in window ? { width: { ideal: 1920 }, height: { ideal: 1080 } } : { width: { ideal: 3840 }, height: { ideal: 2160 } }) },
        });
        if (!live || document.hidden) { s.getTracks().forEach((t) => t.stop()); return; }
        stop();
        stream.current = s;
        const caps = s.getVideoTracks()[0].getCapabilities ? s.getVideoTracks()[0].getCapabilities() : {};
        setTorch(caps.torch ? false : null);
        if ((caps.focusMode || []).includes('continuous')) s.getVideoTracks()[0].applyConstraints({ advanced: [{ focusMode: 'continuous' }] }).catch(() => {});
        video.current.srcObject = s;
        await video.current.play().catch(() => {});
        if (live) { setProblem(''); setReady(true); }
      } catch (e) {
        if (live) setProblem(e && e.name === 'NotAllowedError' ? 'ยังไม่ได้อนุญาตให้ใช้กล้อง' : 'เปิดกล้องในแอปไม่ได้');
      }
    };
    const seen = () => (document.hidden ? stop() : start());
    start();
    document.addEventListener('visibilitychange', seen);
    return () => { live = false; document.removeEventListener('visibilitychange', seen); stop(); };
  }, [picture]);

  useEffect(() => {
    const key = (e) => { if (e.key === 'Escape') { e.stopImmediatePropagation(); closeCamera(); } };
    window.addEventListener('keydown', key, true); // before the sheet under it
    window.addEventListener('hashchange', closeCamera);
    return () => { window.removeEventListener('keydown', key, true); window.removeEventListener('hashchange', closeCamera); };
  }, []);

  const shoot = async () => {
    const v = video.current;
    if (!v || !v.videoWidth || shooting) return;
    feedback.tick();
    setError('');
    setShooting(true);
    const seen = toJpeg(v, v.videoWidth, v.videoHeight);
    const full = torch ? null : await photoOf(stream.current.getVideoTracks()[0]); // a photo puts the torch out
    setShooting(false);
    setShot(full && full.side >= seen.side && (seen.soft || !full.soft) ? full : seen);
  };
  const light = async () => {
    try {
      await stream.current.getVideoTracks()[0].applyConstraints({ advanced: [{ torch: !torch }] });
      setTorch(!torch);
    } catch (e) { /* the camera refused: stays as it is */ }
  };
  const pick = async (e) => {
    const f = e.target.files && e.target.files[0];
    e.target.value = '';
    if (!f) return;
    try {
      const taken = await fileToJpeg(f);
      setError('');
      setShot(taken);
    } catch (err) {
      setError(err.message);
    }
  };
  const keep = async () => {
    setBusy(true);
    setError('');
    try {
      await save(picture);
      closeCamera();
    } catch (e) {
      feedback.error();
      setError(`${e.message || 'ส่งรูปไม่ได้'} – รูปยังอยู่ กดบันทึกอีกครั้งได้`);
      setBusy(false);
    }
  };
  return html`<div class="cam" role="dialog" aria-modal="true" aria-label=${title}>
    <div class="cam-top"><button class="ar-btn" aria-label="ปิดกล้อง" disabled=${busy} onClick=${closeCamera}><${Icon} name="close" /></button>
      <b>${title}</b>
      ${!picture && ready && torch !== null ? html`<button class=${cls('ar-btn', torch && 'on')} aria-label="ไฟฉาย" onClick=${light}><${Icon} name="torch" /></button>`
        : html`<span class="cam-space"></span>`}</div>
    <div class="cam-view">
      ${picture ? html`<img src=${picture} alt="รูปที่ถ่าย" />`
        : html`<video ref=${video} playsinline muted autoplay hidden=${!!problem}></video>`}
      ${!picture && problem ? html`<div class="cam-problem"><${Icon} name="camera" size=${40} /><p>${problem}</p>
            <button class="btn btn-primary btn-lg" onClick=${() => native.current.click()}>ใช้แอปกล้องของเครื่อง</button></div>` : null}
      ${shooting ? html`<p class="cam-soft">กำลังถ่าย – ถือนิ่ง ๆ</p>` : null}
      ${shot && shot.soft && !error ? html`<p class="cam-soft" role="status">รูปนี้อาจไม่ชัด – ถ่ายใหม่โดยถือนิ่ง ๆ ให้ชิ้นงานเต็มจอ และมีแสงพอ (ถ้าบันทึกรูปนี้ โปรแกรมจะปรับให้คมชัดเท่าที่ทำได้)</p>` : null}
      ${error ? html`<p class="cam-error" role="alert">${error}</p>` : null}
    </div>
    ${picture ? html`<div class="cam-bottom two">
        <button class="btn btn-secondary btn-lg" disabled=${busy} onClick=${() => { setShot(null); setError(''); }}><${Icon} name="camera" size=${20} /> ถ่ายใหม่</button>
        <button class="btn btn-primary btn-lg" disabled=${busy} onClick=${keep}><${Icon} name="check" size=${20} /> ${busy ? 'กำลังบันทึก…' : 'บันทึกรูปนี้'}</button></div>`
      : html`<div class="cam-bottom">
        <button class="cam-side" onClick=${() => file.current.click()}><${Icon} name="layers" size=${22} /><span>เลือกรูป</span></button>
        <button class="shutter" aria-label="ถ่ายรูป" disabled=${!ready || shooting} onClick=${shoot}></button>
        <span class="cam-side"></span></div>`}
    <input ref=${file} type="file" accept="image/*" hidden onChange=${pick} />
    <input ref=${native} type="file" accept="image/*" capture="environment" hidden onChange=${pick} />
  </div>`;
}
