"""사람 목소리 ↔ 주변 소리 분리 (비신경망 기본 + 선택적 목표 화자 필터).

비유: 시끄러운 식당에서 친구 목소리만 알아듣는 일을 두 단계로 합니다.
  1) '말소리 모양인가?'  : 에너지(소리 크기) + 조화성(성대 떨림의 규칙성) + 평탄도(잡음 같은 정도)로 프레임을 분류
  2) '내 목소리인가?'    : (선택) 등록된 음성지문과 구간별로 비교해 다른 사람 목소리 구간은 낮춤

한계(정직하게): 사람 말소리와 겹쳐 들리는 소음·반주는 이 단계만으로 완전히 지울 수 없습니다.
그 경우는 Demucs(노래 반주 분리)·noisereduce(정상 잡음 제거) 단계와 함께 쓰고, 결과의 snr_db 와 경고를 확인하세요.
"""
from __future__ import annotations

from typing import Any, Callable

import numpy as np

SR = 16000
FRAME, HOP = 512, 256  # 32ms / 16ms


def _frames(wave: np.ndarray) -> np.ndarray:
    if len(wave) < FRAME:
        wave = np.pad(wave, (0, FRAME - len(wave)))
    n = 1 + (len(wave) - FRAME) // HOP
    idx = np.arange(FRAME)[None, :] + HOP * np.arange(n)[:, None]
    return wave[idx]


def frame_features(wave: np.ndarray) -> dict[str, np.ndarray]:
    fr = _frames(np.asarray(wave, dtype=np.float32))
    win = np.hanning(FRAME).astype(np.float32)
    x = fr * win
    rms = np.sqrt(np.mean(fr ** 2, axis=1) + 1e-12)
    spec = np.abs(np.fft.rfft(x, axis=1)) + 1e-10
    flat = np.exp(np.mean(np.log(spec), axis=1)) / np.mean(spec, axis=1)  # 0=음정 뚜렷, 1=백색잡음
    # 조화성: 정규화 자기상관의 70~500Hz 구간 최대값
    ac = np.fft.irfft(np.abs(np.fft.rfft(x, n=FRAME * 2, axis=1)) ** 2, axis=1)[:, :FRAME]
    ac = ac / (ac[:, :1] + 1e-12)
    lo, hi = int(SR / 500), int(SR / 70)
    harm = ac[:, lo:hi].max(axis=1)
    return {"rms": rms, "flatness": flat, "harmonicity": harm}


def _smooth_mask(mask: np.ndarray, hang: int, min_len: int, max_gap: int) -> np.ndarray:
    m = mask.copy()
    # 짧은 틈 메우기
    i = 0
    while i < len(m):
        if not m[i]:
            j = i
            while j < len(m) and not m[j]:
                j += 1
            if 0 < i and j < len(m) and (j - i) <= max_gap:
                m[i:j] = True
            i = j
        else:
            i += 1
    # 행오버(무성 자음 보호)
    k = np.convolve(m.astype(np.int32), np.ones(2 * hang + 1, dtype=np.int32), mode="same") > 0
    # 너무 짧은 조각 제거
    i = 0
    while i < len(k):
        if k[i]:
            j = i
            while j < len(k) and k[j]:
                j += 1
            if (j - i) < min_len:
                k[i:j] = False
            i = j
        else:
            i += 1
    return k


def detect_voice(wave: np.ndarray) -> dict[str, Any]:
    f = frame_features(wave)
    rms = f["rms"]
    db = 20 * np.log10(rms + 1e-9)
    floor = float(np.percentile(db, 10))
    top = float(np.percentile(db, 95))
    dyn = top - floor
    thr_db = floor + max(6.0, 0.25 * dyn)
    loud = db > thr_db
    voiced = (f["harmonicity"] > 0.35) & (f["flatness"] < 0.35)
    fric = (f["flatness"] >= 0.35) & (db > floor + max(10.0, 0.5 * dyn))  # 'ㅅ' 같은 센소리
    mask = loud & (voiced | fric)
    if dyn < 8.0:  # 쉬는 구간이 없는 연속 소리: 상대 기준이 무의미하므로 절대 크기(-45dBFS)와 조화성만 사용
        mask = (db > -45.0) & voiced
    mask = _smooth_mask(mask, hang=6, min_len=6, max_gap=14)
    return {"mask": mask, "feat": f, "db": db, "floor_db": floor, "dynamic_range_db": round(dyn, 1)}


def _segments(mask: np.ndarray) -> list[tuple[int, int]]:
    out, i = [], 0
    while i < len(mask):
        if mask[i]:
            j = i
            while j < len(mask) and mask[j]:
                j += 1
            out.append((i, j))
            i = j
        else:
            i += 1
    return out


