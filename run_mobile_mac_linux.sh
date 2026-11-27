#!/usr/bin/env bash
# (통합 실행과 같음) 같은 Wi-Fi 의 휴대폰에서도 접속: https://<PC주소>:8443 + 접근 토큰.
cd "$(dirname "$0")"
export PYTHONUTF8=1
[ -x .venv/bin/python ] || ./setup_mac_linux.sh --skip-test || exit 1
echo "※ 리눅스 방화벽(ufw 등)이 켜져 있으면 8443 포트 허용이 필요할 수 있습니다:  sudo ufw allow 8443/tcp"
exec .venv/bin/python app_launcher.py "$@"
