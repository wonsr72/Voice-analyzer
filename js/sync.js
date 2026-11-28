// 구글 시트 동기화(브라우저판). 파이썬판(app/sheets_sync.py)과 같은 열·같은 규칙을 써서
// PC 프로그램과 이 웹앱이 '같은 공용 공책(구글 시트)'을 함께 쓸 수 있습니다.
//
// 개인정보 원칙(코드로 강제): 원본 음성·가사·인식 문장은 절대 보내지 않습니다. 점수·오류 개수·음높이 요약만 보냅니다.
import { kv, seal, unseal, history, uid } from './store.js';

export const SCHEMA_VERSION = 1;
export const SHEET_ANALYSIS = '분석기록', SHEET_PHONEME = '음소기록';
const BASE = ['record_id', 'schema', 'learner', 'device_id', 'device_name', 'client', 'created_at'];
export const COLUMNS = {
  [SHEET_ANALYSIS]: [...BASE, 'stage', 'score', 'error_count', 'initial_errors', 'medial_errors', 'final_errors', 'task', 'language',
    'median_hz', 'range_semitones', 'vibrato_rate_hz', 'voiced_ratio', 'per', 'received_at'],
  [SHEET_PHONEME]: [...BASE, 'analysis_id', 'symbol', 'n', 'err', 'score_sum', 'heard', 'received_at'],
};
const NUMERIC = new Set(['schema', 'score', 'error_count', 'initial_errors', 'medial_errors', 'final_errors', 'median_hz', 'range_semitones',
  'vibrato_rate_hz', 'voiced_ratio', 'per', 'n', 'err', 'score_sum']);
const INTS = new Set(['schema', 'n', 'err', 'error_count', 'initial_errors', 'medial_errors', 'final_errors']);
const BATCH = 100, MAX_BACKOFF = 900;
const DEFAULT_CFG = { enabled: false, consent: false, url: '', token: '', learner: '', device_name: '' };

export class SyncError extends Error {}

export function validScriptUrl(url, { allowLoopback = true } = {}) {
  let u; try { u = new URL(String(url || '').trim()); } catch { return false; }
  if (u.protocol === 'https:' && u.hostname === 'script.google.com' && u.pathname.includes('/macros/s/')) return true;
  return allowLoopback && (u.protocol === 'http:' || u.protocol === 'https:') && ['127.0.0.1', 'localhost', '[::1]'].includes(u.hostname);
}
export const isMobileUA = ua => /android|iphone|ipad|ipod|mobile/i.test(ua || '');
export const nowIso = () => new Date().toISOString().replace(/\.\d{3}Z$/, '+00:00');

export class SheetsSync {
  constructor({ fetchImpl = (...a) => globalThis.fetch(...a), now = () => Date.now() } = {}) {
    this.fetch = fetchImpl; this.now = now; this.failures = 0; this.nextRetry = 0; this.busy = false;
    this.onAnalysis = null;
  }
  async deviceId() {
    let d = await kv.get('device-id');
    if (!d) { d = uid().slice(0, 12); await kv.set('device-id', d); }
    return d;
  }
  async config() {
    const box = await kv.get('sync-config');
    return { ...DEFAULT_CFG, ...(box ? await unseal(box, {}) : {}) };
  }
  async setConfig(patch) {
    const cfg = await this.config();
    for (const k of Object.keys(DEFAULT_CFG)) if (patch[k] !== undefined && patch[k] !== null) cfg[k] = patch[k];
    cfg.url = String(cfg.url).trim(); cfg.token = String(cfg.token).trim();
    cfg.learner = String(cfg.learner).trim().slice(0, 40); cfg.device_name = String(cfg.device_name).trim().slice(0, 40);
    if (cfg.url && !validScriptUrl(cfg.url)) throw new SyncError('구글 Apps Script 웹 앱 주소(https://script.google.com/macros/s/…/exec)만 사용할 수 있습니다.');
    if (cfg.enabled) {
      if (!cfg.consent) throw new SyncError('외부(구글 시트) 저장에 동의해야 켤 수 있습니다.');
      if (!(cfg.url && cfg.token && cfg.learner)) throw new SyncError('주소·토큰·학습자 이름을 모두 입력해야 켤 수 있습니다.');
    }
    await kv.set('sync-config', await seal(cfg));
    return cfg;
  }
  async clearConfig() { await kv.del('sync-config'); await kv.del('sync-outbox'); }
  async active() { const c = await this.config(); return !!(c.enabled && c.consent && c.url && c.token && c.learner); }

