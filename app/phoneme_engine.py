"""음소(phoneme) 단위 AI 분석 엔진.

흐름
  가사 ──(한국어 G2P)──▶ 기대 음소열 ──┐
  녹음 ──(CTC 음향모델)──▶ 프레임별 음소 확률 ──┴─▶ 강제정렬 → 음소별 시간·점수·'무엇으로 들렸는지'
                                           └─▶ 자유 인식(greedy) → 음소 오류율(PER)

이 엔진이 기존 '글자 비교'와 다른 점: 음성 신호에서 음소 확률을 직접 계산합니다.
(ASR 문장 비교는 '인식 오류'와 '발음 오류'를 구분하지 못했습니다.)

모델 기호 자동 대응(SymbolMap)
  모델마다 음소 기호가 다릅니다(IPA, MFA, 자모 …). 기호를 하드코딩하지 않고
  ① 시드 후보표로 모델 어휘와 맞춰 보고 ② '정확히 읽은 녹음'을 관찰해 대응을 스스로 학습·보정하며
  ③ 결과를 파일에 저장합니다. 대응이 없는 음소는 '분석 불가'로 표시하고 점수에서 제외합니다.

의존성: torch, transformers (선택 설치: requirements-ai.txt). 없으면 available=False 와 설치 안내를 반환합니다.
"""
from __future__ import annotations

import json
import os
import threading
import unicodedata
from pathlib import Path
from typing import Any, Protocol

import numpy as np

from app import ctc_tools, korean_g2p

SAMPLE_RATE = 16000
DEFAULT_KO_MODEL = "slplab/wav2vec2-xls-r-300m_phone-mfa_korean"
DEFAULT_MULTI_MODEL = "facebook/wav2vec2-xlsr-53-espeak-cv-ft"

# 한국어 음소 → 모델 어휘에서 찾아볼 후보 기호(우선순위 순). 모델이 자모를 쓰면 라벨 자체가 후보 1순위.
SEED_CANDIDATES: dict[str, list[str]] = {
    "ㄱ": ["k", "ɡ", "g", "k̚"], "ㄲ": ["k͈", "k*", "kʼ", "q", "k"], "ㅋ": ["kʰ", "kh", "k"],
    "ㄷ": ["t", "d", "t̚"], "ㄸ": ["t͈", "t*", "tʼ", "t"], "ㅌ": ["tʰ", "th", "t"],
    "ㅂ": ["p", "b", "p̚"], "ㅃ": ["p͈", "p*", "pʼ", "p"], "ㅍ": ["pʰ", "ph", "p"],
    "ㅅ": ["s", "ɕ", "sʰ"], "ㅆ": ["s͈", "s*", "ɕ͈", "s", "ɕ"],
    "ㅈ": ["tɕ", "dʑ", "tʃ", "dʒ", "ts", "ʑ", "tɕʰ"], "ㅉ": ["t͈ɕ", "tɕ͈", "t͈ʃ", "tɕ*", "tɕ", "tʃ"],
    "ㅊ": ["tɕʰ", "tʃʰ", "tɕh", "tɕ", "tʃ"], "ㅎ": ["h", "ç", "ɦ"],
    "ㄴ": ["n"], "ㅁ": ["m"], "ŋ": ["ŋ", "ng"], "ㄹ": ["ɾ", "l", "r", "ɭ", "ɫ"],
    "ㅏ": ["a", "ɐ", "ä", "ɑ"], "ㅓ": ["ʌ", "ɔ", "ə", "ɘ", "ʌ̹"], "ㅗ": ["o", "ɔ", "o̞"], "ㅜ": ["u", "ʊ"],
    "ㅡ": ["ɯ", "ɨ", "ɤ"], "ㅣ": ["i", "ɪ"], "ㅔ": ["e", "ɛ", "e̞"],
    "j": ["j"], "w": ["w"], "ɰ": ["ɰ", "ɯ̯", "ɰ̃"],
}
SPECIAL_TOKENS = {"<pad>", "<s>", "</s>", "<unk>", "|", "[PAD]", "[UNK]", "<blank>", "_"}


def _norm(sym: str) -> str:
    return unicodedata.normalize("NFC", sym)


class CTCBackend(Protocol):
    model_id: str
    vocab: dict[str, int]
    blank_id: int

    def log_probs(self, wave16k: np.ndarray) -> np.ndarray: ...


