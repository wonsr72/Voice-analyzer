// 발음분석 엔진 (브라우저/Node 공용). 파이썬 버전(app/main.py·korean_g2p.py·korean_phonemes.py)을 그대로 옮겼습니다.
// 같은 입력이면 파이썬과 같은 결과가 나오는지 tests/parity.test.mjs 가 검사합니다.

// ───────────────────────── 1. difflib.SequenceMatcher(autojunk=False) 포팅 ─────────────────────────
function findLongestMatch(a, b2j, alo, ahi, blo, bhi) {
  let besti = alo, bestj = blo, bestsize = 0;
  let j2len = new Map();
  for (let i = alo; i < ahi; i++) {
    const newj2len = new Map();
    const js = b2j.get(a[i]) || [];
    for (const j of js) {
      if (j < blo) continue;
      if (j >= bhi) break;
      const k = (j2len.get(j - 1) || 0) + 1;
      newj2len.set(j, k);
      if (k > bestsize) { besti = i - k + 1; bestj = j - k + 1; bestsize = k; }
    }
    j2len = newj2len;
  }
  return [besti, bestj, bestsize];
}

export function matchingBlocks(a, b) {
  const b2j = new Map();
  b.forEach((x, j) => { if (!b2j.has(x)) b2j.set(x, []); b2j.get(x).push(j); });
  const la = a.length, lb = b.length;
  const queue = [[0, la, 0, lb]];
  const found = [];
  while (queue.length) {
    const [alo, ahi, blo, bhi] = queue.pop();
    const [i, j, k] = findLongestMatch(a, b2j, alo, ahi, blo, bhi);
    if (k) {
      found.push([i, j, k]);
      if (alo < i && blo < j) queue.push([alo, i, blo, j]);
      if (i + k < ahi && j + k < bhi) queue.push([i + k, ahi, j + k, bhi]);
    }
  }
  found.sort((x, y) => x[0] - y[0] || x[1] - y[1] || x[2] - y[2]);
  const merged = [];
  let i1 = 0, j1 = 0, k1 = 0;
  for (const [i2, j2, k2] of found) {
    if (i1 + k1 === i2 && j1 + k1 === j2) k1 += k2;
    else { if (k1) merged.push([i1, j1, k1]); i1 = i2; j1 = j2; k1 = k2; }
  }
  if (k1) merged.push([i1, j1, k1]);
  merged.push([la, lb, 0]);
  return merged;
}

export function opcodes(a, b) {
  let i = 0, j = 0;
  const ans = [];
  for (const [ai, bj, size] of matchingBlocks(a, b)) {
    let tag = '';
    if (i < ai && j < bj) tag = 'replace';
    else if (i < ai) tag = 'delete';
    else if (j < bj) tag = 'insert';
    if (tag) ans.push([tag, i, ai, j, bj]);
    i = ai + size; j = bj + size;
    if (size) ans.push(['equal', ai, i, bj, j]);
  }
  return ans;
}

// ───────────────────────── 2. 글자(토큰) 정렬 ─────────────────────────
// 파이썬 round() 는 .5 를 '가장 가까운 짝수'로 보냅니다(62.5→62). 점수가 파이썬판과 같도록 똑같이 합니다.
export function pyRound(x) {
  const f = Math.floor(x), d = x - f;
  if (Math.abs(d - 0.5) < 1e-9) return f % 2 === 0 ? f : f + 1;
  return Math.round(x);
}
export function normTokens(text) {
  const m = String(text || '').toLowerCase().match(/[\p{L}\p{N}]+/gu);
  return m ? m : [];
}

export function alignText(reference, recognized) {
  const ref = normTokens(reference), hyp = normTokens(recognized);
  const rows = [];
  for (const [tag, i1, i2, j1, j2] of opcodes(ref, hyp)) {
    if (tag === 'equal') {
      for (let k = 0; k < i2 - i1; k++) rows.push({ reference: ref[i1 + k], heard: hyp[j1 + k], status: 'match', advice: '일치한 것으로 인식되었습니다.' });
    } else if (tag === 'replace') {
      const n = Math.max(i2 - i1, j2 - j1);
      for (let k = 0; k < n; k++) {
        rows.push({ reference: i1 + k < i2 ? ref[i1 + k] : '', heard: j1 + k < j2 ? hyp[j1 + k] : '', status: 'different',
          advice: '원문과 인식 결과가 다릅니다. 재생해 자음·모음·받침을 확인하세요.' });
      }
    } else if (tag === 'delete') {
      for (let i = i1; i < i2; i++) rows.push({ reference: ref[i], heard: '', status: 'missing', advice: '기준에는 있으나 인식되지 않은 음절/단어 후보입니다.' });
    } else if (tag === 'insert') {
      for (let j = j1; j < j2; j++) rows.push({ reference: '', heard: hyp[j], status: 'extra', advice: '기준에 없는 음절/단어로 인식된 후보입니다.' });
    }
  }
  const matches = rows.filter(r => r.status === 'match').length;
  return { rows, score: pyRound(matches / Math.max(ref.length, 1) * 100) };
}

