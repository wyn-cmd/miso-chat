# Miso Chat server image. Build from the repository root:
#     docker build -t miso-chat .
# Published images: ghcr.io/wyn-cmd/miso-chat. Setup steps are in docs/DOCKER.md.
FROM python:3.11-slim

# ffmpeg: video backgrounds and theme music. tesseract-ocr: drafting a character from a screenshot or scan.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg tesseract-ocr tesseract-ocr-eng \
    && rm -rf /var/lib/apt/lists/*

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY requirements.txt ./
RUN pip install -r requirements.txt

# Everything the server writes lives in /state: .env, character folders, settings files and data/.
# The account is fixed at uid 10001 so a bind mount can be given to it with chown 10001:10001.
RUN useradd --system --uid 10001 --no-create-home miso \
    && mkdir /state \
    && chown miso:miso /state

COPY VERSION LICENSE ./
COPY *.py ./
COPY client ./client
COPY web ./web

# The login cookie is not marked Secure here, so signing in works over plain http. Set it to 1 once the
# server is behind https (see docs/DOCKER.md).
ENV MISO_STATE_DIR=/state \
    MISO_DATA_DIR=/state/data \
    MISO_COOKIE_SECURE=0

VOLUME /state
USER 10001:10001
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4)"]

CMD ["python", "-m", "uvicorn", "web.app:make_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--timeout-graceful-shutdown", "15"]
