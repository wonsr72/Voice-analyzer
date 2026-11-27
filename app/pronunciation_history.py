"""Encrypted, privacy-minimizing local pronunciation history (no audio/transcript storage)."""
from __future__ import annotations
import hashlib, hmac, json, sqlite3
from contextlib import contextmanager
from pathlib import Path
from datetime import datetime, timezone
from typing import Any
from cryptography.fernet import Fernet, InvalidToken


def _cipher(db_path: Path) -> Fernet:
    key_path = db_path.parent / "private" / "voiceprint.key"
    if not key_path.exists():
        raise RuntimeError("개인별 이력 암호화 키가 없습니다. 음성 프로필을 먼저 등록하세요.")
    return Fernet(key_path.read_bytes())


def _profile_token(db_path: Path, profile_id: str) -> str:
    key_path = db_path.parent / "private" / "voiceprint.key"
    if not key_path.exists():
        raise RuntimeError("개인별 이력 암호화 키가 없습니다.")
    key = key_path.read_bytes()
    return hmac.new(key, profile_id.encode("utf-8"), hashlib.sha256).hexdigest()


def connect(db_path: Path):
    db_path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db_path, timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    # WAL 모드는 -wal/-shm 보조 파일을 남겨 Windows 파일 잠금·클라우드 동기화(MYBOX 등) 문제를 일으키므로
    # 기본 저널(DELETE)을 사용합니다. 이력 DB 는 작아서 성능 차이가 없습니다.
    con.execute("PRAGMA journal_mode=DELETE")
    return con


@contextmanager
def session(db_path: Path):
    """연결을 '반드시 닫는' 컨텍스트 매니저.

    주의: sqlite3 의 `with sqlite3.connect() as con:` 은 커밋/롤백만 하고 연결을 닫지 않습니다.
    Windows 에서는 닫히지 않은 연결이 DB 파일을 계속 잡고 있어 삭제/이동/임시폴더 정리가
    WinError 32(다른 프로세스가 파일을 사용 중)로 실패합니다.
    """
    con = connect(db_path)
    try:
        with con:  # 성공 시 commit, 예외 시 rollback
            yield con
    finally:
        con.close()


def init_db(db_path: Path):
    with session(db_path) as con:
        con.execute('''CREATE TABLE IF NOT EXISTS encrypted_sessions(
          id INTEGER PRIMARY KEY AUTOINCREMENT, profile_token TEXT NOT NULL,
          payload_encrypted BLOB NOT NULL)''')
        con.execute("CREATE INDEX IF NOT EXISTS idx_encrypted_sessions_profile ON encrypted_sessions(profile_token)")


def add_session(db_path: Path, profile_id: str, stage: str, score: float,
                counts: dict[str, int], task: str, vocal: dict[str, Any] | None = None,
                created_at: str | None = None, source: str | None = None) -> dict[str, Any]:
    if stage not in {"baseline", "practice", "followup"}:
        stage = "practice"
    vocal = vocal or {}
    now = created_at or datetime.now(timezone.utc).isoformat()
    row = {"created_at": now, "stage": stage, "score": float(score),
           "error_count": int(sum(counts.values())), "initial_errors": int(counts.get("initial", 0)),
           "medial_errors": int(counts.get("medial", 0)), "final_errors": int(counts.get("final", 0)),
           "task": task, "median_hz": vocal.get("median_hz"), "range_semitones": vocal.get("range_semitones"),
           "vibrato_rate_hz": vocal.get("vibrato_rate_hz"),
           "vibrato_depth_cents": vocal.get("vibrato_depth_cents_approx"), "voiced_ratio": vocal.get("voiced_ratio")}
    if source:  # 다른 기기(구글 시트)에서 가져온 기록 표시
        row["source"] = source
    token = _profile_token(db_path, profile_id)
    encrypted = _cipher(db_path).encrypt(json.dumps(row, ensure_ascii=False).encode("utf-8"))
    with session(db_path) as con:
        cur = con.execute("INSERT INTO encrypted_sessions(profile_token,payload_encrypted) VALUES(?,?)", (token, encrypted))
        row_id = cur.lastrowid
    return {"id": row_id, "profile_id": profile_id, "created_at": now, "stage": stage,
            "score": float(score), "component_error_counts": counts, "task": task,
            "stored_data": "encrypted_aggregated_metrics_only"}


def get_history(db_path: Path, profile_id: str) -> list[dict[str, Any]]:
    token = _profile_token(db_path, profile_id)
    cipher = _cipher(db_path)
    with session(db_path) as con:
        rows = con.execute("SELECT id,payload_encrypted FROM encrypted_sessions WHERE profile_token=? ORDER BY id", (token,)).fetchall()
    output = []
    for row in rows:
        try:
            payload = json.loads(cipher.decrypt(row["payload_encrypted"]).decode("utf-8"))
            payload["id"] = row["id"]
            output.append(payload)
        except (InvalidToken, ValueError, UnicodeDecodeError):
            continue
    # 다른 기기 기록이 나중에 들어와도 '쓴 시간' 순서로 비교되게 정렬
    output.sort(key=lambda r: (str(r.get("created_at", "")), r["id"]))
    return output


def compare_progress(db_path: Path, profile_id: str) -> dict[str, Any]:
    rows = get_history(db_path, profile_id)
    if len(rows) < 2:
        return {"available": False, "sessions": rows, "note": "전후 비교를 위해 최소 2회의 분석 기록이 필요합니다."}
    baseline = next((r for r in rows if r["stage"] == "baseline"), rows[0])
    latest = next((r for r in reversed(rows) if r["stage"] == "followup"), rows[-1])
    vocal_keys = ("median_hz", "range_semitones", "vibrato_rate_hz", "vibrato_depth_cents", "voiced_ratio")
    return {"available": True, "baseline": baseline, "latest": latest,
            "score_change": round(latest["score"] - baseline["score"], 1),
            "error_change": latest["error_count"] - baseline["error_count"],
            "component_change": {k: latest[f"{k}_errors"] - baseline[f"{k}_errors"] for k in ("initial", "medial", "final")},
            "vocal_change": {k: (round(latest[k] - baseline[k], 2) if latest[k] is not None and baseline[k] is not None else None) for k in vocal_keys},
            "sessions": rows,
            "note": "점수·자모 오류는 음성인식 기반 참고 지표입니다. F0·음역·비브라토 변화는 녹음 조건과 곡의 음역·프레이징 차이에도 영향을 받습니다."}


def delete_profile_history(db_path: Path, profile_id: str) -> int:
    try:
        token = _profile_token(db_path, profile_id)
    except RuntimeError:
        return 0
    with session(db_path) as con:
        cur = con.execute("DELETE FROM encrypted_sessions WHERE profile_token=?", (token,))
        return cur.rowcount
