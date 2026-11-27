"""Conservative audio cleanup before ASR and pronunciation analysis.

This module deliberately keeps the source recording untouched.  All processing is
written to a separate PCM WAV file and quality metrics are returned for inspection.
"""
from __future__ import annotations

import os
import uuid
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf


def _quality_metrics(audio: np.ndarray, sr: int) -> dict[str, Any]:
    x = np.asarray(audio, dtype=np.float32)
    if x.ndim > 1:
        x = np.mean(x, axis=1)
    if not x.size:
        return {"duration_seconds": 0.0, "sample_rate": sr, "peak_dbfs": None,
                "rms_dbfs": None, "clipping_percent": 0.0, "estimated_snr_db": None,
                "voice_activity_percent": 0.0}
    eps = 1e-10
    peak = float(np.max(np.abs(x)))
    rms = float(np.sqrt(np.mean(x * x) + eps))
    frame = max(1, int(sr * 0.025))
    usable = x[: len(x) // frame * frame]
    if usable.size:
        frames = usable.reshape(-1, frame)
        frame_rms = np.sqrt(np.mean(frames * frames, axis=1) + eps)
        floor = float(np.percentile(frame_rms, 20))
        active_threshold = max(float(np.percentile(frame_rms, 65)) * 0.12, 10 ** (-48 / 20))
        active_pct = float(np.mean(frame_rms > active_threshold) * 100)
        snr = 20 * np.log10(max(float(np.percentile(frame_rms, 75)), eps) / max(floor, eps))
    else:
        active_pct, snr = 0.0, None
    return {
        "duration_seconds": round(len(x) / sr, 3),
        "sample_rate": int(sr),
        "peak_dbfs": round(20 * np.log10(max(peak, eps)), 2),
        "rms_dbfs": round(20 * np.log10(max(rms, eps)), 2),
        "clipping_percent": round(float(np.mean(np.abs(x) >= 0.999) * 100), 4),
        "estimated_snr_db": round(float(snr), 2) if snr is not None else None,
        "voice_activity_percent": round(active_pct, 1),
    }


def _load_mono(path: Path, target_sr: int = 48000) -> tuple[np.ndarray, int]:
    import librosa
    audio, sr = librosa.load(str(path), sr=target_sr, mono=True)
    if not np.isfinite(audio).all():
        audio = np.nan_to_num(audio, nan=0.0, posinf=0.0, neginf=0.0)
    return audio.astype(np.float32), target_sr


def _reduce_stationary_noise(audio: np.ndarray, sr: int, singing: bool) -> tuple[np.ndarray, dict[str, Any]]:
    """Apply gentle spectral noise reduction only when the recording looks noisy."""
    before = _quality_metrics(audio, sr)
    snr = before.get("estimated_snr_db")
    # Avoid needless processing on clean recordings; protect consonants and vibrato.
    if snr is not None and snr >= float(os.getenv("NOISE_REDUCTION_SKIP_SNR_DB", "25")):
        return audio, {"applied": False, "engine": "none", "reason": "추정 잡음 수준이 낮아 원본 음질을 보존했습니다."}
    try:
        import noisereduce as nr
        # Use a short low-energy region as a conservative noise profile.
        frame = max(1, int(sr * 0.5))
        chunks = [audio[i:i + frame] for i in range(0, len(audio), frame) if len(audio[i:i + frame]) > sr * 0.1]
        if len(chunks) < 2:
            noise_clip = audio[: min(len(audio), sr // 2)]
        else:
            chunks.sort(key=lambda c: float(np.mean(c * c)))
            noise_clip = np.concatenate(chunks[: max(1, min(3, len(chunks) // 4))])
        cleaned = nr.reduce_noise(
            y=audio, sr=sr, y_noise=noise_clip, stationary=True,
            prop_decrease=0.42 if singing else 0.62,
            n_fft=1024, hop_length=256,
        )
        cleaned = np.asarray(cleaned, dtype=np.float32)
        if cleaned.shape != audio.shape or not np.isfinite(cleaned).all():
            raise ValueError("노이즈 제거 결과의 길이 또는 수치가 올바르지 않습니다.")
        return cleaned, {"applied": True, "engine": "noisereduce", "strength": "gentle" if singing else "moderate",
                         "reason": "저에너지 구간을 잡음 프로파일로 사용한 스펙트럼 잡음 억제입니다."}
    except ImportError:
        return audio, {"applied": False, "engine": "none", "reason": "noisereduce가 설치되지 않아 잡음 제거를 건너뛰었습니다."}
    except Exception as exc:
        return audio, {"applied": False, "engine": "none", "reason": f"잡음 제거 실패, 원본 처리 신호 유지: {type(exc).__name__}: {exc}"}


def preprocess_audio(source: Path, output_dir: Path, singing: bool = True,
                     separated_path: Path | None = None) -> dict[str, Any]:
    """Create cleaned WAV. If a Demucs vocal stem is supplied, clean that stem."""
    source_for_processing = separated_path or source
    audio, sr = _load_mono(source_for_processing)
    before = _quality_metrics(audio, sr)
    cleaned, denoise = _reduce_stationary_noise(audio, sr, singing)
    output_dir.mkdir(parents=True, exist_ok=True)
    out = output_dir / f"clean_{uuid.uuid4().hex}.wav"
    sf.write(str(out), cleaned, sr, subtype="PCM_16")
    after = _quality_metrics(cleaned, sr)
    return {
        "path": str(out),
        "source": "demucs_vocal_stem" if separated_path else "original_recording",
        "denoise": denoise,
        "before": before,
        "after": after,
        "notes": [
            "원본 파일은 변경하지 않았습니다.",
            "SNR과 음성 활동률은 신호 기반 추정값이며 전문적인 청취 평가가 아닙니다.",
            "잡음 제거 과정에서 작은 자음이나 성악의 미세한 비브라토가 변형될 수 있으므로 원본과 비교해야 합니다.",
        ],
    }
