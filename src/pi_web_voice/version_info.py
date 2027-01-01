"""Aggregated version, Docker build, git commit, and CI pipeline metadata."""

from __future__ import annotations

import json
import os
from typing import Any

import httpx
from local_speech_server.build_info import (
    LOCAL_SPEECH_PIPELINE_URL,
    LOCAL_SPEECH_REPO_URL,
    TINYASR_PIPELINE_URL,
    TINYASR_REPO_URL,
    collect_package_build_info,
    get_dist_git_commit,
    get_local_speech_build_info,
    make_commit_url,
    normalize_repo_url,
    sanitize_http_url,
    utc_now_iso,
)

PI_WEB_VOICE_REPO_URL = "https://github.com/zubtsov/pi-web-voice"
PI_WEB_VOICE_PIPELINE_URL = f"{PI_WEB_VOICE_REPO_URL}/actions/workflows/publish.yml"

_DEFAULT_COMPONENT_META: dict[str, dict[str, str]] = {
    "pi-web-voice": {
        "label": "Pi Web Voice (gateway)",
        "repo_url": PI_WEB_VOICE_REPO_URL,
        "pipeline_url": PI_WEB_VOICE_PIPELINE_URL,
    },
    "local-speech-server": {
        "label": "Local Speech Server",
        "repo_url": LOCAL_SPEECH_REPO_URL,
        "pipeline_url": LOCAL_SPEECH_PIPELINE_URL,
    },
    "tinyasr": {
        "label": "TinyASR (native STT)",
        "repo_url": TINYASR_REPO_URL,
        "pipeline_url": TINYASR_PIPELINE_URL,
    },
    "ffmpeg": {
        "label": "FFmpeg (audio-only)",
    },
    "my-pi": {
        "label": "My-Pi Sandbox Kit",
        "repo_url": "https://github.com/zubtsov/docker-sbx-my-pi",
        "pipeline_url": "https://github.com/zubtsov/docker-sbx-my-pi/actions/workflows/publish.yml",
    },
    "sbx-pi-web": {
        "label": "Pi Web Mixin (sbx-pi-web)",
        "repo_url": "https://github.com/zubtsov/docker-sbx-pi-web",
        "pipeline_url": "https://github.com/zubtsov/docker-sbx-pi-web/actions/workflows/publish.yml",
    },
    "pi-web": {
        "label": "@agegr/pi-web",
        "repo_url": "https://www.npmjs.com/package/@agegr/pi-web",
    },
    "pi-agent": {
        "label": "Pi Coding Agent",
    },
    "docker-sbx-my-pi": {
        "label": "Host Launcher (docker-sbx-my-pi)",
        "repo_url": "https://github.com/zubtsov/docker-sbx-my-pi",
        "pipeline_url": "https://github.com/zubtsov/docker-sbx-my-pi/actions/workflows/publish.yml",
    },
}

_COMPONENT_ORDER: tuple[str, ...] = (
    "pi-web-voice",
    "local-speech-server",
    "tinyasr",
    "ffmpeg",
    "my-pi",
    "sbx-pi-web",
    "pi-web",
    "pi-agent",
    "docker-sbx-my-pi",
)


def _clean_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _normalize_component(
    comp_id: str,
    raw: dict[str, Any],
    *,
    default_status: str = "ok",
) -> dict[str, Any]:
    defaults = _DEFAULT_COMPONENT_META.get(comp_id, {})
    repo_url = normalize_repo_url(raw.get("repo_url")) or defaults.get("repo_url")
    git_commit = _clean_str(raw.get("git_commit"))
    build_run_id = _clean_str(raw.get("build_run_id"))
    build_run_url = sanitize_http_url(raw.get("build_run_url"))
    if not build_run_url and build_run_id and repo_url and "github.com/" in repo_url:
        build_run_url = f"{repo_url}/actions/runs/{build_run_id}"
    commit_url = sanitize_http_url(raw.get("commit_url")) or make_commit_url(repo_url, git_commit)
    pipeline_url = sanitize_http_url(raw.get("pipeline_url")) or defaults.get("pipeline_url")
    return {
        "id": comp_id,
        "label": _clean_str(raw.get("label")) or defaults.get("label") or comp_id,
        "status": _clean_str(raw.get("status")) or default_status,
        "version": _clean_str(raw.get("version")),
        "git_commit": git_commit,
        "git_ref": _clean_str(raw.get("git_ref")),
        "docker_image": _clean_str(raw.get("docker_image")),
        "docker_tag": _clean_str(raw.get("docker_tag")),
        "docker_target": _clean_str(raw.get("docker_target")),
        "docker_digest": _clean_str(raw.get("docker_digest")),
        "built_at": _clean_str(raw.get("built_at")),
        "build_source": _clean_str(raw.get("build_source")),
        "repo_url": repo_url,
        "commit_url": commit_url,
        "pipeline_url": pipeline_url,
        "build_run_id": build_run_id,
        "build_run_url": build_run_url,
        "detail": _clean_str(raw.get("detail")),
    }


