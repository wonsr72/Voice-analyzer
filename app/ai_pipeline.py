"""AI 파이프라인: 목소리 분리 → 음성지문 확인/학습 → 음소 분석 → 발음 습관 학습.

main.py 의 기존 분석(ASR·자모 비교)과 별개로 동작하는 '선택 단계'입니다.
어떤 단계가 실패해도 기존 분석은 계속되도록 각 단계 결과를 dict 로 격리해 반환합니다.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from app import phoneme_engine, pronunciation_learning, voice_isolation, voiceprint_engine

SR = 16000


def load_wave16k(path: str | Path) -> np.ndarray:
    import librosa
    wave, _ = librosa.load(str(path), sr=SR, mono=True)
    wave = np.nan_to_num(np.asarray(wave, dtype=np.float32))
    peak = float(np.abs(wave).max()) if wave.size else 0.0
    return wave / peak * 0.9 if peak > 1e-6 else wave


def run(audio_path: str | Path, text: str, language: str, data_dir: Path, store: Path,
        profile_id: str | None = None, learn: bool = False, engine: phoneme_engine.PhonemeEngine | None = None) -> dict[str, Any]:
    result: dict[str, Any] = {"enabled": True}
    try:
        wave = load_wave16k(audio_path)
    except Exception as exc:
        return {"enabled": True, "error": f"오디오를 읽지 못했습니다: {type(exc).__name__}: {str(exc)[:120]}"}
    if wave.size < SR * 0.5:
        return {"enabled": True, "error": "녹음이 너무 짧습니다(0.5초 미만)."}

    vp = voiceprint_engine.VoiceprintEngine(store)
    scorer = thr = None
    if profile_id:
        scorer, thr = vp.segment_scorer(profile_id)

    # 1) 목소리 분리
    try:
        clean, iso = voice_isolation.isolate_voice(wave, speaker_scorer=scorer, speaker_threshold=thr)
        result["voice_isolation"] = iso
    except Exception as exc:
        clean = wave
        result["voice_isolation"] = {"error": f"{type(exc).__name__}: {str(exc)[:120]}"}

    # 2) 음성지문 확인 + 학습(동의·프로필이 있을 때만)
    if profile_id:
        try:
            result["voiceprint"] = vp.verify(profile_id, clean)
            if learn and result["voiceprint"].get("available") and result["voiceprint"].get("same_speaker"):
                result["voiceprint_learning"] = vp.learn(profile_id, clean)
        except Exception as exc:
            result["voiceprint"] = {"available": False, "note": f"{type(exc).__name__}: {str(exc)[:120]}"}

    # 3) 음소 분석 (말소리만 남긴 신호 사용)
    eng = engine or phoneme_engine.get_engine(data_dir, language)
    try:
        ph = eng.analyze(clean, text, language, observe=False)
    except Exception as exc:
        ph = {"available": False, "reason": f"음소 분석 중 오류: {type(exc).__name__}: {str(exc)[:160]}"}
    result["phoneme_analysis"] = ph

    # 4) 발음 습관 학습
    if profile_id and ph.get("available"):
        try:
            habit_hits = pronunciation_learning.annotate(store, profile_id, ph["units"])
            if learn:
                pronunciation_learning.record(store, profile_id, ph["units"])
            result["pronunciation_learning"] = {**pronunciation_learning.profile_summary(store, profile_id),
                                                "habitual_errors_in_this_take": habit_hits, "recorded": bool(learn)}
        except Exception as exc:
            result["pronunciation_learning"] = {"error": f"{type(exc).__name__}: {str(exc)[:120]}"}
    return result
