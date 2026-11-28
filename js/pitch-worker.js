// 음높이(YIN) 분석 일꾼. 긴 녹음에서 화면이 멈추지 않도록 별도 일꾼에서 계산합니다.
import { analyzeVocal } from './engine.js';

self.onmessage = ev => {
  const m = ev.data || {};
  if (m.type !== 'pitch') return;
  try {
    const result = analyzeVocal(m.audio, m.sr || 16000, { onProgress: p => self.postMessage({ type: 'progress', id: m.id, p }) });
    self.postMessage({ type: 'result', id: m.id, result });
  } catch (e) {
    self.postMessage({ type: 'error', id: m.id, message: String((e && e.message) || e) });
  }
};
self.postMessage({ type: 'ready' });
