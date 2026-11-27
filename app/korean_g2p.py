"""한국어 표준발음(규칙 기반 G2P): 가사/대본 → '소리 나는 대로의' 음소열.

왜 필요한가?
  가사 '국물' 은 실제로 [궁물] 로 소리 납니다. 글자 단위(초성·중성·종성) 비교만 하면 [궁물] 로 정확히
  발음한 사람을 "오류"로 판정하게 됩니다. 음향 모델이 실제로 들은 음소와 비교할 '기대 발음'을 먼저 만들어야 합니다.

구현 범위 (표준 발음법의 핵심 규칙)
  음절 끝소리 규칙(대표음), 겹받침 단순화, 연음, ㅎ 탈락/축약(격음화), 경음화(받침 ㄱㄷㅂ 뒤),
  비음화, 유음화, 구개음화, ㅢ/ㅈㅉㅊ+이중모음 단모음화.
한계 (의도적으로 처리하지 않음 — 단어 사전이 필요한 규칙)
  사잇소리/ㄴ첨가(솜이불→[솜니불]), 용언 어간 뒤 경음화(신고→[신꼬]), 한자어 ㄹ 뒤 경음화(발달→[발딸]),
  소유격 '의'→[에], 외래어·고유어 예외. → 해당 음절은 규칙 적용형과 원형 모두를 '허용 발음(alt)'으로 표시해
  가수·화자가 원형으로 불러도 오류로 단정하지 않도록 합니다.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

CHO = list("ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅇㅈㅉㅊㅋㅌㅍㅎ")
JUNG = list("ㅏㅐㅑㅒㅓㅔㅕㅖㅗㅘㅙㅚㅛㅜㅝㅞㅟㅠㅡㅢㅣ")
JONG = [""] + list("ㄱㄲㄳㄴㄵㄶㄷㄹㄺㄻㄼㄽㄾㄿㅀㅁㅂㅄㅅㅆㅇㅈㅊㅋㅌㅍㅎ")

# 겹받침 → 구성 자음
DOUBLE = {"ㄳ": ["ㄱ", "ㅅ"], "ㄵ": ["ㄴ", "ㅈ"], "ㄶ": ["ㄴ", "ㅎ"], "ㄺ": ["ㄹ", "ㄱ"], "ㄻ": ["ㄹ", "ㅁ"],
          "ㄼ": ["ㄹ", "ㅂ"], "ㄽ": ["ㄹ", "ㅅ"], "ㄾ": ["ㄹ", "ㅌ"], "ㄿ": ["ㄹ", "ㅍ"], "ㅀ": ["ㄹ", "ㅎ"],
          "ㅄ": ["ㅂ", "ㅅ"]}
# 홑받침 대표음(음절 끝소리 규칙)
NEUTRAL = {"ㄱ": "ㄱ", "ㄲ": "ㄱ", "ㅋ": "ㄱ", "ㄴ": "ㄴ", "ㄷ": "ㄷ", "ㅅ": "ㄷ", "ㅆ": "ㄷ", "ㅈ": "ㄷ", "ㅊ": "ㄷ",
           "ㅌ": "ㄷ", "ㅎ": "ㄷ", "ㄹ": "ㄹ", "ㅁ": "ㅁ", "ㅂ": "ㅂ", "ㅍ": "ㅂ", "ㅇ": "ㅇ"}
# 겹받침 뒤에 자음이 올 때의 대표음 (ㄶ ㅀ 은 ㅎ 처리를 따로 함)
DOUBLE_REP = {"ㄳ": "ㄱ", "ㄵ": "ㄴ", "ㄺ": "ㄱ", "ㄻ": "ㅁ", "ㄼ": "ㄹ", "ㄽ": "ㄹ", "ㄾ": "ㄹ", "ㄿ": "ㅂ", "ㅄ": "ㅂ"}
ASPIRATE = {"ㄱ": "ㅋ", "ㄲ": "ㅋ", "ㅋ": "ㅋ", "ㄷ": "ㅌ", "ㅅ": "ㅌ", "ㅆ": "ㅌ", "ㅌ": "ㅌ", "ㅈ": "ㅊ", "ㅊ": "ㅊ",
            "ㅂ": "ㅍ", "ㅍ": "ㅍ"}
TENSE = {"ㄱ": "ㄲ", "ㄷ": "ㄸ", "ㅂ": "ㅃ", "ㅅ": "ㅆ", "ㅈ": "ㅉ"}
NASAL = {"ㄱ": "ㅇ", "ㄷ": "ㄴ", "ㅂ": "ㅁ"}

# 모음 → 실현 음소 (j, w, ɰ 는 반모음). ㅐ/ㅔ 는 현대 한국어에서 합류하므로 ㅔ 로 통일.
VOWEL = {"ㅏ": ["ㅏ"], "ㅐ": ["ㅔ"], "ㅑ": ["j", "ㅏ"], "ㅒ": ["j", "ㅔ"], "ㅓ": ["ㅓ"], "ㅔ": ["ㅔ"],
         "ㅕ": ["j", "ㅓ"], "ㅖ": ["j", "ㅔ"], "ㅗ": ["ㅗ"], "ㅘ": ["w", "ㅏ"], "ㅙ": ["w", "ㅔ"], "ㅚ": ["w", "ㅔ"],
         "ㅛ": ["j", "ㅗ"], "ㅜ": ["ㅜ"], "ㅝ": ["w", "ㅓ"], "ㅞ": ["w", "ㅔ"], "ㅟ": ["w", "ㅣ"], "ㅠ": ["j", "ㅜ"],
         "ㅡ": ["ㅡ"], "ㅢ": ["ɰ", "ㅣ"], "ㅣ": ["ㅣ"]}

CONSONANT_LABELS = set("ㄱㄲㄴㄷㄸㄹㅁㅂㅃㅅㅆㅈㅉㅊㅋㅌㅍㅎ") | {"ŋ"}
VOWEL_LABELS = set("ㅏㅓㅗㅜㅡㅣㅔ")
GLIDE_LABELS = {"j", "w", "ɰ"}
ALL_LABELS = sorted(CONSONANT_LABELS | VOWEL_LABELS | GLIDE_LABELS)


@dataclass
class Syl:
    ch: str
    onset: str
    vowel: str
    coda: list[str]          # 0~2 개 자음 (겹받침은 분해된 상태)
    word: int
    orig_onset: str = ""
    orig_coda: list[str] = field(default_factory=list)
    rules: list[str] = field(default_factory=list)


def split_syllable(ch: str) -> tuple[str, str, str] | None:
    if len(ch) != 1 or not (0xAC00 <= ord(ch) <= 0xD7A3):
        return None
    n = ord(ch) - 0xAC00
    return CHO[n // 588], JUNG[(n % 588) // 28], JONG[n % 28]


def compose(onset: str, vowel: str, coda: str) -> str:
    try:
        return chr(0xAC00 + CHO.index(onset) * 588 + JUNG.index(vowel) * 28 + JONG.index(coda))
    except ValueError:
        return ""


def _parse(text: str) -> list[Syl]:
    syls: list[Syl] = []
    word = 0
    pending_space = False
    for ch in text:
        parts = split_syllable(ch)
        if parts is None:
            if ch.isspace() or ch in ",.!?;:·…~-—\"'()[]":
                pending_space = True
            continue
        if pending_space and syls:
            word += 1
        pending_space = False
        o, v, c = parts
        coda = DOUBLE.get(c, [c] if c else [])
        syls.append(Syl(ch, o, v, list(coda), word, orig_onset=o, orig_coda=list(coda)))
    return syls


def _neutral(c: str) -> str:
    return NEUTRAL.get(c, c)


def _apply_pair(a: Syl, b: Syl) -> None:
    """인접한 두 음절 사이의 음운 규칙. a 의 받침과 b 의 초성을 고친다."""
    same_word = a.word == b.word
    if not a.coda:
        return
    # ---- b 가 모음으로 시작(초성 ㅇ): 연음 / ㅎ 탈락 / 구개음화
    if b.onset == "ㅇ":
        if a.coda[-1] == "ㅇ":
            return
        if a.coda[-1] == "ㅎ":                       # 좋아→[조아], 많아→[마나]
            a.coda = a.coda[:-1]
            a.rules.append("ㅎ탈락")
            if not a.coda:
                return
        moved = a.coda[-1]
        if same_word and b.vowel == "ㅣ" and b.ch == "이" and moved in ("ㄷ", "ㅌ") and len(a.coda) == 1:
            b.onset = "ㅈ" if moved == "ㄷ" else "ㅊ"   # 굳이→[구지], 같이→[가치]
            a.coda = []
            b.rules.append("구개음화")
            return
        if not same_word:
            moved = _neutral(moved)                     # 옷 안→[오단]
        elif len(a.coda) == 2 and moved == "ㅅ":
            moved = "ㅆ"                                # 값이→[갑씨]
        a.coda = a.coda[:-1]
        b.onset = moved
        b.rules.append("연음")
        return
    # ---- b 가 자음으로 시작
    # (1) ㅎ 이 관여하는 규칙
    if a.coda[-1] == "ㅎ":
        a.coda = a.coda[:-1]
        if b.onset in ("ㄱ", "ㄷ", "ㅈ"):
            b.onset = ASPIRATE[b.onset]                 # 좋고→[조코], 않다→[안타]
            b.rules.append("격음화")
        elif b.onset == "ㅅ":
            b.onset = "ㅆ"
            b.rules.append("경음화")
        elif b.onset == "ㄴ" and not a.coda:
            a.coda = ["ㄴ"]                             # 놓는→[논는]
            a.rules.append("비음화")
        elif not a.coda:
            a.coda = ["ㄷ"]
        if not a.coda:
            return
    elif b.onset == "ㅎ" and a.coda[-1] in ASPIRATE:     # 입학→[이팍], 앉히다→[안치다]
        b.onset = ASPIRATE[a.coda[-1]]
        a.coda = a.coda[:-1]
        b.rules.append("격음화")
        if not a.coda:
            return
    # (2) 겹받침 단순화 / 음절 끝소리 규칙
    if len(a.coda) == 2:
        pair = "".join(a.coda)
        key = next((k for k, v in DOUBLE.items() if "".join(v) == pair), None)
        if key == "ㄺ" and b.onset == "ㄱ":
            rep = "ㄹ"                                  # 읽고→[일꼬]
            b.onset = "ㄲ"
            b.rules.append("경음화")
        else:
            rep = DOUBLE_REP.get(key or "", _neutral(a.coda[-1]))
        a.rules.append("겹받침단순화")
    else:
        rep = _neutral(a.coda[0])
        if rep != a.coda[0]:
            a.rules.append("대표음")
    # (3) 비음화 / 유음화 / 경음화
    if rep in NASAL and b.onset in ("ㄴ", "ㅁ"):
        rep = NASAL[rep]
        a.rules.append("비음화")                         # 국물→[궁물]
    elif rep in ("ㅁ", "ㅇ") and b.onset == "ㄹ":
        b.onset = "ㄴ"
        b.rules.append("비음화")                         # 심리→[심니]
    elif rep in NASAL and b.onset == "ㄹ":
        rep = NASAL[rep]
        b.onset = "ㄴ"
        a.rules.append("비음화")                         # 독립→[동닙]
        b.rules.append("비음화")
    elif rep == "ㄴ" and b.onset == "ㄹ":
        rep = "ㄹ"
        a.rules.append("유음화")                         # 신라→[실라]
    elif rep == "ㄹ" and b.onset == "ㄴ":
        b.onset = "ㄹ"
        b.rules.append("유음화")                         # 설날→[설랄]
    elif same_word and rep in ("ㄱ", "ㄷ", "ㅂ") and b.onset in TENSE:
        b.onset = TENSE[b.onset]
        b.rules.append("경음화")                         # 학교→[학꾜]
    a.coda = [rep]


def _realize(s: Syl, word_initial: bool) -> list[dict[str, Any]]:
    """음절 하나를 음소 목록으로 실현."""
    out: list[dict[str, Any]] = []
    if s.onset != "ㅇ":
        out.append({"symbol": s.onset, "kind": "onset"})
    vowels = list(VOWEL[s.vowel])
    if s.vowel == "ㅢ" and not (word_initial and s.onset == "ㅇ"):
        vowels = ["ㅣ"]                                  # 희→[히], 민주주의→[민주주이]
    if s.onset in ("ㅈ", "ㅉ", "ㅊ") and vowels and vowels[0] == "j":
        vowels = vowels[1:]                              # 져→[저]
    for i, v in enumerate(vowels):
        out.append({"symbol": v, "kind": "glide" if v in GLIDE_LABELS else "nucleus"})
    for c in s.coda:
        out.append({"symbol": "ŋ" if c == "ㅇ" else c, "kind": "coda"})
    return out


def text_to_phonemes(text: str) -> dict[str, Any]:
    """가사 → {'units': [...], 'surface_text': '[국물]→궁물 …', 'rules_applied': n}."""
    syls = _parse(text)
    for i in range(len(syls) - 1):
        _apply_pair(syls[i], syls[i + 1])
    for s in syls:  # 문장/단어 끝 받침도 대표음으로
        if len(s.coda) == 2:
            pair = "".join(s.coda)
            key = next((k for k, v in DOUBLE.items() if "".join(v) == pair), None)
            if key and s.orig_coda == s.coda:
                s.coda = [DOUBLE_REP.get(key, _neutral(s.coda[-1]))] if key not in ("ㄶ", "ㅀ") else [s.coda[0]]
                s.rules.append("겹받침단순화")
        elif len(s.coda) == 1 and s.coda == s.orig_coda and _neutral(s.coda[0]) != s.coda[0]:
            s.coda = [_neutral(s.coda[0])]
            s.rules.append("대표음")
    units: list[dict[str, Any]] = []
    surface: list[str] = []
    prev_word = -1
    for idx, s in enumerate(syls):
        phs = _realize(s, word_initial=(s.word != prev_word))
        prev_word = s.word
        surface_coda = s.coda[0] if s.coda else ""
        surface.append(compose(s.onset, _surface_vowel(s, phs), surface_coda) or s.ch)
        changed = (s.onset != s.orig_onset) or (s.coda != s.orig_coda)
        for p in phs:
            p.update({"syllable_index": idx, "char": s.ch, "word": s.word, "rules": list(dict.fromkeys(s.rules))})
            if changed and p["kind"] in ("onset", "coda"):
                p["alt"] = _alt_symbol(s, p)  # 원형(철자 그대로) 발음도 허용
            units.append(p)
    return {"units": units, "surface_text": "".join(surface),
            "syllables": [s.ch for s in syls],
            "rules_applied": sum(1 for s in syls if s.rules)}


_GLIDE_DROPPED = {"ㅕ": "ㅓ", "ㅑ": "ㅏ", "ㅛ": "ㅗ", "ㅠ": "ㅜ", "ㅖ": "ㅔ", "ㅒ": "ㅐ"}


def _surface_vowel(s: Syl, phs: list[dict[str, Any]]) -> str:
    """화면 표시용: 실제로 실현된 모음 글자(져→저, 희→히)."""
    realized = [p["symbol"] for p in phs if p["kind"] in ("glide", "nucleus")]
    if s.vowel == "ㅢ" and realized == ["ㅣ"]:
        return "ㅣ"
    if s.vowel in _GLIDE_DROPPED and realized and realized[0] not in GLIDE_LABELS:
        return _GLIDE_DROPPED[s.vowel]
    return s.vowel


def _alt_symbol(s: Syl, p: dict[str, Any]) -> str | None:
    """규칙으로 바뀐 소리의 '허용 발음'. 철자대로 읽어도 자연스러운 경우에만 제공한다.

    - 초성: 경음화·비음화·유음화로 바뀐 경우 원래 초성(국밥→[국밥]처럼 읽는 노래/또박또박 발음)을 허용.
      격음화·연음으로 바뀐 초성은 소리가 실제로 달라지므로 허용 발음을 주지 않는다.
    - 종성: 비음화·유음화 등으로 바뀐 경우 철자의 대표음(국→ㄱ)을 허용.
    """
    if p["kind"] == "onset":
        if set(s.rules) & {"경음화", "비음화", "유음화"} and "격음화" not in s.rules and "연음" not in s.rules:
            o = s.orig_onset
            return o if o not in ("ㅇ", p["symbol"]) else None
        return None
    if p["kind"] == "coda" and s.orig_coda:
        if len(s.orig_coda) == 1:
            c = _neutral(s.orig_coda[0])
        else:
            key = next((k for k, v in DOUBLE.items() if v == s.orig_coda), None)
            c = DOUBLE_REP.get(key or "", "")
        c = "ŋ" if c == "ㅇ" else c
        return c if c and c != p["symbol"] else None
    return None


def phoneme_symbols(text: str) -> list[str]:
    return [u["symbol"] for u in text_to_phonemes(text)["units"]]


def has_hangul(text: str) -> bool:
    return any(0xAC00 <= ord(c) <= 0xD7A3 for c in text)
