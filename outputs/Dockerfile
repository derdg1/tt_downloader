FROM python:3.12-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg \
 && rm -rf /var/lib/apt/lists/* \
 && pip install --no-cache-dir "faster-whisper>=1.1,<2" \
 && useradd --uid 1000 clipfeed \
 && install -d -o clipfeed /data /videos

WORKDIR /app
COPY server.py analyzer.py ./
COPY static ./static

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    HF_HOME=/data/whisper \
    CLIPFEED_WHISPER_DOWNLOAD=1 \
    CLIPFEED_DIR=/videos \
    CLIPFEED_DATA=/data

USER clipfeed
VOLUME /data
EXPOSE 8080
# Python beendet sich als PID 1 nur bei SIGINT sauber
STOPSIGNAL SIGINT
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
  CMD ["python", "-c", "import urllib.request as r; r.build_opener(r.ProxyHandler({})).open('http://127.0.0.1:8080/', timeout=4)"]
CMD ["python", "server.py", "--lan"]