// 음절(글자) 단위 정렬. 위의 score 는 '어절' 일치율이라, 한 글자만 틀려도 그 어절은 0점이 됩니다.
// 발음 연습에서는 글자 단위가 실제 감각에 가까워서 두 가지를 함께 내보냅니다.
export function alignSyllables(reference, recognized) {
  const norm = t => [...String(t || '').normalize('NFC').toLowerCase()].filter(c => /[\p{L}\p{N}]/u.test(c));
  const ref = norm(reference), hyp = norm(recognized);
  let hit = 0;
  for (const [tag, i1, i2] of opcodes(ref, hyp)) if (tag === 'equal') hit += i2 - i1;
  return { total: ref.length, hit, score: pyRound(hit / Math.max(ref.length, 1) * 100) };
}

// 원문 가사의 어느 글자가 틀렸는지 표시하기 위한 음절 단위 상태 목록
export function syllableMarks(reference, recognized) {
  const ref = [...String(reference || '').normalize('NFC')].filter(c => /[\p{L}\p{N}]/u.test(c));
  const hyp = [...String(recognized || '').normalize('NFC').toLowerCase()].filter(c => /[\p{L}\p{N}]/u.test(c));
  const marks = new Array(ref.length).fill('missing');
  for (const [tag, i1, i2] of opcodes(ref.map(c => c.toLowerCase()), hyp)) {
    if (tag === 'equal') for (let k = i1; k < i2; k++) marks[k] = 'match';
    else if (tag === 'replace') for (let k = i1; k < i2; k++) marks[k] = 'different';
  }
  return marks;
}

// ───────────────────────── 3. 한글 자모 분해 + 초성/중성/종성 비교 ─────────────────────────
export const CHO = [...'ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ'];
export const JUNG = [...'ㅏㅐㅑㅒㅓㅔㅕㅖㅗㅘㅙㅚㅛㅜㅝㅞㅟㅠㅡㅢㅣ'];
export const JONG = ['', ...'ㄱㄲㄳㄴㄵㄶㄷㄹㄺㄻㄼㄽㄾㄿㅀㅁㅂㅄㅅㅆㅇㅈㅊㅋㅌㅍㅎ'];

export function splitSyllable(ch) {
  if (ch.length !== 1) return null;
  const c = ch.charCodeAt(0);
  if (c < 0xAC00 || c > 0xD7A3) return null;
  const n = c - 0xAC00;
  return { syllable: ch, initial: CHO[Math.floor(n / 588)], medial: JUNG[Math.floor((n % 588) / 28)], final: JONG[n % 28] };
}

function hangulChars(text) {
  return [...String(text || '').normalize('NFC')].filter(c => !/\s/u.test(c));
}

export function comparePhonemes(reference, recognized) {
  const ref = hangulChars(reference), hyp = hangulChars(recognized);
  const charMap = new Map();
  for (const [tag, i1, i2, j1, j2] of opcodes(ref, hyp)) {
    if (tag === 'equal') { for (let k = 0; k < i2 - i1; k++) charMap.set(i1 + k, [j1 + k, 'match']); }
    else if (tag === 'replace') {
      for (let k = 0; k < i2 - i1; k++) charMap.set(i1 + k, [j1 + k < j2 ? j1 + k : null, 'different']);
    } else if (tag === 'delete') { for (let i = i1; i < i2; i++) charMap.set(i, [null, 'missing']); }
  }
  const units = [];
  ref.forEach((ch, i) => {
    const parts = splitSyllable(ch);
    if (!parts) return;
    const [j, status] = charMap.get(i) || [null, 'missing'];
    const heard = j !== null && j < hyp.length ? hyp[j] : '';
    const hp = heard ? splitSyllable(heard) : null;
    const diffs = [];
    for (const [key, label] of [['initial', '초성'], ['medial', '중성'], ['final', '종성']]) {
      const expected = parts[key], actual = hp ? hp[key] : '';
      if (expected !== actual) diffs.push({ part: key, label, expected: expected || '없음', heard: actual || '없음', status: j === null ? 'missing' : 'different' });
    }
    units.push({ reference: ch, heard: heard || '(인식 안 됨)', status, components: parts, heard_components: hp, differences: diffs });
  });
  const counts = {};
  for (const k of ['initial', 'medial', 'final']) counts[k] = units.filter(u => u.differences.some(d => d.part === k)).length;
  return { available: units.length > 0, units, error_count: units.filter(u => u.differences.length).length, component_error_counts: counts };
}

