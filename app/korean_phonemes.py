"""Korean Hangul syllable decomposition and transparent text-derived phoneme comparison.

This module does NOT claim acoustic phoneme recognition. It compares ASR text with
reference text, decomposes aligned Hangul syllables into onset/nucleus/coda, and
labels all sub-syllable timestamps as estimates unless true phoneme alignment exists.
"""
from __future__ import annotations
import difflib
import unicodedata
from typing import Any

CHO = list("ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ")
JUNG = list("ㅏㅐㅑㅒㅓㅔㅕㅖㅗㅘㅙㅚㅛㅜㅝㅞㅟㅠㅡㅢㅣ")
JONG = [""] + list("ㄱㄲㄳㄴㄵㄶㄷㄹㄺㄻㄼㄽㄾㄿㅀㅁㅂㅄㅅㅆㅇㅈㅊㅋㅌㅍㅎ")


def split_syllable(ch: str) -> dict[str, str] | None:
    if len(ch) != 1 or not (0xAC00 <= ord(ch) <= 0xD7A3):
        return None
    n = ord(ch) - 0xAC00
    return {"syllable": ch, "initial": CHO[n // 588], "medial": JUNG[(n % 588) // 28],
            "final": JONG[n % 28]}


def _hangul_chars(text: str) -> list[str]:
    return [c for c in unicodedata.normalize("NFC", text) if not c.isspace()]


def compare_phonemes(reference: str, recognized: str, aligned_chars: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    ref, hyp = _hangul_chars(reference), _hangul_chars(recognized)
    sm = difflib.SequenceMatcher(a=ref, b=hyp, autojunk=False)
    char_map: dict[int, tuple[int | None, str]] = {}
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            for i, j in zip(range(i1, i2), range(j1, j2)):
                char_map[i] = (j, "match")
        elif tag == "replace":
            for k, i in enumerate(range(i1, i2)):
                j = j1 + k if j1 + k < j2 else None
                char_map[i] = (j, "different")
        elif tag == "delete":
            for i in range(i1, i2): char_map[i] = (None, "missing")
    timing: dict[str, list[dict[str, Any]]] = {}
    for x in aligned_chars or []:
        key = str(x.get("unit", ""))
        timing.setdefault(key, []).append(x)
    units = []
    for i, ch in enumerate(ref):
        parts = split_syllable(ch)
        if not parts:
            continue
        j, status = char_map.get(i, (None, "missing"))
        heard = hyp[j] if j is not None and j < len(hyp) else ""
        heard_parts = split_syllable(heard) if heard else None
        diffs = []
        for key, label in (("initial", "초성"), ("medial", "중성"), ("final", "종성")):
            expected, actual = parts[key], (heard_parts or {}).get(key, "")
            # Missing coda and no-coda are both empty; do not count as error.
            if expected != actual:
                diffs.append({"part": key, "label": label, "expected": expected or "없음",
                              "heard": actual or "없음", "status": "missing" if j is None else "different"})
        start = end = None
        char_items = timing.get(ch, [])
        if char_items:
            start, end = char_items[0].get("start"), char_items[0].get("end")
        phonemes = []
        components = [("initial", parts["initial"]), ("medial", parts["medial"])]
        if parts["final"]: components.append(("final", parts["final"]))
        # Equal sub-intervals are a visualization estimate, NOT acoustic boundaries.
        if isinstance(start, (int, float)) and isinstance(end, (int, float)) and end > start:
            step = (end - start) / len(components)
            for k, (kind, symbol) in enumerate(components):
                phonemes.append({"kind": kind, "symbol": symbol, "start": round(start+k*step, 3),
                                 "end": round(start+(k+1)*step, 3), "time_estimated": True})
        else:
            phonemes = [{"kind": kind, "symbol": symbol, "start": None, "end": None,
                         "time_estimated": True} for kind, symbol in components]
        units.append({"reference": ch, "heard": heard or "(인식 안 됨)", "status": status,
                      "components": parts, "heard_components": heard_parts, "differences": diffs,
                      "phonemes": phonemes, "start": start, "end": end,
                      "assessment_basis": "ASR_text_comparison_not_acoustic_phoneme_detection"})
    return {"available": bool(units), "method": "hangul_jamo_decomposition_plus_asr_text_diff",
            "units": units, "error_count": sum(bool(x["differences"]) for x in units),
            "component_error_counts": {k: sum(any(d["part"] == k for d in x["differences"]) for x in units)
                                        for k in ("initial", "medial", "final")},
            "note": "초성·중성·종성 차이는 기준 가사와 음성인식 결과의 문자 차이에서 추출한 교정 후보입니다. 실제 음향에서 음소를 직접 검출한 판정은 아닙니다. 음소별 시간은 음절 정렬 구간을 균등 분할한 추정치입니다."}
