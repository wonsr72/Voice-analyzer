"""Voice Pronunciation Analyzer 실행기 (PC 전용 / 휴대폰 접속 겸용).

사용 예
  python app_launcher.py                 # 통합 실행(기본): 이 PC(http://127.0.0.1:8000, 토큰 불필요)
                                         #   + 같은 Wi-Fi 휴대폰(https://<PC주소>:8443, 토큰 필요) 을 동시에 엽니다
  python app_launcher.py --local-only    # 이 PC 에서만 사용(휴대폰 접속 끔)
  python app_launcher.py --doctor        # 환경 점검만 하고 종료
옵션
  --port(PC용), --mobile-port(휴대폰용), --token 값, --no-browser, --hidden(콘솔 창 없이 실행)
  --host/--https/--no-https : 예전 방식(리스너 1개)으로 직접 지정할 때
"""
from __future__ import annotations

import argparse
import datetime as dt
import ipaddress
import os
import secrets
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

os.environ.setdefault("PYTHONUTF8", "1")
try:  # Windows 콘솔(cp949)에서도 한글이 깨지지 않게
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
except Exception:
    pass

from app import env_check  # noqa: E402  (표준 라이브러리만 사용)

env_check.load_dotenv()


def data_dir() -> Path:
    if os.getenv("VPA_DATA_DIR"):
        return Path(os.environ["VPA_DATA_DIR"])
    if getattr(sys, "frozen", False):
        return Path(os.getenv("LOCALAPPDATA", str(Path.home()))) / "VoicePronunciationAnalyzer" / "data"
    return Path(__file__).resolve().parent / "app" / "data"