// ───────────────────────── 4. 한국어 표준발음 규칙(G2P) ─────────────────────────
const DOUBLE = { 'ㄳ': ['ㄱ', 'ㅅ'], 'ㄵ': ['ㄴ', 'ㅈ'], 'ㄶ': ['ㄴ', 'ㅎ'], 'ㄺ': ['ㄹ', 'ㄱ'], 'ㄻ': ['ㄹ', 'ㅁ'],
  'ㄼ': ['ㄹ', 'ㅂ'], 'ㄽ': ['ㄹ', 'ㅅ'], 'ㄾ': ['ㄹ', 'ㅌ'], 'ㄿ': ['ㄹ', 'ㅍ'], 'ㅀ': ['ㄹ', 'ㅎ'], 'ㅄ': ['ㅂ', 'ㅅ'] };
const NEUTRAL = { 'ㄱ': 'ㄱ', 'ㄲ': 'ㄱ', 'ㅋ': 'ㄱ', 'ㄴ': 'ㄴ', 'ㄷ': 'ㄷ', 'ㅅ': 'ㄷ', 'ㅆ': 'ㄷ', 'ㅈ': 'ㄷ', 'ㅊ': 'ㄷ',
  'ㅌ': 'ㄷ', 'ㅎ': 'ㄷ', 'ㄹ': 'ㄹ', 'ㅁ': 'ㅁ', 'ㅂ': 'ㅂ', 'ㅍ': 'ㅂ', 'ㅇ': 'ㅇ' };
const DOUBLE_REP = { 'ㄳ': 'ㄱ', 'ㄵ': 'ㄴ', 'ㄺ': 'ㄱ', 'ㄻ': 'ㅁ', 'ㄼ': 'ㄹ', 'ㄽ': 'ㄹ', 'ㄾ': 'ㄹ', 'ㄿ': 'ㅂ', 'ㅄ': 'ㅂ' };
const ASPIRATE = { 'ㄱ': 'ㅋ', 'ㄲ': 'ㅋ', 'ㅋ': 'ㅋ', 'ㄷ': 'ㅌ', 'ㅅ': 'ㅌ', 'ㅆ': 'ㅌ', 'ㅌ': 'ㅌ', 'ㅈ': 'ㅊ', 'ㅊ': 'ㅊ', 'ㅂ': 'ㅍ', 'ㅍ': 'ㅍ' };
const TENSE = { 'ㄱ': 'ㄲ', 'ㄷ': 'ㄸ', 'ㅂ': 'ㅃ', 'ㅅ': 'ㅆ', 'ㅈ': 'ㅉ' };
const NASAL = { 'ㄱ': 'ㅇ', 'ㄷ': 'ㄴ', 'ㅂ': 'ㅁ' };
const VOWEL = { 'ㅏ': ['ㅏ'], 'ㅐ': ['ㅔ'], 'ㅑ': ['j', 'ㅏ'], 'ㅒ': ['j', 'ㅔ'], 'ㅓ': ['ㅓ'], 'ㅔ': ['ㅔ'],
  'ㅕ': ['j', 'ㅓ'], 'ㅖ': ['j', 'ㅔ'], 'ㅗ': ['ㅗ'], 'ㅘ': ['w', 'ㅏ'], 'ㅙ': ['w', 'ㅔ'], 'ㅚ': ['w', 'ㅔ'],
  'ㅛ': ['j', 'ㅗ'], 'ㅜ': ['ㅜ'], 'ㅝ': ['w', 'ㅓ'], 'ㅞ': ['w', 'ㅔ'], 'ㅟ': ['w', 'ㅣ'], 'ㅠ': ['j', 'ㅜ'],
  'ㅡ': ['ㅡ'], 'ㅢ': ['ɰ', 'ㅣ'], 'ㅣ': ['ㅣ'] };