class TorchCTCBackend:
    """transformers Wav2Vec2ForCTC 래퍼. 긴 오디오는 20초씩 나누어 처리해 메모리를 아낀다."""

    def __init__(self, model: Any, vocab: dict[str, int], blank_id: int, device: str = "cpu",
                 model_id: str = "custom", do_normalize: bool = True, chunk_seconds: float = 20.0):
        self.model, self.vocab, self.blank_id = model, vocab, blank_id
        self.device, self.model_id, self.do_normalize = device, model_id, do_normalize
        self.chunk = int(chunk_seconds * SAMPLE_RATE)
        self.model.eval()

    @classmethod
    def from_pretrained(cls, model_id: str, device: str = "cpu") -> "TorchCTCBackend":
        from transformers import AutoFeatureExtractor, AutoModelForCTC, AutoTokenizer
        tok = AutoTokenizer.from_pretrained(model_id)
        fe = AutoFeatureExtractor.from_pretrained(model_id)
        model = AutoModelForCTC.from_pretrained(model_id).to(device)
        vocab = {_norm(k): int(v) for k, v in tok.get_vocab().items()}
        blank = tok.pad_token_id if tok.pad_token_id is not None else 0
        return cls(model, vocab, int(blank), device, model_id, bool(getattr(fe, "do_normalize", True)))

    def log_probs(self, wave16k: np.ndarray) -> np.ndarray:
        import torch
        wave = np.asarray(wave16k, dtype=np.float32)
        outs = []
        with torch.inference_mode():
            for i in range(0, len(wave), self.chunk):
                piece = wave[i:i + self.chunk]
                if len(piece) < 400:  # 25ms 미만 조각은 모델이 처리할 수 없음
                    continue
                if self.do_normalize:
                    piece = (piece - piece.mean()) / np.sqrt(piece.var() + 1e-7)
                x = torch.from_numpy(piece).unsqueeze(0).to(self.device)
                logits = self.model(x).logits[0]
                outs.append(torch.log_softmax(logits.float(), dim=-1).cpu().numpy())
        if not outs:
            raise ValueError("분석할 수 있는 길이의 음성이 없습니다.")
        return np.concatenate(outs, axis=0)


class SymbolMap:
    """우리 음소 라벨 ↔ 모델 어휘 기호. 학습된 대응이 시드보다 우선한다."""

    MIN_OBS, MIN_SHARE = 4, 0.4

    def __init__(self, vocab: dict[str, int], store_path: Path | None = None, model_id: str = ""):
        self.vocab = {_norm(k): v for k, v in vocab.items()}
        self.store_path, self.model_id = store_path, model_id
        self.counts: dict[str, dict[str, int]] = {}
        self.learned: dict[str, str] = {}
        self._load()

    # --- 저장/로드
    def _load(self) -> None:
        if not self.store_path or not self.store_path.exists():
            return
        try:
            data = json.loads(self.store_path.read_text(encoding="utf-8")).get(self.model_id, {})
            self.counts = data.get("counts", {})
            self.learned = data.get("mapping", {})
        except (OSError, ValueError):
            pass

    def save(self) -> None:
        if not self.store_path:
            return
        self.store_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            all_data = json.loads(self.store_path.read_text(encoding="utf-8")) if self.store_path.exists() else {}
        except (OSError, ValueError):
            all_data = {}
        all_data[self.model_id] = {"counts": self.counts, "mapping": self.learned}
        tmp = self.store_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(all_data, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.store_path)

    # --- 조회
    def candidates(self, label: str) -> list[str]:
        out: list[str] = []
        if label in self.learned:
            out.append(self.learned[label])
        out.append(label)  # 자모 어휘 모델
        out.extend(SEED_CANDIDATES.get(label, []))
        seen, res = set(), []
        for c in out:
            c = _norm(c)
            if c in self.vocab and c not in seen and c not in SPECIAL_TOKENS:
                seen.add(c)
                res.append(c)
        return res

    def resolve(self, label: str) -> int | None:
        c = self.candidates(label)
        return self.vocab[c[0]] if c else None

    def symbol_of(self, token_id: int) -> str:
        for k, v in self.vocab.items():
            if v == token_id:
                return k
        return "?"

    def label_of(self, token_id: int) -> str:
        """모델 토큰 → 우리 라벨(가장 그럴듯한 것). 없으면 모델 기호 그대로."""
        sym = self.symbol_of(token_id)
        for label in SEED_CANDIDATES:
            if self.resolve(label) == token_id:
                return label
        return sym

    # --- 학습 (정확히 읽은 녹음 관찰)
    def observe(self, expected_labels: list[str], decoded_symbols: list[str]) -> int:
        """기대 라벨열과 모델이 인식한 기호열을 정렬하여 (라벨,기호) 공기 횟수를 누적하고 대응을 갱신."""
        def compatible(label: str, sym: str) -> bool:
            return _norm(sym) in self.candidates(label)

        ops = ctc_tools.edit_ops(expected_labels, decoded_symbols, equal=compatible)
        n = 0
        for o in ops:
            if o["op"] in ("match", "sub") and o["ref"] is not None and o["hyp"] is not None:
                lab, sym = expected_labels[o["ref"]], _norm(decoded_symbols[o["hyp"]])
                if sym in SPECIAL_TOKENS or sym not in self.vocab:
                    continue
                self.counts.setdefault(lab, {}).setdefault(sym, 0)
                self.counts[lab][sym] += 1
                n += 1
        self._rebuild()
        self.save()
        return n

    def _rebuild(self) -> None:
        for lab, c in self.counts.items():
            total = sum(c.values())
            sym, k = max(c.items(), key=lambda kv: kv[1])
            if total >= self.MIN_OBS and k / total >= self.MIN_SHARE:
                self.learned[lab] = sym

    def coverage(self, labels: list[str]) -> dict[str, Any]:
        uniq = sorted(set(labels))
        missing = [l for l in uniq if self.resolve(l) is None]
        return {"mapped": len(uniq) - len(missing), "total": len(uniq), "unmapped_labels": missing,
                "learned_pairs": len(self.learned)}


