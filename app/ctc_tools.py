"""CTC 음향모델 출력(프레임별 확률)을 다루는 순수 numpy 도구.

- forced_align : 기대 음소열을 오디오 프레임에 비터비 정렬 → 음소별 시작/끝 시간
- score_segments: 음소별 발음 점수(GOP 계열) + '무엇으로 들렸는지'(heard_as)
- greedy_decode : 모델이 자유롭게 인식한 음소열
- edit_ops      : 기대열 vs 인식열 편집거리 정렬(치환/삭제/삽입)

PyTorch 없이도 동작하며, 합성 확률로 단위 테스트가 가능합니다.
"""
from __future__ import annotations

from typing import Any, Callable, Sequence

import numpy as np

NEG = -1e30


def log_softmax(logits: np.ndarray) -> np.ndarray:
    x = np.asarray(logits, dtype=np.float64)
    x = x - x.max(axis=-1, keepdims=True)
    return x - np.log(np.exp(x).sum(axis=-1, keepdims=True))


def greedy_decode(logp: np.ndarray, blank: int) -> list[dict[str, Any]]:
    """프레임별 argmax 후 반복/블랭크 제거. 각 토큰의 구간과 최대 확률 포함."""
    ids = logp.argmax(axis=1)
    out: list[dict[str, Any]] = []
    t, T = 0, len(ids)
    while t < T:
        k = int(ids[t])
        j = t
        while j + 1 < T and ids[j + 1] == k:
            j += 1
        if k != blank:
            out.append({"token": k, "start": t, "end": j + 1, "peak": float(np.exp(logp[t:j + 1, k].max()))})
        t = j + 1
    return out


def forced_align(logp: np.ndarray, tokens: Sequence[int], blank: int, max_cells: int = 150_000_000) -> list[dict[str, int]]:
    """CTC 비터비 강제정렬. 반환: 토큰마다 {'start','end'} 프레임 구간 (end 는 미포함)."""
    T, V = logp.shape
    N = len(tokens)
    if N == 0:
        return []
    S = 2 * N + 1
    if T < N:
        raise ValueError(f"오디오가 너무 짧습니다(프레임 {T} < 음소 {N}).")
    if T * S > max_cells:
        raise ValueError("오디오가 너무 깁니다. 구간을 나누어 분석하세요.")
    ext = np.full(S, blank, dtype=np.int64)
    ext[1::2] = np.asarray(tokens, dtype=np.int64)
    lp = logp[:, ext].astype(np.float32)           # (T, S)
    can_skip = np.zeros(S, dtype=bool)             # s-2 → s 전이 허용(같은 토큰 반복이 아닐 때)
    for s in range(3, S, 2):
        can_skip[s] = ext[s] != ext[s - 2]
    dp = np.full((T, S), NEG, dtype=np.float32)
    bp = np.zeros((T, S), dtype=np.int8)
    dp[0, 0] = lp[0, 0]
    if S > 1:
        dp[0, 1] = lp[0, 1]
    for t in range(1, T):
        prev = dp[t - 1]
        c0 = prev
        c1 = np.concatenate(([NEG], prev[:-1]))
        c2 = np.concatenate(([NEG, NEG], prev[:-2]))
        c2 = np.where(can_skip, c2, NEG)
        stack = np.stack((c0, c1, c2))
        arg = stack.argmax(axis=0)
        dp[t] = stack[arg, np.arange(S)] + lp[t]
        bp[t] = arg
    end_state = S - 1 if S == 1 or dp[T - 1, S - 1] >= dp[T - 1, S - 2] else S - 2
    if dp[T - 1, end_state] <= NEG / 2:
        raise ValueError("정렬 경로를 찾지 못했습니다(음소열이 오디오보다 길거나 모델 출력이 부적합).")
    path = np.zeros(T, dtype=np.int64)
    s = end_state
    for t in range(T - 1, -1, -1):
        path[t] = s
        s -= int(bp[t, s])
    segs: list[dict[str, int]] = []
    for k in range(N):
        frames = np.where(path == 2 * k + 1)[0]
        segs.append({"start": int(frames.min()), "end": int(frames.max()) + 1})
    return segs


