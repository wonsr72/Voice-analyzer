from __future__ import annotations
import os, json, uuid, difflib, shutil, sys, subprocess, threading, secrets, hmac, time
from pathlib import Path
from typing import Any
from fastapi import FastAPI, UploadFile, File, Form, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
try:
    from faster_whisper import WhisperModel
except ImportError:
    WhisperModel = None
from app.phonetics import compare_audio_units
from app.alignment import whisperx_character_alignment, estimate_syllable_alignment
from app.vocal_analysis import analyze_vocal
from app.coaching import local_coaching, optional_ai_coaching
from app.g2p import phonetic_transcription
from app.audio_preprocessing import preprocess_audio
from app import speaker_identity
from app.korean_phonemes import compare_phonemes
from app import pronunciation_history
from app import env_check
from app import ai_pipeline, phoneme_engine, pronunciation_learning, voiceprint_engine
from app import sheets_sync, recordings

env_check.load_dotenv()  # .env 의 WHISPER_*, ACCESS_TOKEN 등을 자동 반영
FFMPEG_INFO = env_check.ensure_ffmpeg_on_path()  # 시스템 ffmpeg 가 없으면 pip 의 ffmpeg 를 연결

if getattr(sys, "frozen", False):
    ROOT = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent)) / "app"
    USER_DATA = Path(os.getenv("LOCALAPPDATA", str(Path.home()))) / "VoicePronunciationAnalyzer" / "data"
else:
    ROOT = Path(__file__).resolve().parent
    USER_DATA = ROOT / "data"
if os.getenv("VPA_DATA_DIR"):  # Docker/서버 배포 시 영구 볼륨(/data) 경로 지정용
    USER_DATA = Path(os.environ["VPA_DATA_DIR"])
DATA = USER_DATA
DATA.mkdir(parents=True, exist_ok=True)
SPEAKER_PROFILES = DATA / "speaker_profiles"
VOICEPRINT_MIGRATION = speaker_identity.secure_existing_profiles(SPEAKER_PROFILES)
HISTORY_DB = DATA / "pronunciation_history.sqlite3"
pronunciation_history.init_db(HISTORY_DB)
os.environ.setdefault("SPEAKER_MODEL_CACHE", str(DATA / "models" / "speaker_ecapa"))
_WS = env_check.resolve_whisper_settings()  # auto → 이 PC 사양에 맞는 모델/장치 자동 선택
MODEL_SIZE, DEVICE, COMPUTE_TYPE = _WS["model"], _WS["device"], _WS["compute_type"]
ACCESS_TOKEN = os.getenv("ACCESS_TOKEN", "").strip()  # 설정 시 모든 화면/API 에 토큰 필요(LAN 접속 보호)
MAX_UPLOAD_BYTES = int(os.getenv("MAX_UPLOAD_MB", "100")) * 1024 * 1024
VERSION = "1.3.2"
RECORDINGS = recordings.RecordingStore(DATA)  # 내 녹음 보관함
SYNC = sheets_sync.SheetsSync(DATA)  # 구글 시트 공유 공책(꺼져 있으면 아무 일도 하지 않음)
app = FastAPI(title="Voice Pronunciation Analyzer", version=VERSION)
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")
_model = None
_model_lock = threading.Lock()
_model_info: dict[str, Any] = {"model": MODEL_SIZE, "device": DEVICE, "compute_type": COMPUTE_TYPE, "fallback": None}


def _cleanup_stale_temp(max_age_hours: int = 6) -> int:
    """비정상 종료로 남은 임시 파일/폴더를 시작 시 정리합니다."""
    removed, limit = 0, time.time() - max_age_hours * 3600
    for item in DATA.glob("*"):
        try:
            stale = item.stat().st_mtime < limit
            tmp_name = item.name.startswith(("clean_", "demucs_")) or (
                item.is_file() and len(item.stem) == 32 and item.suffix.lower() in {".wav", ".mp3", ".m4a", ".flac", ".ogg", ".mp4", ".webm", ".aac", ".wma"})
            if stale and tmp_name:
                shutil.rmtree(item, ignore_errors=True) if item.is_dir() else item.unlink(missing_ok=True)
                removed += 1
        except OSError:
            continue
    return removed


_cleanup_stale_temp()


def get_model():
    """Whisper 모델을 한 번만 안전하게 로드. GPU 실패/메모리 부족 시 CPU int8 로 자동 대체."""
    global _model
    if _model is not None:
        return _model
    with _model_lock:
        if _model is not None:
            return _model
        if WhisperModel is None:
            raise RuntimeError("faster-whisper가 설치되지 않았습니다. 설치 스크립트(setup)를 실행하거나 pip install -r requirements.txt를 실행하세요.")
        attempts = [(MODEL_SIZE, DEVICE, COMPUTE_TYPE)]
        if DEVICE != "cpu":
            attempts.append((MODEL_SIZE, "cpu", "int8"))
        if MODEL_SIZE not in {"tiny", "base"}:
            attempts.append(("base", "cpu", "int8"))
        last_exc: Exception | None = None
        for size, dev, comp in attempts:
            try:
                _model = WhisperModel(size, device=dev, compute_type=comp)
                _model_info.update({"model": size, "device": dev, "compute_type": comp,
                                    "fallback": None if (size, dev, comp) == attempts[0] else f"{attempts[0]} 실패 → {(size, dev, comp)} 사용"})
                return _model
            except Exception as exc:  # 모델 다운로드 실패, CUDA 오류, 메모리 부족 등
                last_exc = exc
        raise RuntimeError(f"Whisper 모델을 불러오지 못했습니다({type(last_exc).__name__}: {last_exc}). "
                           "첫 실행은 인터넷으로 모델을 내려받아야 하며, 메모리가 부족하면 WHISPER_MODEL=tiny 로 바꿔 보세요.")