  async state() {
    const box = await kv.get('sync-state');
    const st = box ? await unseal(box, {}) : {};
    st.applied ??= []; st.cursor ??= { a: 0, p: 0 };
    return st;
  }
  async saveState(st) { await kv.set('sync-state', await seal(st)); }
  async status() {
    const c = await this.config(), st = await this.state();
    return { configured: !!(c.url && c.token), enabled: c.enabled, consent: c.consent, learner: c.learner, device_name: c.device_name,
      url_set: !!c.url, token_set: !!c.token, device_id: await this.deviceId(), pending: await this.pendingCount(),
      last_sync: st.last_sync || null, last_error: st.last_error || null, last_push: st.last_push || 0, last_pull: st.last_pull || 0,
      retry_in: Math.max(0, Math.ceil((this.nextRetry - this.now()) / 1000)), schema: SCHEMA_VERSION,
      never_sent: ['원본 음성', '가사·인식 문장 원문'] };
  }

  // 보낼 기록 만들기 — 보내는 값은 아래 필드뿐입니다.
  async buildRecords({ analysisId, stage = 'practice', score, counts = {}, task = '', language = '', vocal = null, client = 'web' }) {
    const c = await this.config(), v = vocal || {};
    const base = { schema: SCHEMA_VERSION, learner: c.learner, device_id: await this.deviceId(), device_name: c.device_name || await this.deviceId(),
      client, created_at: nowIso() };
    const sum = (counts.initial || 0) + (counts.medial || 0) + (counts.final || 0);
    const n2 = x => (x === undefined || x === null ? null : x);
    return [{ ...base, kind: 'analysis', record_id: analysisId, stage, score: Math.round(Number(score) * 100) / 100, error_count: sum,
      initial_errors: counts.initial || 0, medial_errors: counts.medial || 0, final_errors: counts.final || 0,
      task: String(task).slice(0, 20), language: String(language).slice(0, 8),
      median_hz: n2(v.median_hz), range_semitones: n2(v.range_semitones), vibrato_rate_hz: n2(v.vibrato_rate_hz), voiced_ratio: n2(v.voiced_ratio), per: null }];
  }

  async enqueue(records) {
    if (!records.length) return 0;
    const box = await kv.get('sync-outbox');
    const cur = box ? await unseal(box, []) : [];
    await kv.set('sync-outbox', await seal(cur.concat(records)));
    return records.length;
  }
  async outbox() { const box = await kv.get('sync-outbox'); return box ? await unseal(box, []) : []; }
  async pendingCount() { return (await this.outbox()).length; }

