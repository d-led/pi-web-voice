# syntax=docker/dockerfile:1

# Stage 1: build a thin pure-Python venv on Alpine.
# In Docker, pi-web-voice acts purely as an HTTP/SSE reverse-proxy gateway talking to
# local-speech-server over HTTP (--speech-server-url), so we install only the gateway's
# locked web dependencies plus local-speech-server's pure-Python client/shared modules
# (never dragging in PyAV, faster-whisper, ONNX Runtime, Piper, or NumPy).
# uv and git remain strictly in this builder stage and are excluded from the runtime image.
FROM python:3.14-alpine AS builder
COPY --from=ghcr.io/astral-sh/uv:0.10 /uv /usr/local/bin/uv

WORKDIR /app
COPY pyproject.toml uv.lock README.md ./

RUN <<'EOF'
set -eu
apk add --no-cache git ca-certificates

python - <<'PY'
import tomllib
from pathlib import Path

py = tomllib.loads(Path("pyproject.toml").read_text("utf-8"))
lock = tomllib.loads(Path("uv.lock").read_text("utf-8"))
pkgs = {p["name"]: p for p in lock.get("package", [])}

# Write exact locked constraints for all non-local-speech-server packages.
constraints = []
for name, p in sorted(pkgs.items()):
    if name in ("pi-web-voice", "local-speech-server"):
        continue
    ver = p.get("version")
    if ver:
        constraints.append(f"{name}=={ver}")
Path("/tmp/constraints.txt").write_text("\n".join(constraints) + "\n", "utf-8")

# Direct gateway deps excluding local-speech-server.
reqs = [
    d for d in py["project"]["dependencies"]
    if not d.strip().lower().startswith("local-speech-server")
]
Path("/tmp/reqs.txt").write_text("\n".join(reqs) + "\n", "utf-8")

# Exact locked git revision of local-speech-server (installed --no-deps).
lss = pkgs.get("local-speech-server", {})
git_src = (lss.get("source") or {}).get("git", "")
if "#" in git_src:
    repo, rev = git_src.split("#", 1)
    lss_spec = f"git+{repo}@{rev}"
else:
    lss_spec = "git+https://github.com/zubtsov/local-speech-server.git"
Path("/tmp/lss-spec.txt").write_text(lss_spec + "\n", "utf-8")
PY

uv venv /app/.venv
uv pip install --python /app/.venv/bin/python --no-cache \
    -c /tmp/constraints.txt -r /tmp/reqs.txt
uv pip install --python /app/.venv/bin/python --no-cache --no-deps \
    "$(cat /tmp/lss-spec.txt)"
rm -rf /tmp/constraints.txt /tmp/reqs.txt /tmp/lss-spec.txt /root/.cache/uv
EOF

COPY src ./src
RUN uv pip install --python /app/.venv/bin/python --no-cache --no-deps . \
    && find /app/.venv -type d -name '__pycache__' -prune -exec rm -rf {} + \
    && rm -rf /root/.cache/uv

# Stage 2: minimal Alpine runtime (<100 MB) with zero build tools, zero uv, zero ML libs.
FROM python:3.14-alpine AS runtime
WORKDIR /app
COPY --from=builder /app/.venv /app/.venv
ARG GIT_COMMIT=""
ARG GIT_REF=""
ARG BUILT_AT=""
ARG DOCKER_IMAGE="ghcr.io/zubtsov/pi-web-voice"
ARG DOCKER_TAG=""
ARG BUILD_SOURCE=""
ARG BUILD_RUN_ID=""
ARG BUILD_URL=""
ARG PIPELINE_URL="https://github.com/zubtsov/pi-web-voice/actions/workflows/publish.yml"
RUN mkdir -p /data \
    && /app/.venv/bin/python - <<'PY'
import json
import os
from datetime import datetime, timezone
from pathlib import Path

built_at = os.environ.get("BUILT_AT", "").strip() or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
run_id = os.environ.get("BUILD_RUN_ID", "").strip() or None
info = {
    "name": "pi-web-voice",
    "git_commit": os.environ.get("GIT_COMMIT", "").strip() or None,
    "git_ref": os.environ.get("GIT_REF", "").strip() or None,
    "docker_image": os.environ.get("DOCKER_IMAGE", "").strip() or None,
    "docker_tag": os.environ.get("DOCKER_TAG", "").strip() or None,
    "docker_target": "runtime",
    "built_at": built_at,
    "build_source": os.environ.get("BUILD_SOURCE", "").strip() or ("ci" if run_id else "local"),
    "repo_url": "https://github.com/zubtsov/pi-web-voice",
    "pipeline_url": os.environ.get("PIPELINE_URL", "").strip() or None,
    "build_run_id": run_id,
    "build_run_url": os.environ.get("BUILD_URL", "").strip() or None,
}
Path("/app/build-info.json").write_text(json.dumps(info, indent=2) + "\n", "utf-8")
PY

ENV PATH="/app/.venv/bin:${PATH}" \
    PI_WEB_VOICE_BUILD_INFO_FILE="/app/build-info.json" \
    PI_WEB_VOICE_HOST="0.0.0.0" \
    PI_WEB_VOICE_PORT="7860" \
    PI_WEB_VOICE_ALLOW_REMOTE="1" \
    LOCAL_SPEECH_STT_MODEL="tinyasr" \
    PI_WEB_VOICE_SETTINGS_FILE="/data/settings.json" \
    PI_WEB_VOICE_SYSTEM_PROMPT_FILE="/data/system-prompt.txt" \
    PYTHONDONTWRITEBYTECODE="1" \
    PYTHONUNBUFFERED="1"

VOLUME ["/data"]
EXPOSE 7860

HEALTHCHECK --interval=15s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:7860/healthz', timeout=3)"]

ENTRYPOINT ["pi-web-voice"]
