"""구글 시트 동기화 — PC·휴대폰·여러 서버가 같은 '공유 공책'(구글 시트)을 쓰게 합니다.

비유: 집 PC, 회사 PC, 휴대폰이 각자 연습 공책을 갖고 있으면 내용이 제각각이 됩니다.
      그래서 '구글 시트'라는 공용 공책을 하나 두고, 새로 쓴 내용을 거기에 옮겨 적고(push),
      다른 기기가 쓴 내용을 가져와(pull) 내 공책에 합칩니다.

연결 방식: 구글 Apps Script '웹 앱'(google_apps_script/Code.gs). 신용카드·Cloud 프로젝트·JSON 키가 필요 없습니다.

개인정보 원칙(코드로 강제):
  * 음성지문(voiceprint) 템플릿과 원본 음성은 절대 보내지 않습니다. (보내는 필드는 COLUMNS 에 적힌 것뿐)
  * 가사/인식된 문장 원문도 보내지 않습니다. 점수·오류 개수·음소별 통계만 보냅니다.
  * 사용자가 '동의'를 켠 경우에만 동작하며, 설정(주소·토큰)은 암호화되어 저장됩니다.

일관성:
  * 모든 기록은 record_id 로 '멱등'(여러 번 보내도 한 줄) → 재시도·중복 전송이 안전합니다.
  * 시간은 UTC ISO-8601, 열 순서는 COLUMNS 고정(스키마 버전 SCHEMA_VERSION). Code.gs 와 같은 값인지 테스트가 검사합니다.
  * 다른 기기에서 가져온 기록은 applied 목록으로 한 번만 반영합니다(학습 통계 이중 집계 방지).
"""
from __future__ import annotations

import json
import os
import threading
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse

from cryptography.fernet import Fernet, InvalidToken

SCHEMA_VERSION = 1
SHEET_ANALYSIS, SHEET_PHONEME = "분석기록", "음소기록"
_BASE = ["record_id", "schema", "learner", "device_id", "device_name", "client", "created_at"]
COLUMNS: dict[str, list[str]] = {
    SHEET_ANALYSIS: _BASE + ["stage", "score", "error_count", "initial_errors", "medial_errors", "final_errors",
                             "task", "language", "median_hz", "range_semitones", "vibrato_rate_hz", "voiced_ratio",
                             "per", "received_at"],
    SHEET_PHONEME: _BASE + ["analysis_id", "symbol", "n", "err", "score_sum", "heard", "received_at"],
}
KIND_SHEET = {"analysis": SHEET_ANALYSIS, "phoneme": SHEET_PHONEME}
NUMERIC_FIELDS = {"schema", "score", "error_count", "initial_errors", "medial_errors", "final_errors", "median_hz",
                  "range_semitones", "vibrato_rate_hz", "voiced_ratio", "per", "n", "err", "score_sum"}
BATCH = 100
MAX_BACKOFF = 900


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def is_mobile_user_agent(ua: str) -> bool:
    ua = (ua or "").lower()
    return any(k in ua for k in ("android", "iphone", "ipad", "ipod", "mobile"))


def valid_script_url(url: str) -> bool:
    """토큰이 엉뚱한 사이트로 새지 않게 구글 Apps Script 주소(또는 내 PC 개발용 loopback)만 허용."""
    try:
        p = urlparse((url or "").strip())
    except ValueError:
        return False
    if p.scheme == "https" and p.hostname == "script.google.com" and "/macros/s/" in p.path:
        return True
    return p.scheme in ("http", "https") and p.hostname in ("127.0.0.1", "localhost", "::1")


class SyncError(Exception):
    pass


