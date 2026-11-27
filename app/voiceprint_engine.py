"""음성지문 학습 엔진 (설치 없이 항상 동작하는 'lite' 방식 + 선택적 ECAPA).

비유: 친구 얼굴을 여러 번 볼수록 '이 사람은 보통 이렇게 생겼다'는 평균과 '얼마나 달라 보일 수 있는지'(흔들림)를 알게 됩니다.
 - 평균(centroid)  : 여러 번 녹음한 목소리 특징의 평균
 - 흔들림(spread)  : 같은 사람인데도 매번 달라지는 정도 → 합격선(threshold)을 사람별로 스스로 보정
 - 학습(learn)     : '같은 사람'으로 확인된 새 녹음만 평균·흔들림에 섞어 넣음(엉뚱한 목소리가 섞여 망가지는 것을 방지)

특징: MFCC(20)+Δ의 평균·표준편차 + 음높이(F0) 통계 + 스펙트럼 대비. 2초 창 단위로 추출해 창마다 통계를 쌓습니다.
한계: ECAPA 같은 딥러닝 화자 모델보다 정확도가 낮습니다(감기·노래·마이크 변경에 민감). ECAPA 설치 시 그쪽을 병행 사용하세요.
저장: Fernet 암호화(기존 voiceprint.key 공유). 원본 음성은 저장하지 않습니다.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from app import speaker_identity

SR = 16000
WIN, HOPW = int(2.0 * SR), int(1.0 * SR)
MIN_LEARN_SECONDS = 3.0


def embed_windows(wave: np.ndarray) -> np.ndarray:
    """(N, D) 창별 특징. 너무 짧으면 1개 창."""
    import librosa
    wave = np.asarray(wave, dtype=np.float32)
    if len(wave) < int(0.5 * SR):
        return np.zeros((0, 0), dtype=np.float32)
    starts = list(range(0, max(1, len(wave) - WIN + 1), HOPW)) or [0]
    rows = []
    for s in starts:
        seg = wave[s:s + WIN]
        if len(seg) < int(0.5 * SR) or float(np.sqrt(np.mean(seg ** 2))) < 1e-4:
            continue
        mf = librosa.feature.mfcc(y=seg, sr=SR, n_mfcc=20, n_fft=512, hop_length=160)
        d1 = librosa.feature.delta(mf, order=1, width=5) if mf.shape[1] >= 5 else np.zeros_like(mf)
        cen = librosa.feature.spectral_centroid(y=seg, sr=SR, n_fft=512, hop_length=160)
        con = librosa.feature.spectral_contrast(y=seg, sr=SR, n_fft=512, hop_length=160, n_bands=4, fmin=100)
        try:
            f0 = librosa.yin(seg, fmin=70, fmax=500, sr=SR, frame_length=1024, hop_length=320)
            f0 = np.log(f0[np.isfinite(f0)] + 1e-6)
            f0s = np.array([f0.mean(), f0.std()]) if f0.size else np.zeros(2)
        except Exception:
            f0s = np.zeros(2)
        v = np.concatenate([mf.mean(1), mf.std(1), d1.std(1), [cen.mean() / 1000, cen.std() / 1000],
                            con.mean(1), f0s])
        if np.isfinite(v).all():
            rows.append(v.astype(np.float32))
    return np.stack(rows) if rows else np.zeros((0, 0), dtype=np.float32)


def _prior_sigma(dim: int) -> np.ndarray:
    """특징 종류별 '사람 사이 일반적인 폭'(경험적 기본값). MFCC평균20, MFCC표준편차20, Δ표준편차20, 중심주파수2, 대비5, F0 2."""
    base = np.concatenate([np.full(20, 4.0), np.full(20, 2.0), np.full(20, 0.8), np.full(2, 0.3),
                           np.full(5, 2.0), np.array([0.15, 0.1])])
    return base if len(base) == dim else np.full(dim, float(np.median(base)))


class LiteTemplate:
    """Welford 방식 누적 평균/분산 + 거리 분포(자동 합격선)."""

    def __init__(self) -> None:
        self.n = 0
        self.mean: np.ndarray | None = None
        self.m2: np.ndarray | None = None
        self.d_n, self.d_mean, self.d_m2 = 0, 0.0, 0.0
        self.sessions = 0
        self.updated_at = ""

    # --- 통계
    def sigma(self) -> np.ndarray:
        """같은 사람 안의 흔들림 + 사전 지식(prior). 녹음이 적어 흔들림이 0에 가깝게 추정돼도 거리가 폭주하지 않게 한다."""
        assert self.m2 is not None
        var = self.m2 / max(self.n - 1, 1)
        prior = _prior_sigma(len(var))
        return np.sqrt(var + (0.5 * prior) ** 2)

    def distance(self, x: np.ndarray) -> np.ndarray:
        assert self.mean is not None
        z = (np.atleast_2d(x) - self.mean) / self.sigma()
        return np.sqrt(np.mean(z ** 2, axis=1))

    def add(self, rows: np.ndarray) -> None:
        for x in rows:
            if self.mean is None:
                self.mean, self.m2 = x.copy(), np.zeros_like(x)
                self.n = 1
                continue
            self.n += 1
            delta = x - self.mean
            self.mean = self.mean + delta / self.n
            self.m2 = self.m2 + delta * (x - self.mean)
        self.updated_at = datetime.now(timezone.utc).isoformat()

    def add_distances(self, ds: np.ndarray) -> None:
        for d in np.asarray(ds, dtype=np.float64).tolist():
            self.d_n += 1
            delta = d - self.d_mean
            self.d_mean += delta / self.d_n
            self.d_m2 += delta * (d - self.d_mean)

    def threshold(self) -> float:
        """같은 사람 합격선 = 평균 거리 + 2.5×표준편차 (보정 데이터가 적으면 보수적 기본값)."""
        if self.d_n >= 6:
            sd = (self.d_m2 / max(self.d_n - 1, 1)) ** 0.5
            return float(max(1.6, self.d_mean + 2.5 * sd + 0.3))
        return 2.2

    def to_dict(self) -> dict[str, Any]:
        return {"n": self.n, "mean": None if self.mean is None else self.mean.tolist(),
                "m2": None if self.m2 is None else self.m2.tolist(), "d_n": int(self.d_n), "d_mean": float(self.d_mean),
                "d_m2": float(self.d_m2), "sessions": self.sessions, "updated_at": self.updated_at}

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "LiteTemplate":
        t = cls()
        t.n, t.d_n, t.d_mean, t.d_m2 = int(d["n"]), int(d["d_n"]), float(d["d_mean"]), float(d["d_m2"])
        t.sessions, t.updated_at = int(d.get("sessions", 0)), d.get("updated_at", "")
        if d.get("mean") is not None:
            t.mean, t.m2 = np.asarray(d["mean"], dtype=np.float64), np.asarray(d["m2"], dtype=np.float64)
        return t


class VoiceprintEngine:
    def __init__(self, store: Path):
        self.store = Path(store)

    def _path(self, profile_id: str) -> Path:
        pid = "".join(ch for ch in profile_id if ch.isalnum())
        return self.store / f"{pid}.lite.enc"

    def load(self, profile_id: str) -> LiteTemplate | None:
        p = self._path(profile_id)
        if not p.exists():
            return None
        try:
            raw = speaker_identity._cipher(self.store).decrypt(p.read_bytes())
            return LiteTemplate.from_dict(json.loads(raw.decode("utf-8")))
        except Exception:
            return None

    def _save(self, profile_id: str, t: LiteTemplate) -> None:
        self.store.mkdir(parents=True, exist_ok=True)
        data = json.dumps(t.to_dict()).encode("utf-8")
        p = self._path(profile_id)
        tmp = p.with_suffix(".tmp")
        tmp.write_bytes(speaker_identity._cipher(self.store).encrypt(data))
        tmp.replace(p)
        try:
            os.chmod(p, 0o600)
        except OSError:
            pass

    def delete(self, profile_id: str) -> None:
        self._path(profile_id).unlink(missing_ok=True)

    # --- 등록·학습·확인
    def enroll(self, profile_id: str, wave: np.ndarray) -> dict[str, Any]:
        rows = embed_windows(wave)
        if len(rows) < 3:
            raise ValueError("음성지문 학습에는 말소리가 약 4초 이상 필요합니다. 더 길게 녹음해 주세요.")
        t = self.load(profile_id) or LiteTemplate()
        if t.mean is not None:  # 이미 학습된 경우: '새 녹음이 평균에서 얼마나 떨어지는가'(표본 밖 거리)로 합격선을 보정
            t.add_distances(t.distance(rows))
        t.add(rows)
        t.sessions += 1
        self._save(profile_id, t)
        return self.summary(profile_id, t)

    def verify(self, profile_id: str, wave: np.ndarray) -> dict[str, Any]:
        t = self.load(profile_id)
        if t is None or t.mean is None:
            return {"available": False, "note": "이 프로필에는 학습된 음성지문(lite)이 없습니다."}
        rows = embed_windows(wave)
        if len(rows) == 0:
            return {"available": False, "note": "음성이 너무 짧거나 작아 비교할 수 없습니다."}
        d = t.distance(rows)
        thr = t.threshold()
        med = float(np.median(d))
        score = float(100 * np.exp(-np.log(2) * (med / thr) ** 2))
        return {"available": True, "method": "lite_mfcc_mahalanobis", "distance": round(med, 3), "threshold": round(thr, 3),
                "same_speaker": bool(med <= thr), "match_score": round(score, 1),
                "windows": int(len(rows)), "windows_matching": int((d <= thr).sum()),
                "confidence": "높음" if t.n >= 30 else ("보통" if t.n >= 10 else "낮음(학습 데이터 부족)"),
                "note": "참고용 점수입니다. 동일인 확률이나 본인 확인 수단이 아닙니다."}

    def learn(self, profile_id: str, wave: np.ndarray) -> dict[str, Any]:
        """검증을 통과한 녹음만 학습에 반영한다(오염 방지). 첫 등록은 enroll() 사용."""
        t = self.load(profile_id)
        if t is None or t.mean is None:
            return {"learned": False, "reason": "먼저 음성지문을 등록(학습)해야 합니다."}
        rows = embed_windows(wave)
        if len(rows) == 0 or len(rows) * 1.0 < MIN_LEARN_SECONDS - 1:
            return {"learned": False, "reason": "학습에 쓰기에는 음성이 너무 짧습니다."}
        d = t.distance(rows)
        thr = t.threshold()
        ok = d <= thr * 1.15
        if ok.mean() < 0.6:
            return {"learned": False, "reason": "등록된 목소리와 달라 학습에 반영하지 않았습니다(다른 사람 목소리·심한 잡음 방지).",
                    "median_distance": round(float(np.median(d)), 3), "threshold": round(thr, 3)}
        t.add_distances(d[ok])  # 합쳐 넣기 전 거리(표본 밖) → 합격선이 편향되지 않음
        t.add(rows[ok])
        t.sessions += 1
        self._save(profile_id, t)
        return {"learned": True, "added_windows": int(ok.sum()), **self.summary(profile_id, t)}

    def segment_scorer(self, profile_id: str):
        t = self.load(profile_id)
        if t is None or t.mean is None:
            return None, None

        def score(seg: np.ndarray) -> float:
            rows = embed_windows(seg)
            return float(np.median(t.distance(rows))) if len(rows) else 99.0
        return score, t.threshold() * 1.3

    def summary(self, profile_id: str, t: LiteTemplate | None = None) -> dict[str, Any]:
        t = t or self.load(profile_id)
        if t is None:
            return {"trained": False}
        return {"trained": True, "windows_learned": t.n, "sessions": t.sessions, "threshold": round(t.threshold(), 3),
                "updated_at": t.updated_at,
                "stage": "충분" if t.n >= 30 else ("학습 중" if t.n >= 10 else "초기(몇 번 더 녹음하면 정확해집니다)")}
