from app.main import align_text
from app.phonetics import decompose_hangul, text_units


def test_hangul():
    assert decompose_hangul("각") == {"syllable": "각", "initial": "ㄱ", "medial": "ㅏ", "final": "ㄱ"}
    assert [x["syllable"] for x in text_units("가 나", "ko")] == ["가", "나"]


def test_text_alignment():
    rows, score = align_text("나는 바다", "나는 산")
    assert score < 100
    assert any(x["status"] in {"different", "missing", "extra"} for x in rows)


def test_identical_text():
    rows, score = align_text("그리운 바다", "그리운 바다")
    assert score == 100
    assert all(x["status"] == "match" for x in rows)

def test_lyric_only_analysis_flow():
    import io
    import numpy as np
    import soundfile as sf
    from fastapi.testclient import TestClient
    import app.main as main

    class Segment:
        start, end, text = 0.0, 1.0, "hello"
    class Info:
        language, language_probability = "en", 0.99
    class FakeModel:
        def transcribe(self, *args, **kwargs):
            return iter([Segment()]), Info()

    original = main.get_model
    main.get_model = lambda: FakeModel()
    try:
        audio = io.BytesIO()
        sr = 16000
        t = np.arange(sr) / sr
        sf.write(audio, 0.1 * np.sin(2*np.pi*220*t), sr, format="WAV")
        client = TestClient(main.app)
        response = client.post("/api/analyze", files={"user_audio": ("user.wav", audio.getvalue(), "audio/wav")},
                               data={"lyrics": "hello world", "language": "en", "task": "reading"})
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload["target_text"] == "hello world"
        assert payload["acoustic_meta"]["available"] is False
        assert payload["alignment"].get("estimated_units")
        from app import env_check
        # eSpeak 는 선택 설치: 있으면 IPA 가 나오고, 없으면 안내 사유와 함께 정상 동작해야 한다.
        pt = payload["phonetic_transcription"]
        assert pt["available"] is (env_check.espeak_binary() is not None)
        assert pt["available"] or pt.get("reason")
    finally:
        main.get_model = original


def test_reference_audio_analysis_flow():
    import io
    import numpy as np
    import soundfile as sf
    from fastapi.testclient import TestClient
    import app.main as main

    class Segment:
        start, end, text = 0.0, 1.0, "hello"
    class Info:
        language, language_probability = "en", 0.99
    class FakeModel:
        def transcribe(self, *args, **kwargs):
            return iter([Segment()]), Info()

    original = main.get_model
    main.get_model = lambda: FakeModel()
    try:
        def wav_bytes(freq):
            b = io.BytesIO(); sr = 16000; t = np.arange(sr) / sr
            sf.write(b, 0.1*np.sin(2*np.pi*freq*t), sr, format="WAV")
            return b.getvalue()
        client = TestClient(main.app)
        response = client.post("/api/analyze",
            files={"reference_audio": ("ref.wav", wav_bytes(220), "audio/wav"),
                   "user_audio": ("user.wav", wav_bytes(224), "audio/wav")},
            data={"lyrics": "hello", "language": "en", "task": "reading"})
        assert response.status_code == 200, response.text
        payload = response.json()
        assert len(payload["acoustic_units"]) == 5
        assert payload["acoustic_meta"]["pitch_comparison"]["matched_voiced_frames"] > 0
    finally:
        main.get_model = original



def test_audio_preprocessing_quality_and_output():
    import numpy as np
    import soundfile as sf
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from app.audio_preprocessing import preprocess_audio

    with TemporaryDirectory(ignore_cleanup_errors=True) as td:
        root = Path(td)
        sr = 16000
        t = np.arange(sr * 2) / sr
        # A quiet tone plus low-level noise exercises the full preprocess path.
        rng = np.random.default_rng(7)
        signal = 0.12 * np.sin(2 * np.pi * 220 * t) + 0.008 * rng.normal(size=len(t))
        source = root / "source.wav"
        sf.write(source, signal, sr)
        result = preprocess_audio(source, root / "out", singing=True)
        assert Path(result["path"]).exists()
        cleaned, out_sr = sf.read(result["path"])
        assert out_sr == 48000
        assert len(cleaned) > 0
        assert result["before"]["duration_seconds"] == 2.0
        assert "estimated_snr_db" in result["after"]
        # Source recording must remain unchanged and readable.
        assert sf.info(source).samplerate == sr


def test_mobile_pwa_routes():
    from fastapi.testclient import TestClient
    from app.main import app
    client = TestClient(app)
    manifest = client.get("/manifest.webmanifest")
    assert manifest.status_code == 200
    assert manifest.json()["display"] == "standalone"
    assert client.get("/api/health").json()["mobile_pwa"] is True
    assert client.get("/api/health").json()["audio_preprocessing"] is True
    page = client.get("/")
    assert page.status_code == 200
    assert 'name="viewport"' in page.text
    assert 'id="recordBtn"' in page.text
    assert 'rel="manifest"' in page.text
    assert 'id="speakerProfile"' in page.text
    assert 'id="phonemeReport"' in page.text
    assert 'id="historyConsent"' in page.text
    assert 'clearPronunciationHistory' in page.text
    assert 'registerSpeakerProfile' in page.text
    sw = client.get("/sw.js")
    assert sw.status_code == 200
    assert sw.headers.get("service-worker-allowed") == "/"
    assert "voice-pronunciation-analyzer-1.3.2" in sw.text
    assert client.get("/static/icons/icon-192.png").status_code == 200
    assert client.get("/static/icons/icon-512.png").status_code == 200


def test_speaker_profile_store_without_model_download():
    import numpy as np
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from app import speaker_identity as si

    original = si.extract_embedding
    def fake_embedding(_path):
        return np.asarray([1.0, 0.0, 0.0], dtype=np.float32), {
            "duration_seconds": 12.0, "sample_rate": 16000, "rms": 0.05,
            "model": "test-model", "embedding_dimensions": 3,
        }
    si.extract_embedding = fake_embedding
    try:
        with TemporaryDirectory(ignore_cleanup_errors=True) as td:
            store = Path(td)
            profile = si.create_profile(store, "테스트 화자", "unused.wav")
            assert profile["name"] == "테스트 화자"
            assert len(si.list_profiles(store)) == 1
            result = si.compare_to_profile(store, profile["profile_id"], "unused.wav")
            assert result["cosine_similarity"] == 1.0
            assert result["score_kind"] == "cosine_similarity_not_probability"
            assert si.delete_profile(store, profile["profile_id"]) is True
            assert si.list_profiles(store) == []
    finally:
        si.extract_embedding = original


def test_speaker_profile_api_consent_and_registration():
    import io
    from fastapi.testclient import TestClient
    import app.main as main

    original = main.speaker_identity.create_profile
    main.speaker_identity.create_profile = lambda store, name, path: {
        "profile_id": "a" * 32, "name": name, "created_at": "2026-01-01T00:00:00+00:00",
        "model": "test", "enrollment_audio": {"duration_seconds": 12}, "consent_recorded": True,
    }
    try:
        client = TestClient(main.app)
        no_consent = client.post("/api/speaker-profiles", data={"name": "테스트", "consent": "false"},
                                 files={"sample_audio": ("sample.wav", b"wav", "audio/wav")})
        assert no_consent.status_code == 400
        ok = client.post("/api/speaker-profiles", data={"name": "테스트", "consent": "true"},
                         files={"sample_audio": ("sample.wav", b"wav", "audio/wav")})
        assert ok.status_code == 200, ok.text
        assert ok.json()["profile"]["profile_id"] == "a" * 32
    finally:
        main.speaker_identity.create_profile = original




