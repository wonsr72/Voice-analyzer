"""파이썬 원본 엔진으로 '정답표'(tests/reference.json)를 만든다. JS 가 같은 답을 내는지 parity.test.mjs 가 비교."""
import json, random, sys, types
from pathlib import Path
sys.path.insert(0, str(Path(sys.argv[1])))
from app import korean_g2p, korean_phonemes
import difflib, re

def norm_tokens(t): return re.findall(r"[^\W_]+", t.casefold(), flags=re.UNICODE)
def align_text(reference, recognized):
    ref, hyp = norm_tokens(reference), norm_tokens(recognized)
    sm = difflib.SequenceMatcher(a=ref, b=hyp, autojunk=False)
    rows = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            for a, b in zip(ref[i1:i2], hyp[j1:j2]): rows.append([a, b, "match"])
        elif tag == "replace":
            for k in range(max(i2-i1, j2-j1)):
                rows.append([ref[i1+k] if i1+k < i2 else "", hyp[j1+k] if j1+k < j2 else "", "different"])
        elif tag == "delete": rows.extend([a, "", "missing"] for a in ref[i1:i2])
        elif tag == "insert": rows.extend(["", b, "extra"] for b in hyp[j1:j2])
    m = sum(r[2] == "match" for r in rows)
    return rows, round(m / max(len(ref), 1) * 100)

random.seed(7)
H = [chr(c) for c in range(0xAC00, 0xD7A4)]
common = list("가나다라마바사아자차카타파하국물밥집학교독립신라설날좋아많아굳이같이값이읽고입학앉히다놓는희의져여닭맑은옷안꽃잎넓다밟다훑다삶는젊은")
words = ["국물","학교","독립","신라","설날","좋고","많아","굳이","같이","읽고","입학","놓는","값이","옷 안","민주주의","닭고기","꽃이","넓다","밟는","젊은이","없어","앉아","읽는","밝다","희망","의사","무릎","부엌","낮에","팥빵","있다","먹는","심리","종로","백리","십리","막내","국민","합니다","먹었다"]
texts = ["사랑해요 우리 함께 노래해요", "가을 하늘 아래 너를 기다려", "아름다운 강산 우리나라", "Hello 세계 123", "", "  ", "ㅋㅋ 안녕~ 반가워!"]
texts += words
for _ in range(120):
    texts.append("".join(random.choice(common + H[:300]) if random.random() < .5 else random.choice(common) for _ in range(random.randint(1, 8)))
                 + (" " + "".join(random.choice(common) for _ in range(random.randint(1, 5))) if random.random() < .5 else ""))
g2p = []
for t in texts:
    r = korean_g2p.text_to_phonemes(t)
    g2p.append({"text": t, "surface": r["surface_text"], "rules_applied": r["rules_applied"],
                "units": [[u["symbol"], u["kind"], u["syllable_index"], u["word"], u.get("rules", []), u.get("alt")] for u in r["units"]]})
pairs = []
vocab = ["사랑","해요","우리","함께","노래","가을","하늘","아래","너를","기다려","hello","world","봄","여름","겨울","꽃","별"]
for _ in range(150):
    a = [random.choice(vocab) for _ in range(random.randint(0, 9))]
    b = list(a)
    for _ in range(random.randint(0, 4)):
        op = random.random()
        if op < .35 and b: b[random.randrange(len(b))] = random.choice(vocab)
        elif op < .6 and b: del b[random.randrange(len(b))]
        else: b.insert(random.randint(0, len(b)), random.choice(vocab))
    pairs.append((" ".join(a), " ".join(b).upper() if random.random() < .1 else " ".join(b)))
for ta, tb in [("사랑해요 우리", "사랑해요 우리"), ("가나다 라마바", "가나다 라마바 사"), ("", "가나"), ("가나", "")]: pairs.append((ta, tb))
align = []
for ta, tb in pairs:
    rows, score = align_text(ta, tb)
    align.append({"ref": ta, "hyp": tb, "rows": rows, "score": score})
jamo = []
sy = ["국물 먹는 아이", "가나다라마", "굳이 같이 간다", "값있는 삶", "사랑해요", "닭이 울어요"]
hy = ["궁물 먹는 아이", "가나다라", "구지 가치 간다", "갑이 있는 삼", "사랑했어요", "다기 우러요"]
for ta, tb in list(zip(sy, hy)) + [(random.choice(sy), "".join(random.choice(common) for _ in range(6))) for _ in range(40)]:
    r = korean_phonemes.compare_phonemes(ta, tb)
    jamo.append({"ref": ta, "hyp": tb, "error_count": r["error_count"], "counts": r["component_error_counts"],
                 "units": [[u["reference"], u["heard"], u["status"], [[d["part"], d["expected"], d["heard"], d["status"]] for d in u["differences"]]] for u in r["units"]]})
Path(sys.argv[2]).write_text(json.dumps({"g2p": g2p, "align": align, "jamo": jamo}, ensure_ascii=False), encoding="utf-8")
print(len(g2p), len(align), len(jamo))
