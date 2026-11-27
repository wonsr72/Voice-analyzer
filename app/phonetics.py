"""Acoustic comparison helpers. Scores are similarity indicators, not clinical phoneme judgments."""
from __future__ import annotations
import math
import re
import unicodedata
from typing import Any

# Unicode Hangul syllable decomposition (Unicode standard algorithm)
CHO = ["ㄱ","ㄲ","ㄴ","ㄷ","ㄸ","ㄹ","ㅁ","ㅂ","ㅃ","ㅅ","ㅆ","ㅇ","ㅈ","ㅉ","ㅊ","ㅋ","ㅌ","ㅍ","ㅎ"]
JUNG = ["ㅏ","ㅐ","ㅑ","ㅒ","ㅓ","ㅔ","ㅕ","ㅖ","ㅗ","ㅘ","ㅙ","ㅚ","ㅛ","ㅜ","ㅝ","ㅞ","ㅟ","ㅠ","ㅡ","ㅢ","ㅣ"]
JONG = ["","ㄱ","ㄲ","ㄳ","ㄴ","ㄵ","ㄶ","ㄷ","ㄹ","ㄺ","ㄻ","ㄼ","ㄽ","ㄾ","ㄿ","ㅀ","ㅁ","ㅂ","ㅄ","ㅅ","ㅆ","ㅇ","ㅈ","ㅊ","ㅋ","ㅌ","ㅍ","ㅎ"]

