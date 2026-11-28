// 웹판 구글 시트 동기화 검사: 진짜 Code.gs 를 node 로 실행하는 '가짜 구글'과 두 대의 가짜 기기(A,B)로 확인
import 'fake-indexeddb/auto';
import { IDBFactory } from 'fake-indexeddb';
import http from 'node:http';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { spawnSync } from 'node:child_process';
import assert from 'node:assert/strict';
import { _resetForTests, history } from '../js/store.js';
import { SheetsSync, SyncError, validScriptUrl, COLUMNS } from '../js/sync.js';

const runner = path.resolve(new URL('../google_apps_script/mock_runner.js', import.meta.url).pathname);
const stateFile = path.join(fs.mkdtempSync(path.join(os.tmpdir(), 'gs-')), 'state.json');
const results = new Map(); let hits = 0, mode = 'ok';
const server = http.createServer((req, res) => {
  if (req.method === 'POST') {
    hits++;
    let body = ''; req.on('data', d => body += d); req.on('end', () => {
      if (mode === 'down') { res.writeHead(503); return res.end(); }
      const ct = req.headers['content-type'] || '';
      assert.ok(ct.startsWith('text/plain'), 'Content-Type 은 text/plain 이어야 CORS 사전확인을 피함: ' + ct);
      let text;
      if (mode === 'html') text = '<html>login</html>';
      else text = spawnSync('node', [runner, stateFile], { input: JSON.stringify({ properties: { VPA_TOKEN: 'tok123' }, body }), encoding: 'utf8' }).stdout;
      const id = String(results.size); results.set(id, text);
      res.writeHead(302, { Location: `/echo/${id}` }); res.end();
    });
  } else if (req.url.startsWith('/echo/')) {
    res.writeHead(200, { 'Content-Type': 'application/json' }); res.end(results.get(req.url.split('/').pop()));
  } else { res.writeHead(404); res.end(); }
});
await new Promise(r => server.listen(0, '127.0.0.1', r));
const URL_ = `http://127.0.0.1:${server.address().port}/macros/s/FAKE/exec`;
const rows = sheet => (JSON.parse(fs.readFileSync(stateFile, 'utf8')).sheets[sheet]?.rows) || [];

let t = 0; const clock = () => (t += 1000);
function device() { globalThis.indexedDB = new IDBFactory(); _resetForTests(); return new SheetsSync({ now: clock }); }
let pass = 0; const ok = (name, cond, info = '') => { assert.ok(cond, name + ' ' + info); pass++; console.log('OK ', name); };

// 보안: 주소 검증
ok('엉뚱한 주소 거부', !validScriptUrl('https://evil.example.com/macros/s/x/exec'));
ok('구글 주소 허용', validScriptUrl('https://script.google.com/macros/s/AKfy/exec'));
ok('http 구글 거부', !validScriptUrl('http://script.google.com/macros/s/AKfy/exec'));

const A = device(); const dbA = globalThis.indexedDB;
await assert.rejects(() => A.setConfig({ url: 'https://evil.example.com/x', token: 't' }), SyncError); pass++;
await assert.rejects(() => A.setConfig({ enabled: true, consent: false, url: URL_, token: 'tok123', learner: '원성룡' }), SyncError); pass++;
console.log('OK 주소·동의 검증');
await A.setConfig({ enabled: true, consent: true, url: URL_, token: 'tok123', learner: '원성룡', device_name: '휴대폰웹' });
const pong = await A.ping(); ok('핑 + 스키마 일치', pong.schema === 1);

const recs = await A.buildRecords({ analysisId: 'an1', stage: 'baseline', score: 81.5, counts: { initial: 1, medial: 0, final: 2 }, task: 'singing', language: 'ko',
  vocal: { median_hz: 220, range_semitones: 7.5, vibrato_rate_hz: 5.5, voiced_ratio: 64 }, client: 'web' });
