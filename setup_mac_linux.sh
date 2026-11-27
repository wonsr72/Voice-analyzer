#!/usr/bin/env bash
# 환경 자동 설정 (macOS / Linux).  사용: ./setup_mac_linux.sh [--with-speaker] [--with-extras] [--system-packages]
set -u
cd "$(dirname "$0")"
export PYTHONUTF8=1

find_python() {
  for c in python3.12 python3.11 python3.10 python3.13 python3 python; do
    if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys;sys.exit(0 if (3,10)<=sys.version_info[:2]<=(3,13) and sys.maxsize>2**32 else 1)' 2>/dev/null; then
      echo "$c"; return 0
    fi
  done
  return 1
}

PY="$(find_python)" || {
  echo "[안내] Python 3.10~3.13 (64비트)을 찾지 못했습니다."
  if command -v brew >/dev/null 2>&1; then echo "  → brew install python@3.11"
  elif command -v apt-get >/dev/null 2>&1; then echo "  → sudo apt-get install -y python3 python3-venv python3-pip"
  else echo "  → https://www.python.org/downloads/ 에서 설치하세요."; fi
  exit 1
}
echo "사용할 Python: $PY ($($PY --version))"
"$PY" setup_env.py "$@"