def decompose_hangul(ch: str):
    code = ord(ch)
    if 0xAC00 <= code <= 0xD7A3:
        n = code - 0xAC00
        return {"syllable": ch, "initial": CHO[n // 588], "medial": JUNG[(n % 588) // 28], "final": JONG[n % 28]}
    return {"syllable": ch, "initial": None, "medial": None, "final": None}

def text_units(text: str, language: str):
    # Korean Hangul syllables can be decomposed into onset/nucleus/coda.
    if language == "ko" or any("\uac00" <= c <= "\ud7a3" for c in text):
        return [decompose_hangul(c) for c in text if not c.isspace() and unicodedata.category(c).startswith("L")]
    # For other languages, expose grapheme-like letter units; a G2P/IPA model is a later plug-in.
    return [{"syllable": c, "initial": None, "medial": None, "final": None} for c in text if not c.isspace() and unicodedata.category(c).startswith("L")]

def audio_features(path: str, sr: int = 16000):
    import librosa
    import numpy as np
    y, _ = librosa.load(path, sr=sr, mono=True)
    if len(y) < int(sr * 0.15):
        raise ValueError("녹음 길이가 너무 짧습니다. 0.15초 이상의 음원을 사용하세요.")
    hop = 256
    mfcc = librosa.feature.mfcc(y=y, sr=sr, n_mfcc=13, hop_length=hop)
    mfcc = (mfcc - mfcc.mean(axis=1, keepdims=True)) / (mfcc.std(axis=1, keepdims=True) + 1e-6)
    rms = librosa.feature.rms(y=y, frame_length=1024, hop_length=hop)[0]
    centroid = librosa.feature.spectral_centroid(y=y, sr=sr, hop_length=hop)[0]
    # pyin can be expensive; YIN provides a practical pitch-track estimate for voiced frames.
    f0 = librosa.yin(y, fmin=65, fmax=1000, sr=sr, frame_length=2048, hop_length=hop)
    # Downsample feature frames before DTW to keep memory use practical for full songs.
    frame_step = 4
    return {"y": y, "sr": sr, "hop": hop * frame_step, "mfcc": mfcc[:, ::frame_step],
            "rms": rms[::frame_step], "centroid": centroid[::frame_step], "f0": f0[::frame_step],
            "duration": len(y) / sr}

def _cosine(a, b):
    import numpy as np
    den = float(np.linalg.norm(a) * np.linalg.norm(b))
    if den < 1e-9: return 0.0
    return max(0.0, min(100.0, (float(np.dot(a, b)) / den + 1.0) * 50.0))

def articulation_tips(unit: dict[str, Any]):
    tips = []
    ini, med, fin = unit.get("initial"), unit.get("medial"), unit.get("final")
    if ini:
        if ini in {"ㄲ", "ㄸ", "ㅃ", "ㅆ", "ㅉ"}:
            tips.append("된소리: 성대를 세게 누르기보다 구강의 긴장과 막힘을 분명히 한 뒤 짧고 선명하게 시작하세요.")
        elif ini in {"ㅋ", "ㅌ", "ㅍ", "ㅊ"}:
            tips.append("거센소리: 자음 시작에서 공기 흐름이 분명히 나오도록 하되 모음까지 바람이 과도하게 이어지지 않게 하세요.")
        elif ini == "ㄹ":
            tips.append("초성 ㄹ: 혀끝을 윗잇몸 뒤쪽에 가볍게 닿게 하고 빠르게 모음으로 연결하세요.")
        elif ini == "ㅅ" or ini == "ㅆ":
            tips.append("ㅅ 계열: 혀 앞쪽과 잇몸 사이의 좁은 틈으로 공기를 보내며 치찰음이 뭉개지지 않게 하세요.")
        elif ini == "ㅇ":
            tips.append("초성 ㅇ: 소리를 따로 내지 않고 모음으로 자연스럽게 시작하세요.")
        else:
            tips.append("초성 자음 뒤에 불필요한 모음을 붙이지 말고 자음에서 모음으로 바로 연결하세요.")
    if med:
        tips.append(f"중성 {med}: 입술 모양과 혀의 높이를 일정하게 유지하고, 노래에서는 모음의 공명 위치가 흔들리지 않도록 길게 유지하세요.")
    if fin:
        if fin in {"ㄱ", "ㄲ", "ㅋ", "ㄷ", "ㅅ", "ㅆ", "ㅈ", "ㅊ", "ㅌ", "ㅎ", "ㅂ", "ㅍ"}:
            tips.append("받침: 종성을 다음 음절처럼 풀어 발음하지 말고 음절 끝에서 짧게 닫으세요.")
        elif fin in {"ㄴ", "ㅁ", "ㅇ", "ㄹ"}:
            tips.append("받침: 비음·유음의 울림을 유지하되 모음이 덧붙지 않도록 음절 끝을 정리하세요.")
        else:
            tips.append("겹받침: 표준 발음과 노래의 연결 발음을 확인하고 받침이 과도하게 길어지지 않게 하세요.")
    return " ".join(tips) if tips else "해당 음절을 기준 음원과 번갈아 듣고 모음의 길이와 연결을 확인하세요."

def compare_audio_units(reference_path: str, user_path: str, target_text: str, language: str):
    """DTW-aligns acoustic frames, then summarizes approximate equal-duration text units."""
    import numpy as np
    import librosa
    ref = audio_features(reference_path)
    usr = audio_features(user_path)
    # MFCC DTW tolerates different tempo/duration. This is an acoustic path, not forced phoneme alignment.
    _, wp = librosa.sequence.dtw(X=ref["mfcc"], Y=usr["mfcc"], metric="cosine", subseq=False, backtrack=True)
    path = wp[::-1]
    units = text_units(target_text, language)
    if not units:
        return [], {"reference_duration": round(ref["duration"], 2), "user_duration": round(usr["duration"], 2)}
    n = len(units)
    results = []
    for idx, unit in enumerate(units):
        # Equal text-unit bins on the reference timeline, mapped to user frames by DTW.
        r0 = int(idx / n * ref["mfcc"].shape[1]); r1 = max(r0 + 1, int((idx + 1) / n * ref["mfcc"].shape[1]))
        pairs = [(int(a), int(b)) for a, b in path if r0 <= int(a) < r1]
        if pairs:
            uframes = [b for _, b in pairs]
            u0, u1 = max(0, min(uframes)), min(usr["mfcc"].shape[1], max(uframes) + 1)
        else:
            u0 = int(idx / n * usr["mfcc"].shape[1]); u1 = max(u0 + 1, int((idx + 1) / n * usr["mfcc"].shape[1]))
        rvec = np.mean(ref["mfcc"][:, r0:r1], axis=1)
        uvec = np.mean(usr["mfcc"][:, u0:u1], axis=1)
        similarity = round(_cosine(rvec, uvec))
        rf = ref["f0"][min(len(ref["f0"])-1, max(0, (r0+r1)//2))]
        uf = usr["f0"][min(len(usr["f0"])-1, max(0, (u0+u1)//2))]
        pitch_delta = round(float(uf-rf), 1) if np.isfinite(rf) and np.isfinite(uf) else None
        pitch_semitones = round(float(12.0 * math.log2(uf / rf)), 2) if np.isfinite(rf) and np.isfinite(uf) and rf > 0 and uf > 0 else None
        unit_result = dict(unit)
        unit_result.update({"index": idx + 1, "acoustic_similarity": similarity, "articulation_tip": articulation_tips(unit),
            "reference_start": round(r0 * ref["hop"] / ref["sr"], 2),
            "reference_end": round(r1 * ref["hop"] / ref["sr"], 2),
            "user_start": round(u0 * usr["hop"] / usr["sr"], 2),
            "user_end": round(u1 * usr["hop"] / usr["sr"], 2),
            "pitch_difference_hz": pitch_delta, "pitch_difference_semitones": pitch_semitones,
            "interpretation": "두 음향 구간의 유사도 참고값입니다. 발음 오류 확정값은 아닙니다."})
        results.append(unit_result)
    pitch_errors = []
    for a, b in path:
        if 0 <= int(a) < len(ref["f0"]) and 0 <= int(b) < len(usr["f0"]):
            rf, uf = ref["f0"][int(a)], usr["f0"][int(b)]
            if np.isfinite(rf) and np.isfinite(uf) and rf > 0 and uf > 0:
                pitch_errors.append(1200.0 * math.log2(float(uf) / float(rf)))
    pitch_comparison = None
    if pitch_errors:
        pe = np.asarray(pitch_errors)
        pitch_comparison = {"median_cents": round(float(np.median(pe)), 1),
                            "median_absolute_cents": round(float(np.median(np.abs(pe))), 1),
                            "within_50_cents_percent": round(float(np.mean(np.abs(pe) <= 50) * 100), 1),
                            "matched_voiced_frames": int(len(pe)),
                            "note": "DTW로 대응시킨 유성 프레임의 음높이 차이 참고값입니다. 조성 변경·화음·옥타브 오류가 있으면 해석에 주의하세요."}
    return results, {"reference_duration": round(ref["duration"], 2), "user_duration": round(usr["duration"], 2),
                    "alignment": "MFCC-DTW", "alignment_note": "음향 프레임 정렬이며 음소 강제정렬은 아닙니다.",
                    "pitch_comparison": pitch_comparison}