const GLIDES = new Set(['j', 'w', 'ɰ']);
const GLIDE_DROPPED = { 'ㅕ': 'ㅓ', 'ㅑ': 'ㅏ', 'ㅛ': 'ㅗ', 'ㅠ': 'ㅜ', 'ㅖ': 'ㅔ', 'ㅒ': 'ㅐ' };
const neutral = c => (c in NEUTRAL ? NEUTRAL[c] : c);
const eqArr = (a, b) => a.length === b.length && a.every((x, i) => x === b[i]);
const keyOfPair = pair => Object.keys(DOUBLE).find(k => DOUBLE[k].join('') === pair) ?? null;
const uniq = arr => [...new Set(arr)];

function compose(onset, vowel, coda) {
  const a = CHO.indexOf(onset), b = JUNG.indexOf(vowel), c = JONG.indexOf(coda);
  if (a < 0 || b < 0 || c < 0) return '';
  return String.fromCharCode(0xAC00 + a * 588 + b * 28 + c);
}

function parse(text) {
  const syls = [];
  let word = 0, pendingSpace = false;
  for (const ch of text) {
    const p = splitSyllable(ch);
    if (!p) {
      if (/\s/u.test(ch) || ',.!?;:·…~-—"\'()[]'.includes(ch)) pendingSpace = true;
      continue;
    }
    if (pendingSpace && syls.length) word += 1;
    pendingSpace = false;
    const coda = p.final in DOUBLE ? [...DOUBLE[p.final]] : (p.final ? [p.final] : []);
    syls.push({ ch, onset: p.initial, vowel: p.medial, coda: [...coda], word, orig_onset: p.initial, orig_coda: [...coda], rules: [] });
  }
  return syls;
}

function applyPair(a, b) {
  const sameWord = a.word === b.word;
  if (!a.coda.length) return;
  const last = () => a.coda[a.coda.length - 1];
  if (b.onset === 'ㅇ') {
    if (last() === 'ㅇ') return;
    if (last() === 'ㅎ') {
      a.coda = a.coda.slice(0, -1); a.rules.push('ㅎ탈락');
      if (!a.coda.length) return;
    }
    let moved = last();
    if (sameWord && b.vowel === 'ㅣ' && b.ch === '이' && (moved === 'ㄷ' || moved === 'ㅌ') && a.coda.length === 1) {
      b.onset = moved === 'ㄷ' ? 'ㅈ' : 'ㅊ'; a.coda = []; b.rules.push('구개음화'); return;
    }
    if (!sameWord) moved = neutral(moved);
    else if (a.coda.length === 2 && moved === 'ㅅ') moved = 'ㅆ';
    a.coda = a.coda.slice(0, -1); b.onset = moved; b.rules.push('연음');
    return;
  }
  if (last() === 'ㅎ') {
    a.coda = a.coda.slice(0, -1);
    if (b.onset === 'ㄱ' || b.onset === 'ㄷ' || b.onset === 'ㅈ') { b.onset = ASPIRATE[b.onset]; b.rules.push('격음화'); }
    else if (b.onset === 'ㅅ') { b.onset = 'ㅆ'; b.rules.push('경음화'); }
    else if (b.onset === 'ㄴ' && !a.coda.length) { a.coda = ['ㄴ']; a.rules.push('비음화'); }
    else if (!a.coda.length) { a.coda = ['ㄷ']; }
    if (!a.coda.length) return;
  } else if (b.onset === 'ㅎ' && last() in ASPIRATE) {
    b.onset = ASPIRATE[last()]; a.coda = a.coda.slice(0, -1); b.rules.push('격음화');
    if (!a.coda.length) return;
  }
  // 표준 발음법 제10항 [붙임] 예외: '밟-'은 자음 앞에서 [밥], '넓-'은 ㄷ·ㅈ 앞에서 [널] 뒤에 된소리가 옵니다.
  // (밟다→[밥따], 밟는→[밤는], 밟고→[밥꼬], 넓다→[널따], 넓죽→[널쭉])
  if (sameWord && a.orig_coda.length === 2 && keyOfPair(a.orig_coda.join('')) === 'ㄼ') {
    if (a.ch === '밟') { a.coda = ['ㅂ']; a.rules.push('겹받침단순화'); }
    else if (a.ch === '넓' && (b.onset === 'ㄷ' || b.onset === 'ㅈ')) { a.coda = ['ㄹ']; b.onset = TENSE[b.onset]; b.rules.push('경음화'); }
  }
  let rep;
  if (a.coda.length === 2) {
    const key = keyOfPair(a.coda.join(''));
    if (key === 'ㄺ' && b.onset === 'ㄱ') { rep = 'ㄹ'; b.onset = 'ㄲ'; b.rules.push('경음화'); }
    else rep = (key && key in DOUBLE_REP) ? DOUBLE_REP[key] : neutral(a.coda[a.coda.length - 1]);
    a.rules.push('겹받침단순화');
  } else {
    rep = neutral(a.coda[0]);
    if (rep !== a.coda[0]) a.rules.push('대표음');
  }
  if (rep in NASAL && (b.onset === 'ㄴ' || b.onset === 'ㅁ')) { rep = NASAL[rep]; a.rules.push('비음화'); }
  else if ((rep === 'ㅁ' || rep === 'ㅇ') && b.onset === 'ㄹ') { b.onset = 'ㄴ'; b.rules.push('비음화'); }
  else if (rep in NASAL && b.onset === 'ㄹ') { rep = NASAL[rep]; b.onset = 'ㄴ'; a.rules.push('비음화'); b.rules.push('비음화'); }
  else if (rep === 'ㄴ' && b.onset === 'ㄹ') { rep = 'ㄹ'; a.rules.push('유음화'); }
  else if (rep === 'ㄹ' && b.onset === 'ㄴ') { b.onset = 'ㄹ'; b.rules.push('유음화'); }
  else if (sameWord && (rep === 'ㄱ' || rep === 'ㄷ' || rep === 'ㅂ') && b.onset in TENSE) { b.onset = TENSE[b.onset]; b.rules.push('경음화'); }
  a.coda = [rep];
}