def test_korean_phoneme_comparison():
    from app.korean_phonemes import compare_phonemes, split_syllable
    assert split_syllable('각') == {'syllable':'각','initial':'ㄱ','medial':'ㅏ','final':'ㄱ'}
    result = compare_phonemes('가각', '가간')
    assert result['available'] is True
    assert result['units'][0]['differences'] == []
    assert any(x['part'] == 'final' for x in result['units'][1]['differences'])
    assert 'not_acoustic_phoneme_detection' in result['units'][0]['assessment_basis']


def test_pronunciation_history():
    from tempfile import TemporaryDirectory
    from pathlib import Path
    from app import pronunciation_history as ph
    with TemporaryDirectory(ignore_cleanup_errors=True) as td:
        db = Path(td) / 'history.sqlite3'
        key_dir = Path(td) / 'private'; key_dir.mkdir()
        from cryptography.fernet import Fernet
        (key_dir / 'voiceprint.key').write_bytes(Fernet.generate_key())
        ph.init_db(db)
        ph.add_session(db, 'profile1', 'baseline', 70, {'initial':3,'medial':2,'final':1}, 'singing', {'median_hz':220,'range_semitones':18,'vibrato_rate_hz':5.2,'vibrato_depth_cents_approx':30,'voiced_ratio':75})
        ph.add_session(db, 'profile1', 'followup', 82, {'initial':1,'medial':1,'final':0}, 'singing', {'median_hz':225,'range_semitones':19,'vibrato_rate_hz':5.5,'vibrato_depth_cents_approx':28,'voiced_ratio':80})
        result = ph.compare_progress(db, 'profile1')
        assert result['available'] is True
        assert result['score_change'] == 12
        assert result['component_change']['final'] == -1
        assert result['vocal_change']['median_hz'] == 5.0
        import sqlite3
        con = sqlite3.connect(db)
        try:
            raw = str(con.execute('SELECT profile_token,payload_encrypted FROM encrypted_sessions').fetchone())
        finally:
            con.close()
        assert 'profile1' not in raw and 'baseline' not in raw
        assert ph.delete_profile_history(db, 'profile1') == 2


def test_voiceprint_encryption_at_rest():
    import numpy as np, json
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from app import speaker_identity as si
    original = si.extract_embedding
    si.extract_embedding = lambda _path: (np.asarray([0.6,0.8],dtype=np.float32), {'duration_seconds':10,'sample_rate':16000,'rms':0.1,'model':'test','embedding_dimensions':2})
    try:
        with TemporaryDirectory(ignore_cleanup_errors=True) as td:
            store = Path(td) / 'speaker_profiles'
            profile = si.create_profile(store, '개인', 'unused.wav')
            saved = json.loads((store / f"{profile['profile_id']}.json").read_text(encoding='utf-8'))
            assert 'embedding_encrypted' in saved and 'embedding' not in saved
            assert (Path(td) / 'private' / 'voiceprint.key').exists()
            result = si.compare_to_profile(store, profile['profile_id'], 'unused.wav')
            assert result['cosine_similarity'] > 0.99
            assert si.delete_profile(store, profile['profile_id']) is True
            assert not (Path(td) / 'private' / 'voiceprint.key').exists()
    finally:
        si.extract_embedding = original


if __name__ == "__main__":
    test_hangul(); test_text_alignment(); test_identical_text()
    test_lyric_only_analysis_flow()
    test_reference_audio_analysis_flow()
    test_audio_preprocessing_quality_and_output()
    test_mobile_pwa_routes()
    test_speaker_profile_store_without_model_download()
    test_speaker_profile_api_consent_and_registration()
    test_korean_phoneme_comparison()
    test_pronunciation_history()
    test_voiceprint_encryption_at_rest()
    print("smoke + audio preprocessing + lyric-only + reference-audio + mobile PWA + speaker profile + Korean jamo + progress history + encryption: PASS")



# ---------------- v1.1.0: 환경 자동 조정 / 모바일 / 연습 프로필 / 접근 토큰 ----------------
def test_environment_report_and_recommendation():
    from app import env_check
    rep = env_check.environment_report()
    assert rep["checks"] and "whisper" in rep and "lan_ips" in rep
    assert env_check.recommend_whisper(2000, {"available": False})["WHISPER_MODEL"] == "tiny"
    assert env_check.recommend_whisper(8000, {"available": False})["WHISPER_MODEL"] == "base"
    assert env_check.recommend_whisper(16000, {"available": False})["WHISPER_DEVICE"] == "cpu"
    gpu = env_check.recommend_whisper(16000, {"available": True, "name": "X", "vram_mb": 8192})
    assert gpu["WHISPER_DEVICE"] == "cuda" and gpu["WHISPER_COMPUTE_TYPE"] == "float16"


def test_resolve_settings_cpu_never_float16(monkeypatch):
    from app import env_check
    monkeypatch.setenv("WHISPER_DEVICE", "cpu")
    monkeypatch.setenv("WHISPER_COMPUTE_TYPE", "float16")
    monkeypatch.setenv("WHISPER_MODEL", "auto")
    r = env_check.resolve_whisper_settings()
    assert r["device"] == "cpu" and r["compute_type"] == "int8" and r["model"]


def test_dotenv_loader_does_not_override(tmp_path, monkeypatch):
    from app import env_check
    f = tmp_path / ".env"
    f.write_text("\ufeffVPA_TEST_A=1\nVPA_TEST_B=\"two\"\n# c\nVPA_TEST_C=\n", encoding="utf-8")
    monkeypatch.setenv("VPA_TEST_A", "keep")
    monkeypatch.delenv("VPA_TEST_B", raising=False)
    env_check.load_dotenv(f)
    import os
    assert os.environ["VPA_TEST_A"] == "keep" and os.environ["VPA_TEST_B"] == "two" and "VPA_TEST_C" not in os.environ
    monkeypatch.delenv("VPA_TEST_B", raising=False)


def test_environment_api_and_health():
    from fastapi.testclient import TestClient
    import app.main as main
    c = TestClient(main.app)
    env = c.get("/api/environment").json()
    assert env["checks"] and "model_in_use" in env and "data_dir" in env
    h = c.get("/api/health").json()
    assert h["version"] == "1.3.2" and "ffmpeg" in h and h["token_required"] is False
    page = c.get("/").text
    assert 'id="envCard"' in page and 'id="secureBanner"' in page and "createPracticeProfile" in page


