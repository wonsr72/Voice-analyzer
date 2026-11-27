"""발음 학습 엔진 — 사용자별 '음소 습관'을 누적 학습합니다.

비유: 선생님이 학생의 받아쓰기를 매번 채점하며 '이 학생은 ㄹ을 자주 ㄴ으로 쓰네' 하고 공책에 적어 두는 것.
 - 음소마다 맞은 횟수/틀린 횟수와 '무엇으로 들렸는지'를 기록
 - 베이지안(Beta) 평활: 관찰이 적을 때 우연에 휘둘리지 않도록 보수적으로 추정 (예: 1번 틀렸다고 '약점'이라 하지 않음)
 - 다음 분석에서 '습관적 오류'(반복되는 약점)와 '이번에만 틀린 것'을 구분해 표시

신경망 미세조정(fine-tuning)이 아니라 통계적 적응 학습입니다. 데이터가 쌓일수록 개인화가 정확해집니다.
저장: Fernet 암호화 JSON (음성지문 키 공유). 원본 음성은 저장하지 않고 음소별 집계만 저장합니다.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app import speaker_identity

PRIOR_A, PRIOR_B = 1.0, 4.0     # 사전 믿음: 오류율 약 20% (관찰이 쌓이면 자료가 지배)
MIN_OBS = 4                      # 이 횟수 미만이면 '판단 보류'
HABIT_RATE = 0.40                # 평활 오류율이 이 이상이면 습관적 약점
ERR = {"substituted", "missing", "weak"}


def _path(store: Path, profile_id: str) -> Path:
    pid = "".join(ch for ch in profile_id if ch.isalnum())
    return Path(store) / f"{pid}.phon.enc"


def load(store: Path, profile_id: str) -> dict[str, Any]:
    p = _path(store, profile_id)
    if not p.exists():
        return {"sessions": 0, "phonemes": {}, "updated_at": ""}
    try:
        raw = speaker_identity._cipher(Path(store)).decrypt(p.read_bytes())
        return json.loads(raw.decode("utf-8"))
    except Exception:
        return {"sessions": 0, "phonemes": {}, "updated_at": "", "load_error": True}


def _save(store: Path, profile_id: str, data: dict[str, Any]) -> None:
    Path(store).mkdir(parents=True, exist_ok=True)
    p = _path(store, profile_id)
    tmp = p.with_suffix(".tmp")
    tmp.write_bytes(speaker_identity._cipher(Path(store)).encrypt(json.dumps(data, ensure_ascii=False).encode("utf-8")))
    tmp.replace(p)
    try:
        os.chmod(p, 0o600)
    except OSError:
        pass


def smoothed_error_rate(n: int, err: int) -> float:
    return (PRIOR_A + err) / (PRIOR_A + PRIOR_B + n)


def record(store: Path, profile_id: str, units: list[dict[str, Any]]) -> dict[str, Any]:
    """분석 결과(units)를 누적. status 가 ok/alt_ok/weak/substituted/missing 인 단위만 사용."""
    data = load(store, profile_id)
    ph = data.setdefault("phonemes", {})
    used = 0
    for u in units:
        st = u.get("status")
        if st not in ERR | {"ok", "alt_ok"}:
            continue
        e = ph.setdefault(u["symbol"], {"n": 0, "err": 0, "score_sum": 0.0, "heard": {}, "recent": []})
        e["n"] += 1
        e["score_sum"] += float(u.get("score") or 0)
        is_err = st in ERR
        e["err"] += int(is_err)
        if is_err and u.get("heard_as"):
            h = u["heard_as"]["label"]
            e["heard"][h] = e["heard"].get(h, 0) + 1
        e["recent"] = (e["recent"] + [int(is_err)])[-12:]
        used += 1
    data["sessions"] = int(data.get("sessions", 0)) + 1
    data["updated_at"] = datetime.now(timezone.utc).isoformat()
    _save(store, profile_id, data)
    return {"recorded_units": used, "sessions": data["sessions"]}


def apply_counts(store: Path, profile_id: str, symbol: str, n: int, err: int, score_sum: float = 0.0,
                 heard: dict[str, int] | None = None, analysis_id: str | None = None) -> None:
    """다른 기기(구글 시트)에서 가져온 음소별 집계를 더합니다. (호출하는 쪽이 record_id 로 '한 번만' 보장)
    analysis_id 가 새로운 값이면 학습 횟수(sessions)도 1 올립니다."""
    data = load(store, profile_id)
    e = data.setdefault("phonemes", {}).setdefault(symbol, {"n": 0, "err": 0, "score_sum": 0.0, "heard": {}, "recent": []})
    e["n"] += int(n)
    e["err"] += int(err)
    e["score_sum"] += float(score_sum or 0)
    for k, v in (heard or {}).items():
        e["heard"][k] = e["heard"].get(k, 0) + int(v)
    if analysis_id:
        seen = data.setdefault("synced_analyses", [])
        if analysis_id not in seen:
            seen.append(analysis_id)
            data["synced_analyses"] = seen[-500:]
            data["sessions"] = int(data.get("sessions", 0)) + 1
    data["updated_at"] = datetime.now(timezone.utc).isoformat()
    _save(store, profile_id, data)


def profile_summary(store: Path, profile_id: str, top: int = 8) -> dict[str, Any]:
    data = load(store, profile_id)
    rows = []
    for sym, e in data.get("phonemes", {}).items():
        n, err = e["n"], e["err"]
        rate = smoothed_error_rate(n, err)
        recent = e.get("recent", [])
        half = len(recent) // 2
        trend = None
        if len(recent) >= 8:
            old, new = sum(recent[:half]) / half, sum(recent[half:]) / (len(recent) - half)
            trend = "좋아지는 중" if new < old - 0.15 else ("나빠지는 중" if new > old + 0.15 else "비슷함")
        heard = sorted(e.get("heard", {}).items(), key=lambda kv: -kv[1])[:3]
        rows.append({"symbol": sym, "observations": n, "errors": err, "error_rate": round(rate, 3),
                     "mean_score": round(e["score_sum"] / n, 1) if n else None, "trend": trend,
                     "often_heard_as": [{"label": k, "count": v} for k, v in heard],
                     "habitual": bool(n >= MIN_OBS and rate >= HABIT_RATE)})
    enough = [r for r in rows if r["observations"] >= MIN_OBS]
    weak = sorted([r for r in enough if r["habitual"]], key=lambda r: -r["error_rate"])[:top]
    strong = sorted([r for r in enough if r["error_rate"] < 0.15], key=lambda r: r["error_rate"])[:top]
    return {"sessions": data.get("sessions", 0), "phonemes_tracked": len(rows), "weak_habits": weak, "strengths": strong,
            "stage": "개인화 충분" if data.get("sessions", 0) >= 10 else ("학습 중" if data.get("sessions", 0) >= 3 else "초기(분석을 몇 번 더 하면 습관이 보입니다)"),
            "updated_at": data.get("updated_at", "")}


def annotate(store: Path, profile_id: str, units: list[dict[str, Any]]) -> int:
    """현재 분석의 오류 음소에 '이전부터 반복되는 습관인지' 표시를 붙인다(기록 전에 호출)."""
    data = load(store, profile_id)
    ph = data.get("phonemes", {})
    n = 0
    for u in units:
        e = ph.get(u["symbol"])
        if not e:
            continue
        rate = smoothed_error_rate(e["n"], e["err"])
        u["personal"] = {"history_observations": e["n"], "history_error_rate": round(rate, 3),
                         "habitual": bool(e["n"] >= MIN_OBS and rate >= HABIT_RATE)}
        if u.get("status") in ERR and u["personal"]["habitual"]:
            n += 1
    return n


def reset(store: Path, profile_id: str) -> bool:
    p = _path(store, profile_id)
    existed = p.exists()
    p.unlink(missing_ok=True)
    return existed