function realize(s, wordInitial) {
  const out = [];
  if (s.onset !== 'ㅇ') out.push({ symbol: s.onset, kind: 'onset' });
  let vowels = [...VOWEL[s.vowel]];
  if (s.vowel === 'ㅢ' && !(wordInitial && s.onset === 'ㅇ')) vowels = ['ㅣ'];
  if ((s.onset === 'ㅈ' || s.onset === 'ㅉ' || s.onset === 'ㅊ') && vowels.length && vowels[0] === 'j') vowels = vowels.slice(1);
  for (const v of vowels) out.push({ symbol: v, kind: GLIDES.has(v) ? 'glide' : 'nucleus' });
  for (const c of s.coda) out.push({ symbol: c === 'ㅇ' ? 'ŋ' : c, kind: 'coda' });
  return out;
}

function surfaceVowel(s, phs) {
  const realized = phs.filter(p => p.kind === 'glide' || p.kind === 'nucleus').map(p => p.symbol);
  if (s.vowel === 'ㅢ' && eqArr(realized, ['ㅣ'])) return 'ㅣ';
  if (s.vowel in GLIDE_DROPPED && realized.length && !GLIDES.has(realized[0])) return GLIDE_DROPPED[s.vowel];
  return s.vowel;
}

function altSymbol(s, p) {
  if (p.kind === 'onset') {
    const has = r => s.rules.includes(r);
    if ((has('경음화') || has('비음화') || has('유음화')) && !has('격음화') && !has('연음')) {
      const o = s.orig_onset;
      return (o === 'ㅇ' || o === p.symbol) ? null : o;
    }
    return null;
  }
  if (p.kind === 'coda' && s.orig_coda.length) {
    let c;
    if (s.orig_coda.length === 1) c = neutral(s.orig_coda[0]);
    else { const key = keyOfPair(s.orig_coda.join('')); c = key && key in DOUBLE_REP ? DOUBLE_REP[key] : ''; }
    if (c === 'ㅇ') c = 'ŋ';
    return c && c !== p.symbol ? c : null;
  }
  return null;
}