def _is_direct_loopback(request: Request) -> bool:
    """이 PC 에서 직접 연 화면인가? (터널/프록시를 거친 요청은 127.0.0.1 로 보여도 '외부'로 취급)"""
    host = request.client.host if request.client else ""
    if host not in ("127.0.0.1", "::1", "localhost"):
        return False
    proxied = ("x-forwarded-for", "forwarded", "cf-connecting-ip", "x-real-ip", "x-forwarded-host")
    return not any(h in request.headers for h in proxied)


def _token_ok(request: Request) -> bool:
    if not ACCESS_TOKEN:
        return True
    supplied = request.headers.get("x-access-token") or request.cookies.get("vpa_token") or ""
    return hmac.compare_digest(supplied, ACCESS_TOKEN)


@app.middleware("http")
async def access_guard(request: Request, call_next):
    """ACCESS_TOKEN 이 설정된 경우(예: 휴대폰 LAN 접속) 토큰 없는 요청을 차단합니다."""
    if ACCESS_TOKEN:
        qtoken = request.query_params.get("token", "")
        if qtoken and hmac.compare_digest(qtoken, ACCESS_TOKEN):
            resp = RedirectResponse(url=request.url.path or "/", status_code=303)
            resp.set_cookie("vpa_token", ACCESS_TOKEN, httponly=True, samesite="lax", max_age=60 * 60 * 24 * 30,
                            secure=request.url.scheme == "https")
            return resp
        open_paths = {"/api/health", "/manifest.webmanifest", "/sw.js"} | {f"/static/icons/icon-{n}.png" for n in (192, 512)}
        if request.url.path not in open_paths and not _is_direct_loopback(request) and not _token_ok(request):
            return JSONResponse({"detail": "접근 토큰이 필요합니다. PC 콘솔에 표시된 주소(…?token=…)로 접속하세요."}, status_code=401)
    return await call_next(request)


@app.get("/")
def home():
    return FileResponse(ROOT / "static" / "index.html")


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    return FileResponse(ROOT / "static" / "icons" / "icon-192.png", media_type="image/png")


@app.get("/manifest.webmanifest")
def web_manifest():
    return FileResponse(ROOT / "static" / "manifest.webmanifest", media_type="application/manifest+json")


@app.get("/sw.js")
def service_worker():
    # Serve at the origin root so the PWA worker can control the complete app.
    return FileResponse(ROOT / "static" / "sw.js", media_type="application/javascript",
                        headers={"Service-Worker-Allowed": "/", "Cache-Control": "no-cache"})


def save_upload(upload: UploadFile, suffix: str) -> Path:
    path = DATA / f"{uuid.uuid4().hex}{suffix}"
    total = 0
    try:
        with path.open("wb") as out:
            while True:
                chunk = upload.file.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_UPLOAD_BYTES:
                    raise HTTPException(413, f"파일 크기는 {MAX_UPLOAD_BYTES // (1024*1024)}MB 이하여야 합니다.")
                out.write(chunk)
        return path
    except Exception:
        path.unlink(missing_ok=True)
        raise


def norm_tokens(text: str):
    import re
    return re.findall(r"[^\W_]+", text.casefold(), flags=re.UNICODE)


def align_text(reference: str, recognized: str):
    ref, hyp = norm_tokens(reference), norm_tokens(recognized)
    sm = difflib.SequenceMatcher(a=ref, b=hyp, autojunk=False)
    rows = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            for a, b in zip(ref[i1:i2], hyp[j1:j2]):
                rows.append({"reference": a, "heard": b, "status": "match", "advice": "일치한 것으로 인식되었습니다."})
        elif tag == "replace":
            for k in range(max(i2-i1, j2-j1)):
                a = ref[i1+k] if i1+k < i2 else ""
                b = hyp[j1+k] if j1+k < j2 else ""
                rows.append({"reference": a, "heard": b, "status": "different", "advice": "원문과 인식 결과가 다릅니다. 재생해 자음·모음·받침을 확인하세요."})
        elif tag == "delete":
            rows.extend({"reference": a, "heard": "", "status": "missing", "advice": "기준에는 있으나 인식되지 않은 음절/단어 후보입니다."} for a in ref[i1:i2])
        elif tag == "insert":
            rows.extend({"reference": "", "heard": b, "status": "extra", "advice": "기준에 없는 음절/단어로 인식된 후보입니다."} for b in hyp[j1:j2])
    matches = sum(x["status"] == "match" for x in rows)
    return rows, round(matches / max(len(ref), 1) * 100)