def ipa_to_symbols(ipa: str, vocab: dict[str, int]) -> list[str]:
    """eSpeak IPA 문자열을 모델 어휘의 최장 일치로 분해(다국어 espeak 모델용)."""
    text = _norm("".join(ch for ch in ipa if ch not in "ˈˌ ˑ\n\t_-"))
    keys = sorted((k for k in vocab if k not in SPECIAL_TOKENS), key=len, reverse=True)
    out, i = [], 0
    while i < len(text):
        for k in keys:
            if text.startswith(k, i):
                out.append(k)
                i += len(k)
                break
        else:
            i += 1  # 어휘에 없는 기호는 건너뜀
    return out


def torch_status() -> dict[str, Any]:
    import importlib.util as iu
    t, tr = iu.find_spec("torch") is not None, iu.find_spec("transformers") is not None
    return {"torch": t, "transformers": tr, "installed": t and tr,
            "install_hint": "" if (t and tr) else "음소 AI 엔진 설치: install_ai_engine_windows.bat (또는 pip install -r requirements-ai.txt)"}


class PhonemeEngine:
    def __init__(self, data_dir: Path, backend: CTCBackend | None = None, model_id: str | None = None):
        self.data_dir = Path(data_dir)
        self.backend = backend
        self.model_id = model_id or (backend.model_id if backend else "")
        self._lock = threading.Lock()
        self._symbols: SymbolMap | None = None
        self.load_error: str | None = None

    # --- 로딩
    def _ensure(self) -> bool:
        if self.backend is not None:
            if self._symbols is None:
                self._symbols = SymbolMap(self.backend.vocab, self.data_dir / "models" / "phoneme_symbol_map.json",
                                          self.backend.model_id)
            return True
        st = torch_status()
        if not st["installed"]:
            self.load_error = "PyTorch/transformers 가 설치되어 있지 않습니다. " + st["install_hint"]
            return False
        with self._lock:
            if self.backend is None:
                try:
                    import torch
                    device = "cuda" if (os.getenv("PHONEME_DEVICE", "auto") != "cpu" and torch.cuda.is_available()) else "cpu"
                    self.backend = TorchCTCBackend.from_pretrained(self.model_id, device)
                    self.load_error = None
                except Exception as exc:  # 다운로드 실패, 메모리 부족 등
                    self.load_error = (f"음향모델 '{self.model_id}' 을(를) 불러오지 못했습니다 ({type(exc).__name__}: {str(exc)[:200]}). "
                                       "첫 실행은 인터넷으로 모델(약 1GB)을 내려받아야 합니다.")
                    return False
        self._symbols = SymbolMap(self.backend.vocab, self.data_dir / "models" / "phoneme_symbol_map.json", self.backend.model_id)
        return True

    def status(self) -> dict[str, Any]:
        st = torch_status()
        return {**st, "model_id": self.model_id, "loaded": self.backend is not None, "load_error": self.load_error,
                "learned_symbol_pairs": len(self._symbols.learned) if self._symbols else None}

    # --- 기대 음소열
    def _expected(self, text: str, language: str) -> tuple[list[dict[str, Any]], str]:
        assert self._symbols is not None
        if korean_g2p.has_hangul(text) or language == "ko":
            g = korean_g2p.text_to_phonemes(text)
            return g["units"], g["surface_text"]
        from app.g2p import phonetic_transcription
        ipa = phonetic_transcription(text, language)
        if not ipa.get("available"):
            return [], ""
        syms = ipa_to_symbols(ipa["ipa"], self._symbols.vocab)
        return [{"symbol": s, "kind": "phone", "syllable_index": 0, "char": "", "word": 0, "rules": [], "_model_symbol": s}
                for s in syms], ipa["ipa"]

    # --- 본 분석
    def analyze(self, wave16k: np.ndarray, text: str, language: str = "ko", observe: bool = False) -> dict[str, Any]:
        if not text.strip():
            return {"available": False, "reason": "기준 가사/대본이 없어 음소 분석을 생략했습니다."}
        if not self._ensure():
            return {"available": False, "reason": self.load_error or "음소 AI 엔진을 사용할 수 없습니다.", **self.status()}
        be, sm = self.backend, self._symbols
        assert be is not None and sm is not None
        units, surface = self._expected(text, language)
        if not units:
            return {"available": False, "reason": "이 언어의 기대 발음을 만들 수 없습니다(한국어 또는 eSpeak 설치 필요)."}
        ids: list[int] = []
        kept: list[dict[str, Any]] = []
        unmapped: list[dict[str, Any]] = []
        for u in units:
            tid = be.vocab.get(u["_model_symbol"]) if "_model_symbol" in u else sm.resolve(u["symbol"])
            if tid is None:
                unmapped.append(u)
            else:
                ids.append(int(tid))
                kept.append(u)
        if len(ids) < max(2, len(units) // 2):
            return {"available": False, "reason": "이 모델의 음소 기호와 한국어 음소를 대응시키지 못했습니다. "
                    "'음소 기호 보정'으로 정확히 읽은 녹음을 몇 개 학습시키거나 다른 모델(PHONEME_MODEL)을 지정하세요.",
                    "symbol_coverage": sm.coverage([u["symbol"] for u in units]), **self.status()}
        try:
            logp = be.log_probs(wave16k)
            segs = ctc_tools.forced_align(logp, ids, be.blank_id)
        except ValueError as exc:
            return {"available": False, "reason": str(exc)}
        alts = []
        for u in kept:
            a = u.get("alt")
            alts.append([sm.resolve(a)] if a and sm.resolve(a) is not None else [])
        rows = ctc_tools.score_segments(logp, ids, segs, be.blank_id, alts)
        stride = (len(wave16k) / SAMPLE_RATE) / max(logp.shape[0], 1)
        out_units: list[dict[str, Any]] = []
        for u, r in zip(kept, rows):
            heard = None
            if r["heard_as"] is not None:
                heard = {"label": sm.label_of(r["heard_as"]), "model_symbol": sm.symbol_of(r["heard_as"])}
            out_units.append({"symbol": u["symbol"], "model_symbol": sm.symbol_of(r["token"]), "kind": u["kind"],
                              "char": u.get("char", ""), "syllable_index": u.get("syllable_index", 0),
                              "rules": u.get("rules", []), "alt": u.get("alt"),
                              "start": round(r["start_frame"] * stride, 3), "end": round(r["end_frame"] * stride, 3),
                              "score": r["score"], "status": r["status"], "p_expected": r["p_expected"],
                              "heard_as": heard})
        decoded = ctc_tools.greedy_decode(logp, be.blank_id)
        dec_ids = [d["token"] for d in decoded]
        alt_by_idx = {i: (alts[i][0] if alts[i] else None) for i in range(len(ids))}
        ops = ctc_tools.edit_ops(ids, dec_ids)
        per = ctc_tools.phoneme_error_rate(ops, len(ids))
        if observe:
            sm.observe([u["symbol"] for u in kept], [sm.symbol_of(d) for d in dec_ids])
        statuses = [x["status"] for x in out_units]
        scored = [x["score"] for x in out_units]
        return {
            "available": True, "method": "ctc_forced_alignment_gop", "model": be.model_id,
            "expected_surface": surface, "units": out_units, "unmapped": [u["symbol"] for u in unmapped],
            "summary": {
                "phoneme_count": len(out_units), "mean_score": round(float(np.mean(scored)), 1) if scored else None,
                "phoneme_error_rate": min(per, 1.0),
                "ok": statuses.count("ok") + statuses.count("alt_ok"), "weak": statuses.count("weak"),
                "substituted": statuses.count("substituted"), "missing": statuses.count("missing"),
                "decoded_symbols": [sm.symbol_of(i) for i in dec_ids][:400],
            },
            "symbol_coverage": sm.coverage([u["symbol"] for u in units]),
            "note": "음향모델이 신호에서 직접 계산한 음소 확률 기반 결과입니다. 점수는 '모델이 기대 음소를 얼마나 확신하는가'이며 "
                    "전문가 청취 평가를 대체하지 않습니다. 노래·반주·방언·마이크에 따라 달라질 수 있습니다.",
        }


_engines: dict[str, PhonemeEngine] = {}
_engines_lock = threading.Lock()


def get_engine(data_dir: Path, language: str) -> PhonemeEngine:
    model_id = os.getenv("PHONEME_MODEL") or (DEFAULT_KO_MODEL if language == "ko" else DEFAULT_MULTI_MODEL)
    with _engines_lock:
        if model_id not in _engines:
            _engines[model_id] = PhonemeEngine(data_dir, model_id=model_id)
        return _engines[model_id]
