"""Optional timestamp alignment adapters.

WhisperX provides word/character alignment where a language model is available.
This is deliberately NOT labelled phoneme forced alignment: a grapheme timestamp is
not a phoneme boundary, especially for Korean syllable blocks.
"""
from __future__ import annotations
from typing import Any


def whisperx_character_alignment(audio_path: str, text: str, language: str, device: str = "cpu") -> dict[str, Any]:
    try:
        import whisperx  # optional heavyweight dependency
    except Exception as exc:
        return {"available": False, "method": "unavailable", "reason": f"WhisperX 미설치: {type(exc).__name__}"}
    try:
        audio = whisperx.load_audio(audio_path)
        duration = len(audio) / 16000.0
        model_a, metadata = whisperx.load_align_model(language_code=language, device=device)
        segments = [{"start": 0.0, "end": duration, "text": text}]
        aligned = whisperx.align(segments, model_a, metadata, audio, device,
                                 return_char_alignments=True)
        chars = []
        for seg in aligned.get("segments", []):
            for item in seg.get("chars", []):
                if item.get("char") and item.get("start") is not None and item.get("end") is not None:
                    chars.append({"unit": item["char"], "start": round(float(item["start"]), 3),
                                  "end": round(float(item["end"]), 3), "score": item.get("score")})
        if not chars:
            for seg in aligned.get("segments", []):
                if seg.get("text") and seg.get("start") is not None and seg.get("end") is not None:
                    chars.append({"unit": seg["text"], "start": round(float(seg["start"]), 3),
                                  "end": round(float(seg["end"]), 3), "score": seg.get("score")})
        return {"available": bool(chars), "method": "whisperx_character_alignment",
                "units": chars, "note": "문자/단어 시간 정렬입니다. 음소 경계 강제정렬로 간주하지 마세요."}
    except Exception as exc:
        return {"available": False, "method": "whisperx_failed",
                "reason": f"정렬 모델 또는 해당 언어 미지원: {type(exc).__name__}: {exc}"}


def estimate_syllable_alignment(text: str, start: float, end: float) -> list[dict[str, Any]]:
    """Fallback equal-duration grapheme estimate; never presented as measured alignment."""
    import unicodedata
    units = [c for c in text if not c.isspace() and unicodedata.category(c).startswith("L")]
    if not units:
        return []
    duration = max(0.0, end - start)
    step = duration / len(units)
    return [{"unit": c, "start": round(start + i * step, 3),
             "end": round(start + (i + 1) * step, 3), "estimated": True} for i, c in enumerate(units)]
