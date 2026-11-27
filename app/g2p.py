"""Multilingual grapheme-to-phoneme transcription via local eSpeak CLI when present."""
from __future__ import annotations
import shutil, subprocess
from typing import Any

VOICE_MAP = {"ko":"ko", "en":"en-us", "it":"it", "de":"de", "fr":"fr-fr", "es":"es", "ja":"ja",
             "zh":"zh", "ru":"ru", "la":"la", "pt":"pt", "nl":"nl", "uk":"uk"}


def phonetic_transcription(text: str, language: str) -> dict[str, Any]:
    binary = shutil.which("espeak-ng") or shutil.which("espeak")
    if not binary:
        return {"available": False, "reason": "eSpeak/eSpeak-NG 실행 파일이 설치되지 않았습니다."}
    voice = VOICE_MAP.get(language)
    if not voice:
        return {"available": False, "reason": f"현재 언어 코드({language})의 발음기호 변환을 지원하지 않습니다."}
    try:
        proc = subprocess.run([binary, "-q", "--ipa=3", "-v", voice, text],
                              capture_output=True, text=True, timeout=15)
        if proc.returncode != 0:
            return {"available": False, "reason": (proc.stderr or "eSpeak 변환 실패")[:500]}
        ipa = proc.stdout.strip()
        return {"available": bool(ipa), "language": language, "voice": voice, "ipa": ipa,
                "engine": "eSpeak", "note": "IPA는 입력 문장의 사전식 발음 전사입니다. 녹음에서 실제 발음된 음소를 자동 검출한 결과가 아닙니다."}
    except Exception as exc:
        return {"available": False, "reason": f"{type(exc).__name__}: {exc}"}
