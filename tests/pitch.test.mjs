import { analyzeVocal } from '../js/engine.js';
const sr = 16000, dur = 3;
function synth(f0, vibHz, depthCents, noise = 0) {
  const y = new Float32Array(sr * dur); let ph = 0;
  for (let i = 0; i < y.length; i++) {
    const t = i / sr;
    const f = f0 * 2 ** ((depthCents * Math.sin(2 * Math.PI * vibHz * t)) / 1200);
    ph += 2 * Math.PI * f / sr;
    y[i] = 0.4 * Math.sin(ph) + 0.15 * Math.sin(2 * ph) + noise * (Math.random() - 0.5);
  }
  return y;
}
let bad = 0;
const chk = (name, ok, info) => { console.log(ok ? 'OK ' : 'NG ', name, info); if (!ok) bad++; };
let r = analyzeVocal(synth(220, 0, 0), sr);
chk('220Hz 순음 중앙값', r.available && Math.abs(r.median_hz - 220) < 3, r.median_hz);
r = analyzeVocal(synth(440, 5.5, 60), sr);
chk('440Hz+비브라토 중앙값', Math.abs(r.median_hz - 440) < 8, r.median_hz);
chk('비브라토 5.5Hz 검출', r.vibrato_rate_hz !== null && Math.abs(r.vibrato_rate_hz - 5.5) < 0.6, r.vibrato_rate_hz);
r = analyzeVocal(synth(196, 0, 0, 0.1), sr);
chk('잡음 속 196Hz', Math.abs(r.median_hz - 196) < 4, r.median_hz);
r = analyzeVocal(new Float32Array(sr * 2), sr);
chk('무음은 분석 불가로 안내', r.available === false, r.reason);
r = analyzeVocal(new Float32Array(100), sr);
chk('너무 짧음 안내', r.available === false, r.reason);
const t0 = Date.now(); analyzeVocal(synth(262, 5, 40), sr); console.log('3초 분석 시간(ms)', Date.now() - t0);
process.exit(bad ? 1 : 0);