def isolate_voice(wave: np.ndarray, floor_gain: float = 0.08,
                  speaker_scorer: Callable[[np.ndarray], float] | None = None,
                  speaker_threshold: float | None = None) -> tuple[np.ndarray, dict[str, Any]]:
    """말소리 구간만 남기고 나머지를 낮춘다. speaker_scorer(segment)->거리(작을수록 같은 사람)."""
    wave = np.asarray(wave, dtype=np.float32)
    det = detect_voice(wave)
    mask, db = det["mask"], det["db"]
    segs = _segments(mask)
    segments: list[dict[str, Any]] = []
    keep = mask.copy()
    other = 0
    if speaker_scorer is not None and speaker_threshold is not None and segs:
        flags = []
        for a, b in segs:
            s0, s1 = a * HOP, min(len(wave), b * HOP + FRAME)
            if (s1 - s0) < SR * 0.6:
                flags.append(("unknown", None))
                continue
            d = float(speaker_scorer(wave[s0:s1]))
            flags.append(("target" if d <= speaker_threshold else "other", d))
        if all(f[0] == "other" for f in flags):  # 전부 '다른 사람'이면 기준이 잘못됐을 가능성 → 끄지 않고 경고
            flags = [("unknown", f[1]) for f in flags]
            det["speaker_warning"] = "모든 구간이 등록된 목소리와 다르게 판단되어 화자 필터를 적용하지 않았습니다."
        for (a, b), (who, d) in zip(segs, flags):
            if who == "other":
                keep[a:b] = False
                other += (b - a)
            segments.append({"start": round(a * HOP / SR, 2), "end": round((b * HOP + FRAME) / SR, 2),
                             "speaker": who, "distance": None if d is None else round(d, 3)})
    else:
        for a, b in segs:
            segments.append({"start": round(a * HOP / SR, 2), "end": round((b * HOP + FRAME) / SR, 2),
                             "speaker": "unknown", "distance": None})
    # 프레임 마스크 → 샘플 게인(부드러운 경계)
    gain_f = np.where(keep, 1.0, floor_gain).astype(np.float32)
    centers = np.arange(len(gain_f)) * HOP + FRAME // 2
    gain = np.interp(np.arange(len(wave)), centers, gain_f).astype(np.float32)
    ramp = np.ones(int(0.02 * SR), dtype=np.float32) / int(0.02 * SR)
    gain = np.convolve(gain, ramp, mode="same")
    out = wave * gain
    def _expand(m: np.ndarray) -> np.ndarray:
        e = np.repeat(m, HOP)[:len(wave)]
        if len(e) < len(wave):
            e = np.pad(e, (0, len(wave) - len(e)), constant_values=bool(m[-1]) if len(m) else False)
        return e
    v_idx, n_idx = _expand(mask), _expand(~mask)
    v_rms = float(np.sqrt(np.mean(wave[v_idx] ** 2) + 1e-12)) if v_idx.any() else 0.0
    n_rms = float(np.sqrt(np.mean(wave[n_idx] ** 2) + 1e-12)) if n_idx.any() else 0.0
    snr = round(float(20 * np.log10((v_rms + 1e-9) / (n_rms + 1e-9))), 1) if v_rms and n_rms else None
    total = len(mask) * HOP / SR
    voice_s = float(mask.sum()) * HOP / SR
    warnings = []
    if det.get("speaker_warning"):
        warnings.append(det["speaker_warning"])
    if voice_s < 0.5:
        warnings.append("말소리로 판단된 구간이 거의 없습니다. 음량이 너무 작거나 소음만 녹음되었을 수 있습니다.")
    if snr is not None and snr < 10:
        warnings.append(f"말소리와 주변 소리의 차이가 작습니다(약 {snr}dB). 조용한 곳에서 마이크를 가까이 두고 다시 녹음하면 정확도가 크게 올라갑니다.")
    if det["dynamic_range_db"] < 8:
        warnings.append("소리 크기 변화가 거의 없어 말소리와 소음을 구분하기 어렵습니다.")
    report = {
        "method": "energy_harmonicity_flatness_gate", "voice_seconds": round(voice_s, 2), "total_seconds": round(total, 2),
        "voice_ratio": round(voice_s / total, 3) if total else 0.0, "snr_db": snr,
        "noise_floor_db": round(det["floor_db"], 1), "segments": segments[:200],
        "other_speaker_seconds": round(other * HOP / SR, 2), "speaker_filter_applied": speaker_scorer is not None,
        "warnings": warnings,
    }
    return out, report