def separate_vocals_demucs(path: Path) -> dict[str, Any]:
    """Optional Demucs separation. Requires `pip install demucs` and FFmpeg."""
    outdir = DATA / f"demucs_{uuid.uuid4().hex}"
    cmd = [sys.executable, "-m", "demucs", "--two-stems=vocals", "-n", os.getenv("DEMUCS_MODEL", "htdemucs"),
           "-o", str(outdir), str(path)]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60*30)
        if proc.returncode != 0:
            return {"available": False, "reason": (proc.stderr or proc.stdout)[-1600:]}
        matches = list(outdir.rglob("vocals.wav"))
        if not matches:
            return {"available": False, "reason": "Demucs 실행은 끝났지만 vocals.wav를 찾지 못했습니다."}
        return {"available": True, "path": str(matches[0]), "cleanup_dir": str(outdir),
                "note": "Demucs 보컬 분리 결과입니다. 원본보다 음질이 저하될 수 있습니다."}
    except FileNotFoundError:
        return {"available": False, "reason": "Demucs가 설치되어 있지 않습니다. 선택 설치: pip install demucs"}
    except Exception as exc:
        shutil.rmtree(outdir, ignore_errors=True)
        return {"available": False, "reason": f"{type(exc).__name__}: {exc}"}


def _analyze(ref_path: Path | None, usr_path: Path, lyrics: str, language: str, task: str, use_vocals: bool, speaker_profile_id: str | None = None, session_stage: str = "practice", history_consent: bool = False, ai_engine: bool = False, ai_learn: bool = False, client: str = "pc"):
    """Preprocess recordings first, then run ASR/alignment/acoustic analysis."""
    model = get_model()
    lang = None if language == "auto" else language
    cleanup_dirs: list[str] = []
    temp_files: list[Path] = []
    effective_ref, effective_usr = ref_path, usr_path
    separation: dict[str, Any] = {"requested": use_vocals, "available": False,
                                  "note": "보컬 분리 요청 여부와 관계없이 잡음 진단·억제 전처리를 우선 수행합니다."}
    preprocessing: dict[str, Any] = {"user": None, "reference": None}
    speaker_match: dict[str, Any] = {"available": False, "note": "음성 프로필을 선택하지 않았습니다."}

    # 1) For singing, optionally isolate the vocal stem before denoising.
    usr_stem = None
    ref_stem = None
    if use_vocals and task == "singing":
        usr_sep = separate_vocals_demucs(usr_path)
        if usr_sep.get("cleanup_dir"):
            cleanup_dirs.append(usr_sep["cleanup_dir"])
        if usr_sep.get("available"):
            usr_stem = Path(usr_sep["path"])
        if ref_path is not None:
            ref_sep = separate_vocals_demucs(ref_path)
            if ref_sep.get("cleanup_dir"):
                cleanup_dirs.append(ref_sep["cleanup_dir"])
            if ref_sep.get("available"):
                ref_stem = Path(ref_sep["path"])
        separation = {
            "requested": True,
            "available": bool(usr_stem) and (ref_path is None or bool(ref_stem)),
            "user_available": bool(usr_stem),
            "reference_available": bool(ref_stem) if ref_path is not None else None,
            "note": "Demucs 보컬 stem을 전처리에 사용했습니다." if usr_stem and (ref_path is None or ref_stem)
                    else "Demucs 분리에 실패한 음원은 원본을 사용하고 잡음 억제만 적용합니다.",
            "user_reason": usr_sep.get("reason"),
            "reference_reason": ref_sep.get("reason") if ref_path is not None else None,
        }

    try:
        # 2) Always perform quality assessment and conservative denoising before ASR.
        usr_pre = preprocess_audio(usr_path, DATA, singing=(task == "singing"), separated_path=usr_stem)
        effective_usr = Path(usr_pre["path"])
        temp_files.append(effective_usr)
        preprocessing["user"] = {k: v for k, v in usr_pre.items() if k != "path"}
        preprocessing["user"]["processed"] = True
        # Optional speaker verification uses the cleaned recording. It identifies a
        # likely same-speaker relationship only as a reference score, never a certainty.
        has_voiceprint = bool(speaker_profile_id) and any(
            p.get("profile_id") == speaker_profile_id and p.get("has_voiceprint", True)
            for p in speaker_identity.list_profiles(SPEAKER_PROFILES))
        if speaker_profile_id and not has_voiceprint:
            speaker_match = {"available": False, "note": "선택한 연습 프로필에는 음성지문이 없어 화자 비교를 생략했습니다. (교정 이력은 정상 저장됩니다.)"}
        if has_voiceprint:
            user_match = {"available": False, "note": "사용자 음성 비교를 수행하지 못했습니다."}
            reference_match = {"available": False, "note": "기준 음원이 없어 비교하지 않았습니다."}
            try:
                user_match = speaker_identity.compare_to_profile(SPEAKER_PROFILES, speaker_profile_id, effective_usr)
            except Exception as exc:
                user_match = {"available": False, "reason": f"{type(exc).__name__}: {exc}"}
            if effective_ref is not None:
                try:
                    reference_match = speaker_identity.compare_to_profile(SPEAKER_PROFILES, speaker_profile_id, effective_ref)
                except Exception as exc:
                    reference_match = {"available": False, "reason": f"{type(exc).__name__}: {exc}"}
            speaker_match = {"available": bool(user_match.get("available") or reference_match.get("available")),
                             "user": user_match, "reference": reference_match,
                             "note": "두 점수는 각각 등록된 화자 프로필과 사용자 녹음/기준 음원의 유사도입니다. 확률이나 동일인 확정 판정이 아닙니다."}
        if ref_path is not None:
            ref_pre = preprocess_audio(ref_path, DATA, singing=(task == "singing"), separated_path=ref_stem)
            effective_ref = Path(ref_pre["path"])
            temp_files.append(effective_ref)
            preprocessing["reference"] = {k: v for k, v in ref_pre.items() if k != "path"}
            preprocessing["reference"]["processed"] = True

        # 3) ASR now receives cleaned audio, not the noisy source recording.
        if ref_path is not None:
            ref_segments, _ = model.transcribe(str(effective_ref), language=lang, vad_filter=True, word_timestamps=True)
            ref_segments = list(ref_segments)
            ref_text = " ".join(s.text.strip() for s in ref_segments).strip()
        else:
            ref_text = ""
        usr_segments, usr_info = model.transcribe(str(effective_usr), language=lang, vad_filter=True, word_timestamps=True)
        usr_segments = list(usr_segments)
        usr_text = " ".join(s.text.strip() for s in usr_segments).strip()
        target = lyrics.strip() or ref_text
        rows, score = align_text(target, usr_text)
        segments = [{"start": round(s.start, 3), "end": round(s.end, 3), "text": s.text.strip()} for s in usr_segments]

        if effective_ref is not None:
            acoustic_units, acoustic_meta = compare_audio_units(str(effective_ref), str(effective_usr), target,
                                                                 getattr(usr_info, "language", language))
        else:
            acoustic_units, acoustic_meta = [], {"available": False,
                "note": "기준 음원 없이 가사와 사용자 녹음을 비교했습니다. 원곡 음향 유사도는 계산하지 않았습니다."}
        vocal = analyze_vocal(str(effective_usr)) if task == "singing" else {"available": False, "reason": "낭독 모드에서는 성악 분석을 생략합니다."}
        language_code = getattr(usr_info, "language", language)
        alignment = whisperx_character_alignment(str(effective_usr), target, language_code, DEVICE)
    finally:
        for path in temp_files:
            path.unlink(missing_ok=True)
        for folder in cleanup_dirs:
            shutil.rmtree(folder, ignore_errors=True)

    if not alignment.get("available"):
        estimated = []
        if segments:
            estimated = estimate_syllable_alignment(target, segments[0]["start"], segments[-1]["end"])
        alignment = {**alignment, "estimated_units": estimated,
                     "note": "정밀 강제정렬을 사용할 수 없어 전체 구간에 균등 분배한 시간 추정치를 제공합니다. 측정된 음소 경계가 아닙니다."}
    phonetic = phonetic_transcription(target, getattr(usr_info, "language", language))
    # Character/ASR-derived jamo candidates. This is not acoustic phoneme recognition.
    aligned_chars = alignment.get("units", []) if alignment.get("available") else []
    phoneme_comparison = compare_phonemes(target, usr_text, aligned_chars)
    history_record = None
    if speaker_profile_id and history_consent:
        try:
            history_record = pronunciation_history.add_session(
                HISTORY_DB, speaker_profile_id, session_stage, score,
                phoneme_comparison.get("component_error_counts", {}), task, vocal)
        except Exception as exc:
            history_record = {"saved": False, "reason": f"{type(exc).__name__}: {exc}"}

    ai_result: dict[str, Any] = {"enabled": False, "note": "AI 음소 분석을 선택하지 않았습니다."}
    if ai_engine:
        # 학습(음성지문·발음습관 누적)은 프로필 선택 + 저장 동의가 모두 있을 때만 수행
        ai_result = ai_pipeline.run(usr_path, target, getattr(usr_info, "language", language) if language == "auto" else language,
                                    DATA, SPEAKER_PROFILES, speaker_profile_id, learn=bool(ai_learn and history_consent and speaker_profile_id))

    local = local_coaching(target, usr_text, rows, vocal)
    coaching = optional_ai_coaching(target, usr_text, local)
    result = {"reference_text": ref_text, "target_text": target, "recognized_text": usr_text,
            "language": language_code, "language_probability": round(float(getattr(usr_info, "language_probability", 0)), 3),
            "score": score, "rows": rows, "segments": segments, "acoustic_units": acoustic_units,
            "acoustic_meta": acoustic_meta, "alignment": alignment, "vocal_analysis": vocal,
            "phonetic_transcription": phonetic, "phoneme_comparison": phoneme_comparison,
            "pronunciation_history": history_record, "vocal_separation": separation,
            "audio_preprocessing": preprocessing, "speaker_match": speaker_match, "ai_analysis": ai_result, "coaching": coaching,
            "notice": "음성 품질 진단과 잡음 억제를 먼저 수행한 뒤 음성인식·발음 분석을 진행했습니다. 문자 점수는 음성인식 토큰 일치율이며, MFCC-DTW는 음향 참고값입니다. 잡음 억제는 음성의 작은 자음이나 비브라토를 바꿀 수 있으므로 원본 청취를 함께 권장합니다."}
    result["sheet_sync"] = _queue_sync(speaker_profile_id, history_consent, session_stage, score, phoneme_comparison, task, language_code, vocal, ai_result, client)
    return result