export function textToPhonemes(text) {
  const syls = parse(String(text || '').normalize('NFC'));
  for (let i = 0; i < syls.length - 1; i++) applyPair(syls[i], syls[i + 1]);
  for (const s of syls) {
    if (s.coda.length === 2) {
      const key = keyOfPair(s.coda.join(''));
      if (key && eqArr(s.orig_coda, s.coda)) {
        s.coda = (key !== 'ㄶ' && key !== 'ㅀ') ? [key in DOUBLE_REP ? DOUBLE_REP[key] : neutral(s.coda[s.coda.length - 1])] : [s.coda[0]];
        s.rules.push('겹받침단순화');
      }
    } else if (s.coda.length === 1 && eqArr(s.coda, s.orig_coda) && neutral(s.coda[0]) !== s.coda[0]) {
      s.coda = [neutral(s.coda[0])]; s.rules.push('대표음');
    }
  }
  const units = [], surface = [];
  let prevWord = -1;
  syls.forEach((s, idx) => {
    const phs = realize(s, s.word !== prevWord);
    prevWord = s.word;
    const surfaceCoda = s.coda.length ? s.coda[0] : '';
    surface.push(compose(s.onset, surfaceVowel(s, phs), surfaceCoda) || s.ch);
    const changed = s.onset !== s.orig_onset || !eqArr(s.coda, s.orig_coda);
    for (const p of phs) {
      p.syllable_index = idx; p.char = s.ch; p.word = s.word; p.rules = uniq(s.rules);
      if (changed && (p.kind === 'onset' || p.kind === 'coda')) p.alt = altSymbol(s, p);
      units.push(p);
    }
  });
  return { units, surface_text: surface.join(''), syllables: syls.map(s => s.ch), rules_applied: syls.filter(s => s.rules.length).length };
}

export const hasHangul = t => [...String(t || '')].some(c => c.charCodeAt(0) >= 0xAC00 && c.charCodeAt(0) <= 0xD7A3);

// ───────────────────────── 5. 코칭(로컬 규칙) ─────────────────────────
export function articulationTips(unit) {
  const tips = [];
  const { initial: ini, medial: med, final: fin } = unit;
  if (ini) {
    if ('ㄲㄸㅃㅆㅉ'.includes(ini)) tips.push('된소리: 목에 힘을 주기보다 입안을 단단히 막았다가 짧고 또렷하게 시작하세요.');
    else if ('ㅋㅌㅍㅊ'.includes(ini)) tips.push('거센소리: 처음에 바람이 분명히 나오게 하되, 모음까지 바람이 길게 새지 않게 하세요.');
    else if (ini === 'ㄹ') tips.push('초성 ㄹ: 혀끝을 윗잇몸 뒤쪽에 가볍게 대고 빠르게 모음으로 이어 주세요.');
    else if (ini === 'ㅅ') tips.push('ㅅ 계열: 혀 앞쪽과 잇몸 사이 좁은 틈으로 바람을 보내 "스" 소리가 뭉개지지 않게 하세요.');
    else if (ini === 'ㅇ') tips.push('초성 ㅇ: 따로 소리 내지 않고 모음으로 자연스럽게 시작하세요.');
    else tips.push('초성 자음 뒤에 불필요한 모음을 붙이지 말고, 자음에서 모음으로 바로 이어 주세요.');
  }
  if (med) tips.push(`중성 ${med}: 입술 모양과 혀의 높이를 일정하게 유지하세요. 노래에서는 모음을 길게 끌어도 모양이 흔들리지 않게 합니다.`);
  if (fin) {
    if ('ㄱㄲㅋㄷㅅㅆㅈㅊㅌㅎㅂㅍ'.includes(fin)) tips.push('받침: 다음 글자처럼 풀어서 내지 말고, 글자 끝에서 짧게 닫으세요.');
    else if ('ㄴㅁㅇㄹ'.includes(fin)) tips.push('받침: 울림은 살리되, 모음이 덧붙지 않게 글자 끝을 정리하세요.');
    else tips.push('겹받침: 표준 발음과 노래의 이어 읽기를 확인하고, 받침이 길어지지 않게 하세요.');
  }
  return tips.length ? tips.join(' ') : '해당 글자를 기준 음원과 번갈아 들으며 모음의 길이와 이어짐을 확인하세요.';
}