  async post(payload, timeoutMs = 45000) {
    const c = await this.config();
    if (!validScriptUrl(c.url)) throw new SyncError('구글 Apps Script 주소가 올바르지 않습니다.');
    // text/plain 은 '단순 요청'이라 브라우저가 사전 확인(CORS preflight)을 하지 않습니다 → Apps Script 와 잘 맞습니다.
    const ctl = typeof AbortController !== 'undefined' ? new AbortController() : null;
    const timer = ctl ? setTimeout(() => ctl.abort(), timeoutMs) : null;
    let text;
    try {
      const resp = await this.fetch(c.url, { method: 'POST', headers: { 'Content-Type': 'text/plain;charset=utf-8' },
        body: JSON.stringify({ ...payload, token: c.token, schema: SCHEMA_VERSION }), redirect: 'follow', signal: ctl?.signal });
      if (!resp.ok) throw new SyncError(`구글 응답 오류 ${resp.status}`);
      text = await resp.text();
    } catch (e) {
      if (e instanceof SyncError) throw e;
      throw new SyncError(`인터넷/구글 연결 실패: ${e && e.name === 'AbortError' ? '시간 초과' : (e && e.message) || e}`);
    } finally { if (timer) clearTimeout(timer); }
    if (text.trimStart().startsWith('<')) throw new SyncError("구글이 로그인 화면을 돌려줬습니다. 웹 앱 배포의 '액세스 권한'을 '모든 사용자'로 설정했는지 확인하세요.");
    let data; try { data = JSON.parse(text); } catch { throw new SyncError('구글 응답을 해석하지 못했습니다.'); }
    if (!data.ok) throw new SyncError(String(data.error || '구글 시트 스크립트가 오류를 돌려줬습니다.'));
    return data;
  }
  async ping() {
    const d = await this.post({ action: 'ping' }, 30000);
    const sv = Number(d.schema || 0);
    if (sv !== SCHEMA_VERSION) throw new SyncError(`Apps Script 코드 버전(${sv})이 프로그램(${SCHEMA_VERSION})과 다릅니다. 최신 Code.gs 로 다시 붙여넣고 새 버전으로 배포하세요.`);
    return d;
  }
  async flush(maxBatches = 50) {
    let sent = 0;
    for (let i = 0; i < maxBatches; i++) {
      const all = await this.outbox();
      if (!all.length) break;
      const batch = all.slice(0, BATCH);
      await this.post({ action: 'push', records: batch });
      const rest = (await this.outbox()).slice(batch.length);   // 성공한 만큼만 지움
      await kv.set('sync-outbox', await seal(rest));
      sent += batch.length;
    }
    return sent;
  }
  static coerce(rec) {
    const out = { ...rec };
    for (const k of NUMERIC) if (k in out) {
      const v = out[k];
      if (v === '' || v === null || v === undefined) out[k] = null;
      else { const f = Number(v); out[k] = Number.isFinite(f) ? (INTS.has(k) ? Math.trunc(f) : f) : null; }
    }
    return out;
  }
  async merge(records) {
    const c = await this.config(), st = await this.state(), did = await this.deviceId();
    const applied = new Set(st.applied);
    const counts = { applied: 0, skipped: 0, errors: 0 };
    const sorted = records.slice().sort((a, b) => String(a.created_at || '').localeCompare(String(b.created_at || '')));
    for (const raw of sorted) {
      const r = SheetsSync.coerce(raw), rid = r.record_id;
      if (!rid || applied.has(rid) || r.device_id === did || r.learner !== c.learner) { counts.skipped++; continue; }
      if (r.kind === 'phoneme') { applied.add(rid); counts.skipped++; continue; }   // 음소 통계는 PC 프로그램 전용(웹판은 CTC 엔진 없음)
      if (r.kind !== 'analysis') { counts.skipped++; continue; }
      try {
        await (this.onAnalysis ? this.onAnalysis(r) : history.add({ id: 'remote-' + rid, remote: true, created_at: r.created_at, stage: r.stage, score: r.score,
          counts: { initial: r.initial_errors || 0, medial: r.medial_errors || 0, final: r.final_errors || 0 }, task: r.task, language: r.language,
          vocal: { median_hz: r.median_hz, range_semitones: r.range_semitones, vibrato_rate_hz: r.vibrato_rate_hz, voiced_ratio: r.voiced_ratio },
          device_name: r.device_name, client: r.client }));
        applied.add(rid); counts.applied++;
      } catch { counts.errors++; }
    }
    st.applied = [...applied].sort().slice(-2000);   // 목록이 무한히 커지지 않게 최근 2000건만 보관
    await this.saveState(st);
    return counts;
  }
  async pull(maxPages = 40) {
    const total = { applied: 0, skipped: 0, errors: 0, fetched: 0 };
    const c = await this.config();
    for (let i = 0; i < maxPages; i++) {
      let st = await this.state();
      const data = await this.post({ action: 'pull', learner: c.learner, since: st.cursor, limit: 300 });
      const recs = data.records || [];
      const res = await this.merge(recs);
      for (const k of Object.keys(res)) total[k] += res[k];
      total.fetched += recs.length;
      st = await this.state();
      if (res.errors === 0) { st.cursor = data.cursor || st.cursor; await this.saveState(st); }
      if (!data.more || res.errors) break;
    }
    return total;
  }
  async resetCursor() { const st = await this.state(); st.cursor = { a: 0, p: 0 }; await this.saveState(st); }
  async syncNow(force = false) {
    if (!(await this.active())) return { ok: false, skipped: true, reason: '동기화가 꺼져 있습니다.' };
    if (!force && this.now() < this.nextRetry) return { ok: false, skipped: true, reason: `${Math.ceil((this.nextRetry - this.now()) / 1000)}초 후 재시도` };
    if (this.busy) { this.again = true; return { ok: false, skipped: true, reason: '이미 동기화 중입니다.' }; }   // 끝나면 한 번 더 돌림
    this.busy = true;
    try {
      const sent = await this.flush(), pulled = await this.pull();
      const st = await this.state();
      Object.assign(st, { last_sync: nowIso(), last_error: null, last_push: sent, last_pull: pulled.applied });
      await this.saveState(st);
      this.failures = 0; this.nextRetry = 0;
      return { ok: true, pushed: sent, pulled };
    } catch (e) {
      if (!(e instanceof SyncError)) throw e;
      this.failures++; this.nextRetry = this.now() + Math.min(MAX_BACKOFF, 30 * 2 ** (this.failures - 1)) * 1000;
      const st = await this.state(); st.last_error = { at: nowIso(), message: e.message }; await this.saveState(st);
      return { ok: false, error: e.message, pending: await this.pendingCount() };
    } finally {
      this.busy = false;
      if (this.again) { this.again = false; setTimeout(() => this.syncNow(true).catch(() => {}), 0); }
    }
  }
}
