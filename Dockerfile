# syntax=docker/dockerfile:1

FROM python:3.14-slim-bookworm AS runtime
COPY --from=ghcr.io/astral-sh/uv:0.10 /uv /usr/local/bin/uv

WORKDIR /app
COPY pyproject.toml uv.lock README.md ./

# Install dependencies in a cacheable layer (zero voice models are baked into the image).
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates \
    && uv sync --frozen --no-dev --no-install-project \
    && apt-get purge -y --auto-remove git \
    && rm -rf /var/lib/apt/lists/* /root/.cache/uv

COPY src ./src
RUN uv sync --frozen --no-dev \
    && rm -rf /root/.cache/uv \
    && mkdir -p /data

ENV PATH="/app/.venv/bin:${PATH}" \
    PI_WEB_VOICE_HOST="0.0.0.0" \
    PI_WEB_VOICE_PORT="7860" \
    PI_WEB_VOICE_ALLOW_REMOTE="1" \
    LOCAL_SPEECH_STT_MODEL="tinyasr" \
    PI_WEB_VOICE_SETTINGS_FILE="/data/settings.json" \
    PI_WEB_VOICE_SYSTEM_PROMPT_FILE="/data/system-prompt.txt" \
    PYTHONUNBUFFERED="1"

VOLUME ["/data"]
EXPOSE 7860

HEALTHCHECK --interval=15s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:7860/healthz', timeout=3)"

ENTRYPOINT ["pi-web-voice"]