export function localCoaching(target, rows, vocal) {
  const items = [];
  for (const row of rows) {
    if (row.status === 'match' || !row.reference) continue;
    for (const ch of row.reference) {
      const p = splitSyllable(ch);
      if (p) items.push({ target: ch, type: row.status, advice: articulationTips(p), basis: '가사와 음성인식 결과의 차이에 따른 연습 후보' });
    }
    if (items.length >= 12) break;
  }
  if (!items.length && target) items.push({ target: '전체', type: 'practice', advice: '한 소절씩 끊어서 천천히 읽고, 자음은 짧고 분명하게, 모음은 안정적으로 유지해 보세요.', basis: '일반 연습 가이드' });
  if (vocal && vocal.available) items.push({ target: '성악', type: 'vocal', advice: '음높이 그래프를 보며 모음 길이를 유지하고, 자음이 박자보다 앞서거나 늦지 않게 붙여 보세요.', basis: '음높이 분석 참고 안내' });
  return { engine: 'local_rules', items, note: '음성인식 차이와 음향 지표를 바탕으로 만든 연습 후보입니다. 실제 발음 오류를 확정한 결과가 아닙니다.' };
}

// ───────────────────────── 6. 음높이(YIN) 분석 ─────────────────────────
// 입력: 16kHz 모노 Float32Array. 파이썬은 pYIN, 여기서는 YIN(de Cheveigné & Kawahara 2002) 입니다.
export function yinPitch(y, sr, { fmin = 65, fmax = 1100, frame = 1024, hop = 256, threshold = 0.15, onProgress = null } = {}) {
  const tauMin = Math.max(2, Math.floor(sr / fmax)), tauMax = Math.min(Math.floor(sr / fmin), frame - 1);
  const half = frame;                      // 비교 창 길이
  const f0 = [], times = [];
  const d = new Float32Array(tauMax + 1), cmnd = new Float32Array(tauMax + 1);
  const total = Math.max(1, Math.floor((y.length - half - tauMax) / hop) + 1);
  let done = 0;
  for (let start = 0; start + half + tauMax <= y.length; start += hop) {
    if (onProgress && (++done & 127) === 0) onProgress(Math.min(1, done / total));
    let energy = 0;
    for (let i = 0; i < half; i++) energy += y[start + i] * y[start + i];
    times.push(start / sr);
    if (energy / half < 1e-6) { f0.push(NaN); continue; }   // 무음
    d[0] = 0;
    for (let tau = 1; tau <= tauMax; tau++) {
      let s = 0;
      for (let i = 0; i < half; i++) { const diff = y[start + i] - y[start + i + tau]; s += diff * diff; }
      d[tau] = s;
    }
    cmnd[0] = 1; let run = 0;
    for (let tau = 1; tau <= tauMax; tau++) { run += d[tau]; cmnd[tau] = run > 0 ? d[tau] * tau / run : 1; }
    let tauEst = -1;
    for (let tau = tauMin; tau <= tauMax; tau++) {
      if (cmnd[tau] < threshold) {
        while (tau + 1 <= tauMax && cmnd[tau + 1] < cmnd[tau]) tau++;
        tauEst = tau; break;
      }
    }
    if (tauEst < 0) { f0.push(NaN); continue; }
    // 포물선 보간
    let better = tauEst;
    if (tauEst > 1 && tauEst < tauMax) {
      const s0 = cmnd[tauEst - 1], s1 = cmnd[tauEst], s2 = cmnd[tauEst + 1];
      const den = 2 * (2 * s1 - s2 - s0);
      if (Math.abs(den) > 1e-12) better = tauEst + (s2 - s0) / den;
    }
    f0.push(sr / better);
  }
  return { f0, times, hop, sr };
}

const pct = (sorted, p) => {
  if (!sorted.length) return NaN;
  const idx = (sorted.length - 1) * p / 100, lo = Math.floor(idx), hi = Math.ceil(idx);
  return sorted[lo] + (sorted[hi] - sorted[lo]) * (idx - lo);
};
const round = (v, n = 1) => Math.round(v * 10 ** n) / 10 ** n;