@app.post("/api/analyze")
async def analyze(request: Request, reference_audio: UploadFile | None = File(None), user_audio: UploadFile = File(...),
                  lyrics: str = Form(""), language: str = Form("auto"), task: str = Form("singing"),
                  separate_vocals: bool = Form(True), speaker_profile_id: str = Form(""), session_stage: str = Form("practice"), history_consent: bool = Form(False),
                  ai_engine: bool = Form(False), ai_learn: bool = Form(False)):
    allowed = {".wav", ".mp3", ".m4a", ".flac", ".ogg", ".mp4", ".webm", ".aac", ".wma"}
    if reference_audio is None and not lyrics.strip():
        raise HTTPException(400, "기준 음원 또는 기준 가사/대본을 입력해야 합니다.")
    ref_ext = Path(reference_audio.filename or "").suffix.lower() if reference_audio else ""
    usr_ext = Path(user_audio.filename or "").suffix.lower()
    if (reference_audio and ref_ext not in allowed) or usr_ext not in allowed:
        raise HTTPException(400, "WAV, MP3, M4A, FLAC, OGG, AAC, WMA, MP4, WEBM 파일을 지원합니다.")
    ref_path = usr_path = None
    try:
        if reference_audio:
            ref_path = save_upload(reference_audio, ref_ext)
        usr_path = save_upload(user_audio, usr_ext)
        return await run_in_threadpool(_analyze, ref_path, usr_path, lyrics, language, task, separate_vocals, speaker_profile_id.strip() or None, session_stage, history_consent, ai_engine, ai_learn,
                                     "mobile" if sheets_sync.is_mobile_user_agent(request.headers.get("user-agent", "")) else "pc")
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(500, f"분석 실패: {type(exc).__name__}: {exc}")
    finally:
        if ref_path: ref_path.unlink(missing_ok=True)
        if usr_path: usr_path.unlink(missing_ok=True)