const flat = JSON.stringify(recs);
ok('보내는 필드가 열 목록 안에만 있음', Object.keys(recs[0]).filter(k => k !== 'kind').every(k => COLUMNS['분석기록'].includes(k)), Object.keys(recs[0]).join());
ok('가사·인식문·음성 없음', !/lyrics|recognized|target_text|audio|blob|voiceprint/.test(flat));
await A.enqueue(recs);
ok('편지함 1건', (await A.pendingCount()) === 1);
const r1 = await A.syncNow(true);
ok('보내기 성공', r1.ok && r1.pushed === 1 && (await A.pendingCount()) === 0, JSON.stringify(r1));
ok('시트에 머리글+1줄', rows('분석기록').length === 2);
await A.enqueue(recs); await A.syncNow(true);
ok('같은 기록 재전송해도 한 줄(멱등)', rows('분석기록').length === 2);
const hdr = rows('분석기록')[0];
ok('시트 머리글 == 파이썬판 열', JSON.stringify(hdr) === JSON.stringify(COLUMNS['분석기록']), JSON.stringify(hdr));

// 다른 기기 B: 받아서 한 번만 반영
const dbA_keep = dbA;
const B = device();
await B.setConfig({ enabled: true, consent: true, url: URL_, token: 'tok123', learner: '원성룡', device_name: 'PC' });
const r2 = await B.syncNow(true);
ok('B 가 가져옴 1건', r2.ok && r2.pulled.applied === 1, JSON.stringify(r2));
const hb = await history.list();
ok('B 기록에 점수 81.5·휴대폰웹', hb.length === 1 && hb[0].score === 81.5 && hb[0].device_name === '휴대폰웹' && hb[0].counts.final === 2, JSON.stringify(hb));
const r3 = await B.syncNow(true);
ok('두 번째엔 새로 반영 0건', r3.ok && r3.pulled.applied === 0 && (await history.list()).length === 1);

// A 는 자기 기록을 다시 받지 않음
globalThis.indexedDB = dbA_keep; _resetForTests();
const r4 = await A.syncNow(true);
ok('A 는 자기 기록 안 받음', r4.ok && r4.pulled.applied === 0 && (await history.list()).length === 0, JSON.stringify(r4));

// 다른 학습자 기록은 건너뜀
const C = device();
await C.setConfig({ enabled: true, consent: true, url: URL_, token: 'tok123', learner: '다른사람' });
const r5 = await C.syncNow(true);
ok('다른 학습자 것은 안 가져옴', r5.ok && r5.pulled.applied === 0);

// 실패와 재시도: 인터넷 끊김 → 편지함 유지 → 복구되면 전송
await C.enqueue(await C.buildRecords({ analysisId: 'an2', score: 50, counts: {}, client: 'web' }));
mode = 'down';
const r6 = await C.syncNow(true);
ok('서버 다운 시 실패하되 기록 보존', !r6.ok && r6.pending === 1, JSON.stringify(r6));
const st = await C.status();
ok('상태에 마지막 오류+재시도 대기', st.last_error && st.retry_in > 0, JSON.stringify(st.last_error));
const skip = await C.syncNow(false);
ok('대기 중엔 건너뜀', skip.skipped === true);
mode = 'html';
const r7 = await C.syncNow(true);
ok('로그인 화면(HTML) 응답 안내', !r7.ok && /로그인 화면/.test(r7.error), r7.error);
mode = 'ok';
const r8 = await C.syncNow(true);
ok('복구되면 전송', r8.ok && r8.pushed === 1 && (await C.pendingCount()) === 0, JSON.stringify(r8));

// 암호화: 저장된 설정에 토큰이 평문으로 없음
const raw = await new Promise(res => { const q = indexedDB.open('vpa-web'); q.onsuccess = () => { const g = q.result.transaction('kv').objectStore('kv').get('sync-config'); g.onsuccess = () => res(JSON.stringify(g.result)); }; });
ok('저장된 설정에 토큰 평문 없음', !raw.includes('tok123') && !raw.includes(URL_));
server.close();
console.log(`동기화 검사 ${pass}개 통과`);
process.exit(0);