export const MAX_ANALYZE_SECONDS = 180;   // 한 번에 분석하는 최대 길이(3분). 그 이상은 앞부분만 분석합니다.
export function analyzeVocal(y, sr, { onProgress = null, maxSeconds = MAX_ANALYZE_SECONDS } = {}) {
  if (!y || y.length < sr / 2) return { available: false, reason: '분석할 수 있는 소리가 너무 짧습니다(0.5초 이상).' };
  const limit = Math.min(y.length, Math.floor(maxSeconds * sr));
  const truncated = y.length > limit;
  const { f0, times, hop } = yinPitch(y.subarray(0, limit), sr, { onProgress });
  const valid = f0.filter(Number.isFinite).sort((a, b) => a - b);
  if (valid.length < 5) return { available: false, reason: '안정적으로 음높이를 잡은 구간이 부족합니다. 조용한 곳에서 또렷하게 불러 보세요.' };
  const p5 = pct(valid, 5), p95 = pct(valid, 95);
  // 비브라토: 3~9Hz 대역의 음높이 흔들림(센트) 주파수
  let vibratoRate = null, vibratoDepth = null;
  const cents = f0.map(v => (Number.isFinite(v) ? 1200 * Math.log2(Math.max(v, 1e-6)) : NaN));
  if (cents.filter(Number.isFinite).length >= 40) {
    const series = cents.slice();
    const idx = series.map((v, i) => (Number.isFinite(v) ? i : -1)).filter(i => i >= 0);
    for (let i = 0; i < series.length; i++) {
      if (Number.isFinite(series[i])) continue;
      let l = idx.filter(k => k < i).pop(), r = idx.find(k => k > i);
      if (l === undefined) series[i] = series[r]; else if (r === undefined) series[i] = series[l];
      else series[i] = series[l] + (series[r] - series[l]) * (i - l) / (r - l);
    }
    const n = series.length, mod = new Float32Array(n);
    for (let i = 0; i < n; i++) {           // 21칸 이동평균(가장자리는 있는 칸만)을 뺀 흔들림
      let s = 0, c = 0;
      for (let k = i - 10; k <= i + 10; k++) if (k >= 0 && k < n) { s += series[k]; c++; }
      mod[i] = series[i] - s / c;
    }
    const fs = sr / hop;
    let bestF = 0, bestM = 0;
    for (let f = 3; f <= 9.0001; f += 0.05) {
      let re = 0, im = 0;
      for (let i = 0; i < n; i++) {
        const win = 0.5 - 0.5 * Math.cos(2 * Math.PI * i / (n - 1));
        const ang = 2 * Math.PI * f * i / fs;
        re += mod[i] * win * Math.cos(ang); im -= mod[i] * win * Math.sin(ang);
      }
      const m = Math.hypot(re, im);
      if (m > bestM) { bestM = m; bestF = f; }
    }
    if (bestM > 0) {
      vibratoRate = round(bestF, 2);
      const ms = Array.from(mod).filter((_, i) => Number.isFinite(f0[i])).sort((a, b) => a - b);
      vibratoDepth = round((pct(ms, 95) - pct(ms, 5)) / 2, 1);
    }
  }
  const step = Math.max(1, Math.floor(f0.length / 120));
  const contour = [];
  for (let i = 0; i < f0.length; i += step) contour.push({ time: round(times[i], 2), hz: Number.isFinite(f0[i]) ? round(f0[i], 1) : null });
  return {
    available: true, median_hz: round(pct(valid, 50), 1), min_hz: round(p5, 1), max_hz: round(p95, 1),
    range_semitones: round(12 * Math.log2(p95 / p5), 2), voiced_ratio: round(valid.length / f0.length * 100, 1),
    vibrato_rate_hz: vibratoRate, vibrato_depth_cents_approx: vibratoDepth, contour, truncated,
    note: '음높이·비브라토는 소리 파형에서 추정한 값입니다. 반주가 섞이거나 화음·아주 강한 비브라토가 있으면 오차가 커질 수 있습니다.',
  };
}

// ───────────────────────── 7. 한 번에 분석 ─────────────────────────
export function analyzeText(target, recognized, { task = 'reading', vocal = null } = {}) {
  const { rows, score } = alignText(target, recognized);
  const syl = alignSyllables(target, recognized);
  const marks = syllableMarks(target, recognized);
  const phoneme = comparePhonemes(target, recognized);
  const expected = hasHangul(target) ? textToPhonemes(target) : null;
  return { target_text: target, recognized_text: recognized, score, syllable_score: syl.score,
    syllable_total: syl.total, syllable_matches: syl.hit, syllable_marks: marks, rows, phoneme_comparison: phoneme,
    expected_pronunciation: expected ? { surface_text: expected.surface_text, rules_applied: expected.rules_applied } : null,
    vocal_analysis: vocal || { available: false }, coaching: localCoaching(target, rows, vocal), task };
}