@app.get("/api/speaker-profiles")
def get_speaker_profiles():
    return {"profiles": speaker_identity.list_profiles(SPEAKER_PROFILES),
            "enabled": _module_available("speechbrain"),
            "note": "음성 프로필은 화자 비교용 특징값이며 발음 정확도를 직접 판정하지 않습니다."}


@app.post("/api/speaker-profiles")
async def create_speaker_profile(name: str = Form(...), consent: bool = Form(False),
                                 sample_audio: UploadFile = File(...)):
    if not consent:
        raise HTTPException(400, "음성지문 특징정보 저장에 대한 명시적 동의가 필요합니다.")
    if not name.strip():
        raise HTTPException(400, "프로필 이름을 입력해 주세요.")
    suffix = Path(sample_audio.filename or "").suffix.lower()
    allowed = {".wav", ".mp3", ".m4a", ".flac", ".ogg", ".webm", ".aac", ".wma"}
    if suffix not in allowed:
        raise HTTPException(400, "WAV, MP3, M4A, FLAC, OGG, AAC, WMA, WEBM 파일을 지원합니다.")
    temp_path = None
    try:
        temp_path = save_upload(sample_audio, suffix)
        result = await run_in_threadpool(speaker_identity.create_profile, SPEAKER_PROFILES, name, temp_path)
        return {"profile": result, "note": "원본 등록 음원은 임시 파일로 처리 후 삭제했습니다. 음성 특징 벡터는 프로필에 저장됩니다."}
    except RuntimeError as exc:
        raise HTTPException(503, str(exc))
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    finally:
        if temp_path:
            temp_path.unlink(missing_ok=True)


@app.post("/api/practice-profiles")
async def create_practice_profile(name: str = Form(...), consent: bool = Form(False)):
    """음성지문(SpeechBrain) 없이 교정 이력만 쌓는 가벼운 '연습 프로필'. 모바일/저사양 PC 용."""
    if not consent:
        raise HTTPException(400, "교정 이력 저장에 대한 동의가 필요합니다.")
    if not name.strip():
        raise HTTPException(400, "프로필 이름을 입력해 주세요.")
    return {"profile": speaker_identity.create_practice_profile(SPEAKER_PROFILES, name),
            "note": "음성지문 없이 점수·자모 오류 개수·성악 지표만 암호화하여 이 프로필에 누적합니다."}


