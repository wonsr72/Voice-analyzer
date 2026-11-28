// 파이썬 정답표(reference.json)와 JS 엔진 결과가 같은지 비교
import fs from 'node:fs';
import { alignText, textToPhonemes, comparePhonemes } from '../js/engine.js';
const ref = JSON.parse(fs.readFileSync(new URL('./reference.json', import.meta.url), 'utf8'));
// 의도적으로 다르게 만든 부분: 표준 발음법 제10항 [붙임] 예외(밟다·넓다)를 JS 쪽에서 바로잡았습니다.
// (파이썬 원본은 '발다/널다'로 냅니다. 발음 표시는 참고용이므로 개선을 택했고, 여기서는 '알려진 차이'로 셉니다.)
const INTENTIONAL = /밟|넓/;
let bad = 0, n = 0, intentional = 0;
const fail = (kind, info) => { bad++; if (bad <= 8) console.log('불일치', kind, JSON.stringify(info).slice(0, 600)); };
for (const c of ref.g2p) {
  n++;
  const r = textToPhonemes(c.text);
  const units = r.units.map(u => [u.symbol, u.kind, u.syllable_index, u.word, u.rules, u.alt === undefined ? null : u.alt]);
  const diff = r.surface_text !== c.surface || r.rules_applied !== c.rules_applied || JSON.stringify(units) !== JSON.stringify(c.units);
  if (diff) { if (INTENTIONAL.test(c.text)) { intentional++; continue; } fail('g2p', { text: c.text, js: r.surface_text, py: c.surface }); }
}
for (const c of ref.align) {
  n++;
  const r = alignText(c.ref, c.hyp);
  const rows = r.rows.map(x => [x.reference, x.heard, x.status]);
  if (r.score !== c.score || JSON.stringify(rows) !== JSON.stringify(c.rows)) fail('align', { ref: c.ref, hyp: c.hyp, js: rows, py: c.rows });
}
for (const c of ref.jamo) {
  n++;
  const r = comparePhonemes(c.ref, c.hyp);
  const units = r.units.map(u => [u.reference, u.heard, u.status, u.differences.map(d => [d.part, d.expected, d.heard, d.status])]);
  if (r.error_count !== c.error_count || JSON.stringify(r.component_error_counts) !== JSON.stringify(c.counts) || JSON.stringify(units) !== JSON.stringify(c.units)) fail('jamo', { ref: c.ref, hyp: c.hyp });
}
console.log(`검사 ${n}건, 불일치 ${bad}건 (표준발음 예외로 의도적으로 다른 ${intentional}건 제외)`);
process.exit(bad ? 1 : 0);