def test_practice_profile_history_without_voiceprint():
    import io, numpy as np, soundfile as sf
    from fastapi.testclient import TestClient
    import app.main as main
    c = TestClient(main.app)
    assert c.post("/api/practice-profiles", data={"name": "연습", "consent": "false"}).status_code == 400
    r = c.post("/api/practice-profiles", data={"name": "연습 프로필", "consent": "true"})
    assert r.status_code == 200, r.text
    pid = r.json()["profile"]["profile_id"]
    listed = [x for x in c.get("/api/speaker-profiles").json()["profiles"] if x["profile_id"] == pid][0]
    assert listed["has_voiceprint"] is False

    class Seg: start, end, text = 0.0, 1.0, "hello"
    class Info: language, language_probability = "en", 0.9
    class Fake:
        def transcribe(self, *a, **k): return iter([Seg()]), Info()
    orig = main.get_model; main.get_model = lambda: Fake()
    try:
        buf = io.BytesIO(); t = np.arange(16000) / 16000
        sf.write(buf, 0.1 * np.sin(2 * np.pi * 220 * t), 16000, format="WAV")
        for stage in ("baseline", "followup"):
            resp = c.post("/api/analyze", files={"user_audio": ("u.wav", buf.getvalue(), "audio/wav")},
                          data={"lyrics": "hello world", "language": "en", "task": "reading",
                                "speaker_profile_id": pid, "session_stage": stage, "history_consent": "true"})
            assert resp.status_code == 200, resp.text
            body = resp.json()
            assert body["speaker_match"]["available"] is False and "연습 프로필" in body["speaker_match"]["note"]
            assert body["pronunciation_history"]["stored_data"] == "encrypted_aggregated_metrics_only"
        hist = c.get(f"/api/pronunciation-history/{pid}").json()
        assert hist["available"] is True and len(hist["sessions"]) >= 2
    finally:
        main.get_model = orig
        c.delete(f"/api/speaker-profiles/{pid}")


def test_access_token_guard(monkeypatch):
    from fastapi.testclient import TestClient
    import app.main as main
    monkeypatch.setattr(main, "ACCESS_TOKEN", "s3cret")
    c = TestClient(main.app)
    assert c.get("/api/speaker-profiles").status_code == 401
    assert c.get("/").status_code == 401
    assert c.get("/api/health").status_code == 200  # 상태 확인은 개방(민감정보 없음)
    assert c.get("/api/speaker-profiles", headers={"x-access-token": "wrong"}).status_code == 401
    ok = c.get("/api/speaker-profiles", headers={"x-access-token": "s3cret"})
    assert ok.status_code == 200
    r = c.get("/?token=s3cret", follow_redirects=False)  # 토큰 링크 → 쿠키 발급 후 이동
    assert r.status_code == 303 and "vpa_token" in r.headers.get("set-cookie", "")
    assert c.get("/api/speaker-profiles").status_code == 200  # 쿠키로 계속 접근


def test_model_fallback_when_gpu_fails(monkeypatch):
    import app.main as main
    calls = []
    class W:
        def __init__(self, size, device, compute_type):
            calls.append((size, device, compute_type))
            if device == "cuda": raise RuntimeError("no cuda")
    monkeypatch.setattr(main, "WhisperModel", W)
    monkeypatch.setattr(main, "_model", None)
    monkeypatch.setattr(main, "DEVICE", "cuda"); monkeypatch.setattr(main, "COMPUTE_TYPE", "float16")
    main.get_model()
    assert calls[0][1] == "cuda" and calls[-1][1] == "cpu" and calls[-1][2] == "int8"
    assert main._model_info["fallback"]


def test_self_signed_cert_for_mobile(tmp_path, monkeypatch):
    import app_launcher
    monkeypatch.setenv("VPA_DATA_DIR", str(tmp_path))
    crt, key = app_launcher.ensure_self_signed_cert(["192.168.0.10"])
    from cryptography import x509
    cert = x509.load_pem_x509_certificate(crt.read_bytes())
    san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    assert "192.168.0.10" in [str(i) for i in san.get_values_for_type(x509.IPAddress)]
    assert app_launcher.ensure_self_signed_cert(["192.168.0.10"]) == (crt, key)  # 재사용


def test_batch_files_are_utf8_crlf():
    from pathlib import Path
    root = Path(__file__).parent
    for f in root.glob("*.bat"):
        raw = f.read_bytes()
        raw.decode("utf-8")
        assert b"\r\n" in raw and b"\n" not in raw.replace(b"\r\n", b""), f"{f.name}: CRLF 줄바꿈이어야 합니다"
        assert b"chcp 65001" in raw, f"{f.name}: UTF-8 코드페이지(chcp 65001) 필요"
        assert not raw.startswith(b"\xef\xbb\xbf"), f"{f.name}: BOM 없이 저장해야 합니다"


def test_history_db_connections_are_closed(tmp_path):
    """Windows WinError 32 회귀 테스트: 이력 함수 사용 후 DB 파일을 열고 있는 핸들이 없어야 한다."""
    import os, sys
    from cryptography.fernet import Fernet
    from app import pronunciation_history as ph
    (tmp_path / "private").mkdir()
    (tmp_path / "private" / "voiceprint.key").write_bytes(Fernet.generate_key())
    db = tmp_path / "h.sqlite3"
    ph.init_db(db)
    ph.add_session(db, "p", "baseline", 50, {"initial": 1, "medial": 0, "final": 0}, "reading")
    ph.get_history(db, "p"); ph.compare_progress(db, "p"); ph.delete_profile_history(db, "p")
    if sys.platform.startswith("linux"):
        held = [os.readlink(f"/proc/self/fd/{fd}") for fd in os.listdir("/proc/self/fd") if os.path.exists(f"/proc/self/fd/{fd}")]
        assert not [h for h in held if h.endswith("h.sqlite3")], "닫히지 않은 SQLite 연결이 있습니다"
    db.unlink()  # Windows 에서는 열린 핸들이 있으면 여기서 PermissionError
    assert not list(tmp_path.glob("h.sqlite3*"))  # -wal/-shm 보조 파일이 남지 않아야 함


# ---------------- v1.2.0: AI 음소 엔진 / 목소리 분리 / 음성지문·발음습관 학습 ----------------
def _synth_voice(f0, dur, formants=(700, 1200, 2600), seed=0):
    import numpy as np
    sr = 16000
    t = np.arange(int(dur * sr)) / sr
    f = f0 * (1 + 0.03 * np.sin(2 * np.pi * 4 * t))
    ph = 2 * np.pi * np.cumsum(f) / sr
    x = sum(np.sin(k * ph) / k for k in range(1, 25))
    X = np.fft.rfft(x)
    fr = np.fft.rfftfreq(len(x), 1 / sr)
    H = sum(np.exp(-0.5 * ((fr - c) / 150) ** 2) for c in formants) + 0.05
    x = np.fft.irfft(X * H, len(x))
    x = x / np.abs(x).max()
    return (0.3 * x * (0.6 + 0.4 * np.sin(2 * np.pi * 3 * t) ** 2)).astype(np.float32)


def test_korean_g2p_rules():
    from app.korean_g2p import text_to_phonemes
    cases = {"국물": "궁물", "값이": "갑씨", "좋아": "조아", "꽃이": "꼬치", "같이": "가치", "신라": "실라", "학교": "학꾜",
             "입학": "이팍", "독립": "동닙", "많이": "마니", "먹었다": "머걷따"}
    for src, want in cases.items():
        assert text_to_phonemes(src)["surface_text"].replace(" ", "") == want, src
    assert text_to_phonemes("국물")["rules_applied"] >= 1


