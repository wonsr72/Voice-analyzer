/**
 * Voice Pronunciation Analyzer - 구글 시트 공유 공책 (Apps Script 웹 앱)  [스키마 버전 1]
 *
 * 사용법은 google_apps_script/설정방법.md 를 보세요. (이 파일 전체를 복사해서 붙여넣고 저장 → 배포)
 * 처음 한 번: 왼쪽 톱니바퀴 [프로젝트 설정] → [스크립트 속성] 에 VPA_TOKEN = 내가 정한 비밀번호 를 추가합니다.
 *
 * 하는 일
 *  - push : 프로그램이 보낸 기록을 record_id 기준으로 '있으면 덮어쓰고 없으면 추가'(중복이 생기지 않음)
 *  - pull : 다른 기기가 쓴 기록을 돌려줌 (since 커서 이후만)
 *  - ping : 연결 확인 + 시트/머리글 자동 생성
 * 음성지문·원본 음성·가사 원문은 이 시트로 오지 않습니다(프로그램이 보내지 않음).
 */
var SCHEMA_VERSION = 1;
var SHEET_ANALYSIS = '분석기록';
var SHEET_PHONEME = '음소기록';
var BASE_COLS = ['record_id', 'schema', 'learner', 'device_id', 'device_name', 'client', 'created_at'];
var COLUMNS = {};
COLUMNS[SHEET_ANALYSIS] = BASE_COLS.concat(['stage', 'score', 'error_count', 'initial_errors', 'medial_errors', 'final_errors', 'task', 'language', 'median_hz', 'range_semitones', 'vibrato_rate_hz', 'voiced_ratio', 'per', 'received_at']);
COLUMNS[SHEET_PHONEME] = BASE_COLS.concat(['analysis_id', 'symbol', 'n', 'err', 'score_sum', 'heard', 'received_at']);
var KIND_SHEET = { analysis: SHEET_ANALYSIS, phoneme: SHEET_PHONEME };
var CURSOR_KEY = { '분석기록': 'a', '음소기록': 'p' };
// 시트가 날짜/숫자로 멋대로 바꾸지 못하게 '일반 텍스트'로 고정하는 열
var TEXT_COLS = ['record_id', 'learner', 'device_id', 'device_name', 'client', 'created_at', 'stage', 'task', 'language', 'analysis_id', 'symbol', 'heard', 'received_at'];

function json_(obj) {
  return ContentService.createTextOutput(JSON.stringify(obj)).setMimeType(ContentService.MimeType.JSON);
}

function tokenOk_(given) {
  var real = PropertiesService.getScriptProperties().getProperty('VPA_TOKEN');
  if (!real || !given || String(given).length !== real.length) return false;
  var diff = 0;
  for (var i = 0; i < real.length; i++) diff |= real.charCodeAt(i) ^ String(given).charCodeAt(i);
  return diff === 0;
}

function getSheet_(name) {
  var ss = SpreadsheetApp.getActiveSpreadsheet();
  var sh = ss.getSheetByName(name);
  var cols = COLUMNS[name];
  if (!sh) {
    sh = ss.insertSheet(name);
    sh.getRange(1, 1, 1, cols.length).setValues([cols]);
    sh.setFrozenRows(1);
    for (var i = 0; i < cols.length; i++) {
      if (TEXT_COLS.indexOf(cols[i]) >= 0) sh.getRange(1, i + 1, sh.getMaxRows(), 1).setNumberFormat('@');
    }
  }
  return sh;
}

function cellValue_(v) {
  if (v instanceof Date) return v.toISOString();
  return v === null || v === undefined ? '' : v;
}