def score_segments(logp: np.ndarray, tokens: Sequence[int], segs: Sequence[dict[str, int]], blank: int,
                   alts: Sequence[Sequence[int]] | None = None, margin: int = 1,
                   ok_threshold: float = 0.45, sub_threshold: float = 0.30) -> list[dict[str, Any]]:
    """음소별 점수. p_expected = 구간(±margin) 안 기대 음소의 최대 확률, 경쟁 음소 중 최대와 비교.

    status: ok(정확) / alt_ok(허용 발음) / weak(약함) / substituted(다른 소리로 들림) / missing(거의 안 들림)
    * 임계값은 일반 기본값이며, 개인 학습(pronunciation_learning)이 사용자별 기준으로 보정합니다.
    """
    T, V = logp.shape
    probs = np.exp(logp)
    rows: list[dict[str, Any]] = []
    for k, (tok, seg) in enumerate(zip(tokens, segs)):
        # 기대 음소는 ±margin 프레임까지 허용(정렬 경계 오차), 경쟁 음소는 '자기 구간 안'에서만 찾는다.
        # (경쟁 구간까지 넓히면 이웃 음소의 확률이 잡혀 '탈락'이 '치환'으로 오판됨)
        a, b = max(0, seg["start"] - margin), min(T, seg["end"] + margin)
        window = probs[a:b]
        inner = probs[seg["start"]:seg["end"]]
        p_exp = float(window[:, tok].max())
        comp = inner.max(axis=0).copy()
        comp[blank] = 0.0
        comp[tok] = 0.0
        alt_ids = [int(x) for x in (alts[k] if alts else []) if x is not None and x != tok]
        p_alt = max((float(window[:, x].max()) for x in alt_ids), default=0.0)
        for x in alt_ids:
            comp[x] = 0.0
        comp_id = int(comp.argmax())
        p_comp = float(comp[comp_id])
        neighbors = {int(tokens[j]) for j in (k - 1, k + 1) if 0 <= j < len(tokens)}
        if p_exp >= ok_threshold and p_exp >= p_comp:
            status = "ok"
        elif p_alt >= ok_threshold and p_alt >= p_comp:
            status = "alt_ok"
        elif comp_id in neighbors and p_exp < 0.12:
            status = "missing"          # 탈락한 음소가 이웃 음소 소리 위에 겹쳐 정렬된 경우(경쟁 음소=이웃)
        elif p_comp >= sub_threshold and p_comp > p_exp:
            status = "substituted"
        elif p_exp >= 0.12:
            status = "weak"
        else:
            status = "missing"
        best = max(p_exp, p_alt) if status in ("ok", "alt_ok") else p_exp
        rows.append({"index": k, "token": int(tok), "start_frame": seg["start"], "end_frame": seg["end"],
                     "p_expected": round(p_exp, 4), "p_alt": round(p_alt, 4), "p_competitor": round(p_comp, 4),
                     "heard_as": comp_id if (status in ("substituted", "weak") or (status == "missing" and comp_id not in neighbors))
                     and p_comp > 0.05 else None,
                     "score": int(round(100 * min(1.0, best))), "status": status})
    return rows


def edit_ops(ref: Sequence[Any], hyp: Sequence[Any],
             equal: Callable[[Any, Any], bool] | None = None) -> list[dict[str, Any]]:
    """기대열(ref)과 인식열(hyp)의 최소 편집 정렬. op: match/sub/del/ins."""
    eq = equal or (lambda a, b: a == b)
    n, m = len(ref), len(hyp)
    d = np.zeros((n + 1, m + 1), dtype=np.int32)
    d[:, 0] = np.arange(n + 1)
    d[0, :] = np.arange(m + 1)
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            cost = 0 if eq(ref[i - 1], hyp[j - 1]) else 1
            d[i, j] = min(d[i - 1, j] + 1, d[i, j - 1] + 1, d[i - 1, j - 1] + cost)
    ops: list[dict[str, Any]] = []
    i, j = n, m
    while i > 0 or j > 0:
        if i > 0 and j > 0 and d[i, j] == d[i - 1, j - 1] + (0 if eq(ref[i - 1], hyp[j - 1]) else 1):
            ops.append({"op": "match" if eq(ref[i - 1], hyp[j - 1]) else "sub", "ref": i - 1, "hyp": j - 1})
            i, j = i - 1, j - 1
        elif i > 0 and d[i, j] == d[i - 1, j] + 1:
            ops.append({"op": "del", "ref": i - 1, "hyp": None})
            i -= 1
        else:
            ops.append({"op": "ins", "ref": None, "hyp": j - 1})
            j -= 1
    ops.reverse()
    return ops


def phoneme_error_rate(ops: Sequence[dict[str, Any]], n_ref: int) -> float:
    errors = sum(1 for o in ops if o["op"] != "match")
    return round(errors / max(n_ref, 1), 4)