def _ctc_posteriors(tokens, n_vocab, drop=None, sub=None, frames=6):
    import numpy as np
    rows = []
    for i, tk in enumerate(tokens):
        if drop == i:
            continue
        t = sub[1] if (sub and sub[0] == i) else tk
        for _ in range(frames):
            r = np.full(n_vocab, 0.01)
            r[t] = 0.9
            rows.append(r)
        r = np.full(n_vocab, 0.01)
        r[0] = 0.9
        rows.append(r)
    p = np.array(rows)
    p = p / p.sum(1, keepdims=True)
    return np.log(p)


def test_ctc_substitution_and_deletion_are_distinguished():
    from app import ctc_tools
    toks = [3, 5, 6, 7, 2]
    ok = ctc_tools.score_segments(*(lambda lp: (lp, toks, ctc_tools.forced_align(lp, toks, 0), 0))(_ctc_posteriors(toks, 10)))
    assert all(r["status"] == "ok" for r in ok)
    lp = _ctc_posteriors(toks, 10, sub=(2, 8))
    rows = ctc_tools.score_segments(lp, toks, ctc_tools.forced_align(lp, toks, 0), 0)
    assert rows[2]["status"] == "substituted" and rows[2]["heard_as"] == 8
    lp = _ctc_posteriors(toks, 10, drop=3)
    rows = ctc_tools.score_segments(lp, toks, ctc_tools.forced_align(lp, toks, 0), 0)
    assert rows[3]["status"] == "missing"
    ops = ctc_tools.edit_ops([1, 2, 3], [1, 3])
    assert [o["op"] for o in ops] == ["match", "del", "match"]


def test_voice_isolation_finds_voice_and_flags_noise_only():
    import numpy as np
    from app import voice_isolation as vi
    rng = np.random.default_rng(1)
    sil = lambda d: (rng.standard_normal(int(d * 16000)) * 0.01).astype(np.float32)
    wave = np.concatenate([sil(1), _synth_voice(120, 2, seed=1), sil(1), _synth_voice(120, 2, seed=2), sil(1)])
    out, rep = vi.isolate_voice(wave + (rng.standard_normal(len(wave)) * 0.02).astype(np.float32))
    assert len(out) == len(wave) and 3.5 < rep["voice_seconds"] < 5.0 and len(rep["segments"]) == 2
    assert rep["segments"][0]["start"] < 1.3 and rep["segments"][0]["end"] > 2.8
    # 소음만 있으면 경고
    _, rep2 = vi.isolate_voice((rng.standard_normal(16000 * 3) * 0.05).astype(np.float32))
    assert rep2["voice_seconds"] < 0.5 and rep2["warnings"]


def test_voiceprint_lite_learns_and_rejects_other_voice(tmp_path):
    from app import speaker_identity, voiceprint_engine as vp
    store = tmp_path / "speaker_profiles"
    store.mkdir()
    import numpy as np
    eng = vp.VoiceprintEngine(store)
    me = lambda seed, dur=5: _synth_voice(120, dur, (700, 1200, 2600), seed)
    other = _synth_voice(200, 5, (500, 1800, 3000), 9)
    eng.enroll("p1", np.concatenate([me(1, 6), me(2, 6), me(3, 6)]))
    same, diff = eng.verify("p1", me(9)), eng.verify("p1", other)
    assert same["same_speaker"] and not diff["same_speaker"] and same["match_score"] > diff["match_score"] + 40
    assert eng.learn("p1", me(11))["learned"] is True
    assert eng.learn("p1", other)["learned"] is False   # 다른 사람 목소리는 학습 오염 방지로 거부
    # 암호화 저장: 평문 특징 벡터가 파일에 없어야 함
    raw = (store / "p1.lite.enc").read_bytes()
    assert b"mean" not in raw and eng.summary("p1")["trained"]
    eng.delete("p1")
    assert eng.load("p1") is None


def test_pronunciation_learning_tracks_habits(tmp_path):
    from app import pronunciation_learning as pl
    store = tmp_path / "speaker_profiles"
    store.mkdir()
    bad = {"symbol": "ㄹ", "status": "substituted", "score": 10, "heard_as": {"label": "ㄴ"}}
    good = {"symbol": "ㅏ", "status": "ok", "score": 95}
    pl.record(store, "p1", [bad, good])
    s1 = pl.profile_summary(store, "p1")
    assert s1["weak_habits"] == []           # 1번 틀렸다고 습관으로 단정하지 않음
    for _ in range(5):
        pl.record(store, "p1", [bad, good])
    s2 = pl.profile_summary(store, "p1")
    assert s2["weak_habits"] and s2["weak_habits"][0]["symbol"] == "ㄹ"
    assert s2["weak_habits"][0]["often_heard_as"][0]["label"] == "ㄴ"
    u = [dict(bad)]
    assert pl.annotate(store, "p1", u) == 1 and u[0]["personal"]["habitual"]
    assert pl.reset(store, "p1") and pl.profile_summary(store, "p1")["sessions"] == 0


def _tiny_backend():
    import torch  # noqa: F401
    from transformers import Wav2Vec2Config, Wav2Vec2ForCTC
    from app import korean_g2p, phoneme_engine as pe
    vocab = {"<pad>": 0, "|": 1}
    for lab in sorted(korean_g2p.ALL_LABELS):
        vocab[lab] = len(vocab)
    cfg = Wav2Vec2Config(vocab_size=len(vocab), hidden_size=32, num_hidden_layers=2, num_attention_heads=2,
                         intermediate_size=64, conv_dim=(16, 16, 16), conv_stride=(5, 2, 2), conv_kernel=(10, 3, 3),
                         num_feat_extract_layers=3, num_conv_pos_embeddings=16, num_conv_pos_embedding_groups=2, pad_token_id=0)
    return pe.TorchCTCBackend(Wav2Vec2ForCTC(cfg), vocab, 0, model_id="tiny-test")


def test_phoneme_engine_plumbing_with_tiny_torch_model(tmp_path):
    import pytest
    pytest.importorskip("torch")
    pytest.importorskip("transformers")
    import numpy as np
    from app import phoneme_engine as pe
    eng = pe.PhonemeEngine(tmp_path, backend=_tiny_backend())
    wave = (np.random.default_rng(0).standard_normal(16000 * 3) * 0.1).astype(np.float32)
    r = eng.analyze(wave, "국물이 좋아", "ko", observe=True)
    assert r["available"] and r["units"] and r["expected_surface"]
    assert {"symbol", "start", "end", "score", "status", "heard_as"} <= set(r["units"][0])
    assert 0 <= r["summary"]["phoneme_error_rate"] <= 1
    assert not eng.analyze(wave, "", "ko")["available"]
    # 모델 미설치/미다운로드 상황은 예외 대신 안내를 돌려줘야 한다
    bare = pe.PhonemeEngine(tmp_path, model_id="no/such-model")
    bare.backend = None
    res = bare.analyze(wave, "안녕", "ko")
    assert res["available"] is False and res["reason"]


