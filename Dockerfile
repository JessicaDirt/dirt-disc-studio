FROM python:3.12-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 APP_PORT=8787
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg sox libsox-fmt-all xorriso cdrdao \
    && rm -rf /var/lib/apt/lists/* \
    && install -d -m 0755 /music \
    && install -d -m 0755 -o 1000 -g 1000 /config /output /cache
WORKDIR /app
COPY requirements.txt requirements.lock ./
RUN pip install --no-cache-dir --only-binary=:all: -r requirements.txt && pip check
COPY VERSION LICENSE THIRD_PARTY_NOTICES.md ./
COPY app.py cassette.py mp3_disc.py library.py source_audio.py mastering.py ./
COPY static/ ./static/
USER 1000:1000
EXPOSE 8787
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
  CMD python -c "import os; from urllib.request import urlopen; urlopen('http://127.0.0.1:' + os.environ['APP_PORT'] + '/health', timeout=3).close()"
CMD ["sh", "-c", "exec uvicorn app:app --host 0.0.0.0 --port \"$APP_PORT\" --no-proxy-headers"]

FROM runtime AS test
USER root
RUN apt-get update \
    && apt-get install -y --no-install-recommends genisoimage libcue2 \
    && rm -rf /var/lib/apt/lists/*
COPY requirements-test.txt ./
RUN sed '/^playwright==/d' requirements-test.txt > /app/requirements-container-test.txt \
    && pip install --no-cache-dir --only-binary=:all: -r requirements-container-test.txt
COPY demo.py test_mastering.py test_web.py ./
USER 1000:1000
CMD ["python", "-m", "unittest", "-v"]

FROM runtime AS production
LABEL org.opencontainers.image.title="Dirt Disc Studio" \
      org.opencontainers.image.description="Self-hosted CD and cassette mastering" \
      org.opencontainers.image.version="0.1.1" \
      org.opencontainers.image.licenses="GPL-3.0-or-later"
LABEL org.opencontainers.image.source="https://github.com/JessicaDirt/dirt-disc-studio" \
      org.opencontainers.image.documentation="https://github.com/JessicaDirt/dirt-disc-studio/releases/tag/v0.1.1"
