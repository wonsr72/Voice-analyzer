// 화면 동작. 엔진(engine.js)·서랍장(store.js)·시트 동기화(sync.js)·일꾼(worker)을 이어 줍니다.
import { analyzeText, analyzeVocal, MAX_ANALYZE_SECONDS } from './engine.js';
import { recordings, history, kv, uid, storageOk } from './store.js';
import { SheetsSync, isMobileUA } from './sync.js';

export const VERSION = '1.4.1-web';
const $ = id => document.getElementById(id);
const sync = new SheetsSync();
const state = { current: null, recorder: null, stream: null, chunks: [], timer: null, startedAt: 0, cancelled: false, audioCtx: null, raf: 0,
  worker: null, workerReq: new Map(), pitch: null, pitchReq: new Map(), modelReady: {}, deferredInstall: null,
  analyzing: false, cancelReq: false, downloading: false, reloading: false };
window.__vpa = { state, sync };   // 점검·테스트용

// ───────────── 작은 도구
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const fmtTime = s => { s = Math.max(0, Math.round(s || 0)); return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`; };
const fmtBytes = b => (b >= 1e9 ? (b / 1e9).toFixed(2) + ' GB' : b >= 1e6 ? (b / 1e6).toFixed(1) + ' MB' : Math.max(1, Math.round(b / 1e3)) + ' KB');
const fmtDate = iso => { const d = new Date(iso); return isNaN(d) ? '' : `${d.getMonth() + 1}/${d.getDate()} ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`; };
let toastT = 0;
function toast(msg, ms = 2600) { const t = $('toast'); if (!t) return; t.textContent = msg; t.hidden = false; clearTimeout(toastT); toastT = setTimeout(() => { t.hidden = true; }, ms); }
function setStatus(msg, kind = '') { const s = $('status'); s.textContent = msg; s.className = 'status ' + kind; }
const MODEL_INFO = { tiny: { mb: 40 }, base: { mb: 80 }, small: { mb: 250 } };

// ───────────── 탭
function showTab(name) {
  document.querySelectorAll('.tab').forEach(t => t.classList.toggle('active', t.id === 'tab-' + name));
  document.querySelectorAll('.tabs button').forEach(b => {
    const on = b.dataset.tab === name;
    b.classList.toggle('active', on); b.setAttribute('aria-selected', on ? 'true' : 'false');
  });
  if (name === 'recs') loadRecordings();
  if (name === 'history') loadHistory();
  if (name === 'settings') refreshSettings();
  window.scrollTo(0, 0);
}
document.querySelectorAll('.tabs button').forEach(b => b.addEventListener('click', () => showTab(b.dataset.tab)));

// ───────────── 온라인/오프라인 표시
function updateNet() {
  const on = navigator.onLine, b = $('netBadge');
  b.textContent = on ? '온라인' : '오프라인 (사용 가능)'; b.classList.toggle('off', !on);
  if (on) kickSync(3);
}
// 인터넷이 돌아오면 바로 보내 보고, 실패하면 몇 초 뒤 다시 시도합니다(최대 tries 번).
async function kickSync(tries) {
  sync.failures = 0; sync.nextRetry = 0;
  try {
    const r = await sync.syncNow(true); refreshSyncState();
    if (!r.ok && !r.skipped && tries > 1 && navigator.onLine) setTimeout(() => kickSync(tries - 1), 3000);
  } catch { /* 다음 주기에 다시 */ }
}
addEventListener('online', updateNet); addEventListener('offline', updateNet);

// ───────────── 소리 디코딩(16kHz 모노) — 긴 파일에서 메모리가 터지지 않도록 길이를 제한합니다
let decCtx = null;
function getAudioCtx() {
  if (!decCtx || decCtx.state === 'closed') decCtx = new (window.AudioContext || window.webkitAudioContext)();
  return decCtx;
}
export async function decodeTo16k(blob, maxSeconds = MAX_ANALYZE_SECONDS + 60) {
  const buf = await blob.arrayBuffer();
  const ctx = getAudioCtx();
  if (ctx.state === 'suspended') { try { await ctx.resume(); } catch { /* 무시 */ } }
  const decoded = await new Promise((res, rej) => ctx.decodeAudioData(buf.slice(0), res, rej));
  const useDur = Math.min(decoded.duration, maxSeconds);
  const truncated = decoded.duration > useDur + 0.05;
  const len = Math.max(1, Math.ceil(useDur * 16000));
  const off = new OfflineAudioContext(1, len, 16000);
  const src = off.createBufferSource(); src.buffer = decoded; src.connect(off.destination); src.start(0, 0, useDur);
  const out = await off.startRendering();
  return { samples: out.getChannelData(0).slice(), duration: decoded.duration, analyzed: useDur, truncated };
}

// ───────────── 캔버스(고해상도 대응)
function setupCanvas(cv, cssH) {
  const dpr = Math.min(2.5, window.devicePixelRatio || 1);
  const cssW = Math.max(240, Math.floor(cv.clientWidth || cv.parentElement?.clientWidth || 320));
  const h = cssH || Number(cv.dataset.h) || 120;
  cv.width = Math.round(cssW * dpr); cv.height = Math.round(h * dpr);
  cv.style.width = '100%'; cv.style.height = h + 'px';
  const g = cv.getContext('2d'); g.setTransform(dpr, 0, 0, dpr, 0, 0);
  g.clearRect(0, 0, cssW, h);
  return { g, w: cssW, h };
}

// ───────────── 마이크 목록·녹음
async function listMics() {
  try {
    const devs = (await navigator.mediaDevices.enumerateDevices()).filter(d => d.kind === 'audioinput');
    const sel = $('micSelect'), keep = sel.value;
    sel.innerHTML = '<option value="">기본 마이크</option>' + devs.map((d, i) => `<option value="${esc(d.deviceId)}">${esc(d.label || '마이크 ' + (i + 1))}</option>`).join('');
    sel.value = [...sel.options].some(o => o.value === keep) ? keep : '';
  } catch { /* 권한 전에는 목록이 비어 있을 수 있음 */ }
}
function pickMime() {
  const c = ['audio/webm;codecs=opus', 'audio/webm', 'audio/mp4', 'audio/ogg;codecs=opus'];
  return c.find(t => window.MediaRecorder && MediaRecorder.isTypeSupported?.(t)) || '';
}
function drawMeter(an) {
  const cv = $('meter'), { g, w, h } = setupCanvas(cv, 14), data = new Uint8Array(an.fftSize);
  const tick = () => {
    an.getByteTimeDomainData(data);
    let peak = 0; for (const v of data) peak = Math.max(peak, Math.abs(v - 128) / 128);
    g.clearRect(0, 0, w, h);
    g.fillStyle = peak > .9 ? '#d13b34' : peak > .6 ? '#c07a12' : '#1a8f4c';
    g.beginPath(); g.roundRect ? g.roundRect(0, 0, Math.min(1, peak) * w, h, 7) : g.rect(0, 0, Math.min(1, peak) * w, h); g.fill();
    state.raf = requestAnimationFrame(tick);
  };
  tick();
}
function stopMeter() { cancelAnimationFrame(state.raf); const cv = $('meter'); cv.getContext('2d').clearRect(0, 0, cv.width, cv.height); }
function recUI(recording) {
  $('recStart').disabled = recording; $('recStop').disabled = !recording; $('recCancel').disabled = !recording;
  $('micSelect').disabled = recording; $('analyzeBtn').disabled = recording;
}
async function startRecording() {
  if (!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder) { setStatus('이 브라우저는 녹음을 지원하지 않아요. 크롬/사파리 최신 버전을 쓰거나 파일을 골라 주세요.', 'err'); return; }
  try {
    const dev = $('micSelect').value;
    // 노래·발음 분석에서는 자동 보정이 소리를 깎을 수 있어 끕니다.
    state.stream = await navigator.mediaDevices.getUserMedia({ audio: { deviceId: dev ? { exact: dev } : undefined, echoCancellation: false, noiseSuppression: false, autoGainControl: false } });
  } catch (e) {
    setStatus(e && e.name === 'NotAllowedError' ? '마이크 사용이 막혀 있어요. 주소창 왼쪽 자물쇠 → 마이크 → 허용으로 바꿔 주세요.' : `마이크를 열 수 없어요: ${e && e.message}`, 'err'); return;
  }
  listMics();
  const mime = pickMime();
  state.chunks = []; state.cancelled = false;
  state.recorder = new MediaRecorder(state.stream, mime ? { mimeType: mime } : undefined);
  state.recorder.ondataavailable = ev => { if (ev.data && ev.data.size) state.chunks.push(ev.data); };
  state.recorder.onstop = onRecorderStop;
  state.audioCtx = new (window.AudioContext || window.webkitAudioContext)();
  const an = state.audioCtx.createAnalyser(); an.fftSize = 1024;
  state.audioCtx.createMediaStreamSource(state.stream).connect(an); drawMeter(an);
  state.recorder.start(250); state.startedAt = Date.now();
  state.timer = setInterval(() => { $('recTimer').textContent = fmtTime((Date.now() - state.startedAt) / 1000); }, 250);
  recUI(true); setStatus('녹음 중이에요… 끝나면 [끝내기]를 누르세요.');
}
function releaseMic() {
  clearInterval(state.timer); stopMeter();
  state.stream?.getTracks().forEach(t => t.stop()); state.stream = null;
  state.audioCtx?.close?.(); state.audioCtx = null;
}
async function onRecorderStop() {
  const dur = (Date.now() - state.startedAt) / 1000, mime = state.recorder?.mimeType || pickMime() || 'audio/webm';
  releaseMic(); recUI(false); $('recTimer').textContent = '0:00';
  if (state.cancelled) { state.chunks = []; setStatus('녹음을 취소했어요. 저장하지 않았습니다.'); return; }
  const blob = new Blob(state.chunks, { type: mime }); state.chunks = [];
  if (blob.size < 500) { setStatus('녹음된 소리가 거의 없어요. 다시 시도해 주세요.', 'err'); return; }
  setCurrent({ blob, mime, duration: dur, source: 'mic' });
  setStatus(`녹음 완료 (${fmtTime(dur)}). 설명을 적어 저장하거나 바로 분석하세요.`, 'ok');
}
function stopRecording() { if (state.recorder && state.recorder.state !== 'inactive') state.recorder.stop(); }
function cancelRecording() { if (state.recorder && state.recorder.state !== 'inactive') { state.cancelled = true; state.recorder.stop(); } }

function setCurrent(c) {
  if (state.current?.url) URL.revokeObjectURL(state.current.url);
  c.url = URL.createObjectURL(c.blob); state.current = c;
  $('current').hidden = false; $('curAudio').src = c.url; $('curDesc').value = c.description || '';
  $('curInfo').textContent = `${fmtTime(c.duration || 0)} · ${fmtBytes(c.blob.size)}${c.recId ? ' · 저장된 녹음' : ' · 아직 저장 안 됨'}`;
}
async function saveCurrent() {
  const c = state.current; if (!c) return;
  const desc = $('curDesc').value.trim();
  if (c.recId) { await recordings.setDescription(c.recId, desc); toast('설명을 저장했어요'); }
  else {
    const m = await recordings.add({ blob: c.blob, mime: c.mime, duration: c.duration, description: desc, source: c.source });
    c.recId = m.id; toast('녹음 목록에 저장했어요');
  }
  c.description = desc;
  $('curInfo').textContent = `${fmtTime(c.duration || 0)} · ${fmtBytes(c.blob.size)} · 저장된 녹음`;
  loadRecordings();
}

// ───────────── 녹음 목록
const recUrls = [];
async function loadRecordings() {
  let list = [];
  try { list = await recordings.list(); } catch (e) { $('recsInfo').textContent = '저장된 녹음을 읽지 못했어요: ' + (e.message || e); return; }
  const box = $('recsList');
  $('recsInfo').textContent = list.length ? `${list.length}개 · 합계 ${fmtBytes(list.reduce((s, m) => s + (m.size || 0), 0))} (이 기기 안에만 저장돼요)` : '아직 저장한 녹음이 없어요. [연습] 탭에서 녹음하고 저장해 보세요.';
  box.innerHTML = '';
  recUrls.splice(0).forEach(u => URL.revokeObjectURL(u));
  for (const m of list) {
    const el = document.createElement('div'); el.className = 'item'; el.dataset.id = m.id;
    el.innerHTML = `<div class="meta">${esc(fmtDate(m.created_at))} · ${esc(fmtTime(m.duration))} · ${esc(fmtBytes(m.size))}</div>
      <input type="text" class="desc" maxlength="200" placeholder="설명을 적어 두세요" value="${esc(m.description)}">
      <audio controls preload="none"></audio>
      <div class="row"><button class="btn small act-use">🔍 분석에 사용</button><button class="btn small act-save">💾 기기에 저장</button><button class="btn small danger act-del">🗑 삭제</button></div>`;
    const au = el.querySelector('audio');
    recordings.getBlob(m.id).then(b => { if (b) { const u = URL.createObjectURL(b); recUrls.push(u); au.src = u; } }).catch(() => {});
    const inp = el.querySelector('.desc');
    inp.addEventListener('change', async () => { try { await recordings.setDescription(m.id, inp.value.trim()); m.description = inp.value.trim(); toast('설명을 저장했어요'); } catch (e) { toast(String(e.message || e)); } });
    el.querySelector('.act-use').addEventListener('click', async () => {
      const blob = await recordings.getBlob(m.id); if (!blob) return toast('소리를 찾지 못했어요');
      m.description = inp.value.trim();
      setCurrent({ blob, mime: m.mime, duration: m.duration, source: m.source, recId: m.id, description: m.description });
      showTab('practice'); setStatus('목록의 녹음을 불러왔어요. [분석하기]를 누르세요.', 'ok');
    });
    el.querySelector('.act-save').addEventListener('click', async () => { const b = await recordings.getBlob(m.id); if (b) downloadBlob(b, m); });
    el.querySelector('.act-del').addEventListener('click', async () => {
      if (!confirm('이 녹음을 지울까요? 되돌릴 수 없어요.')) return;
      await recordings.remove(m.id); if (state.current?.recId === m.id) state.current.recId = null; loadRecordings(); toast('삭제했어요');
    });
    box.appendChild(el);
  }
}
function downloadBlob(blob, m) {
  const ext = (m.mime || '').includes('mp4') ? 'm4a' : (m.mime || '').includes('ogg') ? 'ogg' : 'webm';
  const name = `녹음_${(m.created_at || '').slice(0, 16).replace(/[:T]/g, '-')}${m.description ? '_' + m.description.replace(/[\\/:*?"<>|]/g, '').slice(0, 30) : ''}.${ext}`;
  const a = document.createElement('a'); a.href = URL.createObjectURL(blob); a.download = name; document.body.appendChild(a); a.click();
  setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1500);
}

// ───────────── 음성인식 일꾼
function ensureWorker() {
  if (state.worker) return state.worker;
  const w = new Worker(new URL('./asr-worker.js', import.meta.url), { type: 'module' });
  w.onmessage = ev => {
    const m = ev.data || {};
    if (m.type === 'progress') { onModelProgress(m); return; }
    const p = state.workerReq.get(m.id);
    if (!p) return;
    if (m.type === 'error') { state.workerReq.delete(m.id); p.rej(new Error(m.message)); }
    else if (m.type === 'loaded' || m.type === 'result') { state.workerReq.delete(m.id); p.res(m); }
  };
  w.onerror = e => { rejectAll(state.workerReq, new Error('음성인식 일꾼 오류: ' + (e.message || '알 수 없음'))); state.worker = null; };
  state.worker = w; return w;
}
function rejectAll(map, err) { for (const p of map.values()) { try { p.rej(err); } catch { /* 이미 끝난 요청 */ } } map.clear(); }
function callWorker(msg) {
  const w = ensureWorker(), id = uid();
  return new Promise((res, rej) => { state.workerReq.set(id, { res, rej }); w.postMessage({ ...msg, id }); });
}
function onModelProgress(m) {
  const bar = $('modelProg');
  if (m.total) { bar.hidden = false; bar.value = Math.round(m.loaded / m.total * 100); $('modelState').textContent = `내려받는 중… ${fmtBytes(m.loaded)} / ${fmtBytes(m.total)} (${bar.value}%)`; }
  if (m.ready) bar.hidden = true;
}
async function modelIsReady(size) { return !!(await kv.get('model-ready-' + size)); }

// ───────────── 음높이 일꾼(긴 녹음에서 화면이 얼지 않게)
function ensurePitchWorker() {
  if (state.pitch) return state.pitch;
  const w = new Worker(new URL('./pitch-worker.js', import.meta.url), { type: 'module' });
  w.onmessage = ev => {
    const m = ev.data || {};
    if (m.type === 'progress') { setAnalyzeProgress(0.08 + m.p * 0.32, '음높이를 재는 중…'); return; }
    const p = state.pitchReq.get(m.id); if (!p) return;
    state.pitchReq.delete(m.id);
    m.type === 'error' ? p.rej(new Error(m.message)) : p.res(m.result);
  };
  w.onerror = () => { rejectAll(state.pitchReq, new Error('음높이 일꾼 오류')); state.pitch = null; };
  state.pitch = w; return w;
}
async function runPitch(samples) {
  try {
    const w = ensurePitchWorker(), id = uid();
    return await new Promise((res, rej) => { state.pitchReq.set(id, { res, rej }); w.postMessage({ type: 'pitch', id, audio: samples, sr: 16000 }); });
  } catch (e) {
    if (state.cancelReq) throw e;
    // 일꾼을 못 쓰는 환경이면 화면에서 계산(느리지만 동작은 함)
    setAnalyzeProgress(0.12, '음높이를 재는 중… (느린 모드)');
    return analyzeVocal(samples, 16000);
  }
}

// ───────────── 분석 진행률
function setAnalyzeProgress(p, msg) {
  const bar = $('analyzeProg');
  if (bar) { bar.hidden = p >= 1 || p <= 0 ? true : false; bar.value = Math.round(Math.min(1, Math.max(0, p)) * 100); }
  if (msg) setStatus(msg);
}
function hideAnalyzeProgress() { const b = $('analyzeProg'); if (b) { b.hidden = true; b.value = 0; } }
function throwIfCancelled() { if (state.cancelReq) throw new Error('cancelled'); }
function resetWorkers(err) {
  try { state.worker?.terminate(); } catch { /* 무시 */ }
  state.worker = null; rejectAll(state.workerReq, err);
  try { state.pitch?.terminate(); } catch { /* 무시 */ }
  state.pitch = null; rejectAll(state.pitchReq, err);
}
function cancelAnalysis() {
  if (!state.analyzing) return;
  state.cancelReq = true;
  resetWorkers(new Error('사용자가 취소했습니다.'));
  setStatus('취소하는 중…');
}

async function downloadModel() {
  if (state.downloading) return;
  const size = $('modelSize').value, btn = $('modelDl');
  if (!navigator.onLine && !(await modelIsReady(size))) { $('modelState').textContent = '지금은 오프라인이에요. 인터넷에 연결한 뒤 내려받아 주세요.'; return; }
  state.downloading = true; btn.disabled = true; $('modelState').textContent = '준비 중…'; let err = '';
  try {
    await callWorker({ type: 'load', size });
    await kv.set('model-ready-' + size, true); await kv.set('model-size', size);
    $('modelProg').hidden = true; toast('모델 준비 완료! 이제 인터넷 없이도 돼요');
  } catch (e) {
    $('modelProg').hidden = true; err = '내려받기 실패: ' + friendlyErr(e);
  } finally {
    state.downloading = false; btn.disabled = false; await refreshSettings(); refreshAsrBox(size);
    if (err) $('modelState').textContent = err;       // 오류 문구가 상태 갱신에 덮어써지지 않게 마지막에 표시
  }
}
function friendlyErr(e) {
  const m = String(e && e.message || e);
  if (/Failed to fetch|NetworkError|load failed|Could not locate file|404|HTTP/i.test(m)) return '인터넷 연결 또는 모델 서버(huggingface.co) 접속에 문제가 있어요. 와이파이 상태를 확인하고 다시 눌러 주세요. (' + m.slice(0, 80) + ')';
  if (/memory|alloc|Out of memory/i.test(m)) return '기기 메모리가 부족해요. 더 작은 모델(tiny/base)을 고르거나 더 짧게 녹음해 주세요.';
  if (/cancelled|취소/.test(m)) return '취소했어요.';
  return m.slice(0, 200);
}
async function deleteModel() {
  const size = $('modelSize').value;
  if (!confirm(`${size} 모델을 지울까요? 다시 쓰려면 인터넷으로 내려받아야 해요.`)) return;
  resetWorkers(new Error('모델을 지웠습니다.'));
  try {
    const names = await caches.keys();
    for (const n of names) if (/transformers/i.test(n)) { const c = await caches.open(n); for (const r of await c.keys()) if (r.url.includes(`whisper-${size}`)) await c.delete(r); }
  } catch { /* 저장소 접근 실패는 무시 */ }
  await kv.del('model-ready-' + size);
  toast('모델을 지웠어요'); refreshSettings(); refreshAsrBox();
}
async function refreshAsrBox(size) {
  size = size || (await kv.get('model-size')) || $('modelSize').value;
  const ready = await modelIsReady(size), box = $('asrBox');
  if (!box) return;
  box.classList.toggle('warn', !ready);
  box.innerHTML = ready ? `🎙 음성인식 모델 <b>${esc(size)}</b> 준비됨 — 글자 비교와 음높이를 모두 분석해요.`
    : `⚠️ 음성인식 모델이 아직 없어요. <b>음높이 분석만</b> 가능하고, 글자 비교는 ‘직접 적기’를 쓰거나 [설정]에서 모델을 내려받으세요.`;
}

// ───────────── 분석
async function analyze() {
  if (state.analyzing) return;
  const lyrics = $('lyrics').value.trim(), manual = $('manualHeard').value.trim();
  if (!state.current) { setStatus('먼저 녹음하거나 파일을 골라 주세요.', 'err'); return; }
  state.analyzing = true; state.cancelReq = false;
  $('analyzeBtn').disabled = true; $('analyzeBtn').hidden = true; $('analyzeCancel').hidden = false;
  $('result').hidden = true; setAnalyzeProgress(0.02, '소리를 읽는 중…');
  try {
    const task = $('task').value, language = $('language').value, size = (await kv.get('model-size')) || $('modelSize').value;
    const { samples, duration, truncated } = await decodeTo16k(state.current.blob);
    throwIfCancelled();
    const vocal = await runPitch(samples);
    throwIfCancelled();
    let heard = manual, asrNote = '', chunks = [];
    if (!heard && lyrics) {
      if (await modelIsReady(size)) {
        setAnalyzeProgress(0.5, '음성을 글자로 바꾸는 중… (기기 안에서 도니 시간이 걸려요)');
        try {
          const r = await callWorker({ type: 'transcribe', size, audio: samples, language });
          heard = r.text; chunks = r.chunks;
        } catch (e) { if (state.cancelReq) throw e; asrNote = '음성인식에 실패했어요: ' + friendlyErr(e); }
      } else asrNote = '음성인식 모델이 없어 글자 비교는 건너뛰었어요.';
    }
    throwIfCancelled();
    setAnalyzeProgress(0.9, '점수를 매기는 중…');
    let res;
    if (lyrics && heard) res = analyzeText(lyrics, heard, { task, vocal });
    else res = { score: null, syllable_score: null, syllable_marks: [], rows: [], phoneme_comparison: null,
      expected_pronunciation: null, vocal_analysis: vocal, coaching: null, target_text: lyrics, recognized_text: heard || '' };
    Object.assign(res, { asrNote, chunks, duration, analyzed: Math.min(duration, MAX_ANALYZE_SECONDS), language, task,
      truncated: !!(truncated || vocal?.truncated) });
    const analysisId = uid();
    if (res.score !== null || vocal?.available) await afterAnalysis(res, analysisId);
    renderResult(res);
    setStatus(res.score === null ? '분석 끝! (글자 비교는 건너뜀)' : '분석 끝!', 'ok');
    try { await kv.set('last-input', { lyrics, stage: $('stage').value, task, language }); } catch { /* 선택 */ }
  } catch (e) {
    if (state.cancelReq) setStatus('분석을 취소했어요.');
    else setStatus('분석에 실패했어요: ' + friendlyErr(e) + '\n(이 파일을 브라우저가 열 수 없는 형식일 수 있어요. 다른 녹음으로 시도해 보세요.)', 'err');
  } finally {
    state.analyzing = false; state.cancelReq = false;
    $('analyzeBtn').disabled = false; $('analyzeBtn').hidden = false; $('analyzeCancel').hidden = true;
    hideAnalyzeProgress();
  }
}

async function afterAnalysis(res, analysisId) {
  const counts = res.phoneme_comparison?.component_error_counts || {};
  if ($('saveHistory').checked && res.score !== null) {
    try {
      await history.add({ id: analysisId, stage: $('stage').value, score: res.score, syllable_score: res.syllable_score, counts, task: res.task, language: res.language,
        vocal: res.vocal_analysis?.available ? { median_hz: res.vocal_analysis.median_hz, range_semitones: res.vocal_analysis.range_semitones, vibrato_rate_hz: res.vocal_analysis.vibrato_rate_hz, voiced_ratio: res.vocal_analysis.voiced_ratio } : {},
        description: state.current?.description || '', client: isMobileUA(navigator.userAgent) ? 'mobile' : 'pc' });
    } catch (e) { toast('기기 기록을 저장하지 못했어요: ' + (e.message || e), 4000); }
  }
  try {
    if (res.score !== null && (await sync.active())) {
      const recs = await sync.buildRecords({ analysisId, stage: $('stage').value, score: res.score, counts, task: res.task, language: res.language,
        vocal: res.vocal_analysis?.available ? res.vocal_analysis : null, client: isMobileUA(navigator.userAgent) ? 'mobile' : 'pc' });
      await sync.enqueue(recs); res.sheet_sync = { queued: true };
      sync.syncNow(true).then(refreshSyncState).catch(() => {});
    }
  } catch (e) { res.sheet_sync = { queued: false, reason: String(e.message || e) }; }
}

const band = s => s >= 90 ? { t: '아주 좋아요', c: 'ok' } : s >= 75 ? { t: '좋아요', c: 'ok' } : s >= 55 ? { t: '조금 더 또렷하게', c: 'warn' } : { t: '천천히 다시', c: 'bad' };
function markHtml(text, marks) {
  let i = 0, out = '';
  for (const ch of String(text || '').normalize('NFC')) {
    if (/[\p{L}\p{N}]/u.test(ch)) { const m = (marks && marks[i]) || 'match'; i++; out += `<span class="syl ${m}">${esc(ch)}</span>`; }
    else out += ch === '\n' ? '<br>' : esc(ch);
  }
  return out;
}
function renderResult(r) {
  const box = $('result'); box.hidden = false; const v = r.vocal_analysis;
  let h = '<div class="res-head"><h2>분석 결과</h2>';
  if (r.truncated) h += `<span class="chip warn">앞 ${fmtTime(r.analyzed)}만 분석</span>`;
  h += '</div>';
  if (r.score !== null) {
    const syl = r.syllable_score, b = band(syl ?? r.score);
    h += `<div class="scorebox">
      <div class="ring ${b.c}" style="--p:${syl ?? r.score}"><span><b>${syl ?? r.score}</b><small>점</small></span></div>
      <div class="scoretxt"><b class="band ${b.c}">${b.t}</b>
        <div class="hint">글자 일치율 ${syl ?? r.score}% · 어절 일치율 ${r.score}%</div>
        ${r.syllable_total ? `<div class="hint">${r.syllable_total}글자 중 ${r.syllable_matches}글자 일치</div>` : ''}</div>
    </div>`;
    if (r.expected_pronunciation) h += `<p class="hint">표준 발음법으로 소리 나는 대로: <b>${esc(r.expected_pronunciation.surface_text)}</b> (규칙 ${r.expected_pronunciation.rules_applied}곳 적용)</p>`;
    if (r.target_text) h += `<div class="lyrics-view" aria-label="글자별 결과">${markHtml(r.target_text, r.syllable_marks)}</div>
      <p class="legend"><span class="syl match">맞음</span><span class="syl different">다름</span><span class="syl missing">빠짐</span></p>`;
    h += `<p class="heard"><b>들린 말:</b> ${esc(r.recognized_text) || '(없음)'}</p>`;
    const pc = r.phoneme_comparison?.component_error_counts;
    if (pc) h += `<div class="kv"><div><b>${pc.initial}</b><span>초성 차이</span></div><div><b>${pc.medial}</b><span>중성 차이</span></div><div><b>${pc.final}</b><span>종성 차이</span></div></div>`;
    const diffs = (r.phoneme_comparison?.units || []).filter(u => u.differences.length).slice(0, 12);
    if (diffs.length) h += '<h3>고쳐 볼 글자</h3><ul class="fixlist">' + diffs.map(u => `<li><b>${esc(u.reference)}</b> <span class="arrow">→</span> ${esc(u.heard)} <span class="hint">${u.differences.map(d => `${d.label} ${esc(d.expected)}→${esc(d.heard)}`).join(', ')}</span></li>`).join('') + '</ul>';
    const rows = r.rows || [];
    if (rows.length) h += `<details class="rows"><summary>글자별 표 ${rows.length}줄 보기</summary>
      <table><tr><th>기준</th><th>들린 말</th><th>상태</th></tr>` +
      rows.slice(0, 200).map(x => `<tr><td>${esc(x.reference) || '—'}</td><td>${esc(x.heard) || '—'}</td><td><span class="pill ${x.status}">${{ match: '일치', different: '다름', missing: '빠짐', extra: '더 들림' }[x.status] || x.status}</span></td></tr>`).join('') +
      (rows.length > 200 ? `</table><p class="hint">…외 ${rows.length - 200}줄</p>` : '</table>') + '</details>';
  } else h += `<p class="hint">글자 비교는 하지 않았어요. ${esc(r.asrNote || '가사(연습할 글)와 인식 결과가 모두 있어야 비교해요.')}</p>`;
  if (r.asrNote && r.score !== null) h += `<p class="hint">${esc(r.asrNote)}</p>`;
  if (v && v.available) {
    h += `<h3>음높이(목소리 높낮이)</h3><div class="kv"><div><b>${v.median_hz} Hz</b><span>가운데 음높이</span></div><div><b>${v.range_semitones}</b><span>음역(반음)</span></div><div><b>${v.vibrato_rate_hz ?? '—'}</b><span>떨림 속도(Hz)</span></div><div><b>${v.voiced_ratio}%</b><span>소리 나는 비율</span></div></div>
      <canvas id="contour" data-h="120" aria-label="음높이 그래프"></canvas><p class="hint">${esc(v.note)}</p>`;
  } else if (v) h += `<p class="hint">음높이: ${esc(v.reason || '분석하지 못했어요.')}</p>`;
  if (r.coaching?.items?.length) h += '<h3>연습 팁</h3><ul>' + r.coaching.items.slice(0, 8).map(i => `<li><b>${esc(i.target)}</b> — ${esc(i.advice)}</li>`).join('') + `</ul><p class="hint">${esc(r.coaching.note)}</p>`;
  if (r.sheet_sync?.queued) h += '<p class="hint">📊 구글 시트로 보낼 기록에 담았어요.</p>';
  h += `<div class="row"><button class="btn small" id="copyBtn">결과 복사</button></div>`;
  box.innerHTML = h;
  window.__lastVocal = v?.available ? v : null;
  if (v?.available) { const cv = $('contour'); if (cv) drawContour(cv, v.contour); }
  const cb = $('copyBtn');
  if (cb) cb.onclick = async () => {
    const txt = [r.syllable_score !== null ? `글자 일치율 ${r.syllable_score}%` : '', r.score !== null ? `어절 일치율 ${r.score}%` : '',
      r.expected_pronunciation ? `표준 발음: ${r.expected_pronunciation.surface_text}` : '',
      v?.available ? `음높이 ${v.median_hz}Hz, 음역 ${v.range_semitones}반음` : ''].filter(Boolean).join(' · ');
    try { await navigator.clipboard.writeText(txt || '결과 없음'); toast('복사했어요'); } catch { toast('복사할 수 없어요'); }
  };
  box.scrollIntoView({ behavior: 'smooth', block: 'start' });
}
function drawContour(cv, pts) {
  const { g, w, h } = setupCanvas(cv, 120);
  const vals = (pts || []).filter(p => p.hz).map(p => 12 * Math.log2(p.hz / 440));
  if (!vals.length) return;
  const lo = Math.min(...vals) - 1, hi = Math.max(...vals) + 1, span = Math.max(0.5, hi - lo);
  g.strokeStyle = 'rgba(128,128,128,.25)'; g.lineWidth = 1; g.beginPath();
  for (let i = 1; i < 4; i++) { const y = h - 8 - (i / 4) * (h - 16); g.moveTo(0, y); g.lineTo(w, y); }
  g.stroke();
  g.strokeStyle = getComputedStyle(document.documentElement).getPropertyValue('--pri').trim() || '#1f6feb';
  g.lineWidth = 2; g.lineJoin = 'round'; g.beginPath();
  let pen = false;
  (pts || []).forEach((p, i) => {
    if (!p.hz) { pen = false; return; }
    const x = i / Math.max(1, pts.length - 1) * (w - 8) + 4, y = h - 8 - (12 * Math.log2(p.hz / 440) - lo) / span * (h - 16);
    if (pen) g.lineTo(x, y); else g.moveTo(x, y); pen = true;
  });
  g.stroke();
}

// ───────────── 기록
async function loadHistory() {
  let list = [];
  try { list = await history.list(100); } catch { /* 저장소 없음 */ }
  const box = $('histList');
  box.innerHTML = list.length ? '' : '<p class="hint">아직 기록이 없어요.</p>';
  for (const h of list) {
    const el = document.createElement('div'); el.className = 'item';
    const c = h.counts || {};
    const s = h.syllable_score ?? h.score;
    el.innerHTML = `<b>${esc(s)}점</b> <span class="chip ${band(s).c}">${band(s).t}</span>
      <div class="meta">${esc(fmtDate(h.created_at))} · ${esc({ practice: '연습', baseline: '처음 상태', final: '마무리' }[h.stage] || h.stage || '')} · ${h.remote ? '다른 기기(' + esc(h.device_name || '') + ')' : '이 기기'}</div>
      <div class="meta">초성 ${c.initial ?? 0} · 중성 ${c.medial ?? 0} · 종성 ${c.final ?? 0}${h.vocal?.median_hz ? ' · ' + h.vocal.median_hz + 'Hz' : ''}${h.description ? ' · ' + esc(h.description) : ''}</div>`;
    box.appendChild(el);
  }
  const cv = $('histChart'); if (!cv) return;
  const { g, w, h } = setupCanvas(cv, 140);
  const pts = list.slice(0, 30).reverse().map(x => Number(x.syllable_score ?? x.score)).filter(Number.isFinite);
  g.strokeStyle = 'rgba(128,128,128,.25)'; g.lineWidth = 1; g.beginPath();
  for (const y of [0, 50, 100]) { const yy = h - 10 - y / 100 * (h - 20); g.moveTo(0, yy); g.lineTo(w, yy); }
  g.stroke();
  if (pts.length) {
    g.strokeStyle = getComputedStyle(document.documentElement).getPropertyValue('--pri').trim() || '#1f6feb'; g.lineWidth = 2; g.beginPath();
    pts.forEach((s, i) => { const x = pts.length === 1 ? w / 2 : 8 + i / (pts.length - 1) * (w - 16), y = h - 10 - s / 100 * (h - 20); i ? g.lineTo(x, y) : g.moveTo(x, y); });
    g.stroke();
  }
}

// ───────────── 설정
async function refreshSettings() {
  const size = $('modelSize').value; let ready = false;
  try { ready = await modelIsReady(size); } catch { /* 무시 */ }
  $('modelState').textContent = ready ? `✅ ${size} 모델이 이 기기에 저장되어 있어요 (오프라인 사용 가능).` : `아직 ${size} 모델이 없어요. (약 ${MODEL_INFO[size]?.mb || '?'}MB)`;
  $('modelDel').disabled = !ready;
  await refreshStorage(); await refreshSyncState(); await refreshSwState(); refreshInstallUi();
  try {
    const cfg = await sync.config();
    // 사용자가 이미 입력을 시작한 칸은 덮어쓰지 않습니다.
    for (const [id, k] of [['syUrl', 'url'], ['syLearner', 'learner'], ['syDevice', 'device_name']]) if (!$(id).dataset.touched) $(id).value = cfg[k] || '';
    $('syToken').placeholder = cfg.token ? '(저장됨 — 바꾸려면 새로 입력)' : '';
    if (!$('syConsent').dataset.touched) $('syConsent').checked = !!cfg.consent;
    if (!$('syEnabled').dataset.touched) $('syEnabled').checked = !!cfg.enabled;
  } catch { /* 암호화 저장소를 못 쓰면 빈 값 유지 */ }
}
async function refreshStorage() {
  let txt = '';
  try {
    const est = await navigator.storage?.estimate?.();
    if (est) txt += `사용 ${fmtBytes(est.usage || 0)} / 가능 ${fmtBytes(est.quota || 0)}\n`;
    const p = await navigator.storage?.persisted?.();
    txt += p ? '🔒 지우지 않게 보호됨' : '보호 안 됨(공간이 모자라면 브라우저가 지울 수 있어요)';
  } catch { txt = '저장 공간 정보를 읽을 수 없어요.'; }
  $('storageState').textContent = txt;
}
async function refreshSyncState() {
  let s = null;
  try { s = await sync.status(); } catch { $('syState').textContent = '설정을 읽지 못했어요.'; return; }
  $('syState').textContent = !s.configured ? '아직 연결 전이에요.' :
    `${s.enabled ? '켜짐' : '꺼짐'} · 대기 중 ${s.pending}건 · 마지막 동기화 ${s.last_sync ? fmtDate(s.last_sync) : '없음'}${s.last_error ? '\n⚠ ' + s.last_error.message : ''}${s.retry_in ? `\n${s.retry_in}초 뒤 다시 시도` : ''}`;
}
async function saveSync() {
  const patch = { url: $('syUrl').value, learner: $('syLearner').value, device_name: $('syDevice').value, consent: $('syConsent').checked, enabled: $('syEnabled').checked };
  if ($('syToken').value.trim()) patch.token = $('syToken').value;
  await sync.setConfig(patch);
  $('syToken').value = '';
  document.querySelectorAll('#syUrl,#syLearner,#syDevice,#syConsent,#syEnabled').forEach(e => delete e.dataset.touched);
}

// ───────────── 설치(PWA)
const isStandalone = () => matchMedia('(display-mode: standalone)').matches || navigator.standalone === true;
const isIOS = () => /iphone|ipad|ipod/i.test(navigator.userAgent) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
const isInApp = () => /KAKAOTALK|NAVER\(inapp|FBAN|FBAV|Instagram|Line\//i.test(navigator.userAgent);
function refreshInstallUi() {
  const installed = isStandalone();
  $('installState').textContent = installed ? '✅ 이미 앱으로 설치되어 실행 중이에요.' : '설치하면 홈 화면 아이콘으로 열고, 인터넷이 없어도 쓸 수 있어요.';
  const can = !!state.deferredInstall && !installed;
  $('installBtn').hidden = !can; $('installBtn2').hidden = !can;
  $('iosGuide').hidden = installed || !isIOS();
  $('androidGuide').hidden = installed || isIOS() || can;
  $('inappWarn').hidden = !isInApp();
}
addEventListener('beforeinstallprompt', e => { e.preventDefault(); state.deferredInstall = e; refreshInstallUi(); });
addEventListener('appinstalled', () => { state.deferredInstall = null; toast('설치 완료! 홈 화면을 확인해 보세요'); refreshInstallUi(); });
async function doInstall() {
  const e = state.deferredInstall; if (!e) return;
  e.prompt(); const r = await e.userChoice; state.deferredInstall = null; if (r.outcome !== 'accepted') toast('설치를 취소했어요'); refreshInstallUi();
}

// ───────────── 서비스 워커(오프라인 보관)
async function registerSW() {
  if (!('serviceWorker' in navigator)) { $('swState').textContent = '이 브라우저는 오프라인 보관(서비스 워커)을 지원하지 않아요.'; return; }
  const hadController = !!navigator.serviceWorker.controller;
  try {
    const reg = await navigator.serviceWorker.register('./sw.js');
    reg.addEventListener('updatefound', () => {
      const nw = reg.installing; if (!nw) return;
      nw.addEventListener('statechange', () => {
        if (nw.state === 'installed' && navigator.serviceWorker.controller) {
          const b = $('banner'); b.hidden = false;
          b.innerHTML = '🆕 새 버전이 준비됐어요. <button class="btn small primary" id="reloadBtn" type="button">새로고침</button>';
          $('reloadBtn').onclick = () => {
            nw.postMessage({ type: 'SKIP_WAITING' });
            setTimeout(() => { if (!state.reloading) { state.reloading = true; location.reload(); } }, 2500);
          };
        }
      });
    });
    // 처음 설치될 때(이전 관리자 없음)는 새로고침하지 않고, '업데이트'로 관리자가 바뀔 때만 새로고침합니다.
    navigator.serviceWorker.addEventListener('controllerchange', () => { if (!hadController || state.reloading) return; state.reloading = true; location.reload(); });
  } catch (e) { $('swState').textContent = '오프라인 보관 등록 실패: ' + (e.message || e); }
}
async function refreshSwState() {
  if (!('serviceWorker' in navigator)) return;
  try {
    const reg = await navigator.serviceWorker.getRegistration();
    if (!reg) { $('swState').textContent = '오프라인 보관 준비 중…'; return; }
    const names = await caches.keys(), core = names.find(n => n.startsWith('vpa-core-'));
    const n = core ? (await (await caches.open(core)).keys()).length : 0;
    $('swState').textContent = n ? `✅ 오프라인 준비 완료 — 화면·분석 프로그램 ${n}개를 이 기기에 보관했어요.` : '오프라인 보관 준비 중… (처음 열었을 땐 잠시 걸려요)';
  } catch { $('swState').textContent = ''; }
}

// ───────────── 시작
async function init() {
  $('verTag').textContent = 'v' + VERSION;
  updateNet(); registerSW(); listMics();

  // 저장소를 쓸 수 없으면 앱이 조용히 죽지 않도록 먼저 알립니다.
  if (!(await storageOk())) {
    const b = $('banner'); b.hidden = false;
    b.innerHTML = '⚠️ 이 브라우저에서 <b>기기 저장소</b>를 쓸 수 없어 녹음·기록 저장이 안 돼요. (사생활 보호 모드이거나 저장 공간이 가득 찼을 수 있어요.) 분석 기능은 그대로 쓸 수 있습니다.';
  }
  try {
    const savedSize = await kv.get('model-size'); if (savedSize && MODEL_INFO[savedSize]) $('modelSize').value = savedSize;
    const last = await kv.get('last-input');
    if (last) { if (last.lyrics) $('lyrics').value = last.lyrics; if (last.stage) $('stage').value = last.stage; if (last.task) $('task').value = last.task; if (last.language) $('language').value = last.language; }
  } catch { /* 저장소 없이도 동작 */ }

  $('modelSize').addEventListener('change', () => { refreshSettings(); refreshAsrBox($('modelSize').value); });
  $('recStart').onclick = startRecording; $('recStop').onclick = stopRecording; $('recCancel').onclick = cancelRecording;
  $('fileIn').addEventListener('change', e => {
    const f = e.target.files[0]; if (!f) return;
    setCurrent({ blob: f, mime: f.type, duration: 0, source: 'file', description: f.name });
    setStatus(`파일을 불러왔어요: ${f.name}`, 'ok');
    const a = $('curAudio');
    a.onloadedmetadata = () => {
      if (!state.current) return;
      state.current.duration = a.duration || 0;
      $('curInfo').textContent = `${fmtTime(a.duration || 0)} · ${fmtBytes(f.size)} · 아직 저장 안 됨`;
    };
  });
  $('curSave').onclick = () => saveCurrent().catch(e => toast(String(e.message || e)));
  $('curClear').onclick = () => { if (state.current?.url) URL.revokeObjectURL(state.current.url); state.current = null; $('current').hidden = true; $('fileIn').value = ''; };
  $('analyzeBtn').onclick = analyze;
  $('analyzeCancel').onclick = cancelAnalysis;
  $('modelDl').onclick = downloadModel; $('modelDel').onclick = deleteModel;
  document.querySelectorAll('#syUrl,#syLearner,#syDevice,#syConsent,#syEnabled').forEach(e => ['input', 'change'].forEach(ev => e.addEventListener(ev, () => { e.dataset.touched = '1'; })));
  $('sySave').onclick = async () => {
    try { await saveSync(); toast('저장했어요'); } catch (e) { toast(e.message || String(e), 6000); }
    refreshSettings();
  };
  $('syTest').onclick = async () => {
    try { await saveSync(); } catch (e) { toast(e.message || String(e), 6000); refreshSyncState(); return; }
    try { const d = await sync.ping(); toast(`연결 성공! (스키마 v${d.schema})`); } catch (e) { toast(e.message || String(e), 6000); }
    refreshSyncState();
  };
  $('syNow').onclick = async () => { const r = await sync.syncNow(true); toast(r.ok ? `보냄 ${r.pushed}건 · 받음 ${r.pulled.applied}건` : (r.error || r.reason || '동기화하지 못했어요'), 5000); refreshSyncState(); };
  $('histClear').onclick = async () => { if (confirm('이 기기의 연습 기록을 모두 지울까요?')) { await history.clear(); loadHistory(); } };
  $('persistBtn').onclick = async () => { const ok = await navigator.storage?.persist?.(); toast(ok ? '보호됐어요' : '브라우저가 허락하지 않았어요(앱으로 설치하면 더 잘 허락돼요)'); refreshStorage(); };
  $('installBtn').onclick = doInstall; $('installBtn2').onclick = doInstall;
  try { await navigator.storage?.persist?.(); } catch { /* 선택 기능 */ }
  refreshAsrBox(); refreshInstallUi();
  setInterval(() => { if (!document.hidden && navigator.onLine) sync.syncNow().then(refreshSyncState).catch(() => {}); }, 60000);
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) return;
    updateNet();
    if (navigator.serviceWorker) navigator.serviceWorker.getRegistration().then(r => r?.update?.()).catch(() => {});
  });
  addEventListener('resize', () => { if (!$('result').hidden && $('contour')) { const v = window.__lastVocal; if (v) drawContour($('contour'), v); } });
}

init().catch(e => {
  const b = $('banner'); if (b) { b.hidden = false; b.textContent = '앱을 시작하지 못했어요: ' + (e.message || e); }
  console.error(e);
});