def test_ai_api_flow_with_tiny_model_and_learning():
    import io
    import pytest
    pytest.importorskip("torch")
    pytest.importorskip("transformers")
    import numpy as np
    import soundfile as sf
    from fastapi.testclient import TestClient
    import app.main as main
    from app import phoneme_engine as pe

    class Seg:
        start, end, text = 0.0, 3.0, "국물이 좋아"
    class Info:
        language, language_probability = "ko", 0.99
    class FakeModel:
        def transcribe(self, *a, **k):
            return iter([Seg()]), Info()

    def wav_bytes(seconds=6):
        buf = io.BytesIO()
        sf.write(buf, _synth_voice(120, seconds, seed=3), 16000, format="WAV")
        buf.seek(0)
        return buf

    orig_model, saved = main.get_model, dict(pe._engines)
    main.get_model = lambda: FakeModel()
    pe._engines[pe.DEFAULT_KO_MODEL] = pe.PhonemeEngine(main.DATA, backend=_tiny_backend())
    pid = None
    try:
        c = TestClient(main.app)
        assert c.get("/api/ai-engine").json()["voiceprint_lite"] is True
        pid = c.post("/api/practice-profiles", data={"name": "AI테스트", "consent": "true"}).json()["profile"]["profile_id"]
        # 동의 없이는 음성 학습 불가
        assert c.post(f"/api/voiceprint-learn/{pid}", data={"consent": "false"}, files={"sample_audio": ("a.wav", wav_bytes(), "audio/wav")}).status_code == 400
        r = c.post(f"/api/voiceprint-learn/{pid}", data={"consent": "true"}, files={"sample_audio": ("a.wav", wav_bytes(10), "audio/wav")})
        assert r.status_code == 200 and r.json()["saved"], r.text
        d = c.post("/api/analyze", data={"lyrics": "국물이 좋아", "language": "ko", "task": "reading", "separate_vocals": "false",
                                         "speaker_profile_id": pid, "history_consent": "true", "ai_engine": "true", "ai_learn": "true"},
                   files={"user_audio": ("u.wav", wav_bytes(), "audio/wav")})
        assert d.status_code == 200, d.text
        ai = d.json()["ai_analysis"]
        assert ai["enabled"] and ai["phoneme_analysis"]["available"] and ai["voice_isolation"]["voice_seconds"] > 1
        assert ai["voiceprint"]["available"] and ai["pronunciation_learning"]["recorded"] is True
        summ = c.get(f"/api/pronunciation-learning/{pid}").json()
        assert summ["voiceprint"]["trained"] and summ["pronunciation"]["sessions"] == 1
        # AI 를 끄면 기존 흐름 그대로
        d2 = c.post("/api/analyze", data={"lyrics": "국물이 좋아", "language": "ko", "task": "reading", "separate_vocals": "false"},
                    files={"user_audio": ("u.wav", wav_bytes(), "audio/wav")})
        assert d2.status_code == 200 and d2.json()["ai_analysis"]["enabled"] is False
        assert c.delete(f"/api/pronunciation-learning/{pid}").json()["reset"]
    finally:
        main.get_model = orig_model
        pe._engines.clear()
        pe._engines.update(saved)
        if pid:
            TestClient(main.app).delete(f"/api/speaker-profiles/{pid}")


def test_ai_install_scripts_utf8_crlf():
    from pathlib import Path
    root = Path(__file__).parent
    bat = (root / "install_ai_engine_windows.bat").read_bytes()
    assert b"\r\n" in bat and b"\n" not in bat.replace(b"\r\n", b"") and not bat.startswith(b"\xef\xbb\xbf")
    bat.decode("utf-8")
    assert b"chcp 65001" in bat
    assert "torch" in (root / "requirements-ai.txt").read_text(encoding="utf-8")


# ---------------- v1.2.2: 창 없이 실행 / 종료 버튼 / PC 녹음 UI ----------------
def test_shutdown_endpoint_only_from_this_pc(monkeypatch):
    from fastapi.testclient import TestClient
    import app.main as main
    called = []
    monkeypatch.setattr(main, "_schedule_exit", lambda *a, **k: called.append(1))
    # 다른 기기(testclient)에서는 거부
    assert TestClient(main.app).post("/api/shutdown").status_code == 403 and not called
    # 이 PC(127.0.0.1)에서는 허용
    r = TestClient(main.app, client=("127.0.0.1", 50000)).post("/api/shutdown")
    assert r.status_code == 200 and r.json()["shutting_down"] and called


def test_recorder_ui_and_hidden_launch_files():
    from pathlib import Path
    root = Path(__file__).parent
    html = (root / "app" / "static" / "index.html").read_text(encoding="utf-8")
    for key in ("micSelect", "levelBar", "saveRecBtn", "quitProgram", "echoCancellation:false"):
        assert key in html, key
    run = (root / "run_windows.bat").read_bytes()
    assert b"pythonw.exe" in run and b"--hidden" in run          # 평소 실행은 콘솔 창 없이
    assert b"python.exe" in (root / "run_windows_debug.bat").read_bytes()  # 문제 확인용은 창 표시
    vbs = (root / "VoiceAnalyzer.vbs").read_bytes()
    vbs.decode("ascii")                                          # VBS 는 ASCII 만(한글 깨짐 방지)
    assert b"\r\n" in vbs and b", 0, False" in vbs               # 창 스타일 0 = 숨김
    stop = (root / "stop_windows.bat").read_bytes()
    assert b"app_launcher.py" in stop and b"\r\n" in stop


def test_launcher_single_instance_and_log(tmp_path, monkeypatch):
    import importlib
    monkeypatch.setenv("VPA_DATA_DIR", str(tmp_path))
    launcher = importlib.import_module("app_launcher")
    assert launcher._port_busy(1) is False and launcher._already_running(1, wait=0.1) is False
    log = launcher._redirect_output_to_log()
    import sys
    out, err = sys.stdout, sys.stderr
    try:
        print("hello-log")
        sys.stdout.flush()
        assert "hello-log" in log.read_text(encoding="utf-8") and log.parent == tmp_path / "logs"
    finally:
        sys.stdout.close()
        sys.stdout, sys.stderr = sys.__stdout__, sys.__stderr__


# ---------------- v1.3.0: PC+모바일 통합 / 구글 시트 동기화 ----------------
class _FakeAppsScript:
    """진짜 Code.gs 를 node 로 실행하는 '가짜 구글'. 실제 Apps Script 처럼 POST → 302 → GET 으로 결과를 돌려준다."""

    def __init__(self, tmp_path, token="tok123"):
        import http.server, subprocess, threading, shutil
        self.state = tmp_path / "gs_state.json"
        self.token, self.down, self.html, self.hits = token, False, False, 0
        runner = Path(__file__).parent / "google_apps_script" / "mock_runner.js"
        outer, results = self, {}

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                outer.hits += 1
                body = self.rfile.read(int(self.headers.get("Content-Length", 0))).decode("utf-8")
                if outer.down:
                    self.send_response(503); self.end_headers(); return
                if outer.html:
                    text = "<html>login</html>"
                else:
                    req = json.dumps({"properties": {"VPA_TOKEN": outer.token}, "body": body})
                    text = subprocess.run(["node", str(runner), str(outer.state)], input=req, capture_output=True,
                                          text=True, encoding="utf-8", timeout=60).stdout
                rid = str(len(results)); results[rid] = text
                self.send_response(302); self.send_header("Location", f"/echo/{rid}"); self.end_headers()

            def do_GET(self):
                if self.path.startswith("/echo/"):
                    data = results[self.path.split("/")[-1]].encode("utf-8")
                    self.send_response(200); self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)
                else:
                    self.send_response(404); self.end_headers()

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_port}/macros/s/FAKE/exec"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def rows(self, sheet):
        st = json.loads(self.state.read_text(encoding="utf-8")) if self.state.exists() else {"sheets": {}}
        return st["sheets"].get(sheet, {"rows": []})["rows"]

    def close(self):
        self.httpd.shutdown()


