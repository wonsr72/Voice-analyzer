// 음성인식(Whisper) 일꾼. 화면이 멈추지 않도록 별도 '일꾼(Web Worker)'에서 돌립니다.
// 모델 파일은 처음 한 번만 내려받아 이 기기(브라우저 저장소)에 보관 → 다음부터는 인터넷 없이 사용됩니다.
//  1순위: 사이트 안의 models/ 폴더(미리 넣어 두면 허깅페이스 접속이 아예 필요 없음)
//  2순위: 허깅페이스(huggingface.co)에서 1회 내려받기
import { pipeline, env } from '../vendor/transformers.min.js';

const here = u => new URL(u, import.meta.url).href;
env.allowLocalModels = true;
env.localModelPath = here('../models/');
env.allowRemoteModels = true;
env.useBrowserCache = true;                     // 내려받은 모델을 브라우저 저장소(Cache Storage)에 보관
env.backends.onnx.wasm.wasmPaths = { mjs: here('../vendor/ort-wasm-simd-threaded.mjs'), wasm: here('../vendor/ort-wasm-simd-threaded.wasm') };
env.backends.onnx.wasm.numThreads = 1;          // 깃허브 페이지는 보안 헤더가 없어 다중 스레드를 쓸 수 없음 → 1개로 고정

export const MODELS = { tiny: 'Xenova/whisper-tiny', base: 'Xenova/whisper-base', small: 'Xenova/whisper-small' };
const LANG = { ko: 'korean', en: 'english', ja: 'japanese', zh: 'chinese', es: 'spanish', fr: 'french', de: 'german' };

let asr = null, loadedKey = null;
const post = (type, data = {}) => self.postMessage({ type, ...data });

async function load(size) {
  const id = MODELS[size];
  if (!id) throw new Error('알 수 없는 모델 크기: ' + size);
  if (asr && loadedKey === size) return;
  asr = null;
  const files = new Map();
  asr = await pipeline('automatic-speech-recognition', id, {
    dtype: 'q8', device: 'wasm',
    progress_callback: p => {
      if (p.status === 'progress' && p.total) {
        files.set(p.file, { loaded: p.loaded, total: p.total });
        let l = 0, t = 0; for (const f of files.values()) { l += f.loaded; t += f.total; }
        post('progress', { loaded: l, total: t, file: p.file });
      } else if (p.status === 'ready') post('progress', { ready: true });
    },
  });
  loadedKey = size;
}

self.onmessage = async ev => {
  const m = ev.data || {};
  try {
    if (m.type === 'ping') return post('pong', { id: m.id });
    if (m.type === 'load') { await load(m.size); return post('loaded', { id: m.id, size: m.size }); }
    if (m.type === 'transcribe') {
      await load(m.size);
      const opts = { task: 'transcribe', chunk_length_s: 30, stride_length_s: 5, return_timestamps: true };
      if (m.language && m.language !== 'auto' && LANG[m.language]) opts.language = LANG[m.language];
      const out = await asr(m.audio, opts);
      return post('result', { id: m.id, text: (out.text || '').trim(), chunks: (out.chunks || []).map(c => ({ text: c.text, start: c.timestamp?.[0] ?? null, end: c.timestamp?.[1] ?? null })) });
    }
  } catch (e) {
    post('error', { id: m.id, message: String((e && e.message) || e), name: e && e.name });
  }
};
post('ready');