@app.delete("/api/speaker-profiles/{profile_id}")
def remove_speaker_profile(profile_id: str):
    try:
        if not any(p.get("profile_id") == profile_id for p in speaker_identity.list_profiles(SPEAKER_PROFILES)):
            raise HTTPException(404, "음성 프로필을 찾을 수 없습니다.")
        deleted_history = pronunciation_history.delete_profile_history(HISTORY_DB, profile_id)
        removed = speaker_identity.delete_profile(SPEAKER_PROFILES, profile_id)
        voiceprint_engine.VoiceprintEngine(SPEAKER_PROFILES).delete(profile_id)
        pronunciation_learning.reset(SPEAKER_PROFILES, profile_id)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    if not removed:
        raise HTTPException(404, "음성 프로필을 찾을 수 없습니다.")
    return {"deleted": True, "profile_id": profile_id, "deleted_history_records": deleted_history}


@app.get("/api/pronunciation-history/{profile_id}")
def get_pronunciation_history(profile_id: str):
    if not any(p.get("profile_id") == profile_id for p in speaker_identity.list_profiles(SPEAKER_PROFILES)):
        raise HTTPException(404, "선택한 음성 프로필을 찾을 수 없습니다.")
    return pronunciation_history.compare_progress(HISTORY_DB, profile_id)


@app.delete("/api/pronunciation-history/{profile_id}")
def clear_pronunciation_history(profile_id: str):
    if not any(p.get("profile_id") == profile_id for p in speaker_identity.list_profiles(SPEAKER_PROFILES)):
        raise HTTPException(404, "선택한 음성 프로필을 찾을 수 없습니다.")
    deleted = pronunciation_history.delete_profile_history(HISTORY_DB, profile_id)
    return {"deleted_records": deleted, "profile_id": profile_id}


def _require_profile(profile_id: str) -> None:
    if not any(p.get("profile_id") == profile_id for p in speaker_identity.list_profiles(SPEAKER_PROFILES)):
        raise HTTPException(404, "선택한 프로필을 찾을 수 없습니다.")


# ---------------------------------------------------------------- 내 녹음 보관함
@app.get("/api/recordings")
def recordings_list(request: Request):
    return {"recordings": RECORDINGS.list(), "folder": str(RECORDINGS.dir),
            "can_open_folder": _is_direct_loopback(request)}


@app.post("/api/recordings")
async def recordings_add(request: Request, audio: UploadFile = File(...), description: str = Form("")):
    ext = Path(audio.filename or "").suffix.lower()
    if ext not in recordings.ALLOWED_EXT:
        raise HTTPException(400, "지원하지 않는 녹음 형식입니다.")
    tmp = save_upload(audio, ext)
    try:
        client = "mobile" if sheets_sync.is_mobile_user_agent(request.headers.get("user-agent", "")) else "pc"
        return RECORDINGS.add(tmp, audio.filename or "", description, client)
    except ValueError as exc:
        tmp.unlink(missing_ok=True)
        raise HTTPException(400, str(exc))


@app.get("/api/recordings/{rid}/audio")
def recordings_audio(rid: str, download: bool = False):
    found = RECORDINGS.path(rid)
    if not found:
        raise HTTPException(404, "녹음을 찾을 수 없습니다.")
    item = RECORDINGS.get(rid) or {}
    return FileResponse(found[0], media_type=found[1],
                        filename=(item.get("name") or found[0].name) if download else None)


@app.patch("/api/recordings/{rid}")
async def recordings_describe(rid: str, request: Request):
    body = await request.json()
    updated = RECORDINGS.set_description(rid, str(body.get("description", "")))
    if not updated:
        raise HTTPException(404, "녹음을 찾을 수 없습니다.")
    return updated


@app.delete("/api/recordings/{rid}")
def recordings_delete(rid: str):
    try:
        if not RECORDINGS.delete(rid):
            raise HTTPException(404, "녹음을 찾을 수 없습니다.")
    except RuntimeError as exc:
        raise HTTPException(409, str(exc))
    return {"deleted": True}


@app.post("/api/recordings/open-folder")
def recordings_open_folder(request: Request):
    """이 PC 화면에서만: 녹음 폴더를 탐색기로 엽니다. 휴대폰 등 다른 기기에서는 거부."""
    if not _is_direct_loopback(request):
        raise HTTPException(403, "폴더 열기는 이 PC 화면에서만 할 수 있습니다.")
    try:
        _open_folder(RECORDINGS.dir)
    except Exception as exc:
        return {"opened": False, "folder": str(RECORDINGS.dir), "error": f"{type(exc).__name__}: {exc}"}
    return {"opened": True, "folder": str(RECORDINGS.dir)}


_open_folder = recordings.open_folder  # 테스트에서 교체 가능


# ---------------------------------------------------------------- 휴대폰 접속 안내(QR)
CONNECT_FILE = DATA / "connect_info.json"  # 실행기(app_launcher)가 서버 시작 때 기록: 주소·토큰


def _qr_svg_data_url(text: str) -> str | None:
    try:
        import base64, qrcode
        from qrcode.image.svg import SvgPathImage
        img = qrcode.make(text, image_factory=SvgPathImage, box_size=10, border=2)
        import io
        buf = io.BytesIO()
        img.save(buf)
        return "data:image/svg+xml;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
    except Exception:
        return None