import json
from pathlib import Path


def _node_available():
    import shutil
    return shutil.which("node") is not None


def test_code_gs_columns_match_python_schema():
    import pytest, subprocess
    if not _node_available():
        pytest.skip("node 없음")
    from app import sheets_sync as ss
    js = ("const vm=require('vm'),fs=require('fs');const c=vm.createContext({});"
          "vm.runInContext(fs.readFileSync('google_apps_script/Code.gs','utf8')+';this.out=JSON.stringify({C:COLUMNS,V:SCHEMA_VERSION});',c);"
          "console.log(c.out)")
    out = json.loads(subprocess.run(["node", "-e", js], capture_output=True, text=True, encoding="utf-8",
                                    cwd=str(Path(__file__).parent)).stdout)
    assert out["V"] == ss.SCHEMA_VERSION and out["C"] == ss.COLUMNS  # 열 순서/이름이 한 글자도 다르면 안 됨


def test_sheets_sync_two_devices_consistency_and_idempotency(tmp_path):
    import pytest
    if not _node_available():
        pytest.skip("node 없음")
    from app import sheets_sync as ss
    fake = _FakeAppsScript(tmp_path)
    try:
        a, b = ss.SheetsSync(tmp_path / "A"), ss.SheetsSync(tmp_path / "B")
        assert a.device_id != b.device_id
        got_a, got_b = {"a": [], "p": []}, {"a": [], "p": []}
        a.set_handlers(lambda r: got_a["a"].append(r), lambda r: got_a["p"].append(r))
        b.set_handlers(lambda r: got_b["a"].append(r), lambda r: got_b["p"].append(r))
        # 보안/검증: 엉뚱한 주소, 동의 없이 켜기 금지
        with pytest.raises(ss.SyncError):
            a.set_config(url="https://evil.example.com/x", token="t")
        with pytest.raises(ss.SyncError):
            a.set_config(enabled=True, consent=False, url=fake.url, token="tok123", learner="원성룡")
        for d, name in ((a, "집PC"), (b, "휴대폰서버")):
            d.set_config(enabled=True, consent=True, url=fake.url, token="tok123", learner="원성룡", device_name=name, profile_id="p1")
        assert a.ping()["schema"] == ss.SCHEMA_VERSION

        units = [{"symbol": "ㄹ", "status": "substituted", "score": 20, "heard_as": {"label": "ㄴ"}},
                 {"symbol": "ㄹ", "status": "ok", "score": 90}, {"symbol": "ㅏ", "status": "ok", "score": 95}]
        recs = a.build_records("an1", "baseline", 81.5, {"initial": 1, "medial": 0, "final": 2}, "singing", "ko",
                               {"median_hz": 220.0}, 0.12, units, "mobile")
        assert [r["kind"] for r in recs] == ["analysis", "phoneme", "phoneme"]
        assert not any(k in json.dumps(recs) for k in ("voiceprint", "embedding", "lyrics", "recognized"))
        a.enqueue(recs)
        assert a.pending_count() == 3
        r1 = a.sync_now(force=True)
        assert r1["ok"] and r1["pushed"] == 3 and a.pending_count() == 0
        assert len(fake.rows("분석기록")) == 2 and len(fake.rows("음소기록")) == 3  # 머리글 + 데이터

        # 같은 기록을 또 보내도 줄이 늘지 않는다(멱등) + 텍스트 열이 문자열로 유지
        a.enqueue(recs); a.sync_now(force=True)
        assert len(fake.rows("분석기록")) == 2 and len(fake.rows("음소기록")) == 3

        # 다른 기기: 한 번만 반영, 내 기록은 내가 다시 받지 않음
        r2 = b.sync_now(force=True)
        assert r2["ok"] and r2["pulled"]["applied"] == 3 and len(got_b["a"]) == 1 and len(got_b["p"]) == 2
        an = got_b["a"][0]
        assert an["score"] == 81.5 and an["final_errors"] == 2 and an["client"] == "mobile" and an["device_name"] == "집PC"
        ph = {p["symbol"]: p for p in got_b["p"]}
        assert ph["ㄹ"]["n"] == 2 and ph["ㄹ"]["err"] == 1 and json.loads(ph["ㄹ"]["heard"]) == {"ㄴ": 1}
        b.sync_now(force=True); b.reset_cursor(); b.sync_now(force=True)  # 커서를 되돌려 전체 재수신해도
        assert len(got_b["a"]) == 1 and len(got_b["p"]) == 2               # 이중 반영 없음
        a.sync_now(force=True)
        assert got_a["a"] == [] and got_a["p"] == []

        # 다른 학습자 기록은 섞이지 않는다
        c = ss.SheetsSync(tmp_path / "C")
        got_c = []
        c.set_handlers(lambda r: got_c.append(r), lambda r: got_c.append(r))
        c.set_config(enabled=True, consent=True, url=fake.url, token="tok123", learner="다른사람", profile_id="p9")
        assert c.sync_now(force=True)["pulled"]["applied"] == 0 and got_c == []

        # 설정은 암호화 저장(평문 토큰이 디스크에 없음) + 상태에 토큰 미노출
        raw = b"".join(p.read_bytes() for p in (tmp_path / "A" / "sync").glob("*") if p.is_file())
        assert b"tok123" not in raw and "tok123" not in json.dumps(a.status())
    finally:
        fake.close()


def test_sheets_sync_failures_keep_outbox_and_backoff(tmp_path):
    import pytest
    if not _node_available():
        pytest.skip("node 없음")
    from app import sheets_sync as ss
    fake = _FakeAppsScript(tmp_path)
    try:
        a = ss.SheetsSync(tmp_path / "A")
        a.set_config(enabled=True, consent=True, url=fake.url, token="WRONG", learner="나", profile_id="p1")
        a.enqueue(a.build_records("x1", "practice", 70, {}, "reading", "ko", None, None, None, "pc"))
        r = a.sync_now(force=True)
        assert not r["ok"] and "토큰" in r["error"] and a.pending_count() == 1  # 실패하면 편지함에 그대로
        assert a.failures == 1 and a.sync_now()["skipped"]                       # 곧바로 재시도하지 않음(백오프)
        a.set_config(token="tok123")
        fake.down = True
        assert not a.sync_now(force=True)["ok"] and a.pending_count() == 1 and a.failures == 2
        fake.down, fake.html = False, True
        assert "로그인" in a.sync_now(force=True)["error"] and a.pending_count() == 1
        fake.html = False
        ok = a.sync_now(force=True)
        assert ok["ok"] and ok["pushed"] == 1 and a.pending_count() == 0 and a.failures == 0
        assert a.status()["last_error"] is None
    finally:
        fake.close()


