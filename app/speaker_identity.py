"""Opt-in speaker verification using SpeechBrain ECAPA-TDNN embeddings.

Embeddings are biometric templates. Raw enrollment audio is never retained by this module.
The similarity score is NOT a calibrated probability and must not be used as an access-control factor.
"""
from __future__ import annotations

import json
import os
import uuid
import base64
from cryptography.fernet import Fernet, InvalidToken
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

MODEL_SOURCE = os.getenv("SPEAKER_MODEL_SOURCE", "speechbrain/spkrec-ecapa-voxceleb")
_MIN_SECONDS = float(os.getenv("SPEAKER_MIN_SECONDS", "8"))
_encoder = None


def _load_encoder():
    global _encoder
    if _encoder is None:
        try:
            from speechbrain.inference.speaker import EncoderClassifier
        except ImportError as exc:
            raise RuntimeError(
                "음성지문 기능을 사용하려면 선택 패키지를 설치해야 합니다: "
                "pip install -r requirements-speaker.txt"
            ) from exc
        _encoder = EncoderClassifier.from_hparams(
            source=MODEL_SOURCE,
            savedir=str(Path(os.getenv("SPEAKER_MODEL_CACHE", "models/speaker_ecapa"))),
            run_opts={"device": os.getenv("SPEAKER_DEVICE", "cpu")},
        )
    return _encoder


def extract_embedding(audio_path: str | Path) -> tuple[np.ndarray, dict[str, Any]]:
    import librosa
    import torch

    signal, _ = librosa.load(str(audio_path), sr=16000, mono=True)
    signal = np.asarray(signal, dtype=np.float32)
    duration = len(signal) / 16000.0
    if duration < _MIN_SECONDS:
        raise ValueError(f"음성지문 등록에는 최소 {_MIN_SECONDS:.0f}초 이상의 음성이 필요합니다. 현재 {duration:.1f}초입니다.")
    if not np.isfinite(signal).all():
        signal = np.nan_to_num(signal)
    rms = float(np.sqrt(np.mean(signal * signal) + 1e-12))
    if rms < 0.002:
        raise ValueError("녹음 음량이 너무 작습니다. 마이크에 조금 더 가까이에서 다시 녹음해 주세요.")

    wav = torch.from_numpy(signal).unsqueeze(0)
    with torch.no_grad():
        vector = _load_encoder().encode_batch(wav).squeeze().detach().cpu().numpy().astype(np.float32)
    norm = float(np.linalg.norm(vector))
    if vector.ndim != 1 or not np.isfinite(vector).all() or norm <= 1e-8:
        raise ValueError("음성지문 특징을 안정적으로 추출하지 못했습니다. 다른 녹음으로 다시 시도해 주세요.")
    vector = vector / norm
    return vector, {"duration_seconds": round(duration, 2), "sample_rate": 16000, "rms": round(rms, 5),
                    "model": MODEL_SOURCE, "embedding_dimensions": int(vector.size)}


def _profile_path(store: Path, profile_id: str) -> Path:
    if not profile_id or any(c not in "0123456789abcdef-" for c in profile_id.lower()):
        raise ValueError("올바르지 않은 음성 프로필 ID입니다.")
    return store / f"{profile_id}.json"


def _cipher(store: Path) -> Fernet:
    """Encrypt biometric templates at rest; key is kept in the user's local data directory."""
    private = store.parent / "private"
    private.mkdir(parents=True, exist_ok=True)
    key_path = private / "voiceprint.key"
    if not key_path.exists():
        key_path.write_bytes(Fernet.generate_key())
        try:
            os.chmod(key_path, 0o600)
        except OSError:
            pass
    return Fernet(key_path.read_bytes())


def _encode_embedding(store: Path, vector: np.ndarray) -> str:
    raw = vector.astype(np.float32).tobytes()
    return _cipher(store).encrypt(raw).decode("ascii")


def _decode_embedding(store: Path, profile: dict[str, Any]) -> np.ndarray:
    # Backward compatibility for 0.9.0 unencrypted profiles; next save will encrypt.
    if "embedding_encrypted" in profile:
        try:
            raw = _cipher(store).decrypt(profile["embedding_encrypted"].encode("ascii"))
        except (InvalidToken, OSError, ValueError) as exc:
            raise ValueError("음성지문 암호화 키를 읽을 수 없습니다. 백업된 private/voiceprint.key가 필요합니다.") from exc
        return np.frombuffer(raw, dtype=np.float32).copy()
    return np.asarray(profile.get("embedding", []), dtype=np.float32)


