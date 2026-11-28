// 서비스 워커: 앱의 화면·프로그램 파일을 이 기기에 보관해서 인터넷이 없어도 열리게 합니다.
// 경로는 모두 '상대 경로'라서 깃허브 페이지(/저장소이름/)처럼 하위 주소에 올려도 그대로 동작합니다.
const VERSION = '1.4.1-web';
const CORE = `vpa-core-${VERSION}`;

// 앱 실행에 반드시 필요한 파일만. (문서 파일은 오프라인 필수품이 아니므로 넣지 않습니다.
//  — 목록에 하나라도 빠지면 설치 전체가 실패해 '오프라인 기능 없음'이 되기 때문입니다.)
const PRECACHE = [
  './', './index.html', './style.css', './manifest.webmanifest',
  './js/app.js', './js/engine.js', './js/store.js', './js/sync.js', './js/asr-worker.js', './js/pitch-worker.js',
  './vendor/transformers.min.js', './vendor/ort-wasm-simd-threaded.mjs', './vendor/ort-wasm-simd-threaded.wasm',
  './icons/icon-192.png', './icons/icon-512.png',
];
const OPTIONAL = ['./google_apps_script/설정방법.md'];

self.addEventListener('install', ev => {
  ev.waitUntil((async () => {
    const c = await caches.open(CORE);
    // 필수 파일은 하나라도 못 받으면 설치를 실패시켜 '반쪽 오프라인'이 되지 않게 합니다.
    await Promise.all(PRECACHE.map(async u => {
      const r = await fetch(new Request(u, { cache: 'reload' }));
      if (!r.ok) throw new Error('보관 실패: ' + u + ' ' + r.status);
      await c.put(u, r);
    }));
    // 있으면 좋은 파일은 실패해도 넘어갑니다.
    await Promise.allSettled(OPTIONAL.map(async u => {
      const r = await fetch(new Request(u, { cache: 'reload' }));
      if (r.ok) await c.put(u, r);
    }));
  })());
});

self.addEventListener('activate', ev => {
  ev.waitUntil((async () => {
    for (const k of await caches.keys()) if (k.startsWith('vpa-core-') && k !== CORE) await caches.delete(k);
    await self.clients.claim();
  })());
});

self.addEventListener('message', ev => { if (ev.data && ev.data.type === 'SKIP_WAITING') self.skipWaiting(); });

self.addEventListener('fetch', ev => {
  const req = ev.request;
  if (req.method !== 'GET') return;
  const url = new URL(req.url);
  if (url.origin !== location.origin) return;              // 허깅페이스·구글 등 바깥 요청은 건드리지 않음
  // 소리 조각(range) 요청은 캐시가 어긋날 수 있어 그대로 네트워크로 보냅니다.
  if (req.headers.has('range')) return;
  ev.respondWith((async () => {
    const cache = await caches.open(CORE);
    // 보관본 우선(cache-first): 인터넷이 느리거나 없어도 바로 열림.
    // 파일을 새 버전으로 바꾸는 일은 '새 서비스 워커가 설치될 때' 한꺼번에만 일어나서 파일 버전이 섞이지 않습니다.
    const hit = await cache.match(req, { ignoreSearch: true });
    if (hit) return hit;
    if (req.mode === 'navigate') {
      const page = (await cache.match('./index.html')) || (await cache.match('./'));
      if (page) return page;
    }
    try { return await fetch(req); }
    catch {
      if (req.mode === 'navigate') {
        const page = (await cache.match('./index.html')) || (await cache.match('./'));
        if (page) return page;
      }
      return new Response('오프라인이라 이 파일을 열 수 없어요.', { status: 503, headers: { 'Content-Type': 'text/plain; charset=utf-8' } });
    }
  })());
});
