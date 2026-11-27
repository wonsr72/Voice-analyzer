"""실행 환경 점검 및 자동 조정 도우미 (PC · 서버 · 모바일 접속 공통).

- 이 모듈은 외부 패키지 없이 표준 라이브러리만으로 동작해야 합니다.
  (설치 전 단계의 setup_env.py 에서도 import 해서 사용하기 때문입니다.)
- 하드웨어(RAM/GPU)를 보고 Whisper 모델 크기·장치·연산 정밀도를 추천합니다.
- FFmpeg가 시스템에 없어도 pip 패키지 imageio-ffmpeg 의 실행 파일을 PATH 에 연결합니다.
"""
from __future__ import annotations

import importlib.util
import os
import platform
import shutil
import socket
import subprocess
import sys
from pathlib import Path
from typing import Any


# ---------------------------------------------------------------- .env 로더
def load_dotenv(path: Path | None = None) -> list[str]:
    """간단한 .env 로더. 이미 설정된 환경변수는 덮어쓰지 않습니다."""
    candidates = [path] if path else [Path.cwd() / ".env", Path(__file__).resolve().parents[1] / ".env"]
    loaded: list[str] = []
    for p in candidates:
        if not p or not p.is_file():
            continue
        try:
            for raw in p.read_text(encoding="utf-8-sig").splitlines():
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, value = line.partition("=")
                key, value = key.strip(), value.strip().strip('"').strip("'")
                if key and value != "" and key not in os.environ:
                    os.environ[key] = value
                    loaded.append(key)
        except OSError:
            continue
    return loaded


# ---------------------------------------------------------------- 하드웨어
def total_ram_mb() -> int | None:
    try:
        if hasattr(os, "sysconf") and "SC_PAGE_SIZE" in os.sysconf_names and "SC_PHYS_PAGES" in os.sysconf_names:
            return int(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / (1024 * 1024))
    except (ValueError, OSError):
        pass
    if sys.platform.startswith("win"):
        try:
            import ctypes

            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("sullAvailExtendedVirtual", ctypes.c_ulonglong)]
            stat = MEMORYSTATUSEX()
            stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):  # type: ignore[attr-defined]
                return int(stat.ullTotalPhys / (1024 * 1024))
        except Exception:
            pass
    if sys.platform == "darwin":
        try:
            out = subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True, timeout=5)
            return int(int(out.stdout.strip()) / (1024 * 1024))
        except Exception:
            pass
    return None


