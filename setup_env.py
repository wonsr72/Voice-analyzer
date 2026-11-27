"""환경 자동 설정 (Windows / macOS / Linux 공통).

하는 일
  1) 이 PC 의 Python·메모리·GPU·FFmpeg·eSpeak 상태를 점검
  2) 가상환경(.venv) 생성 및 필수 패키지 설치 (Python 버전에 맞는 numpy 자동 선택)
  3) FFmpeg 가 없으면 pip 패키지(imageio-ffmpeg)로 자동 준비 → 시스템 설치 불필요
  4) 사양에 맞는 Whisper 모델/장치를 추천하여 .env 에 기록 (이미 있으면 덮어쓰지 않음)
  5) 선택 기능 설치:  --with-speaker (음성지문)  --with-extras (WhisperX·Demucs)  --with-ai (AI 음소 엔진)  --system-packages (eSpeak 등)
  6) 마지막에 환경 점검(doctor)과 빠른 자체 테스트 실행

사용:  python setup_env.py [--with-ai] [--with-speaker] [--with-extras] [--system-packages] [--skip-test] [--yes]
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

os.environ.setdefault("PYTHONUTF8", "1")
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
except Exception:
    pass

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from app import env_check  # noqa: E402

IS_WIN = sys.platform.startswith("win")
VENV = ROOT / ".venv"
VENV_PY = VENV / ("Scripts/python.exe" if IS_WIN else "bin/python")


def say(msg: str) -> None:
    print(f"[설정] {msg}", flush=True)


def run(cmd: list[str], check: bool = True, **kw) -> subprocess.CompletedProcess:
    say("실행: " + " ".join(str(c) for c in cmd))
    return subprocess.run(cmd, check=check, **kw)


def check_python() -> None:
    v = sys.version_info
    if not ((3, 10) <= (v.major, v.minor) <= (3, 13)) or sys.maxsize <= 2 ** 32:
        say(f"지원하지 않는 Python 입니다: {sys.version.split()[0]} ({'64' if sys.maxsize > 2**32 else '32'}비트)")
        say("Python 3.10 ~ 3.13 (64비트) 을 설치한 뒤 다시 실행하세요. (https://www.python.org/downloads/)")
        sys.exit(2)


def ensure_venv() -> None:
    if VENV_PY.exists():
        try:
            subprocess.run([str(VENV_PY), "-c", "import sys"], check=True, capture_output=True)
            say(f"기존 가상환경 사용: {VENV}")
            return
        except Exception:
            say("기존 가상환경이 손상되어 다시 만듭니다.")
            shutil.rmtree(VENV, ignore_errors=True)
    say("가상환경(.venv) 생성 중…")
    try:
        run([sys.executable, "-m", "venv", str(VENV)])
    except subprocess.CalledProcessError:
        if not IS_WIN and shutil.which("apt-get"):
            say("python3-venv 패키지가 필요합니다:  sudo apt-get install -y python3-venv python3-pip")
        raise


def pip(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    return run([str(VENV_PY), "-m", "pip", *args], check=check)


def install_requirements(with_extras: bool, with_speaker: bool, with_ai: bool = False) -> None:
    pip("install", "--upgrade", "pip", "wheel", check=False)
    try:
        pip("install", "-r", str(ROOT / "requirements.txt"))
    except subprocess.CalledProcessError:
        say("일괄 설치가 실패했습니다. 한 패키지씩 다시 시도해 원인을 찾습니다…")
        failed = []
        for line in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                if pip("install", line, check=False).returncode != 0:
                    failed.append(line)
        if failed:
            say("설치 실패 패키지: " + ", ".join(failed))
            say("네트워크 연결(회사/학교 방화벽·프록시)과 Python 버전을 확인하세요.")
            sys.exit(3)
    if with_speaker:
        say("음성지문 기능(SpeechBrain/PyTorch) 설치 — 용량이 크므로 시간이 걸립니다.")
        pip("install", "-r", str(ROOT / "requirements-speaker.txt"), check=False)
    if with_ai:
        say("AI 음소 분석 엔진(PyTorch + transformers) 설치 — 용량이 크므로 시간이 걸립니다.")
        r = pip("install", "torch>=2.2", "--index-url", "https://download.pytorch.org/whl/cpu", check=False)
        if r.returncode != 0:
            say("CPU 전용 휠을 받지 못해 기본 저장소에서 다시 시도합니다.")
            pip("install", "torch>=2.2", check=False)
        if pip("install", "transformers>=4.40", check=False).returncode != 0:
            say("transformers 설치에 실패했습니다. 네트워크를 확인하고 다시 실행하세요(AI 없이도 기본 기능은 동작합니다).")
    if with_extras:
        say("WhisperX / Demucs 설치 — 용량이 크므로 시간이 걸립니다.")
        pip("install", "whisperx>=3.3.1", "demucs>=4.0.1", check=False)


def install_system_packages(assume_yes: bool) -> None:
    """eSpeak-NG(발음기호)·FFmpeg(시스템) 설치 시도. 실패해도 프로그램은 동작합니다."""
    if not assume_yes:
        ans = input("시스템 프로그램(eSpeak-NG, FFmpeg)을 설치할까요? [y/N] ").strip().lower()
        if ans != "y":
            return
    try:
        if IS_WIN and shutil.which("winget"):
            for pkg in ("Gyan.FFmpeg", "eSpeak-NG.eSpeak-NG"):
                run(["winget", "install", "-e", "--id", pkg, "--accept-source-agreements", "--accept-package-agreements"], check=False)
        elif sys.platform == "darwin" and shutil.which("brew"):
            run(["brew", "install", "ffmpeg", "espeak-ng"], check=False)
        elif shutil.which("apt-get"):
            sudo = [] if (hasattr(os, "geteuid") and os.geteuid() == 0) else ["sudo"]
            run([*sudo, "apt-get", "install", "-y", "ffmpeg", "espeak-ng", "libsndfile1"], check=False)
        elif shutil.which("dnf"):
            run(["sudo", "dnf", "install", "-y", "ffmpeg", "espeak-ng"], check=False)
        else:
            say("자동 설치 도구(winget/brew/apt)를 찾지 못했습니다. FFmpeg 는 pip 버전으로 대체되며, eSpeak 는 선택 사항입니다.")
    except Exception as exc:
        say(f"시스템 프로그램 설치 중 오류(무시하고 계속): {exc}")


def write_env_file() -> None:
    env_path = ROOT / ".env"
    if env_path.exists():
        say(".env 가 이미 있어 그대로 둡니다.")
        return
    rec = env_check.recommend_whisper()
    example = (ROOT / ".env.example").read_text(encoding="utf-8") if (ROOT / ".env.example").exists() else ""
    lines = [f"# setup_env.py 가 자동 생성 — {rec['reason']}",
             f"WHISPER_MODEL={rec['WHISPER_MODEL']}", f"WHISPER_DEVICE={rec['WHISPER_DEVICE']}",
             f"WHISPER_COMPUTE_TYPE={rec['WHISPER_COMPUTE_TYPE']}", "MAX_UPLOAD_MB=100", ""]
    skip = ("WHISPER_MODEL", "WHISPER_DEVICE", "WHISPER_COMPUTE_TYPE", "MAX_UPLOAD_MB")
    lines += [l for l in example.splitlines() if not l.startswith(skip)]
    env_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    say(f".env 작성 완료 (Whisper: {rec['WHISPER_MODEL']}/{rec['WHISPER_DEVICE']}) — {rec['reason']}")
    if rec["WHISPER_DEVICE"] == "cuda":
        say("GPU 사용을 위해 CUDA 12 / cuDNN 9 런타임이 필요합니다. 실패하면 자동으로 CPU 로 전환됩니다.")


def final_checks(skip_test: bool) -> int:
    say("환경 점검(doctor) 실행")
    rc = run([str(VENV_PY), str(ROOT / "app_launcher.py"), "--doctor"], check=False).returncode
    if not skip_test and (ROOT / "tests_smoke.py").exists():
        say("빠른 자체 테스트 실행 (실패해도 설치 자체는 유지됩니다)")
        pip("install", "pytest", "httpx", check=False)
        # -x 를 쓰지 않고 전체를 돌려 몇 개가 실패했는지 보여 줍니다. 임시 폴더는 프로젝트 안(.test_tmp)에 만듭니다.
        tmp = ROOT / ".test_tmp"
        tmp.mkdir(exist_ok=True)
        env = {**os.environ, "TMP": str(tmp), "TEMP": str(tmp), "TMPDIR": str(tmp)}
        t = run([str(VENV_PY), "-m", "pytest", "-q", "-p", "no:cacheprovider", str(ROOT / "tests_smoke.py")],
                check=False, cwd=str(ROOT), env=env)
        shutil.rmtree(tmp, ignore_errors=True)
        if t.returncode != 0:
            say("⚠ 자체 테스트 일부가 실패했습니다. 프로그램 실행에는 보통 지장이 없지만, 위 'FAILED' 줄을 개발자에게 알려 주세요.")
        else:
            say("자체 테스트 모두 통과")
    return rc


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--with-speaker", action="store_true")
    ap.add_argument("--with-extras", action="store_true")
    ap.add_argument("--with-ai", action="store_true", help="AI 음소 분석 엔진(PyTorch/transformers) 설치")
    ap.add_argument("--system-packages", action="store_true")
    ap.add_argument("--skip-test", action="store_true")
    ap.add_argument("--yes", action="store_true", help="모든 확인 질문에 예")
    ap.add_argument("--auto", action="store_true", help="(배치 파일용) 설치 끝에 일시정지하지 않음")
    a = ap.parse_args()

    say(env_check.format_report(env_check.environment_report()).split("\n", 1)[0])
    check_python()
    ensure_venv()
    if a.system_packages:
        install_system_packages(a.yes)
    install_requirements(a.with_extras, a.with_speaker, a.with_ai)
    write_env_file()
    rc = final_checks(a.skip_test)
    say("완료! 이 PC 에서 실행: run_windows.bat / run_mac_linux.sh   |   휴대폰 접속: run_mobile_windows.bat / run_mobile_mac_linux.sh")
    return rc


if __name__ == "__main__":
    sys.exit(main())
