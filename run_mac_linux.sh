#!/usr/bin/env bash
# 통합 실행: 이 PC(http://127.0.0.1:8000) + 같은 Wi-Fi 휴대폰(https://<PC주소>:8443, QR 은 화면 위 [휴대폰으로 열기]).
# 이 PC 에서만 쓰려면:  ./run_mac_linux.sh --local-only
cd "$(dirname "$0")"
export PYTHONUTF8=1
[ -x .venv/bin/python ] || ./setup_mac_linux.sh --skip-test || exit 1
exec .venv/bin/python app_launcher.py "$@"