def nvidia_gpu() -> dict[str, Any]:
    """nvidia-smi 로 NVIDIA GPU 존재 여부와 VRAM 을 확인합니다."""
    exe = shutil.which("nvidia-smi")
    if not exe:
        return {"available": False}
    try:
        out = subprocess.run([exe, "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=10)
        if out.returncode == 0 and out.stdout.strip():
            name, _, mem = out.stdout.strip().splitlines()[0].partition(",")
            return {"available": True, "name": name.strip(), "vram_mb": int(float(mem.strip() or 0))}
    except Exception:
        pass
    return {"available": False}


def cuda_usable() -> bool:
    """CTranslate2 가 실제로 CUDA 장치를 쓸 수 있는지 확인합니다."""
    try:
        import ctranslate2  # type: ignore
        return ctranslate2.get_cuda_device_count() > 0
    except Exception:
        return False


# ---------------------------------------------------------------- 외부 도구
def ensure_ffmpeg_on_path() -> dict[str, Any]:
    """시스템 ffmpeg 가 없으면 imageio-ffmpeg 가 제공하는 실행 파일을 PATH 에 추가합니다."""
    found = shutil.which("ffmpeg")
    if found:
        return {"available": True, "source": "system", "path": found}
    try:
        import imageio_ffmpeg  # type: ignore
        exe = Path(imageio_ffmpeg.get_ffmpeg_exe())
        if exe.is_file():
            # imageio 의 실행 파일 이름은 ffmpeg-win64-v4.2.2.exe 처럼 달라서 'ffmpeg' 이름의 링크/복사본을 만든다.
            shim_dir = Path(os.getenv("VPA_DATA_DIR", Path.home() / ".voice_pronunciation_analyzer")) / "bin"
            shim_dir.mkdir(parents=True, exist_ok=True)
            shim = shim_dir / ("ffmpeg.exe" if sys.platform.startswith("win") else "ffmpeg")
            if not shim.exists():
                try:
                    if sys.platform.startswith("win"):
                        shutil.copy2(exe, shim)
                    else:
                        shim.symlink_to(exe)
                except OSError:
                    shutil.copy2(exe, shim)
                    shim.chmod(0o755)
            os.environ["PATH"] = str(shim_dir) + os.pathsep + os.environ.get("PATH", "")
            return {"available": True, "source": "imageio-ffmpeg", "path": str(shim)}
    except Exception:
        pass
    return {"available": False, "source": None,
            "hint": "FFmpeg 가 없습니다. setup 스크립트를 실행하거나 'pip install imageio-ffmpeg' 를 설치하세요."}


def espeak_binary() -> str | None:
    return shutil.which("espeak-ng") or shutil.which("espeak")


def module_available(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


# ---------------------------------------------------------------- 추천 설정
def recommend_whisper(ram_mb: int | None = None, gpu: dict[str, Any] | None = None) -> dict[str, str]:
    """하드웨어에 맞는 Whisper 설정 추천. (정확도보다 '실행 가능'을 우선)"""
    ram_mb = ram_mb if ram_mb is not None else total_ram_mb()
    gpu = gpu if gpu is not None else nvidia_gpu()
    if gpu.get("available") and gpu.get("vram_mb", 0) >= 6000:
        return {"WHISPER_MODEL": "medium", "WHISPER_DEVICE": "cuda", "WHISPER_COMPUTE_TYPE": "float16",
                "reason": f"NVIDIA GPU({gpu.get('name')}) 감지 — GPU 가속 사용"}
    if gpu.get("available") and gpu.get("vram_mb", 0) >= 3000:
        return {"WHISPER_MODEL": "small", "WHISPER_DEVICE": "cuda", "WHISPER_COMPUTE_TYPE": "int8_float16",
                "reason": f"NVIDIA GPU({gpu.get('name')}) VRAM 이 작아 small 모델 사용"}
    if ram_mb is None:
        return {"WHISPER_MODEL": "base", "WHISPER_DEVICE": "cpu", "WHISPER_COMPUTE_TYPE": "int8",
                "reason": "메모리 용량을 알 수 없어 안전한 base 모델 사용"}
    if ram_mb >= 12000:
        return {"WHISPER_MODEL": "small", "WHISPER_DEVICE": "cpu", "WHISPER_COMPUTE_TYPE": "int8",
                "reason": f"RAM {ram_mb // 1024}GB — CPU 에서 small 모델 사용"}
    if ram_mb >= 6000:
        return {"WHISPER_MODEL": "base", "WHISPER_DEVICE": "cpu", "WHISPER_COMPUTE_TYPE": "int8",
                "reason": f"RAM {ram_mb // 1024}GB — CPU 에서 base 모델 사용"}
    return {"WHISPER_MODEL": "tiny", "WHISPER_DEVICE": "cpu", "WHISPER_COMPUTE_TYPE": "int8",
            "reason": f"RAM {ram_mb // 1024}GB — 메모리가 적어 tiny 모델 사용(정확도 낮음)"}


def resolve_whisper_settings() -> dict[str, str]:
    """환경변수 WHISPER_* 가 'auto' 이거나 비어 있으면 추천값으로 채웁니다."""
    rec = recommend_whisper()
    model = os.getenv("WHISPER_MODEL", "auto")
    device = os.getenv("WHISPER_DEVICE", "auto")
    compute = os.getenv("WHISPER_COMPUTE_TYPE", "auto")
    if device == "auto":
        device = "cuda" if rec["WHISPER_DEVICE"] == "cuda" and cuda_usable() else "cpu"
    if model == "auto":
        model = rec["WHISPER_MODEL"] if device == rec["WHISPER_DEVICE"] else \
            ("base" if rec["WHISPER_MODEL"] in {"medium", "small"} and (total_ram_mb() or 0) < 12000 else "small")
    if compute == "auto":
        compute = "float16" if device == "cuda" else "int8"
    if device == "cpu" and compute in {"float16", "int8_float16"}:
        compute = "int8"  # CPU 에서는 float16 미지원
    return {"model": model, "device": device, "compute_type": compute, "reason": rec["reason"]}


# ---------------------------------------------------------------- 네트워크
def lan_ips() -> list[str]:
    """이 PC 의 사설 IPv4 주소 목록 (휴대폰이 같은 Wi-Fi 에서 접속할 때 사용)."""
    ips: list[str] = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(0.5)
        s.connect(("10.255.255.255", 1))  # 실제 패킷은 전송되지 않음
        ips.append(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip not in ips and not ip.startswith("127."):
                ips.append(ip)
    except OSError:
        pass
    return [ip for ip in ips if not ip.startswith("127.") and not ip.startswith("169.254.")]


# ---------------------------------------------------------------- 종합 보고
def environment_report() -> dict[str, Any]:
    ram = total_ram_mb()
    gpu = nvidia_gpu()
    ff = ensure_ffmpeg_on_path()
    settings = resolve_whisper_settings()
    py_ok = (3, 10) <= sys.version_info[:2] <= (3, 13)
    checks = [
        {"name": "Python", "ok": py_ok, "detail": platform.python_version(),
         "fix": "Python 3.10~3.13 (64비트) 이 필요합니다." if not py_ok else ""},
        {"name": "64비트", "ok": sys.maxsize > 2 ** 32, "detail": platform.architecture()[0],
         "fix": "64비트 Python 을 설치하세요."},
        {"name": "FFmpeg", "ok": ff["available"], "detail": ff.get("source") or "없음", "fix": ff.get("hint", "")},
        {"name": "faster-whisper", "ok": module_available("faster_whisper"), "detail": "음성인식 엔진",
         "fix": "pip install -r requirements.txt"},
        {"name": "librosa/soundfile", "ok": module_available("librosa") and module_available("soundfile"),
         "detail": "음향 분석", "fix": "pip install -r requirements.txt"},
        {"name": "eSpeak-NG (선택)", "ok": espeak_binary() is not None, "detail": espeak_binary() or "미설치",
         "fix": "발음기호(IPA) 표시용. 없어도 나머지 기능은 정상 동작합니다.", "optional": True},
        {"name": "WhisperX (선택)", "ok": module_available("whisperx"), "detail": "문자 정렬", "optional": True,
         "fix": "pip install -r requirements-extras.txt"},
        {"name": "Demucs (선택)", "ok": module_available("demucs"), "detail": "보컬 분리", "optional": True,
         "fix": "pip install demucs"},
        {"name": "AI 음소 엔진: PyTorch (선택)", "ok": module_available("torch"), "detail": "음소 단위 분석", "optional": True,
         "fix": "install_ai_engine_windows.bat (또는 python setup_env.py --with-ai)"},
        {"name": "AI 음소 엔진: transformers (선택)", "ok": module_available("transformers"), "detail": "음향모델 로딩", "optional": True,
         "fix": "install_ai_engine_windows.bat (또는 python setup_env.py --with-ai)"},
        {"name": "SpeechBrain (선택)", "ok": module_available("speechbrain"), "detail": "음성지문", "optional": True,
         "fix": "pip install -r requirements-speaker.txt"},
    ]
    return {
        "python": platform.python_version(), "platform": platform.platform(), "machine": platform.machine(),
        "ram_mb": ram, "gpu": gpu, "ffmpeg": ff, "espeak": espeak_binary(), "whisper": settings,
        "lan_ips": lan_ips(), "checks": checks,
        "required_ok": all(c["ok"] for c in checks if not c.get("optional")),
    }


def format_report(rep: dict[str, Any]) -> str:
    lines = ["=" * 60, " 실행 환경 점검 결과", "=" * 60,
             f" OS      : {rep['platform']}", f" Python  : {rep['python']}",
             f" RAM     : {rep['ram_mb']} MB" if rep["ram_mb"] else " RAM     : 알 수 없음",
             f" GPU     : {rep['gpu'].get('name', '없음 (CPU 사용)')}",
             f" Whisper : {rep['whisper']['model']} / {rep['whisper']['device']} / {rep['whisper']['compute_type']}",
             f"           ({rep['whisper']['reason']})", "-" * 60]
    for c in rep["checks"]:
        mark = "OK " if c["ok"] else ("-- " if c.get("optional") else "NG ")
        lines.append(f" [{mark}] {c['name']}: {c['detail']}" + ("" if c["ok"] or not c.get("fix") else f"\n         → {c['fix']}"))
    lines.append("=" * 60)
    return "\n".join(lines)


if __name__ == "__main__":
    load_dotenv()
    print(format_report(environment_report()))
