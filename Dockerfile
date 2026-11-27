# 웹/모바일 배포용 (Render, Hugging Face Spaces, Fly.io, 일반 서버 공통)
FROM python:3.11-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONUTF8=1 \
    WHISPER_MODEL=base WHISPER_DEVICE=cpu WHISPER_COMPUTE_TYPE=int8 \
    VPA_DATA_DIR=/data HF_HOME=/data/hf_cache PHONEME_DEVICE=cpu
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg libsndfile1 espeak-ng && rm -rf /var/lib/apt/lists/*
# Hugging Face Spaces 는 uid 1000 사용자로 실행합니다.
RUN useradd -m -u 1000 appuser && mkdir -p /data && chown appuser:appuser /data
WORKDIR /app
COPY requirements.txt requirements-ai.txt ./
RUN pip install --no-cache-dir -r requirements.txt \
 && (pip install --no-cache-dir torch --index-url https://download.pytorch.org/whl/cpu || pip install --no-cache-dir torch) \
 && pip install --no-cache-dir "transformers>=4.40"
COPY --chown=appuser:appuser app ./app
COPY --chown=appuser:appuser app_launcher.py ./
USER appuser
VOLUME ["/data"]
EXPOSE 7860
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s CMD python -c "import urllib.request,os;urllib.request.urlopen('http://127.0.0.1:'+os.environ.get('PORT','7860')+'/api/health')" || exit 1
# 공개 배포 시에는 ACCESS_TOKEN 을 반드시 설정하세요(없으면 누구나 접속 가능).
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-7860}"]