def get_gateway_build_info() -> dict[str, Any]:
    """Return build metadata for the ``pi-web-voice`` gateway itself."""
    info = collect_package_build_info(
        name="pi-web-voice",
        env_prefix="PI_WEB_VOICE",
        repo_url=PI_WEB_VOICE_REPO_URL,
        pipeline_url=PI_WEB_VOICE_PIPELINE_URL,
        module_file=__file__,
    )
    lss_commit, lss_repo = get_dist_git_commit("local-speech-server")
    if lss_commit:
        info["lss_client_commit"] = lss_commit
        info["lss_client_commit_url"] = make_commit_url(
            lss_repo or LOCAL_SPEECH_REPO_URL, lss_commit
        )
    return info


def _load_host_components() -> list[dict[str, Any]]:
    raw_json = (os.environ.get("PI_WEB_VOICE_COMPONENTS_JSON") or "").strip()
    if not raw_json:
        return []
    try:
        parsed = json.loads(raw_json)
    except ValueError:
        return []
    items: list[tuple[str, dict[str, Any]]] = []
    if isinstance(parsed, dict):
        for key, val in parsed.items():
            if isinstance(val, dict):
                items.append((str(key).strip(), val))
    elif isinstance(parsed, list):
        for val in parsed:
            if isinstance(val, dict) and _clean_str(val.get("id")):
                items.append((str(val["id"]).strip(), val))
    return [_normalize_component(cid, data) for cid, data in items if cid]


async def _fetch_remote_speech_build(
    endpoint: str,
    http_client: httpx.AsyncClient,
) -> tuple[dict[str, Any] | None, str | None]:
    url = f"{endpoint.rstrip('/')}/readyz"
    try:
        resp = await http_client.get(url, timeout=2.5)
        if resp.status_code != 200:
            return None, f"HTTP {resp.status_code} from {url}"
        data = resp.json()
    except Exception as exc:
        return None, f"Unreachable ({exc})"
    if not isinstance(data, dict):
        return None, "Invalid response from speech server"
    build = data.get("build")
    if isinstance(build, dict):
        return build, None
    return {"name": "local-speech-server", "detail": "Older server image (no build metadata)"}, None


async def collect_all_component_versions(
    state: Any,
    bridge: Any,
    *,
    http_client: httpx.AsyncClient,
) -> dict[str, Any]:
    """Assemble version/build/pipeline info across gateway, speech, and host-provided components."""
    by_id: dict[str, dict[str, Any]] = {}

    gw_build = get_gateway_build_info()
    if gw_build.get("lss_client_commit"):
        short_client = str(gw_build["lss_client_commit"])[:7]
        gw_build["detail"] = f"Bundled speech client: {short_client}"
    by_id["pi-web-voice"] = _normalize_component("pi-web-voice", gw_build)

    endpoint = _clean_str(getattr(state.speaker, "endpoint", None))
    if endpoint:
        speech_build, speech_err = await _fetch_remote_speech_build(endpoint, http_client)
        if speech_build is not None:
            status = "ok"
            by_id["local-speech-server"] = _normalize_component(
                "local-speech-server",
                speech_build,
                default_status=status,
            )
            subs = speech_build.get("subcomponents")
            if isinstance(subs, dict):
                for sub_id, sub_data in subs.items():
                    if isinstance(sub_data, dict):
                        by_id[str(sub_id)] = _normalize_component(str(sub_id), sub_data)
        else:
            by_id["local-speech-server"] = _normalize_component(
                "local-speech-server",
                {"detail": speech_err or f"Unreachable at {endpoint}"},
                default_status="error",
            )
    else:
        local_build = get_local_speech_build_info()
        local_build.setdefault("build_source", "in-process")
        by_id["local-speech-server"] = _normalize_component("local-speech-server", local_build)
        subs = local_build.get("subcomponents")
        if isinstance(subs, dict):
            for sub_id, sub_data in subs.items():
                if isinstance(sub_data, dict):
                    by_id[str(sub_id)] = _normalize_component(str(sub_id), sub_data)

    for comp in _load_host_components():
        by_id[comp["id"]] = comp

    if "pi-web" not in by_id and getattr(bridge, "upstream_url", None):
        snap = bridge.snapshot()
        by_id["pi-web"] = _normalize_component(
            "pi-web",
            {
                "status": "ok" if snap.status == "ready" else snap.status,
                "detail": f"Upstream: {snap.upstream_url}" if snap.upstream_url else snap.message,
            },
        )

    ordered: list[dict[str, Any]] = []
    seen: set[str] = set()
    for cid in _COMPONENT_ORDER:
        if cid in by_id:
            ordered.append(by_id[cid])
            seen.add(cid)
    for cid, comp in by_id.items():
        if cid not in seen:
            ordered.append(comp)

    return {
        "generated_at": utc_now_iso(),
        "components": ordered,
    }