def ensure_self_signed_cert(ips: list[str]) -> tuple[Path, Path]:
    """휴대폰 마이크 사용에 필요한 HTTPS 용 자체 서명 인증서를 만듭니다(없거나 IP 가 바뀌면 재생성)."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID

    cert_dir = data_dir() / "tls"
    cert_dir.mkdir(parents=True, exist_ok=True)
    cert_path, key_path, ips_path = cert_dir / "server.crt", cert_dir / "server.key", cert_dir / "ips.txt"
    wanted = ",".join(sorted(set(ips)))
    if cert_path.exists() and key_path.exists() and ips_path.exists() and ips_path.read_text() == wanted:
        return cert_path, key_path
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Voice Pronunciation Analyzer (local)")])
    san = [x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
    for ip in ips:
        try:
            san.append(x509.IPAddress(ipaddress.ip_address(ip)))
        except ValueError:
            pass
    now = dt.datetime.now(dt.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - dt.timedelta(days=1))
            .not_valid_after(now + dt.timedelta(days=825))
            .add_extension(x509.SubjectAlternativeName(san), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .sign(key, hashes.SHA256()))
    key_path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL,
                                           serialization.NoEncryption()))
    try:
        os.chmod(key_path, 0o600)
    except OSError:
        pass
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    ips_path.write_text(wanted)
    return cert_path, key_path


def print_qr(url: str) -> None:
    try:
        import qrcode  # type: ignore
        qr = qrcode.QRCode(border=1)
        qr.add_data(url)
        qr.make(fit=True)
        qr.print_ascii(invert=True)
    except Exception:
        pass  # QR 은 편의 기능 — 없어도 주소를 직접 입력하면 됩니다.


def _data_dir() -> Path:
    if os.getenv("VPA_DATA_DIR"):
        return Path(os.environ["VPA_DATA_DIR"])
    if getattr(sys, "frozen", False):
        return Path(os.getenv("LOCALAPPDATA", str(Path.home()))) / "VoicePronunciationAnalyzer" / "data"
    return Path(__file__).resolve().parent / "app" / "data"


def _redirect_output_to_log() -> Path:
    """콘솔 창이 없을 때(pythonw) 출력이 사라지거나 오류가 나지 않도록 로그 파일로 보낸다. 1MB 넘으면 새로 시작."""
    logdir = _data_dir() / "logs"
    logdir.mkdir(parents=True, exist_ok=True)
    log = logdir / "server.log"
    try:
        if log.exists() and log.stat().st_size > 1_000_000:
            log.replace(logdir / "server.old.log")
    except OSError:
        pass
    fh = open(log, "a", encoding="utf-8", buffering=1)
    sys.stdout = fh
    sys.stderr = fh
    print(f"\n===== {dt.datetime.now().isoformat(timespec='seconds')} 시작 =====", flush=True)
    return log


def _message_box(title: str, text: str) -> None:
    """창 없이 실행 중 오류가 나면 사용자가 알 수 있게 Windows 메시지 상자를 띄운다."""
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, text, title, 0x10)  # type: ignore[attr-defined]
    except Exception:
        pass


def _port_busy(port: int) -> bool:
    import socket
    with socket.socket() as sk:
        sk.settimeout(1)
        return sk.connect_ex(("127.0.0.1", port)) == 0


def _already_running(port: int, wait: float = 15.0) -> bool:
    """이 프로그램이 이미 떠 있으면 True. 막 켜지는 중일 수 있어 포트가 사용 중이면 잠시 기다리며 확인한다.
    다른 프로그램이 포트를 쓰는 경우는 False."""
    deadline = time.time() + wait
    while _port_busy(port):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=3) as r:
                if b"mobile_pwa" in r.read(4096):
                    return True
        except Exception:
            pass
        if time.time() > deadline:
            return False
        time.sleep(1)
    return False


def main() -> int:
    ap = argparse.ArgumentParser(description="Voice Pronunciation Analyzer")
    ap.add_argument("--mobile", action="store_true", help="(통합 실행이 기본이므로 생략 가능) 휴대폰 접속 허용")
    ap.add_argument("--local-only", action="store_true", help="이 PC 에서만 사용(휴대폰 접속 끔)")
    ap.add_argument("--mobile-port", type=int, default=int(os.getenv("MOBILE_PORT", "8443")), help="휴대폰용 HTTPS 포트")
    ap.add_argument("--host", default=None)
    ap.add_argument("--port", type=int, default=int(os.getenv("PORT", "8000")))
    ap.add_argument("--https", dest="https", action="store_true", default=None)
    ap.add_argument("--no-https", dest="https", action="store_false")
    ap.add_argument("--token", default=None, help="접근 토큰(미지정 시 --mobile 에서 자동 생성)")
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--hidden", action="store_true", help="콘솔 창 없이 실행(로그는 data/logs/server.log). pythonw 로 실행하면 자동 적용")
    ap.add_argument("--doctor", action="store_true", help="환경 점검만 하고 종료")
    args = ap.parse_args()

    hidden = args.hidden or sys.stdout is None or Path(sys.executable).name.lower() == "pythonw.exe"
    log_path = None
    if hidden and not args.doctor:
        log_path = _redirect_output_to_log()
        if _already_running(args.port):  # 이미 실행 중이면 새로 띄우지 않고 브라우저만 연다
            print("이미 실행 중입니다. 브라우저만 엽니다.", flush=True)
            webbrowser.open(f"http://127.0.0.1:{args.port}/")
            return 0
        if _port_busy(args.port):
            _message_box("Voice Pronunciation Analyzer", f"{args.port}번 포트를 다른 프로그램이 사용 중입니다.\n그 프로그램을 끄거나 --port 로 다른 번호를 지정하세요.")
            return 1

    if args.doctor:
        rep = env_check.environment_report()
        print(env_check.format_report(rep))
        return 0 if rep["required_ok"] else 1

    legacy = bool(args.host) or args.https is not None  # 예전 방식: 리스너 1개를 직접 지정
    if legacy:
        return _run_legacy(args, hidden, log_path)
    return _run_unified(args, hidden, log_path)


def _persistent_token() -> str:
    """휴대폰 접속 토큰: 한 번 만들면 파일에 저장해 재시작해도 같은 값(휴대폰에 저장된 주소가 계속 유효)."""
    if os.getenv("ACCESS_TOKEN"):
        return os.environ["ACCESS_TOKEN"].strip()
    path = _data_dir() / "private" / "access_token.txt"
    try:
        if path.exists() and path.read_text(encoding="utf-8").strip():
            return path.read_text(encoding="utf-8").strip()
    except OSError:
        pass
    tok = secrets.token_urlsafe(9)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(tok, encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return tok


def _write_connect_info(pc_url: str, phone_urls: list[str], token: str) -> None:
    import json
    f = _data_dir() / "connect_info.json"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({"pc_url": pc_url, "phone_urls": phone_urls, "token": token}, ensure_ascii=False), encoding="utf-8")
    try:
        os.chmod(f, 0o600)
    except OSError:
        pass


def _serve_in_thread(server, name: str) -> threading.Thread:
    server.install_signal_handlers = lambda: None  # 신호 처리는 주 스레드 서버만

    def target() -> None:
        try:
            server.run()
        except BaseException as exc:  # 휴대폰용 서버가 실패해도 PC용은 계속 동작
            print(f"[{name}] 서버가 시작되지 못했습니다: {type(exc).__name__}: {exc}", flush=True)

    t = threading.Thread(target=target, name=name, daemon=True)
    t.start()
    return t


def _run_unified(args, hidden: bool, log_path) -> int:
    """PC(http, 토큰 없음) + 휴대폰(https, 토큰) 두 문을 한 프로그램에서 동시에 엽니다. 데이터는 하나라서 PC·휴대폰이 항상 같습니다."""
    import uvicorn

    phone_on = not args.local_only
    if args.token:
        os.environ["ACCESS_TOKEN"] = args.token
    token = ""
    ips = env_check.lan_ips() if phone_on else []
    ssl_kwargs: dict = {}
    if phone_on:
        token = _persistent_token()
        os.environ["ACCESS_TOKEN"] = token  # 이 PC(127.0.0.1) 화면은 토큰 없이, 외부 접속은 토큰 필요
        try:
            cert, key = ensure_self_signed_cert(ips)
            ssl_kwargs = {"ssl_certfile": str(cert), "ssl_keyfile": str(key)}
        except Exception as exc:
            print(f"휴대폰용 인증서를 만들지 못해 PC 전용으로 시작합니다: {type(exc).__name__}: {exc}", flush=True)
            phone_on = False
            os.environ.pop("ACCESS_TOKEN", None)
    from app.main import app, VERSION  # ACCESS_TOKEN 설정 이후에 import 해야 적용됩니다.

    pc_url = f"http://127.0.0.1:{args.port}/"
    phone_urls = [f"https://{ip}:{args.mobile_port}/?token={token}" for ip in ips] if phone_on else []
    _write_connect_info(pc_url, phone_urls, token) if phone_on else (_data_dir() / "connect_info.json").unlink(missing_ok=True)

    print("=" * 64)
    print(f" Voice Pronunciation Analyzer {VERSION}  (PC + 휴대폰 통합)")
    print(f"  이 PC        : {pc_url}")
    for u in phone_urls:
        print(f"  휴대폰       : {u}")
    if phone_urls:
        print_qr(phone_urls[0])
        print("  ※ 휴대폰과 PC 가 같은 Wi-Fi 여야 합니다. 처음 접속 시 '안전하지 않음' 경고는 [고급] → [계속]")
        print("  ※ 휴대폰 접속이 안 되면 open_firewall_windows.bat 을 '관리자 권한'으로 한 번 실행하세요.")
        print("  ※ 화면 맨 위 [📱 휴대폰으로 열기] 에서 QR 을 다시 볼 수 있습니다.")
    elif phone_on:
        print("  (이 PC 의 Wi-Fi/LAN 주소를 찾지 못해 휴대폰 접속은 꺼졌습니다)")
    print("  종료: 화면 아래 [프로그램 종료] 버튼 또는 stop_windows.bat" if hidden else "  종료하려면 이 창에서 Ctrl+C 를 누르세요.")
    print("=" * 64, flush=True)

    if phone_on and phone_urls:
        mobile_cfg = uvicorn.Config(app, host="0.0.0.0", port=args.mobile_port, log_level="info", **ssl_kwargs)
        _serve_in_thread(uvicorn.Server(mobile_cfg), "mobile-https")
    if not args.no_browser:
        threading.Thread(target=lambda: (time.sleep(2.5), webbrowser.open(pc_url)), daemon=True).start()
    try:
        uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="info")
    except OSError as exc:
        print(f"서버를 시작하지 못했습니다: {exc}", flush=True)
        if hidden:
            _message_box("Voice Pronunciation Analyzer", f"프로그램을 시작하지 못했습니다.\n{exc}\n\n자세한 내용: {log_path}")
        return 1
    return 0


def _run_legacy(args, hidden: bool, log_path) -> int:
    host = args.host or "127.0.0.1"
    use_https = args.https if args.https is not None else False
    ips = env_check.lan_ips() if host != "127.0.0.1" else []
    if args.token:
        os.environ["ACCESS_TOKEN"] = args.token
    ssl_kwargs: dict = {}
    if use_https:
        cert, key = ensure_self_signed_cert(ips)
        ssl_kwargs = {"ssl_certfile": str(cert), "ssl_keyfile": str(key)}
    import uvicorn
    from app.main import app

    scheme = "https" if use_https else "http"
    token = os.environ.get("ACCESS_TOKEN", "")
    suffix = f"/?token={token}" if token else "/"
    local_url = f"{scheme}://127.0.0.1:{args.port}{suffix}"
    print(f"서버 시작: {local_url}", flush=True)
    if not args.no_browser:
        threading.Thread(target=lambda: (time.sleep(2.5), webbrowser.open(local_url)), daemon=True).start()
    try:
        uvicorn.run(app, host=host, port=args.port, log_level="info", **ssl_kwargs)
    except OSError as exc:
        print(f"서버를 시작하지 못했습니다: {exc}", flush=True)
        if hidden:
            _message_box("Voice Pronunciation Analyzer", f"프로그램을 시작하지 못했습니다.\n{exc}\n\n자세한 내용: {log_path}")
        return 1
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except BaseException as exc:  # 창이 없을 때는 오류가 사라지므로 로그와 메시지 상자로 알린다
        import traceback
        traceback.print_exc()
        if "--hidden" in sys.argv or Path(sys.executable).name.lower() == "pythonw.exe":
            _message_box("Voice Pronunciation Analyzer", f"예상하지 못한 오류로 종료되었습니다.\n{type(exc).__name__}: {exc}\n\n자세한 내용: {_data_dir() / 'logs' / 'server.log'}")
        sys.exit(1)