@app.get("/api/connect-info")
def connect_info(request: Request):
    """이 PC 화면에서만: 휴대폰이 접속할 주소와 QR. (콘솔 창을 숨겼으므로 화면에서 보여 줍니다)"""
    if not _is_direct_loopback(request):
        raise HTTPException(403, "접속 안내는 이 PC 에서만 볼 수 있습니다.")
    info: dict[str, Any] = {"available": False}
    if CONNECT_FILE.exists():
        try:
            info = {**json.loads(CONNECT_FILE.read_text(encoding="utf-8")), "available": True}
        except (OSError, ValueError):
            pass
    if info.get("available"):
        info["phone_urls"] = [{"url": u, "qr": _qr_svg_data_url(u)} for u in info.get("phone_urls", [])]
    else:
        info["note"] = "휴대폰 접속 모드가 꺼져 있습니다. VoiceAnalyzer.vbs(통합 실행)로 시작하면 자동으로 켜집니다."
    return info


# ---------------------------------------------------------------- 구글 시트 동기화
def _queue_sync(profile_id, consent, stage, score, phoneme_comparison, task, language, vocal, ai_result, client) -> dict[str, Any]:
    """분석이 끝나면 요약만 '보낼 편지함'에 넣고 백그라운드로 전송. 실패해도 분석 결과에는 영향이 없습니다."""
    try:
        if not (SYNC.active() and profile_id and consent):
            return {"queued": False}
        cfg = SYNC.config()
        if not cfg["profile_id"]:
            SYNC.set_config(profile_id=profile_id)  # 처음 분석한 프로필을 '내 프로필'로 연결
            cfg = SYNC.config()
        if cfg["profile_id"] != profile_id:
            return {"queued": False, "reason": "다른 프로필의 분석은 시트에 보내지 않습니다."}
        learn = isinstance(ai_result, dict) and (ai_result.get("pronunciation_learning") or {}).get("recorded")
        units = ((ai_result.get("phoneme_analysis") or {}).get("units") if learn else None) or []
        per = ((ai_result.get("phoneme_analysis") or {}).get("summary") or {}).get("phoneme_error_rate") if isinstance(ai_result, dict) else None
        recs = SYNC.build_records(uuid.uuid4().hex, stage, score, phoneme_comparison.get("component_error_counts", {}), task,
                                  language, vocal, per, units, client)
        SYNC.enqueue(recs)
        threading.Thread(target=SYNC.sync_now, kwargs={"force": True}, daemon=True).start()
        return {"queued": True, "records": len(recs)}
    except Exception as exc:  # 시트 문제로 분석이 실패하면 안 됨
        return {"queued": False, "reason": f"{type(exc).__name__}: {str(exc)[:100]}"}


def _apply_remote_analysis(r: dict[str, Any]) -> None:
    pid = SYNC.config()["profile_id"]
    if not pid:
        raise RuntimeError("연결된 프로필이 없습니다.")
    vocal = {k: r.get(k) for k in ("median_hz", "range_semitones", "vibrato_rate_hz", "voiced_ratio")}
    counts = {"initial": r.get("initial_errors") or 0, "medial": r.get("medial_errors") or 0, "final": r.get("final_errors") or 0}
    pronunciation_history.add_session(HISTORY_DB, pid, r.get("stage") or "practice", float(r.get("score") or 0), counts,
                                      r.get("task") or "", vocal, created_at=r.get("created_at"),
                                      source=f"sheet:{r.get('device_name') or r.get('device_id')}")


def _apply_remote_phoneme(r: dict[str, Any]) -> None:
    pid = SYNC.config()["profile_id"]
    if not pid:
        raise RuntimeError("연결된 프로필이 없습니다.")
    try:
        heard = json.loads(r.get("heard") or "{}")
    except ValueError:
        heard = {}
    pronunciation_learning.apply_counts(SPEAKER_PROFILES, pid, str(r["symbol"]), r.get("n") or 0, r.get("err") or 0,
                                        r.get("score_sum") or 0.0, heard, r.get("analysis_id"))


SYNC.set_handlers(_apply_remote_analysis, _apply_remote_phoneme)
SYNC.start_background(60.0)


@app.get("/api/sync/status")
def sync_status():
    return SYNC.status()


@app.post("/api/sync/config")
async def sync_config(request: Request):
    body = await request.json()
    try:
        SYNC.set_config(**{k: body.get(k) for k in ("enabled", "consent", "url", "token", "learner", "device_name", "profile_id")
                           if k in body and not (k == "token" and body.get(k) in ("", None))})
    except sheets_sync.SyncError as exc:
        raise HTTPException(400, str(exc))
    pid = SYNC.config()["profile_id"]
    if pid:
        _require_profile(pid)
    return SYNC.status()


@app.post("/api/sync/test")
def sync_test():
    try:
        info = SYNC.ping()
    except sheets_sync.SyncError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=200)
    return {"ok": True, "sheets": info.get("sheets", []), "schema": info.get("schema")}


@app.post("/api/sync/now")
async def sync_now_endpoint():
    return await run_in_threadpool(SYNC.sync_now, True)


