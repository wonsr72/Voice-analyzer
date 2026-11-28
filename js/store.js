// 브라우저 안의 '서랍장'(IndexedDB). 녹음·기록·설정이 이 기기 안에만 저장됩니다.
// 비유: 서랍 4개 — recordings(녹음 정보), blobs(녹음 소리 자체), history(연습 기록), kv(설정·보낼 편지함).
const DB_NAME = 'vpa-web', DB_VERSION = 1;
let dbp = null;

export function openDB() {
  if (dbp) return dbp;
  dbp = new Promise((resolve, reject) => {
    if (!globalThis.indexedDB) { reject(new Error('이 브라우저는 기기 저장소(IndexedDB)를 쓸 수 없습니다.')); return; }
    const req = indexedDB.open(DB_NAME, DB_VERSION);
    req.onupgradeneeded = () => {
      const db = req.result;
      if (!db.objectStoreNames.contains('recordings')) db.createObjectStore('recordings', { keyPath: 'id' });
      if (!db.objectStoreNames.contains('blobs')) db.createObjectStore('blobs');
      if (!db.objectStoreNames.contains('history')) db.createObjectStore('history', { keyPath: 'id' });
      if (!db.objectStoreNames.contains('kv')) db.createObjectStore('kv');
    };
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => { dbp = null; reject(req.error); };
    req.onblocked = () => { /* 다른 탭이 옛 버전을 붙잡고 있음: 열리면 그때 진행 */ };
  });
  return dbp;
}

// 저장소를 쓸 수 있는지 미리 확인(사생활 보호 모드 등에서 앱 전체가 멈추지 않게).
export async function storageOk() {
  try { const db = await openDB(); return !!db.objectStoreNames.length; } catch { return false; }
}

export function _resetForTests() { dbp = null; }

const req2p = r => new Promise((res, rej) => { r.onsuccess = () => res(r.result); r.onerror = () => rej(r.error); });
async function get(store, key) { const db = await openDB(); return req2p(db.transaction(store).objectStore(store).get(key)); }
async function getAll(store) { const db = await openDB(); return req2p(db.transaction(store).objectStore(store).getAll()); }
async function put(store, val, key) {
  const db = await openDB();
  return new Promise((res, rej) => {
    const t = db.transaction(store, 'readwrite'); t.objectStore(store).put(val, key);
    t.oncomplete = () => res(); t.onerror = () => rej(t.error); t.onabort = () => rej(t.error || new Error('저장 중단'));
  });
}
async function del(store, key) {
  const db = await openDB();
  return new Promise((res, rej) => {
    const t = db.transaction(store, 'readwrite'); t.objectStore(store).delete(key);
    t.oncomplete = () => res(); t.onerror = () => rej(t.error); t.onabort = () => rej(t.error || new Error('삭제 중단'));
  });
}

export const uid = () => (globalThis.crypto?.randomUUID ? crypto.randomUUID().replace(/-/g, '') : Math.random().toString(16).slice(2) + Date.now().toString(16));

// ── 설정(kv)
export const kv = {
  get: (k, d = null) => get('kv', k).then(v => (v === undefined ? d : v)),
  set: (k, v) => put('kv', v, k),
  del: k => del('kv', k),
};

// ── 암호화(토큰·주소 보호). 키는 '꺼낼 수 없는' 형태로 이 기기에만 보관됩니다.
// 주의: 이 함수는 여러 곳에서 동시에 불릴 수 있어 반드시 '한 번만' 키를 만들도록 약속을 기억합니다.
// (동시에 두 번 만들면 한쪽으로 암호화한 설정을 영영 풀 수 없게 됩니다.)
let keyPromise = null;
function cryptoKey() {
  if (!keyPromise) {
    keyPromise = (async () => {
      let key = await kv.get('crypto-key');
      if (!key) {
        if (!globalThis.crypto?.subtle) throw new Error('이 브라우저는 암호화 저장(crypto.subtle)을 지원하지 않습니다.');
        key = await crypto.subtle.generateKey({ name: 'AES-GCM', length: 256 }, false, ['encrypt', 'decrypt']);
        await kv.set('crypto-key', key);
      }
      return key;
    })().catch(e => { keyPromise = null; throw e; });
  }
  return keyPromise;
}
export async function seal(obj) {
  const key = await cryptoKey(), iv = crypto.getRandomValues(new Uint8Array(12));
  const data = new TextEncoder().encode(JSON.stringify(obj));
  const ct = new Uint8Array(await crypto.subtle.encrypt({ name: 'AES-GCM', iv }, key, data));
  return { iv: Array.from(iv), ct: Array.from(ct) };
}
export async function unseal(box, fallback = null) {
  if (!box || !box.iv || !box.ct) return fallback;
  try {
    const key = await cryptoKey();
    const pt = await crypto.subtle.decrypt({ name: 'AES-GCM', iv: new Uint8Array(box.iv) }, key, new Uint8Array(box.ct));
    return JSON.parse(new TextDecoder().decode(pt));
  } catch { return fallback; }
}

// ── 녹음 보관함(소리와 정보를 한 트랜잭션으로 저장해 '반쪽 저장'을 막습니다)
export const recordings = {
  async add({ blob, mime, duration, description = '', source = 'mic' }) {
    const id = uid();
    const meta = { id, mime: mime || blob.type || 'audio/webm', duration: Math.round((duration || 0) * 10) / 10, size: blob.size,
      description: String(description || '').slice(0, 200), source, created_at: new Date().toISOString() };
    const db = await openDB();
    await new Promise((res, rej) => {
      const t = db.transaction(['blobs', 'recordings'], 'readwrite');
      t.objectStore('blobs').put(blob, id);
      t.objectStore('recordings').put(meta);
      t.oncomplete = () => res(); t.onerror = () => rej(t.error); t.onabort = () => rej(t.error || new Error('저장 중단'));
    });
    return meta;
  },
  async list() { return (await getAll('recordings')).sort((a, b) => (a.created_at < b.created_at ? 1 : -1)); },
  getBlob: id => get('blobs', id),
  async get(id) { return get('recordings', id); },
  async setDescription(id, description) {
    const m = await get('recordings', id);
    if (!m) throw new Error('녹음을 찾을 수 없습니다.');
    m.description = String(description || '').slice(0, 200);
    await put('recordings', m);
    return m;
  },
  async remove(id) { await del('blobs', id); await del('recordings', id); },
  async totalBytes() { return (await getAll('recordings')).reduce((s, m) => s + (m.size || 0), 0); },
};

// ── 연습 기록
export const history = {
  async add(rec) { const r = { id: rec.id || uid(), created_at: new Date().toISOString(), ...rec }; await put('history', r); return r; },
  async list(limit = 400) { return (await getAll('history')).sort((a, b) => (a.created_at < b.created_at ? 1 : -1)).slice(0, limit); },
  async clear() {
    const db = await openDB();
    return new Promise((res, rej) => {
      const t = db.transaction('history', 'readwrite'); t.objectStore('history').clear();
      t.oncomplete = () => res(); t.onerror = () => rej(t.error);
    });
  },
};