function push_(records) {
  var written = 0, updated = 0, rejected = [];
  var bySheet = {};
  (records || []).forEach(function (r) {
    var name = KIND_SHEET[r && r.kind];
    if (!name || !r.record_id) { rejected.push(r && r.record_id); return; }
    (bySheet[name] = bySheet[name] || []).push(r);
  });
  Object.keys(bySheet).forEach(function (name) {
    var sh = getSheet_(name), cols = COLUMNS[name];
    var last = sh.getLastRow();
    var index = {};
    if (last > 1) {
      sh.getRange(2, 1, last - 1, 1).getValues().forEach(function (row, i) { index[String(row[0])] = i + 2; });
    }
    var recvIdx = cols.indexOf('received_at');
    var appendRows = [];
    bySheet[name].forEach(function (r) {
      var row = cols.map(function (c) { return c === 'received_at' ? new Date().toISOString() : cellValue_(r[c]); });
      var at = index[String(r.record_id)];
      if (at) {
        var old = sh.getRange(at, recvIdx + 1).getValue();
        row[recvIdx] = cellValue_(old) || row[recvIdx];
        sh.getRange(at, 1, 1, cols.length).setValues([row]);
        updated++;
      } else {
        index[String(r.record_id)] = last + 1 + appendRows.length;  // 같은 묶음 안의 중복도 한 줄로
        appendRows.push(row);
        written++;
      }
    });
    if (appendRows.length) sh.getRange(last + 1, 1, appendRows.length, cols.length).setValues(appendRows);
  });
  return { ok: true, schema: SCHEMA_VERSION, written: written, updated: updated, rejected: rejected };
}

function pull_(learner, since, limit) {
  since = since || {};
  limit = Math.min(Math.max(parseInt(limit, 10) || 300, 1), 1000);
  var out = [], cursor = {}, more = false;
  [SHEET_ANALYSIS, SHEET_PHONEME].forEach(function (name) {
    var key = CURSOR_KEY[name], cols = COLUMNS[name];
    var start = parseInt(since[key], 10) || 0;      // 이미 가져간 데이터 줄 수
    var sh = getSheet_(name);
    var total = Math.max(sh.getLastRow() - 1, 0);
    var take = Math.max(Math.min(total - start, limit), 0);
    if (take > 0) {
      sh.getRange(2 + start, 1, take, cols.length).getValues().forEach(function (row) {
        var rec = { kind: name === SHEET_ANALYSIS ? 'analysis' : 'phoneme' };
        cols.forEach(function (c, i) { rec[c] = cellValue_(row[i]); });
        if (!learner || rec.learner === learner) out.push(rec);
      });
    }
    cursor[key] = start + take;
    if (start + take < total) more = true;
  });
  return { ok: true, schema: SCHEMA_VERSION, records: out, cursor: cursor, more: more };
}

function handle_(body) {
  if (!tokenOk_(body.token)) return { ok: false, error: '토큰이 맞지 않습니다. (스크립트 속성 VPA_TOKEN 과 프로그램에 입력한 토큰을 확인하세요)' };
  var lock = LockService.getScriptLock();
  lock.waitLock(20000);  // 여러 기기가 동시에 보내도 순서대로 처리
  try {
    if (body.action === 'ping') {
      getSheet_(SHEET_ANALYSIS); getSheet_(SHEET_PHONEME);
      return { ok: true, schema: SCHEMA_VERSION, sheets: [SHEET_ANALYSIS, SHEET_PHONEME] };
    }
    if (body.action === 'push') return push_(body.records);
    if (body.action === 'pull') return pull_(body.learner, body.since, body.limit);
    return { ok: false, error: '알 수 없는 요청입니다: ' + body.action };
  } finally {
    lock.releaseLock();
  }
}

function doPost(e) {
  try {
    var body = JSON.parse((e && e.postData && e.postData.contents) || '{}');
    return json_(handle_(body));
  } catch (err) {
    return json_({ ok: false, error: String(err && err.message ? err.message : err) });
  }
}

function doGet() {
  // 브라우저로 주소를 열어 봤을 때 '살아 있음'만 알려 줍니다(데이터는 절대 보여주지 않음).
  return json_({ ok: true, service: 'Voice Pronunciation Analyzer sheet bridge', schema: SCHEMA_VERSION });
}
