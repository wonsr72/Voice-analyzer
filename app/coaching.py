"""Transparent rule-based coaching plus opt-in OpenAI-compatible feedback."""
from __future__ import annotations
import json, os, urllib.request
from typing import Any
from app.phonetics import decompose_hangul, articulation_tips


def local_coaching(target: str, recognized: str, rows: list[dict[str, Any]], vocal: dict[str, Any] | None = None):
    advice = []
    for row in rows:
        if row.get("status") == "match":
            continue
        ref = row.get("reference", "")
        if ref:
            for ch in ref:
                if "\uac00" <= ch <= "\ud7a3":
                    unit = decompose_hangul(ch)
                    advice.append({"target": ch, "type": row.get("status"),
                                   "advice": articulation_tips(unit),
                                   "basis": "가사와 음성인식 결과의 차이에 따른 연습 후보"})
        if len(advice) >= 12:
            break
    if not advice and target:
        advice.append({"target": "전체", "type": "practice",
                       "advice": "한 소절씩 끊어 기준 음원을 먼저 듣고, 자음은 짧고 분명하게 시작한 뒤 모음을 안정적으로 유지해 보세요.",
                       "basis": "일반 연습 가이드"})
    if vocal and vocal.get("available"):
        advice.append({"target": "성악", "type": "vocal",
                       "advice": "음높이 윤곽을 확인하며 모음의 길이를 유지하고, 자음은 박자보다 지나치게 앞서거나 늦지 않게 붙이세요.",
                       "basis": "F0 분석 참고 안내"})
    return {"engine": "local_rules", "items": advice,
            "note": "현재는 음성인식 차이와 음향 지표를 바탕으로 만든 교정 후보입니다. 실제 발음 오류를 확정한 결과가 아닙니다."}


def optional_ai_coaching(target: str, recognized: str, local_result: dict[str, Any]):
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        return {**local_result, "ai_status": "not_configured"}
    endpoint = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/") + "/chat/completions"
    model = os.getenv("PRONUNCIATION_COACH_MODEL", "gpt-4o-mini")
    body = {"model": model, "temperature": 0.2,
            "messages": [{"role": "system", "content": "You are a careful singing diction coach. Do not claim phoneme errors from ASR alone. Distinguish evidence from hypotheses. Respond in Korean JSON with keys summary and exercises (array of short actionable exercises)."},
                         {"role": "user", "content": json.dumps({"target_lyrics": target, "recognized_speech": recognized,
                                                                       "local_candidates": local_result.get("items", [])}, ensure_ascii=False)}],
            "response_format": {"type": "json_object"}}
    req = urllib.request.Request(endpoint, data=json.dumps(body).encode(),
                                 headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=35) as response:
            payload = json.loads(response.read().decode("utf-8"))
        content = payload["choices"][0]["message"]["content"]
        return {"engine": "openai_compatible", "ai_status": "completed", "feedback": json.loads(content),
                "local_candidates": local_result.get("items", []),
                "note": "AI 피드백도 제공된 텍스트와 분석 후보를 해석한 연습 제안이며, 음소 정답률 측정 결과는 아닙니다."}
    except Exception as exc:
        return {**local_result, "ai_status": "error", "ai_error": f"{type(exc).__name__}: {exc}"}
