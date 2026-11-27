#!/usr/bin/env bash
# AI 음소 분석 엔진 설치 (macOS / Linux). 사용: ./install_ai_engine_mac_linux.sh
set -u
cd "$(dirname "$0")"
export PYTHONUTF8=1
[ -x ".venv/bin/python" ] || ./setup_mac_linux.sh --auto --skip-test
if [ ! -x ".venv/bin/python" ]; then echo "기본 환경 설정에 실패했습니다."; exit 1; fi
echo "AI 음소 분석 엔진(PyTorch + transformers) 설치 중... 용량이 커서 몇 분 걸립니다."
.venv/bin/python setup_env.py --with-ai --skip-test --auto || { echo "AI 엔진 설치 실패. 기본 기능은 AI 없이도 동작합니다."; exit 1; }
echo "완료. ./run_mac_linux.sh 로 실행 후 화면에서 'AI 엔진'을 체크하세요."
