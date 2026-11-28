// 시험용 '가짜 구글': 진짜 Code.gs 를 node 로 실행. 사용: node fake_gs_server.mjs <포트> <상태파일>
// 브라우저(다른 주소의 웹앱)가 읽을 수 있도록 CORS 허용 헤더를 붙입니다(실제 구글 응답도 같은 방식).
import http from 'node:http';
import { spawnSync } from 'node:child_process';
import path from 'node:path';
const [port, stateFile] = [Number(process.argv[2]), process.argv[3]];
const runner = path.resolve(new URL('../google_apps_script/mock_runner.js', import.meta.url).pathname);
const results = new Map(); const cors = { 'Access-Control-Allow-Origin': '*' };
http.createServer((req, res) => {
  if (req.method === 'OPTIONS') { res.writeHead(204, { ...cors, 'Access-Control-Allow-Headers': '*', 'Access-Control-Allow-Methods': 'POST,GET' }); return res.end(); }
  if (req.method === 'POST') {
    let body = ''; req.on('data', d => body += d); req.on('end', () => {
      if (!(req.headers['content-type'] || '').startsWith('text/plain')) { res.writeHead(415, cors); return res.end('CORS preflight 가 필요한 형식입니다'); }
      const text = spawnSync('node', [runner, stateFile], { input: JSON.stringify({ properties: { VPA_TOKEN: 'tok123' }, body }), encoding: 'utf8' }).stdout;
      const id = String(results.size); results.set(id, text);
      res.writeHead(302, { ...cors, Location: `http://127.0.0.1:${port}/echo/${id}` }); res.end();
    });
  } else if (req.url.startsWith('/echo/')) { res.writeHead(200, { ...cors, 'Content-Type': 'application/json' }); res.end(results.get(req.url.split('/').pop())); }
  else { res.writeHead(404); res.end(); }
}).listen(port, '127.0.0.1', () => console.log('ready'));