def secure_existing_profiles(store: Path) -> dict[str, int]:
    """One-time migration of legacy plaintext embedding JSON files to encrypted templates."""
    migrated = 0
    failed = 0
    if not store.exists():
        return {"migrated": 0, "failed": 0}
    for path in store.glob("*.json"):
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
            if "embedding" not in record or "embedding_encrypted" in record:
                continue
            vector = np.asarray(record.pop("embedding"), dtype=np.float32)
            record["embedding_encrypted"] = _encode_embedding(store, vector)
            temp = path.with_suffix(".tmp")
            temp.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
            try:
                os.chmod(temp, 0o600)
            except OSError:
                pass
            temp.replace(path)
            migrated += 1
        except Exception:
            failed += 1
    return {"migrated": migrated, "failed": failed}


def create_profile(store: Path, name: str, audio_path: str | Path) -> dict[str, Any]:
    vector, audio_info = extract_embedding(audio_path)
    store.mkdir(parents=True, exist_ok=True)
    profile_id = uuid.uuid4().hex
    record = {
        "profile_id": profile_id,
        "name": name.strip()[:60],
        "created_at": datetime.now(timezone.utc).isoformat(),
        "model": MODEL_SOURCE,
        "embedding_encrypted": _encode_embedding(store, vector),
        "enrollment_audio": audio_info,
        "consent_recorded": True,
    }
    profile_path = _profile_path(store, profile_id)
    profile_path.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
    try:
        os.chmod(profile_path, 0o600)
    except OSError:
        pass
    return {k: v for k, v in record.items() if k not in {"embedding", "embedding_encrypted"}}


def create_practice_profile(store: Path, name: str) -> dict[str, Any]:
    """음성지문 없는 연습 프로필(교정 이력 전용). 암호화 키만 준비한다."""
    store.mkdir(parents=True, exist_ok=True)
    _cipher(store)  # 이력 암호화 키 생성
    profile_id = uuid.uuid4().hex
    record = {"profile_id": profile_id, "name": name.strip()[:60],
              "created_at": datetime.now(timezone.utc).isoformat(), "model": None,
              "has_voiceprint": False, "enrollment_audio": None, "consent_recorded": True}
    path = _profile_path(store, profile_id)
    path.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return {k: v for k, v in record.items()}


def list_profiles(store: Path) -> list[dict[str, Any]]:
    if not store.exists():
        return []
    rows = []
    for path in sorted(store.glob("*.json")):
        try:
            item = json.loads(path.read_text(encoding="utf-8"))
            row = {k: item.get(k) for k in ("profile_id", "name", "created_at", "model", "enrollment_audio")}
            row["has_voiceprint"] = bool(item.get("embedding_encrypted") or item.get("embedding"))
            rows.append(row)
        except (OSError, ValueError):
            continue
    return rows


def delete_profile(store: Path, profile_id: str) -> bool:
    path = _profile_path(store, profile_id)
    if not path.exists():
        return False
    path.unlink()
    # Remove the local encryption key when the last biometric template is removed.
    if not list(store.glob("*.json")):
        key_path = store.parent / "private" / "voiceprint.key"
        key_path.unlink(missing_ok=True)
    return True


def compare_to_profile(store: Path, profile_id: str, audio_path: str | Path) -> dict[str, Any]:
    path = _profile_path(store, profile_id)
    if not path.exists():
        raise FileNotFoundError("선택한 음성 프로필을 찾을 수 없습니다.")
    profile = json.loads(path.read_text(encoding="utf-8"))
    if not (profile.get("embedding_encrypted") or profile.get("embedding")):
        raise ValueError("이 프로필은 음성지문 없이 만든 연습 프로필입니다.")
    current, info = extract_embedding(audio_path)
    enrolled = _decode_embedding(store, profile)
    if current.shape != enrolled.shape:
        raise ValueError("등록된 음성지문과 현재 모델의 특징 차원이 다릅니다. 프로필을 다시 등록해 주세요.")
    similarity = float(np.dot(current, enrolled) / (np.linalg.norm(current) * np.linalg.norm(enrolled) + 1e-12))
    return {
        "available": True,
        "profile_id": profile_id,
        "profile_name": profile.get("name", ""),
        "cosine_similarity": round(similarity, 4),
        "score_kind": "cosine_similarity_not_probability",
        "current_audio": info,
        "note": "코사인 유사도는 화자 비교 참고값이며 동일인 확률이나 확정 판정이 아닙니다. 노래·반주·잡음·마이크·음역 차이로 점수가 달라질 수 있습니다.",
    }
