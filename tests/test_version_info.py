"""Tests for /wk/api/version aggregation and host component metadata sanitization."""

from __future__ import annotations

import json

import httpx
from starlette.testclient import TestClient

from pi_web_voice import StaticUpstreamBridge, VoiceGatewayState, create_pi_web_gateway


class _RemoteSpeakerStub:
    def __init__(self, endpoint: str, voices_dir) -> None:
        self.endpoint = endpoint
        self.voices_dir = voices_dir
        self.engine = "piper"

    def selected_filename(self, lang: str, engine: str | None = None) -> str:
        return f"{lang}.onnx"

    def missing_engine_modules(self, engine: str) -> list[str]:
        return []

    def supports_streaming(self, engine: str) -> bool:
        return True


def _make_gateway(tmp_path, *, speaker=None, upstream_client=None):
    state = VoiceGatewayState(
        voices_dir=tmp_path,
        tts_dir=tmp_path / "tts",
        settings_path=tmp_path / "settings.json",
        speaker=speaker,
    )
    bridge = StaticUpstreamBridge("http://127.0.0.1:30141", sandbox_label="demo")
    app = create_pi_web_gateway(
        state,
        bridge,
        allowed_hosts=("testserver",),
        http_client=upstream_client,
    )
    return TestClient(app), state


def test_api_version_aggregates_remote_speech_and_host_components(tmp_path, monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == "http://speech:7900/readyz":
            return httpx.Response(
                200,
                json={
                    "status": "ready",
                    "build": {
                        "name": "local-speech-server",
                        "version": "0.1.0",
                        "git_commit": "dd17f242a022001fa46c1e8fe5fb433a81d8277f",
                        "git_ref": "main",
                        "docker_image": "ghcr.io/zubtsov/local-speech-server",
                        "docker_tag": "latest",
                        "docker_target": "runtime",
                        "built_at": "2027-01-01T18:00:00Z",
                        "build_source": "ci",
                        "build_run_id": "9991",
                        "subcomponents": {
                            "tinyasr": {
                                "name": "tinyasr",
                                "version": "v0.1.0",
                                "git_commit": "768dc4bdc1b8ddd0f8b30383b3b372f845d862e1",
                                "repo_url": "https://github.com/zubtsov/tinyasr",
                                "pipeline_url": "https://github.com/zubtsov/tinyasr/actions/workflows/release-windows.yml",
                            },
                            "ffmpeg": {"name": "ffmpeg", "version": "7.1.1"},
                        },
                    },
                },
            )
        return httpx.Response(404)

    monkeypatch.setenv("PI_WEB_VOICE_GIT_COMMIT", "1111111222222233333333444444445555555566")
    monkeypatch.setenv("PI_WEB_VOICE_BUILD_SOURCE", "local")
    monkeypatch.setenv(
        "PI_WEB_VOICE_COMPONENTS_JSON",
        json.dumps(
            {
                "my-pi": {
                    "version": "0.8.1",
                    "docker_image": "ghcr.io/zubtsov/my-pi:latest",
                    "git_commit": "20f4d7d1234567890abcdef1234567890abcdef1",
                    "pipeline_url": "javascript:alert(1)",
                },
                "pi-web": {
                    "version": "0.27.0",
                    "repo_url": "https://www.npmjs.com/package/@agegr/pi-web",
                },
            }
        ),
    )

    client, state = _make_gateway(
        tmp_path,
        speaker=_RemoteSpeakerStub("http://speech:7900", tmp_path),
        upstream_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    try:
        res = client.get("/wk/api/version")
        assert res.status_code == 200
        assert res.headers.get("cache-control") == "no-store"
        data = res.json()
        by_id = {c["id"]: c for c in data["components"]}

        assert by_id["pi-web-voice"]["git_commit"] == "1111111222222233333333444444445555555566"
        assert by_id["pi-web-voice"]["commit_url"].endswith(
            "/commit/1111111222222233333333444444445555555566"
        )
        assert by_id["local-speech-server"]["status"] == "ok"
        assert by_id["local-speech-server"]["build_run_url"].endswith("/actions/runs/9991")
        assert by_id["tinyasr"]["version"] == "v0.1.0"
        assert by_id["tinyasr"]["commit_url"].endswith(
            "/commit/768dc4bdc1b8ddd0f8b30383b3b372f845d862e1"
        )
        assert by_id["ffmpeg"]["version"] == "7.1.1"
        assert by_id["my-pi"]["version"] == "0.8.1"
        # Malicious javascript: URL falls back to safe default pipeline URL.
        assert by_id["my-pi"]["pipeline_url"] == (
            "https://github.com/zubtsov/docker-sbx-my-pi/actions/workflows/publish.yml"
        )
        assert by_id["pi-web"]["version"] == "0.27.0"
    finally:
        state.close()


def test_api_version_handles_unreachable_speech_server(tmp_path):
    def handler(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    client, state = _make_gateway(
        tmp_path,
        speaker=_RemoteSpeakerStub("http://speech:7900", tmp_path),
        upstream_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    try:
        res = client.get("/wk/api/version")
        assert res.status_code == 200
        by_id = {c["id"]: c for c in res.json()["components"]}
        assert by_id["local-speech-server"]["status"] == "error"
        assert "Unreachable" in by_id["local-speech-server"]["detail"]
    finally:
        state.close()
