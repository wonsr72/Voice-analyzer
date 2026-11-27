// 개발/테스트용: 진짜 Code.gs 를 구글 없이 node 로 실행합니다(SpreadsheetApp 등을 흉내).
// 사용: node mock_runner.js <상태파일.json>   (표준입력: {"properties":{...},"body":"..."} → 표준출력: 응답 텍스트)
const fs = require('fs'), vm = require('vm'), path = require('path');
const statePath = process.argv[2];
let input = '';
process.stdin.on('data', d => input += d);
process.stdin.on('end', () => {
  const req = JSON.parse(input);
  const state = fs.existsSync(statePath) ? JSON.parse(fs.readFileSync(statePath, 'utf8')) : { sheets: {} };
  function makeSheet(name) {
    const s = state.sheets[name];
    const api = {
      getLastRow: () => s.rows.length,
      getMaxRows: () => Math.max(1000, s.rows.length),
      setFrozenRows: () => {},
      getRange(r, c, nr, nc) {
        nr = nr || 1; nc = nc || 1;
        return {
          getValues: () => { const o = []; for (let i = 0; i < nr; i++) { const row = s.rows[r - 1 + i] || []; const x = []; for (let j = 0; j < nc; j++) x.push(row[c - 1 + j] === undefined ? '' : row[c - 1 + j]); o.push(x); } return o; },
          getValue: () => { const row = s.rows[r - 1] || []; return row[c - 1] === undefined ? '' : row[c - 1]; },
          setValues: (vals) => { vals.forEach((rowVals, i) => { const row = s.rows[r - 1 + i] = s.rows[r - 1 + i] || []; rowVals.forEach((v, j) => { row[c - 1 + j] = v; }); }); },
          setNumberFormat: (f) => { s.formats = s.formats || {}; for (let j = 0; j < nc; j++) s.formats[c + j] = f; },
        };
      },
    };
    return api;
  }
  const sandbox = {
    console,
    SpreadsheetApp: { getActiveSpreadsheet: () => ({
      getSheetByName: n => state.sheets[n] ? makeSheet(n) : null,
      insertSheet: n => { state.sheets[n] = { rows: [] }; return makeSheet(n); },
    }) },
    PropertiesService: { getScriptProperties: () => ({ getProperty: k => (req.properties || {})[k] || null }) },
    LockService: { getScriptLock: () => ({ waitLock: () => {}, releaseLock: () => {} }) },
    ContentService: { MimeType: { JSON: 'json' }, createTextOutput: t => ({ text: t, setMimeType() { return this; }, getContent() { return t; } }) },
  };
  vm.createContext(sandbox);
  vm.runInContext(fs.readFileSync(path.join(__dirname, 'Code.gs'), 'utf8'), sandbox);
  const out = req.method === 'GET' ? sandbox.doGet() : sandbox.doPost({ postData: { contents: req.body } });
  fs.writeFileSync(statePath, JSON.stringify(state));
  process.stdout.write(out.getContent());
});
