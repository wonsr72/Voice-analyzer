#!/usr/bin/env bash
# 전체 시험: 엔진 일치·음높이·동기화(node) + 브라우저 종합(오프라인 포함)
set -e
cd "$(dirname "$0")"
node parity.test.mjs && node pitch.test.mjs && node sync.test.mjs
echo "브라우저 시험은 사이트를 정적 서버로 연 뒤: python e2e.py <주소> <가짜구글포트> <상태파일>  (README 참고)"