def test_sync_api_flow_privacy_and_history_merge(tmp_path, monkeypatch):
    import io
    import pytest
    if not _node_available():
        pytest.skip("node 없음")
    from fastapi.testclient import TestClient
    import app.main as main
    from app import sheets_sync as ss

    fake = _FakeAppsScript(tmp_path)
    other = ss.SheetsSync(tmp_path / "OTHER")  # 다른 기기(예: 사무실 PC)
    pid = None
    try:
        c = TestClient(main.app)
        pid = c.post("/api/practice-profiles", data={"name": "동기화테스트", "consent": "true"}).json()["profile"]["profile_id"]
        # 동의 없이는 켤 수 없다 / 잘못된 주소는 거부
        assert c.post("/api/sync/config", json={"enabled": True, "url": fake.url, "token": "tok123", "learner": "L"}).status_code == 400
        assert c.post("/api/sync/config", json={"url": "https://example.com/x"}).status_code == 400
        st = c.post("/api/sync/config", json={"enabled": True, "consent": True, "url": fake.url, "token": "tok123",
                                              "learner": "원성룡", "device_name": "이PC", "profile_id": pid}).json()
        assert st["enabled"] and st["token_set"] and "tok123" not in json.dumps(st)
        assert c.post("/api/sync/test").json()["ok"] is True

        # 다른 기기가 시트에 쓴 기록 → 이 서버의 이력/학습으로 합쳐진다
        other.set_config(enabled=True, consent=True, url=fake.url, token="tok123", learner="원성룡", device_name="사무실PC", profile_id="px")
        other.enqueue(other.build_records("remote1", "followup", 90.0, {"initial": 0, "medial": 1, "final": 0}, "singing", "ko",
                                          {"median_hz": 200.0}, 0.1,
                                          [{"symbol": "ㅅ", "status": "weak", "score": 30, "heard_as": {"label": "ㅆ"}}], "pc"))
        assert other.sync_now(force=True)["ok"]
        r = c.post("/api/sync/now").json()
        assert r["ok"] and r["pulled"]["applied"] == 2, r
        from app import pronunciation_history as ph, pronunciation_learning as pl
        rows = ph.get_history(main.HISTORY_DB, pid)
        assert any(x.get("source", "").startswith("sheet:사무실PC") and x["score"] == 90.0 for x in rows)
        learned = pl.load(main.SPEAKER_PROFILES, pid)
        assert learned["phonemes"]["ㅅ"]["n"] == 1 and learned["phonemes"]["ㅅ"]["err"] == 1 and learned["sessions"] == 1
        c.post("/api/sync/reset-cursor"); c.post("/api/sync/now")
        assert pl.load(main.SPEAKER_PROFILES, pid)["phonemes"]["ㅅ"]["n"] == 1  # 두 번 세지 않음

        # 이 서버에서 분석하면 요약만 시트로 간다(원문·음성지문 없음)
        out = main._queue_sync(pid, True, "practice", 77.0, {"component_error_counts": {"initial": 2}}, "reading", "ko",
                               {"median_hz": 180.0}, {"pronunciation_learning": {"recorded": True},
                                                      "phoneme_analysis": {"summary": {"phoneme_error_rate": 0.2},
                                                                           "units": [{"symbol": "ㄱ", "status": "ok", "score": 88}]}}, "mobile")
        assert out["queued"] and out["records"] == 2
        deadline = __import__("time").time() + 20
        while main.SYNC.pending_count() and __import__("time").time() < deadline:
            __import__("time").sleep(0.3)
        assert main.SYNC.pending_count() == 0
        blob = json.dumps(fake.rows("분석기록") + fake.rows("음소기록"), ensure_ascii=False)
        assert "77" in blob and "mobile" in blob and "embedding" not in blob and "국물" not in blob
        # 동의가 없으면 아무것도 대기열에 넣지 않는다 / 다른 프로필도 보내지 않는다
        assert main._queue_sync(pid, False, "practice", 1, {}, "t", "ko", None, {}, "pc")["queued"] is False
        assert main._queue_sync("other-profile", True, "practice", 1, {}, "t", "ko", None, {}, "pc")["queued"] is False
        # 연결 해제
        assert c.delete("/api/sync/config").json()["disconnected"]
        assert c.get("/api/sync/status").json()["configured"] is False
    finally:
        main.SYNC.clear_config()
        fake.close()
        if pid:
            TestClient(main.app).delete(f"/api/speaker-profiles/{pid}")


