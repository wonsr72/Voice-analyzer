"""Singer-oriented pitch and vibrato descriptors (practice aids, not grading)."""
from __future__ import annotations
from typing import Any


def analyze_vocal(path: str) -> dict[str, Any]:
    import numpy as np
    import librosa
    y, sr = librosa.load(path, sr=22050, mono=True)
    if len(y) < sr // 2:
        return {"available": False, "reason": "분석 가능한 유성 구간이 너무 짧습니다."}
    f0, voiced, prob = librosa.pyin(y, fmin=65, fmax=1100, sr=sr,
                                   frame_length=2048, hop_length=256)
    valid = f0[np.isfinite(f0)]
    if len(valid) < 5:
        return {"available": False, "reason": "안정적으로 추정된 음높이 구간이 부족합니다."}
    times = librosa.times_like(f0, sr=sr, hop_length=256)
    cents = 1200.0 * np.log2(np.maximum(f0, 1e-6))
    cents_valid = cents[np.isfinite(cents)]
    # Vibrato is estimated from detrended, voiced pitch modulation in a broad 3–9 Hz band.
    vibrato_rate = None
    vibrato_depth = None
    if len(cents_valid) >= 40:
        series = cents.copy()
        mask = np.isfinite(series)
        x = np.arange(len(series))
        series[~mask] = np.interp(x[~mask], x[mask], series[mask])
        trend = np.convolve(series, np.ones(21) / 21, mode="same")
        mod = series - trend
        spec = np.abs(np.fft.rfft(mod * np.hanning(len(mod))))
        freqs = np.fft.rfftfreq(len(mod), d=256 / sr)
        band = (freqs >= 3.0) & (freqs <= 9.0)
        if band.any() and spec[band].max() > 0:
            vibrato_rate = round(float(freqs[band][np.argmax(spec[band])]), 2)
            vibrato_depth = round(float(np.percentile(mod[mask], 95) - np.percentile(mod[mask], 5)) / 2, 1)
    sample_idx = np.linspace(0, len(f0)-1, min(120, len(f0)), dtype=int)
    contour = [{"time": round(float(times[i]), 2),
                "hz": round(float(f0[i]), 1) if np.isfinite(f0[i]) else None}
               for i in sample_idx]
    return {"available": True, "median_hz": round(float(np.median(valid)), 1),
            "min_hz": round(float(np.percentile(valid, 5)), 1),
            "max_hz": round(float(np.percentile(valid, 95)), 1),
            "range_semitones": round(float(12 * np.log2(np.percentile(valid, 95) / np.percentile(valid, 5))), 2),
            "voiced_ratio": round(float(np.mean(np.isfinite(f0))) * 100, 1),
            "vibrato_rate_hz": vibrato_rate, "vibrato_depth_cents_approx": vibrato_depth,
            "contour": contour,
            "note": "F0·비브라토는 음향 기반 추정치입니다. 반주가 섞이거나 화음·강한 비브라토가 있으면 오차가 커질 수 있습니다."}