class SheetsSync:
    def __init__(self, data_dir: Path, key_dir: Path | None = None):
        self.dir = Path(data_dir) / "sync"
        self.dir.mkdir(parents=True, exist_ok=True)
        self._key_file = (key_dir or Path(data_dir) / "private") / "voiceprint.key"
        self._lock = threading.RLock()
        self._sync_lock = threading.Lock()
        self.failures = 0
        self.next_retry = 0.0
        self._handlers: tuple[Callable[[dict], None] | None, Callable[[dict], None] | None] = (None, None)
        self.device_id = self._load_device_id()

    # ------------------------------------------------------------------ 저장소
    def _cipher(self) -> Fernet:
        self._key_file.parent.mkdir(parents=True, exist_ok=True)
        if not self._key_file.exists():
            self._key_file.write_bytes(Fernet.generate_key())
            try:
                os.chmod(self._key_file, 0o600)
            except OSError:
                pass
        return Fernet(self._key_file.read_bytes())

    def _load_device_id(self) -> str:
        p = self.dir / "device_id.txt"
        if p.exists() and p.read_text().strip():
            return p.read_text().strip()
        did = uuid.uuid4().hex[:12]
        p.write_text(did)
        return did

    def _read_enc(self, name: str, default: dict) -> dict:
        p = self.dir / name
        if not p.exists():
            return dict(default)
        try:
            return json.loads(self._cipher().decrypt(p.read_bytes()).decode("utf-8"))
        except (InvalidToken, ValueError, OSError):
            return dict(default)

    def _write_enc(self, name: str, data: dict) -> None:
        p = self.dir / name
        tmp = p.with_suffix(".tmp")
        tmp.write_bytes(self._cipher().encrypt(json.dumps(data, ensure_ascii=False).encode("utf-8")))
        tmp.replace(p)
        try:
            os.chmod(p, 0o600)
        except OSError:
            pass

    # ------------------------------------------------------------------ 설정
    DEFAULT_CFG = {"enabled": False, "consent": False, "url": "", "token": "", "learner": "", "device_name": "",
                   "profile_id": ""}

    def config(self) -> dict[str, Any]:
        with self._lock:
            return {**self.DEFAULT_CFG, **self._read_enc("config.enc", self.DEFAULT_CFG)}

    def set_config(self, **kw: Any) -> dict[str, Any]:
        with self._lock:
            cfg = self.config()
            for k in self.DEFAULT_CFG:
                if k in kw and kw[k] is not None:
                    cfg[k] = kw[k]
            cfg["url"] = str(cfg["url"]).strip()
            cfg["token"] = str(cfg["token"]).strip()
            cfg["learner"] = str(cfg["learner"]).strip()[:40]
            cfg["device_name"] = str(cfg["device_name"]).strip()[:40]
            if cfg["url"] and not valid_script_url(cfg["url"]):
                raise SyncError("구글 Apps Script 웹 앱 주소(https://script.google.com/macros/s/…/exec)만 사용할 수 있습니다.")
            if cfg["enabled"]:
                if not cfg["consent"]:
                    raise SyncError("외부(구글 시트) 저장에 동의해야 켤 수 있습니다.")
                if not (cfg["url"] and cfg["token"] and cfg["learner"]):
                    raise SyncError("주소·토큰·학습자 이름을 모두 입력해야 켤 수 있습니다.")
            self._write_enc("config.enc", cfg)
            return cfg

    def clear_config(self, purge_outbox: bool = True) -> None:
        with self._lock:
            (self.dir / "config.enc").unlink(missing_ok=True)
            if purge_outbox:
                (self.dir / "outbox.jsonl").unlink(missing_ok=True)

    def active(self) -> bool:
        c = self.config()
        return bool(c["enabled"] and c["consent"] and c["url"] and c["token"] and c["learner"])

    # ------------------------------------------------------------------ 상태
    def _state(self) -> dict[str, Any]:
        st = self._read_enc("state.enc", {})
        st.setdefault("applied", [])
        st.setdefault("cursor", {"a": 0, "p": 0})
        return st

    def status(self) -> dict[str, Any]:
        c, st = self.config(), self._state()
        return {"configured": bool(c["url"] and c["token"]), "enabled": bool(c["enabled"]), "consent": bool(c["consent"]),
                "learner": c["learner"], "device_name": c["device_name"], "profile_id": c["profile_id"],
                "url_set": bool(c["url"]), "token_set": bool(c["token"]),
                "url_hint": (c["url"][:38] + "…" + c["url"][-8:]) if len(c["url"]) > 50 else c["url"],
                "device_id": self.device_id, "pending": self.pending_count(),
                "last_sync": st.get("last_sync"), "last_error": st.get("last_error"),
                "last_push": st.get("last_push", 0), "last_pull": st.get("last_pull", 0),
                "retry_in": max(0, int(self.next_retry - time.time())), "schema": SCHEMA_VERSION,
                "never_sent": ["음성지문(voiceprint)", "원본 음성", "가사·인식 문장 원문"]}

    # ------------------------------------------------------------------ 보낼 기록 만들기
    def build_records(self, analysis_id: str, stage: str, score: float, counts: dict[str, int], task: str,
                      language: str, vocal: dict | None, per: float | None, units: list[dict] | None,
                      client: str) -> list[dict[str, Any]]:
        c = self.config()
        vocal = vocal or {}
        created = now_iso()
        base = {"schema": SCHEMA_VERSION, "learner": c["learner"], "device_id": self.device_id,
                "device_name": c["device_name"] or self.device_id, "client": client, "created_at": created}
        recs = [{**base, "kind": "analysis", "record_id": analysis_id, "stage": stage, "score": round(float(score), 2),
                 "error_count": int(sum(counts.values())), "initial_errors": int(counts.get("initial", 0)),
                 "medial_errors": int(counts.get("medial", 0)), "final_errors": int(counts.get("final", 0)),
                 "task": (task or "")[:20], "language": (language or "")[:8],
                 "median_hz": vocal.get("median_hz"), "range_semitones": vocal.get("range_semitones"),
                 "vibrato_rate_hz": vocal.get("vibrato_rate_hz"), "voiced_ratio": vocal.get("voiced_ratio"),
                 "per": None if per is None else round(float(per), 4)}]
        agg: dict[str, dict[str, Any]] = {}
        for u in units or []:
            st = u.get("status")
            if st not in {"ok", "alt_ok", "weak", "substituted", "missing"} or not u.get("symbol"):
                continue
            e = agg.setdefault(u["symbol"], {"n": 0, "err": 0, "score_sum": 0.0, "heard": {}})
            e["n"] += 1
            e["score_sum"] += float(u.get("score") or 0)
            if st in {"weak", "substituted", "missing"}:
                e["err"] += 1
                if u.get("heard_as"):
                    h = u["heard_as"].get("label")
                    if h:
                        e["heard"][h] = e["heard"].get(h, 0) + 1
        for sym, e in agg.items():
            recs.append({**base, "kind": "phoneme", "record_id": f"{analysis_id}:p:{sym}", "analysis_id": analysis_id,
                         "symbol": sym, "n": e["n"], "err": e["err"], "score_sum": round(e["score_sum"], 2),
                         "heard": json.dumps(e["heard"], ensure_ascii=False, sort_keys=True)})
        return recs

    # ------------------------------------------------------------------ 보낼 편지함(outbox)
    def _outbox(self) -> Path:
        return self.dir / "outbox.jsonl"

    def enqueue(self, records: list[dict[str, Any]]) -> int:
        if not records:
            return 0
        cipher = self._cipher()
        with self._lock, open(self._outbox(), "ab") as fh:
            for r in records:
                fh.write(cipher.encrypt(json.dumps(r, ensure_ascii=False).encode("utf-8")) + b"\n")
        return len(records)

    def _read_outbox(self) -> list[bytes]:
        p = self._outbox()
        if not p.exists():
            return []
        return [ln for ln in p.read_bytes().split(b"\n") if ln.strip()]

    def pending_count(self) -> int:
        with self._lock:
            return len(self._read_outbox())

    # ------------------------------------------------------------------ 통신
    def _post(self, payload: dict[str, Any], timeout: float = 45.0) -> dict[str, Any]:
        c = self.config()
        if not valid_script_url(c["url"]):
            raise SyncError("구글 Apps Script 주소가 올바르지 않습니다.")
        body = json.dumps({**payload, "token": c["token"], "schema": SCHEMA_VERSION}, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(c["url"], data=body, method="POST",
                                     headers={"Content-Type": "text/plain;charset=utf-8"})
        try:
            # Apps Script 는 POST 를 302 로 넘겨 결과를 돌려줍니다. urllib 이 자동으로 따라갑니다.
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                text = resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            raise SyncError(f"구글 응답 오류 {exc.code}") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise SyncError(f"인터넷/구글 연결 실패: {getattr(exc, 'reason', exc)}") from exc
        if text.lstrip().startswith("<"):
            raise SyncError("구글이 로그인 화면을 돌려줬습니다. 웹 앱 배포의 '액세스 권한'을 '모든 사용자'로 설정했는지 확인하세요.")
        try:
            data = json.loads(text)
        except ValueError as exc:
            raise SyncError("구글 응답을 해석하지 못했습니다.") from exc
        if not data.get("ok"):
            raise SyncError(str(data.get("error") or "구글 시트 스크립트가 오류를 돌려줬습니다."))
        return data

    def ping(self) -> dict[str, Any]:
        data = self._post({"action": "ping"}, timeout=30)
        sv = int(data.get("schema", 0) or 0)
        if sv != SCHEMA_VERSION:
            raise SyncError(f"Apps Script 코드 버전({sv})이 프로그램({SCHEMA_VERSION})과 다릅니다. 최신 Code.gs 로 다시 붙여넣고 새 버전으로 배포하세요.")
        return data

    def flush(self, max_batches: int = 50) -> int:
        """편지함의 기록을 구글 시트로 보냅니다. 성공한 만큼만 편지함에서 지웁니다(실패하면 그대로 남음)."""
        sent = 0
        cipher = self._cipher()
        for _ in range(max_batches):
            with self._lock:
                lines = self._read_outbox()[:BATCH]
            if not lines:
                break
            recs = []
            for ln in lines:
                try:
                    recs.append(json.loads(cipher.decrypt(ln).decode("utf-8")))
                except (InvalidToken, ValueError):
                    pass  # 손상된 줄은 버립니다
            if recs:
                self._post({"action": "push", "records": recs})
            with self._lock:
                rest = self._read_outbox()[len(lines):]
                tmp = self._outbox().with_suffix(".tmp")
                tmp.write_bytes(b"".join(x + b"\n" for x in rest))
                tmp.replace(self._outbox())
            sent += len(recs)
        return sent

    @staticmethod
    def _coerce(rec: dict[str, Any]) -> dict[str, Any]:
        out = dict(rec)
        for k in NUMERIC_FIELDS:
            if k in out:
                v = out[k]
                if v in ("", None):
                    out[k] = None
                else:
                    try:
                        f = float(v)
                        out[k] = int(f) if k in {"schema", "n", "err", "error_count", "initial_errors", "medial_errors", "final_errors"} else f
                    except (TypeError, ValueError):
                        out[k] = None
        return out

    def set_handlers(self, on_analysis: Callable[[dict], None] | None, on_phoneme: Callable[[dict], None] | None) -> None:
        self._handlers = (on_analysis, on_phoneme)

    def merge(self, records: list[dict[str, Any]]) -> dict[str, int]:
        """다른 기기가 쓴 기록을 내 공책에 합칩니다. 이미 반영한 것·내가 보낸 것·다른 학습자 것은 건너뜁니다."""
        c, st = self.config(), self._state()
        applied = set(st["applied"])
        counts = {"applied": 0, "skipped": 0, "errors": 0}
        on_a, on_p = self._handlers
        for raw in sorted(records, key=lambda r: str(r.get("created_at", ""))):
            r = self._coerce(raw)
            rid = r.get("record_id")
            if not rid or rid in applied or r.get("device_id") == self.device_id or r.get("learner") != c["learner"]:
                counts["skipped"] += 1
                continue
            handler = on_a if r.get("kind") == "analysis" else on_p if r.get("kind") == "phoneme" else None
            if handler is None:
                counts["skipped"] += 1
                continue
            try:
                handler(r)
                applied.add(rid)
                counts["applied"] += 1
            except Exception:
                counts["errors"] += 1
        st["applied"] = sorted(applied)
        self._write_enc("state.enc", st)
        return counts

    def pull(self, max_pages: int = 40) -> dict[str, int]:
        total = {"applied": 0, "skipped": 0, "errors": 0, "fetched": 0}
        c = self.config()
        if not c["profile_id"]:  # 내 기록을 합칠 프로필이 정해지기 전에는 가져오지 않음(커서도 그대로 유지)
            return total
        for _ in range(max_pages):
            st = self._state()
            data = self._post({"action": "pull", "learner": c["learner"], "since": st["cursor"], "limit": 300})
            recs = data.get("records", [])
            res = self.merge(recs)
            for k in res:
                total[k] += res[k]
            total["fetched"] += len(recs)
            st = self._state()
            if res["errors"] == 0:  # 오류가 있으면 커서를 올리지 않아 다음에 다시 시도
                st["cursor"] = data.get("cursor", st["cursor"])
                self._write_enc("state.enc", st)
            if not data.get("more") or res["errors"]:
                break
        return total

    def reset_cursor(self) -> None:
        st = self._state()
        st["cursor"] = {"a": 0, "p": 0}
        self._write_enc("state.enc", st)

    def sync_now(self, force: bool = False) -> dict[str, Any]:
        """보내기 → 가져오기 한 바퀴. 실패하면 점점 길게 쉬었다가(최대 15분) 다시 시도합니다."""
        if not self.active():
            return {"ok": False, "skipped": True, "reason": "동기화가 꺼져 있습니다."}
        if not force and time.time() < self.next_retry:
            return {"ok": False, "skipped": True, "reason": f"{int(self.next_retry - time.time())}초 후 재시도"}
        if not self._sync_lock.acquire(blocking=False):
            return {"ok": False, "skipped": True, "reason": "이미 동기화 중입니다."}
        try:
            sent = self.flush()
            pulled = self.pull()
            st = self._state()
            st.update({"last_sync": now_iso(), "last_error": None, "last_push": sent, "last_pull": pulled["applied"]})
            self._write_enc("state.enc", st)
            self.failures, self.next_retry = 0, 0.0
            return {"ok": True, "pushed": sent, "pulled": pulled}
        except SyncError as exc:
            self.failures += 1
            self.next_retry = time.time() + min(MAX_BACKOFF, 30 * 2 ** (self.failures - 1))
            st = self._state()
            st["last_error"] = {"at": now_iso(), "message": str(exc)}
            self._write_enc("state.enc", st)
            return {"ok": False, "error": str(exc), "pending": self.pending_count()}
        finally:
            self._sync_lock.release()

    # ------------------------------------------------------------------ 백그라운드 반복
    def start_background(self, interval: float = 60.0) -> threading.Thread:
        def loop() -> None:
            while True:
                time.sleep(interval)
                try:
                    if self.active():
                        self.sync_now()
                except Exception:  # 백그라운드는 절대 죽지 않게
                    pass
        t = threading.Thread(target=loop, name="sheets-sync", daemon=True)
        t.start()
        return t