@app.post("/api/sync/reset-cursor")
def sync_reset_cursor():
    SYNC.reset_cursor()
    return {"reset": True}


@app.delete("/api/sync/config")
def sync_delete():
    SYNC.clear_config(purge_outbox=True)
    return {"disconnected": True}


def _schedule_exit(delay: float = 0.6) -> None:
    """응답을 보낸 뒤 프로세스를 끝낸다(테스트에서 교체 가능)."""
    threading.Timer(delay, lambda: os._exit(0)).start()


@app.post("/api/shutdown")
def shutdown(request: Request):
    """이 PC 에서 연 화면의 [프로그램 종료] 버튼용. 다른 기기(휴대폰 등)에서는 거부합니다."""
    host = request.client.host if request.client else ""
    if host not in ("127.0.0.1", "::1", "localhost"):
        raise HTTPException(403, "프로그램 종료는 이 PC 에서만 할 수 있습니다.")
    _schedule_exit()
    return {"shutting_down": True}


@app.get("/api/ai-engine")
def ai_engine_status():
    """AI 엔진(음소 분석·음성지문 학습) 상태. 화면의 'AI 엔진' 카드용."""
    lang = os.getenv("PHONEME_LANG", "ko")
    return {"phoneme": phoneme_engine.get_engine(DATA, lang).status(), "default_model": phoneme_engine.DEFAULT_KO_MODEL,
            "voiceprint_lite": True, "voiceprint_ecapa": _module_available("speechbrain"),
            "learning": "통계적 적응 학습(음소별 오류 습관, 음성지문 평균/합격선 보정). 신경망 미세조정은 포함하지 않습니다."}


@app.post("/api/voiceprint-learn/{profile_id}")
async def voiceprint_learn(profile_id: str, consent: bool = Form(False), sample_audio: UploadFile = File(...)):
    """내 목소리(lite 음성지문) 등록·추가 학습. 녹음이 쌓일수록 합격선이 내 목소리에 맞게 보정됩니다."""
    if not consent:
        raise HTTPException(400, "음성 특징정보 저장에 대한 명시적 동의가 필요합니다.")
    _require_profile(profile_id)
    suffix = Path(sample_audio.filename or "").suffix.lower()
    if suffix not in {".wav", ".mp3", ".m4a", ".flac", ".ogg", ".webm", ".aac", ".wma", ".mp4"}:
        raise HTTPException(400, "지원하지 않는 오디오 형식입니다.")
    temp_path = None
    try:
        temp_path = save_upload(sample_audio, suffix)

        def work():
            wave = ai_pipeline.load_wave16k(temp_path)
            clean, iso = ai_pipeline.voice_isolation.isolate_voice(wave)
            eng = voiceprint_engine.VoiceprintEngine(SPEAKER_PROFILES)
            if eng.load(profile_id) is None:
                res = eng.enroll(profile_id, clean)
            else:
                res = eng.learn(profile_id, clean)
                if not res.get("learned"):
                    return {"saved": False, **res, "voice_isolation": {k: v for k, v in iso.items() if k != "segments"}}
            return {"saved": True, **res, "voice_isolation": {k: v for k, v in iso.items() if k != "segments"}}
        return await run_in_threadpool(work)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    finally:
        if temp_path:
            temp_path.unlink(missing_ok=True)


@app.get("/api/pronunciation-learning/{profile_id}")
def get_pronunciation_learning(profile_id: str):
    _require_profile(profile_id)
    return {"voiceprint": voiceprint_engine.VoiceprintEngine(SPEAKER_PROFILES).summary(profile_id),
            "pronunciation": pronunciation_learning.profile_summary(SPEAKER_PROFILES, profile_id)}


@app.delete("/api/pronunciation-learning/{profile_id}")
def reset_pronunciation_learning(profile_id: str):
    _require_profile(profile_id)
    voiceprint_engine.VoiceprintEngine(SPEAKER_PROFILES).delete(profile_id)
    return {"reset": True, "phoneme_habits_deleted": pronunciation_learning.reset(SPEAKER_PROFILES, profile_id)}


@app.get("/api/health")
def health():
    return {"status": "ok", "version": app.version, "mobile_pwa": True, "sheets_sync": True, "audio_preprocessing": True, "korean_jamo_comparison": True, "pronunciation_history": True, "voiceprint_encryption": True, "ai_engine": True, "model": _model_info["model"], "device": _model_info["device"],
            "ffmpeg": bool(FFMPEG_INFO.get("available")), "token_required": bool(ACCESS_TOKEN),
            "optional": {"whisperx": _module_available("whisperx"), "demucs": _module_available("demucs"), "noisereduce": _module_available("noisereduce"), "speechbrain": _module_available("speechbrain")}}


@app.get("/api/environment")
def environment():
    """화면의 '환경 점검' 카드용. 어떤 기능이 이 기기/서버에서 사용 가능한지 알려줍니다."""
    rep = env_check.environment_report()
    rep["model_in_use"] = _model_info
    rep["data_dir"] = str(DATA)
    rep["token_required"] = bool(ACCESS_TOKEN)
    return rep


def _module_available(name: str) -> bool:
    return env_check.module_available(name)