def test_loopback_bypass_and_connect_info(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    import app.main as main
    monkeypatch.setattr(main, "ACCESS_TOKEN", "s3cret")
    cf = tmp_path / "ci.json"
    cf.write_text(json.dumps({"pc_url": "http://127.0.0.1:8000/", "phone_urls": ["https://192.168.0.5:8443/?token=s3cret"], "token": "s3cret"}), encoding="utf-8")
    monkeypatch.setattr(main, "CONNECT_FILE", cf)
    pc = TestClient(main.app, client=("127.0.0.1", 5000))
    assert pc.get("/api/sync/status").status_code == 200            # 이 PC: 토큰 없이 사용
    info = pc.get("/api/connect-info").json()
    assert info["available"] and info["phone_urls"][0]["qr"].startswith("data:image/svg+xml;base64,")
    # 터널/프록시를 거친 요청은 127.0.0.1 로 보여도 외부로 취급
    assert pc.get("/api/sync/status", headers={"X-Forwarded-For": "8.8.8.8"}).status_code == 401
    assert pc.get("/api/connect-info", headers={"X-Forwarded-For": "8.8.8.8"}).status_code == 401
    phone = TestClient(main.app, client=("192.168.0.20", 6000))
    assert phone.get("/api/sync/status").status_code == 401
    assert phone.get("/api/sync/status", headers={"x-access-token": "s3cret"}).status_code == 200
    assert phone.get("/api/connect-info", headers={"x-access-token": "s3cret"}).status_code == 403  # 토큰이 있어도 QR 은 PC 에서만


def test_real_analyze_request_flows_to_sheet_without_private_data(tmp_path):
    """/api/analyze 가 실제로 끝까지 돌고, 시트에는 요약·음소 통계만(문장·음성지문 없이) 올라가는지."""
    import io, time
    import pytest
    pytest.importorskip("torch"); pytest.importorskip("transformers")
    if not _node_available():
        pytest.skip("node 없음")
    import soundfile as sf
    from fastapi.testclient import TestClient
    import app.main as main
    from app import phoneme_engine as pe

    class Seg:
        start, end, text = 0.0, 3.0, "국물이 좋아"
    class Info:
        language, language_probability = "ko", 0.99
    class FakeModel:
        def transcribe(self, *a, **k):
            return iter([Seg()]), Info()

    def wav():
        buf = io.BytesIO(); sf.write(buf, _synth_voice(120, 6, seed=5), 16000, format="WAV"); buf.seek(0); return buf

    fake = _FakeAppsScript(tmp_path)
    orig, saved, pid = main.get_model, dict(pe._engines), None
    main.get_model = lambda: FakeModel()
    pe._engines[pe.DEFAULT_KO_MODEL] = pe.PhonemeEngine(main.DATA, backend=_tiny_backend())
    try:
        c = TestClient(main.app)
        pid = c.post("/api/practice-profiles", data={"name": "시트E2E", "consent": "true"}).json()["profile"]["profile_id"]
        assert c.post("/api/sync/config", json={"enabled": True, "consent": True, "url": fake.url, "token": "tok123",
                                                "learner": "E2E", "device_name": "서버A"}).status_code == 200  # 프로필 미지정 → 자동 연결
        d = c.post("/api/analyze", data={"lyrics": "국물이 좋아", "language": "ko", "task": "reading", "separate_vocals": "false",
                                         "speaker_profile_id": pid, "history_consent": "true", "ai_engine": "true", "ai_learn": "true"},
                   files={"user_audio": ("u.wav", wav(), "audio/wav")},
                   headers={"User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) Mobile"})
        assert d.status_code == 200, d.text
        assert d.json()["sheet_sync"]["queued"] is True
        end = time.time() + 30
        while main.SYNC.pending_count() and time.time() < end:
            time.sleep(0.3)
        assert main.SYNC.pending_count() == 0 and main.SYNC.config()["profile_id"] == pid
        a, p = fake.rows("분석기록"), fake.rows("음소기록")
        assert len(a) == 2 and len(p) >= 2
        head = a[0]; row = dict(zip(head, a[1]))
        assert row["client"] == "mobile" and row["learner"] == "E2E" and row["device_name"] == "서버A" and row["stage"] == "practice"
        blob = json.dumps(a + p, ensure_ascii=False)
        assert "국물이 좋아" not in blob and "embedding" not in blob and "voiceprint" not in blob
        # AI 학습을 끄면 음소 통계는 보내지 않는다(로컬 학습과 시트가 어긋나지 않게)
        n_before = len(p)
        d2 = c.post("/api/analyze", data={"lyrics": "국물이 좋아", "language": "ko", "task": "reading", "separate_vocals": "false",
                                          "speaker_profile_id": pid, "history_consent": "true", "ai_engine": "true", "ai_learn": "false"},
                    files={"user_audio": ("u.wav", wav(), "audio/wav")})
        assert d2.status_code == 200
        end = time.time() + 30
        while main.SYNC.pending_count() and time.time() < end:
            time.sleep(0.3)
        assert len(fake.rows("음소기록")) == n_before and len(fake.rows("분석기록")) == 3
    finally:
        main.get_model = orig
        pe._engines.clear(); pe._engines.update(saved)
        main.SYNC.clear_config(); fake.close()
        if pid:
            TestClient(main.app).delete(f"/api/speaker-profiles/{pid}")


# ---------------- v1.3.1: 녹음 취소 / 녹음 보관함(목록·설명·삭제·폴더 열기) ----------------
def test_recordings_store_and_api(tmp_path, monkeypatch):
    import io
    import numpy as np
    import soundfile as sf
    from fastapi.testclient import TestClient
    import app.main as main
    from app import recordings

    store = recordings.RecordingStore(tmp_path)
    monkeypatch.setattr(main, "RECORDINGS", store)
    opened = []
    monkeypatch.setattr(main, "_open_folder", lambda p: opened.append(str(p)))
    monkeypatch.setattr(main, "ACCESS_TOKEN", "s3cret")

    def wav():
        b = io.BytesIO(); sf.write(b, (np.sin(np.linspace(0, 440 * 6.28, 16000)) * 0.1).astype("float32"), 16000, format="WAV"); b.seek(0); return b

    pc = TestClient(main.app, client=("127.0.0.1", 5000))
    r = pc.post("/api/recordings", data={"description": "  가곡   ‘그리움’ 1절 \n"}, files={"audio": ("../../evil name.wav", wav(), "audio/wav")})
    assert r.status_code == 200, r.text
    rec = r.json()
    assert rec["description"] == "가곡 ‘그리움’ 1절" and rec["id"].isalnum() and ".." not in rec["name"] and "/" not in rec["name"]
    saved = list(store.dir.glob(f"{rec['id']}.wav"))
    assert saved and saved[0].parent == store.dir                              # 사용자 입력은 파일 경로에 쓰이지 않음
    assert pc.post("/api/recordings", files={"audio": ("x.exe", wav(), "application/octet-stream")}).status_code == 400
    lst = pc.get("/api/recordings").json()
    assert lst["can_open_folder"] is True and [x["id"] for x in lst["recordings"]] == [rec["id"]]
    a = pc.get(f"/api/recordings/{rec['id']}/audio")
    assert a.status_code == 200 and a.headers["content-type"] == "audio/wav" and len(a.content) > 1000
    assert "attachment" in pc.get(f"/api/recordings/{rec['id']}/audio?download=true").headers.get("content-disposition", "")
    up = pc.patch(f"/api/recordings/{rec['id']}", json={"description": "수정된 설명"}).json()
    assert up["description"] == "수정된 설명" and pc.get("/api/recordings").json()["recordings"][0]["description"] == "수정된 설명"
    assert pc.patch("/api/recordings/" + "0" * 32, json={"description": "x"}).status_code == 404
    assert pc.get("/api/recordings/..%2F..%2Fetc/audio").status_code in (404, 422)
    assert pc.get("/api/recordings/" + "g" * 32 + "/audio").status_code == 404   # 형식이 틀린 id 거부

    # 폴더 열기: 이 PC 에서만 / 휴대폰(토큰 있어도) 거부
    assert pc.post("/api/recordings/open-folder").json()["opened"] is True and opened == [str(store.dir)]
    phone = TestClient(main.app, client=("192.168.0.9", 6000))
    h = {"x-access-token": "s3cret"}
    assert phone.get("/api/recordings", headers=h).json()["can_open_folder"] is False
    assert phone.post("/api/recordings/open-folder", headers=h).status_code == 403 and len(opened) == 1
    assert phone.get("/api/recordings").status_code == 401                        # 토큰 없으면 목록도 못 봄
    ph = phone.post("/api/recordings", headers={**h, "User-Agent": "Mozilla/5.0 (iPhone) Mobile"}, files={"audio": ("m.m4a", wav(), "audio/mp4")}).json()
    assert ph["client"] == "mobile"

    # 파일이 폴더에서 직접 지워지면 목록에서 자동 정리 / 삭제
    (store.dir / f"{ph['id']}.m4a").unlink()
    assert [x["id"] for x in pc.get("/api/recordings").json()["recordings"]] == [rec["id"]]
    assert pc.delete(f"/api/recordings/{rec['id']}").json()["deleted"] is True
    assert not saved[0].exists() and pc.get("/api/recordings").json()["recordings"] == []
    assert pc.delete(f"/api/recordings/{rec['id']}").status_code == 404


def test_recorder_cancel_and_library_ui_present():
    html = (Path(__file__).parent / "app" / "static" / "index.html").read_text(encoding="utf-8")
    for key in ("cancelRecBtn", "cancelRecording", "recCancelled", "recDesc", "recLibCard", "openRecFolder", "useRecording", "discardRecorded"):
        assert key in html, key
