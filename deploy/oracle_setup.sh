#!/usr/bin/env bash
# Oracle Cloud(Ubuntu) 서버 1회 설치 스크립트.
# 사용법:  bash oracle_setup.sh  내도메인.duckdns.org  나만아는긴비밀번호
# 하는 일: Docker 설치 → 프로그램 빌드·실행 → Caddy 로 https 자동 발급 → 방화벽 80/443 열기
set -eu
DOMAIN="${1:-}"; TOKEN="${2:-}"
if [ -z "$DOMAIN" ] || [ -z "$TOKEN" ]; then
  echo "사용법: bash oracle_setup.sh 내도메인.duckdns.org 나만아는긴비밀번호"; exit 1
fi
cd "$(dirname "$0")/.."
echo "[1/5] Docker 설치"
if ! command -v docker >/dev/null 2>&1; then
  curl -fsSL https://get.docker.com | sudo sh
  sudo usermod -aG docker "$USER" || true
fi
echo "[2/5] 방화벽(80,443) 열기"
sudo iptables -I INPUT 6 -p tcp --dport 80 -j ACCEPT || true
sudo iptables -I INPUT 6 -p tcp --dport 443 -j ACCEPT || true
sudo sh -c 'command -v netfilter-persistent >/dev/null && netfilter-persistent save' || true
echo "[3/5] 설정 파일 작성"
cat > docker-compose.yml <<YML
services:
  app:
    build: .
    restart: unless-stopped
    environment:
      - ACCESS_TOKEN=${TOKEN}
      - PORT=7860
      - VPA_DATA_DIR=/data
      - WHISPER_MODEL=small
    volumes:
      - vpa-data:/data
  caddy:
    image: caddy:2
    restart: unless-stopped
    ports: ["80:80", "443:443"]
    command: caddy reverse-proxy --from ${DOMAIN} --to app:7860
    volumes:
      - caddy-data:/data
    depends_on: [app]
volumes:
  vpa-data:
  caddy-data:
YML
echo "[4/5] 빌드 및 실행 (처음엔 10~20분 걸립니다)"
sudo docker compose up -d --build
echo "[5/5] 완료!  접속 주소:  https://${DOMAIN}/?token=${TOKEN}"
echo "상태 확인: sudo docker compose ps     로그: sudo docker compose logs -f app"
