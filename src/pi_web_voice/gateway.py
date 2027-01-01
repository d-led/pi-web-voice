"""Host ASGI gateway: reverse-proxies ``@agegr/pi-web`` and serves local voice & host APIs."""

from __future__ import annotations

import base64
import inspect
import re
import tempfile
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import anyio
import httpx
from local_speech_server.core.audio_store import (
    DEFAULT_AUDIO_CACHE_MAX_ENTRIES,
    AudioLruCache,
    CachedAudio,
)
from local_speech_server.dialogue import parse_new_session_command, plan_reply_language
from local_speech_server.http_utils import (
    MAX_AUDIO_UPLOAD_BYTES,
    MAX_JSON_BODY_BYTES,
    CleanupStreamingResponse,
    RequestBodyTooLarge,
    enforce_request_body_limit,
    parse_bool,
    pcm_stream_headers,
    read_json_object,
    safe_upload_filename,
    stream_and_cache_pcm,
    wav_metadata,
    wav_response,
)
from local_speech_server.languages import normalize_language
from local_speech_server.speech import (
    VoiceMissingError,
    detect_text_language,
    split_text_for_streaming_tts,
    strip_markdown_for_speech,
)
from local_speech_server.speech.streaming import TtsPcmStream
from local_speech_server.tts import (
    TtsDependencyMissingError,
    engine_info,
    engine_languages,
    engine_supports_streaming,
    normalize_engine_id,
)
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, PlainTextResponse, Response
from starlette.routing import Route

from pi_web_voice.assets_bundle import ASSETS_DIR, build_extension_js
from pi_web_voice.preferences import (
    SETTINGS_COOKIE_NAME,
    VOICE_TEST_SAMPLES,
    VoicePreferences,
    set_settings_cookie,
)
from pi_web_voice.proxy import PiWebProxy
from pi_web_voice.security import (
    HostValidationMiddleware,
    SameOriginMutationMiddleware,
    TokenAuthMiddleware,
)
from pi_web_voice.state import speaker_missing_engine_modules
from pi_web_voice.version_info import collect_all_component_versions
from pi_web_voice.voice_compress import compress_for_voice

__all__ = ["SETTINGS_COOKIE_NAME", "create_pi_web_gateway"]

_ASSETS_DIR = ASSETS_DIR
_MAX_AUDIO_UPLOAD_BYTES = MAX_AUDIO_UPLOAD_BYTES
_MAX_JSON_BODY_BYTES = MAX_JSON_BODY_BYTES
_MAX_PROXY_BODY_BYTES = 120 * 1024 * 1024
_ALLOWED_ASSETS = {
    "wilhelm-extension.js": "application/javascript; charset=utf-8",
    "wilhelm-extension.css": "text/css; charset=utf-8",
}


class _PiWebGateway:
    """Controller implementing all ``/wk/*`` endpoints for the Pi Web voice gateway."""

    def __init__(self, state: Any, bridge: Any, proxy: PiWebProxy) -> None:
        self._state = state
        self._bridge = bridge
        self._proxy = proxy
        self._prefs = VoicePreferences(state)
        self._stt_lock = threading.Lock()
        self._tts_lock = threading.Lock()
        self._auth_probe_lock = threading.Lock()
        self._auth_probe_at = 0.0
        self._auth_probe_state: Any = None
        self._audio_cache = AudioLruCache(max_entries=DEFAULT_AUDIO_CACHE_MAX_ENTRIES)
        self._instance_label = (
            getattr(state.settings, "display_name", None)
            or getattr(state.settings, "instance_id", None)
            or "Pi"
        )

    def _docker_auth_payload(self, auth_state: Any, *, include_html: bool = True) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "status": auth_state.status,
            "message": auth_state.message,
            "confirmation_code": auth_state.confirmation_code,
            "verification_url": auth_state.verification_url,
        }
        if include_html:
            payload["html"] = self._state.docker_auth.format_status_html(auth_state)
        return payload

    def _maybe_recover_bridge_after_auth(self, auth_status: str) -> None:
        if auth_status == "authenticated" and self._bridge.snapshot().status == "auth_required":
            self._bridge.restart()

    def _probe_docker_auth(self, *, force: bool = False) -> Any:
        with self._auth_probe_lock:
            now = time.monotonic()
            if not force and self._auth_probe_state is not None and now - self._auth_probe_at < 5.0:
                return self._auth_probe_state
            state = self._state.docker_auth.check_status()
            self._auth_probe_at = time.monotonic()
            self._auth_probe_state = state
            return state

    def _synthesize_wav(self, text: str, lang: str, engine: str) -> tuple[bytes, float]:
        with self._tts_lock:
            out_path = self._state.next_sentence_path()
            synth_kwargs: dict[str, Any] = {"engine": engine}
            if getattr(self._state.speaker, "endpoint", None):
                try:
                    params = inspect.signature(self._state.speaker.synthesize).parameters
                except TypeError, ValueError:
                    params = {}
                if "strip_markdown" in params:
                    synth_kwargs["strip_markdown"] = False
            duration = float(self._state.speaker.synthesize(text, lang, out_path, **synth_kwargs))
            wav_bytes = out_path.read_bytes()
        return wav_bytes, duration

    def _synthesis_error_response(self, exc: Exception) -> Response:
        if not getattr(self._state.speaker, "endpoint", None):
            return JSONResponse({"error": f"Speech synthesis failed: {exc}"}, status_code=500)
        text = str(exc)
        status = getattr(exc, "status_code", None)
        code = getattr(exc, "code", None)
        if status is None:
            match = re.search(r"Speech server HTTP (\d{3})", text)
            if match:
                status = int(match.group(1))
            if code is None and "voice_unavailable" in text:
                code = "voice_unavailable"
        if isinstance(status, int) and 400 <= status < 500:
            payload: dict[str, Any] = {"error": text}
            if isinstance(code, str) and code:
                payload["code"] = code
            return JSONResponse(payload, status_code=status)
        return JSONResponse({"error": text}, status_code=502)

    def _speaker_supports_streaming(self, engine: str) -> bool:
        checker = getattr(self._state.speaker, "supports_streaming", None)
        if callable(checker):
            return bool(checker(engine))
        return engine_supports_streaming(engine) and callable(
            getattr(self._state.speaker, "synthesize_stream", None)
        )

    def _selected_voice(self, lang: str, engine: str) -> str:
        selected_fn = getattr(self._state.speaker, "selected_filename", None)
        if not callable(selected_fn):
            return ""
        try:
            return str(selected_fn(lang, engine=engine) or "").strip()
        except TypeError:
            return str(selected_fn(lang) or "").strip()

    def _tts_cache_key(self, clean_text: str, lang: str, engine: str) -> tuple[str, ...]:
        return (clean_text, lang, engine, self._selected_voice(lang, engine).lower())

    def _resolve_tts_lang(self, payload: dict[str, Any], clean: str) -> str:
        explicit_language = str(payload.get("language") or "").strip().lower()
        if explicit_language and explicit_language != "auto":
            return normalize_language(explicit_language)
        requested_voice = str(payload.get("voice") or self._prefs.voice or "en").strip().lower()
        fallback_lang = str(payload.get("fallback_language") or "en").strip().lower()
        if requested_voice != "auto":
            return normalize_language(requested_voice)
        detected = detect_text_language(clean)
        if detected is not None:
            return detected
        try:
            return normalize_language(fallback_lang)
        except ValueError:
            return "en"

    # -- Static extension assets ----------------------------------------

    async def serve_asset(self, request: Request) -> Response:
        name = Path(str(request.path_params.get("name") or "")).name
        media = _ALLOWED_ASSETS.get(name)
        if media is None:
            return JSONResponse({"error": "Not found"}, status_code=404)
        if name == "wilhelm-extension.js":
            try:
                content = build_extension_js()
            except FileNotFoundError:
                return JSONResponse({"error": "Asset missing"}, status_code=404)
            return Response(
                content=content,
                media_type=media,
                headers={"Cache-Control": "no-store"},
            )
        asset_path = _ASSETS_DIR / name
        if not asset_path.is_file():
            return JSONResponse({"error": "Asset missing"}, status_code=404)
        return Response(
            content=asset_path.read_bytes(),
            media_type=media,
            headers={"Cache-Control": "no-store"},
        )

    # -- Status & settings ----------------------------------------------

    async def api_status(self, request: Request) -> Response:
        await anyio.to_thread.run_sync(
            self._prefs.restore_from_cookie_value,
            request.cookies.get(SETTINGS_COOKIE_NAME),
        )
        bridge_snap_obj = await anyio.to_thread.run_sync(self._bridge.snapshot)
        docker_state = await anyio.to_thread.run_sync(self._state.docker_auth.current_login_state)
        if bridge_snap_obj.status == "auth_required":
            if docker_state is None:
                docker_state = await anyio.to_thread.run_sync(self._probe_docker_auth)
            if docker_state is not None and docker_state.status == "authenticated":
                await anyio.to_thread.run_sync(self._bridge.restart)
                bridge_snap_obj = await anyio.to_thread.run_sync(self._bridge.snapshot)
        bridge_snap = bridge_snap_obj.to_dict()
        if docker_state is None:
            docker_payload: dict[str, Any] = {
                "status": "auth_required"
                if bridge_snap["status"] == "auth_required"
                else "unknown",
                "message": bridge_snap["message"],
            }
        else:
            docker_payload = self._docker_auth_payload(docker_state, include_html=False)

        engine = normalize_engine_id(getattr(self._state.speaker, "engine", "piper"))
        prompt_path = self._state.system_prompt_path()
        workspace = getattr(self._state.settings, "workspace", None)
        settings_snapshot = await anyio.to_thread.run_sync(self._prefs.snapshot)
        supports_streaming = await anyio.to_thread.run_sync(
            self._speaker_supports_streaming, engine
        )
        missing_modules = await anyio.to_thread.run_sync(
            speaker_missing_engine_modules, self._state.speaker, engine
        )
        return JSONResponse(
            {
                "instance": {
                    "id": getattr(self._state.settings, "instance_id", None) or "default",
                    "label": self._instance_label,
                    "workspace": str(workspace) if workspace is not None else "",
                },
                "bridge": bridge_snap,
                "settings": settings_snapshot,
                "stt": {
                    "model": getattr(self._state.transcriber, "model_name", "tinyasr"),
                    "loading": bool(getattr(self._state.transcriber, "is_loading", False)),
                    "loaded": bool(getattr(self._state.transcriber, "is_loaded", False)),
                    "device": getattr(self._state.transcriber, "effective_device", None),
                    "load_warning": getattr(self._state.transcriber, "load_warning", None),
                },
                "tts": {
                    "engine": engine,
                    "label": engine_info(engine).label,
                    "languages": list(engine_languages(engine)),
                    "supports_streaming": supports_streaming,
                    "missing_modules": missing_modules,
                    "extra_name": engine_info(engine).extra_name,
                    "voices_dir": str(self._state.speaker.voices_dir),
                },
                "browser": self._state.browser_status(),
                "docker_auth": docker_payload,
                "system_prompt": {
                    "text": self._state.get_system_prompt(),
                    "path": str(prompt_path) if prompt_path is not None else "",
                },
            }
        )

    async def api_version(self, _request: Request) -> Response:
        payload = await collect_all_component_versions(
            self._state,
            self._bridge,
            http_client=self._proxy.get_client(),
        )
        return JSONResponse(payload, headers={"Cache-Control": "no-store"})

    async def api_get_settings(self, request: Request) -> Response:
        await anyio.to_thread.run_sync(
            self._prefs.restore_from_cookie_value,
            request.cookies.get(SETTINGS_COOKIE_NAME),
        )
        return JSONResponse(await anyio.to_thread.run_sync(self._prefs.snapshot))

    async def api_post_settings(self, request: Request) -> Response:
        payload, err = await read_json_object(request, check_content_length=False)
        if err is not None:
            return err
        assert payload is not None
        snap, notes = await anyio.to_thread.run_sync(self._prefs.update, payload)
        resp = JSONResponse({"settings": snap, "notes": notes})
        set_settings_cookie(resp, snap["values"])
        return resp

    # -- Local STT ------------------------------------------------------

    async def _extract_stt_input(
        self, request: Request
    ) -> tuple[tuple[bytes, str, str, str, bool, bool] | None, Response | None]:
        content_type = (request.headers.get("content-type") or "").lower()
        filename = "recording.webm"
        language_choice = self._prefs.language
        voice_choice = self._prefs.voice
        speak_flag = self._prefs.speak and self._state.speak_enabled
        partial_flag = False

        if "multipart/form-data" in content_type:
            raw_length = request.headers.get("content-length")
            try:
                too_large = bool(raw_length) and int(raw_length) > (
                    _MAX_AUDIO_UPLOAD_BYTES + _MAX_JSON_BODY_BYTES
                )
            except ValueError:
                too_large = False
            if too_large:
                return None, JSONResponse(
                    {"error": "Audio recording exceeds 50 MiB limit"}, status_code=413
                )
            try:
                form = await request.form()
            except RequestBodyTooLarge:
                raise
            except Exception:
                return None, JSONResponse({"error": "Invalid multipart form"}, status_code=400)
            upload = form.get("audio")
            if upload is None or not hasattr(upload, "read"):
                return None, JSONResponse({"error": "Missing 'audio' file field"}, status_code=400)
            audio_bytes = await upload.read(_MAX_AUDIO_UPLOAD_BYTES + 1)
            if getattr(upload, "filename", None):
                filename = safe_upload_filename(upload.filename, filename)
            if form.get("language"):
                language_choice = str(form.get("language"))
            if form.get("voice"):
                voice_choice = str(form.get("voice"))
            if form.get("speak") is not None:
                speak_flag = parse_bool(form.get("speak"))
            if form.get("partial") is not None:
                partial_flag = parse_bool(form.get("partial"))
        else:
            payload, err = await read_json_object(
                request,
                max_bytes=(_MAX_AUDIO_UPLOAD_BYTES * 4 // 3) + _MAX_JSON_BODY_BYTES,
                too_large_message="Audio recording exceeds 50 MiB limit",
                check_content_length=False,
            )
            if err is not None:
                if err.status_code == 413:
                    return None, err
                return None, JSONResponse(
                    {"error": "Expected multipart form or JSON"}, status_code=400
                )
            assert payload is not None
            audio_b64 = payload.get("audio_b64")
            if not isinstance(audio_b64, str) or not audio_b64:
                return None, JSONResponse({"error": "audio_b64 is required"}, status_code=400)
            try:
                audio_bytes = base64.b64decode(audio_b64)
            except Exception as exc:
                return None, JSONResponse(
                    {"error": f"Invalid base64 audio: {exc}"}, status_code=400
                )
            if payload.get("filename"):
                filename = safe_upload_filename(payload["filename"], filename)
            if payload.get("language"):
                language_choice = str(payload["language"])
            if payload.get("voice"):
                voice_choice = str(payload["voice"])
            if "speak" in payload:
                speak_flag = parse_bool(payload["speak"])
            if "partial" in payload:
                partial_flag = parse_bool(payload["partial"])

        if not audio_bytes:
            return None, JSONResponse({"error": "Empty audio recording"}, status_code=400)
        if len(audio_bytes) > _MAX_AUDIO_UPLOAD_BYTES:
            return None, JSONResponse(
                {"error": "Audio recording exceeds 50 MiB limit"}, status_code=413
            )
        return (
            audio_bytes,
            filename,
            language_choice,
            voice_choice,
            speak_flag,
            partial_flag,
        ), None

    async def api_stt_transcribe(self, request: Request) -> Response:
        parsed, err = await self._extract_stt_input(request)
        if err is not None:
            return err
        assert parsed is not None
        audio_bytes, filename, language_choice, voice_choice, speak_flag, partial_flag = parsed
        force_lang = None if language_choice in ("", "auto") else language_choice

        def _run_stt():
            with tempfile.TemporaryDirectory(prefix="pwv-stt-") as tmp:
                path = Path(tmp) / filename
                path.write_bytes(audio_bytes)
                with self._stt_lock:
                    return self._state.transcriber.transcribe(str(path), language=force_lang)

        try:
            result = await anyio.to_thread.run_sync(_run_stt)
        except Exception as exc:
            if partial_flag:
                return JSONResponse(
                    {
                        "text": "",
                        "display_text": "",
                        "prompt_text": "",
                        "language": None,
                        "probability": None,
                        "new_session": False,
                        "new_session_remainder": "",
                        "tts_lang": None,
                        "notes": [],
                        "partial": True,
                    }
                )
            return JSONResponse({"error": f"Transcription failed: {exc}"}, status_code=500)

        text = (getattr(result, "text", "") or "").strip()
        detected_lang = getattr(result, "language", None) or None
        probability = getattr(result, "probability", None)
        notes: list[str] = []
        if getattr(self._state.transcriber, "load_warning", None):
            notes.append(str(self._state.transcriber.load_warning))

        if partial_flag:
            return JSONResponse(
                {
                    "text": text,
                    "display_text": text,
                    "prompt_text": text,
                    "language": detected_lang,
                    "probability": probability,
                    "new_session": False,
                    "new_session_remainder": "",
                    "tts_lang": None,
                    "notes": [],
                    "partial": True,
                }
            )

        if not text:
            return JSONResponse(
                {
                    "text": "",
                    "display_text": "",
                    "prompt_text": "",
                    "language": detected_lang,
                    "probability": probability,
                    "new_session": False,
                    "new_session_remainder": "",
                    "tts_lang": None,
                    "notes": notes,
                    "partial": False,
                }
            )

        cmd_rest = parse_new_session_command(text)
        new_session = cmd_rest is not None
        effective_text = cmd_rest if new_session else text
        engine = normalize_engine_id(getattr(self._state.speaker, "engine", "piper"))

        if effective_text:
            prompt_text, tts_lang, plan_notes = plan_reply_language(
                effective_text,
                detected_lang=detected_lang,
                voice_choice=voice_choice,
                speak=speak_flag,
                engine=engine,
            )
            notes.extend(plan_notes)
        else:
            prompt_text = ""
            tts_lang = None

        return JSONResponse(
            {
                "text": text,
                "display_text": effective_text,
                "prompt_text": prompt_text,
                "language": detected_lang,
                "probability": probability,
                "new_session": new_session,
                "new_session_remainder": cmd_rest or "",
                "tts_lang": tts_lang,
                "notes": notes,
                "partial": False,
            }
        )

    # -- Local TTS ------------------------------------------------------

    async def _prepare_tts_request(
        self, request: Request, *, require_text: bool = False
    ) -> tuple[dict[str, Any] | None, Response | None]:
        payload, err = await read_json_object(request, check_content_length=False)
        if err is not None:
            return None, err
        assert payload is not None
        raw_text = str(payload.get("text") or "").strip()
        if require_text and not raw_text:
            return None, JSONResponse({"error": "text is required"}, status_code=400)
        strip_md = parse_bool(payload.get("strip_markdown", True), default=True)
        clean = strip_markdown_for_speech(raw_text) if strip_md else raw_text
        if not clean:
            return None, Response(status_code=204)

        engine = normalize_engine_id(
            payload.get("engine") or getattr(self._state.speaker, "engine", "piper")
        )
        supported = engine_languages(engine)
        lang = self._resolve_tts_lang(payload, clean)
        if supported and lang not in supported:
            return None, Response(
                status_code=204,
                headers={"X-Skipped-Reason": f"unsupported-language:{lang}"},
            )
        return {
            "raw_text": raw_text,
            "clean": clean,
            "strip_md": strip_md,
            "engine": engine,
            "lang": lang,
            "cache_key": self._tts_cache_key(clean, lang, engine),
        }, None

    async def _synthesize_and_cache(
        self, req: dict[str, Any], *, cache: bool, streaming: bool = False
    ) -> Response:
        try:
            wav_bytes, duration = await anyio.to_thread.run_sync(
                self._synthesize_wav, req["clean"], req["lang"], req["engine"]
            )
        except (VoiceMissingError, TtsDependencyMissingError) as exc:
            return JSONResponse({"error": str(exc), "code": "voice_unavailable"}, status_code=422)
        except Exception as exc:
            return self._synthesis_error_response(exc)

        if cache:
            sr, ch, sw = wav_metadata(wav_bytes)
            self._audio_cache.put(
                req["cache_key"],
                CachedAudio(
                    wav_bytes=wav_bytes,
                    duration=duration,
                    language=req["lang"],
                    engine=req["engine"],
                    sample_rate=sr,
                    channels=ch,
                    sample_width=sw,
                ),
            )
        return wav_response(
            wav_bytes,
            duration=duration,
            lang=req["lang"],
            engine=req["engine"],
            cache_status="miss",
            streaming=streaming,
        )

    async def _proxy_remote_tts_stream(self, req: dict[str, Any], endpoint: str) -> Response:
        lang = req["lang"]
        engine = req["engine"]
        selected_voice = self._selected_voice(lang, engine) or None
        client = self._proxy.get_client()
        upstream_url = f"{str(endpoint).rstrip('/')}/v1/tts/stream"
        try:
            upstream_req = client.build_request(
                "POST",
                upstream_url,
                json={
                    "text": req["raw_text"],
                    "language": lang,
                    "engine": engine,
                    "voice": selected_voice,
                    "strip_markdown": req["strip_md"],
                },
            )
            upstream_resp = await client.send(upstream_req, stream=True)
        except httpx.HTTPError as exc:
            return JSONResponse({"error": f"Could not reach speech server: {exc}"}, status_code=502)

        passthrough_headers: dict[str, str] = {"Cache-Control": "no-store"}
        for hdr in (
            "x-audio-duration",
            "x-audio-sample-rate",
            "x-audio-channels",
            "x-audio-sample-width",
            "x-detected-language",
            "x-tts-engine",
            "x-audio-cache",
            "x-audio-streaming",
            "x-skipped-reason",
        ):
            val = upstream_resp.headers.get(hdr)
            if val is not None:
                passthrough_headers[hdr] = val

        if upstream_resp.status_code == 204:
            await upstream_resp.aclose()
            return Response(status_code=204, headers=passthrough_headers)

        media_type = upstream_resp.headers.get("content-type") or "application/octet-stream"
        if upstream_resp.status_code >= 400:
            try:
                err_body = await upstream_resp.aread()
            finally:
                await upstream_resp.aclose()
            return Response(
                content=err_body,
                status_code=upstream_resp.status_code,
                media_type=media_type,
                headers=passthrough_headers,
            )

        async def _proxy_stream():
            async for chunk in upstream_resp.aiter_bytes():
                if chunk:
                    yield chunk

        return CleanupStreamingResponse(
            _proxy_stream(),
            cleanup=upstream_resp.aclose,
            status_code=upstream_resp.status_code,
            media_type=media_type,
            headers=passthrough_headers,
        )

    async def api_tts_synthesize(self, request: Request) -> Response:
        req, err = await self._prepare_tts_request(request, require_text=False)
        if err is not None:
            return err
        assert req is not None
        is_remote = bool(getattr(self._state.speaker, "endpoint", None))
        if not is_remote:
            cached = self._audio_cache.get(req["cache_key"])
            if cached is not None:
                return wav_response(
                    cached.wav_bytes,
                    duration=cached.duration,
                    lang=cached.language,
                    engine=cached.engine,
                    cache_status="hit",
                )
        return await self._synthesize_and_cache(req, cache=not is_remote)

    async def api_tts_stream(self, request: Request) -> Response:
        req, err = await self._prepare_tts_request(request, require_text=True)
        if err is not None:
            return err
        assert req is not None
        endpoint = getattr(self._state.speaker, "endpoint", None)
        if endpoint:
            return await self._proxy_remote_tts_stream(req, endpoint)

        cached = self._audio_cache.get(req["cache_key"])
        if cached is not None:
            return wav_response(
                cached.wav_bytes,
                duration=cached.duration,
                lang=cached.language,
                engine=cached.engine,
                cache_status="hit",
            )

        engine = req["engine"]
        can_stream = engine_supports_streaming(engine) and callable(
            getattr(self._state.speaker, "synthesize_stream", None)
        )
        if not can_stream:
            return await self._synthesize_and_cache(req, cache=True, streaming=False)

        segments = split_text_for_streaming_tts(req["raw_text"], strip_markdown=req["strip_md"])
        if not segments:
            return Response(status_code=204)

        pcm_stream = TtsPcmStream(
            speaker=self._state.speaker,
            tts_lock=self._tts_lock,
            segments=segments,
            lang=req["lang"],
            engine=engine,
        )
        try:
            first_chunk = await anyio.to_thread.run_sync(pcm_stream.start)
        except (VoiceMissingError, TtsDependencyMissingError) as exc:
            pcm_stream.cancel()
            return JSONResponse({"error": str(exc), "code": "voice_unavailable"}, status_code=422)
        except Exception as exc:
            pcm_stream.cancel()
            return JSONResponse({"error": f"Speech synthesis failed: {exc}"}, status_code=500)

        if first_chunk is None:
            pcm_stream.cancel()
            return Response(status_code=204)

        _first_pcm, sample_rate, channels, sample_width = first_chunk
        return CleanupStreamingResponse(
            stream_and_cache_pcm(
                pcm_stream=pcm_stream,
                first_chunk=first_chunk,
                audio_cache=self._audio_cache,
                cache_key=req["cache_key"],
                lang=req["lang"],
                engine=engine,
            ),
            cleanup=pcm_stream.cancel,
            media_type="audio/pcm",
            headers=pcm_stream_headers(
                sample_rate=sample_rate,
                channels=channels,
                sample_width=sample_width,
                lang=req["lang"],
                engine=engine,
            ),
        )

    async def api_tts_compress(self, request: Request) -> Response:
        payload, err = await read_json_object(request, check_content_length=False)
        if err is not None:
            return err
        assert payload is not None
        raw_text = str(payload.get("text") or "").strip()
        if not raw_text:
            return JSONResponse({"text": "", "compressed": False, "source": "empty"})

        voice_choice = str(payload.get("voice") or self._prefs.voice or "en").strip().lower()
        fallback_lang = str(payload.get("fallback_language") or "en").strip().lower()
        session_id = str(payload.get("session_id") or "").strip() or None
        cwd = str(payload.get("cwd") or "").strip() or None

        result = await compress_for_voice(
            raw_text,
            voice_choice=voice_choice,
            fallback_language=fallback_lang,
            upstream_url=self._bridge.upstream_url,
            http_client=self._proxy.get_client(),
            session_id=session_id,
            cwd=cwd,
        )
        return JSONResponse(result)

    async def api_tts_plan(self, request: Request) -> Response:
        payload, err = await read_json_object(request, check_content_length=False)
        if err is not None:
            return err
        assert payload is not None
        user_text = str(payload.get("text") or "").strip()
        if not user_text:
            return JSONResponse(
                {"prompt_text": "", "constrained": False, "tts_lang": None, "notes": []}
            )
        voice_choice = str(payload.get("voice") or self._prefs.voice or "en")
        speak_flag = (
            parse_bool(payload["speak"])
            if "speak" in payload
            else (self._prefs.speak and self._state.speak_enabled)
        )
        engine = normalize_engine_id(getattr(self._state.speaker, "engine", "piper"))
        prompt_text, tts_lang, notes = plan_reply_language(
            user_text,
            detected_lang=None,
            voice_choice=voice_choice,
            speak=speak_flag,
            engine=engine,
        )
        return JSONResponse(
            {
                "prompt_text": prompt_text,
                "constrained": prompt_text != user_text,
                "tts_lang": tts_lang,
                "notes": notes,
            }
        )

    async def api_tts_test(self, request: Request) -> Response:
        payload, err = await read_json_object(request, check_content_length=False)
        if err is not None:
            return err
        assert payload is not None
        raw_lang = str(payload.get("language") or "en").strip().lower()
        try:
            lang = normalize_language(raw_lang)
        except ValueError:
            lang = "en"
        engine = normalize_engine_id(getattr(self._state.speaker, "engine", "piper"))
        supported = engine_languages(engine)
        if supported and lang not in supported:
            return JSONResponse(
                {"error": f"{engine_info(engine).short_name} does not support {lang.upper()}."},
                status_code=422,
            )
        sample_text = VOICE_TEST_SAMPLES.get(lang, VOICE_TEST_SAMPLES["en"])
        try:
            wav_bytes, duration = await anyio.to_thread.run_sync(
                self._synthesize_wav, sample_text, lang, engine
            )
        except (VoiceMissingError, TtsDependencyMissingError) as exc:
            return JSONResponse({"error": str(exc)}, status_code=422)
        except Exception as exc:
            if getattr(self._state.speaker, "endpoint", None):
                return self._synthesis_error_response(exc)
            return JSONResponse({"error": f"Voice test failed: {exc}"}, status_code=500)

        return wav_response(wav_bytes, duration=duration, lang=lang, engine=engine)

    # -- Host browser controls ------------------------------------------

    async def api_host_browser(self, _request: Request) -> Response:
        return JSONResponse(self._state.browser_status())

    async def api_host_browser_action(self, request: Request) -> Response:
        action = str(request.path_params.get("action") or "")
        mapping = {
            "close": self._state.close_browser,
            "clear-cookies": self._state.clear_browser_cookies,
            "reset-profile": self._state.reset_browser_profile,
        }
        fn = mapping.get(action)
        if fn is None:
            return JSONResponse({"error": f"Unknown browser action {action!r}"}, status_code=404)
        msg = await anyio.to_thread.run_sync(fn)
        return JSONResponse({"message": msg, "browser": self._state.browser_status()})

    # -- Sandbox / upstream controls ------------------------------------

    async def api_host_sandboxes(self, _request: Request) -> Response:
        items = await anyio.to_thread.run_sync(self._bridge.list_sandboxes)
        snap = await anyio.to_thread.run_sync(self._bridge.snapshot)
        return JSONResponse({"sandboxes": items, "bridge": snap.to_dict()})

    async def api_host_sandbox_connect(self, request: Request) -> Response:
        payload, err = await read_json_object(request, check_content_length=False)
        if err is not None:
            return err
        assert payload is not None
        sandbox = str(payload.get("sandbox") or "").strip()
        if not sandbox:
            return JSONResponse({"error": "sandbox is required"}, status_code=400)
        try:
            snap = await anyio.to_thread.run_sync(self._bridge.connect_sandbox, sandbox)
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        self._state.update_sandbox(sandbox)
        return JSONResponse({"bridge": snap.to_dict()})

    async def api_host_sandbox_restart(self, _request: Request) -> Response:
        snap = await anyio.to_thread.run_sync(self._bridge.restart)
        return JSONResponse({"bridge": snap.to_dict()})

    # -- Docker auth panel ----------------------------------------------

    async def api_docker_auth_status(self, _request: Request) -> Response:
        def _check():
            cur = self._state.docker_auth.current_login_state()
            if cur is not None and cur.status != "authenticated":
                return cur
            return self._state.docker_auth.check_status()

        auth_state = await anyio.to_thread.run_sync(_check)
        await anyio.to_thread.run_sync(self._maybe_recover_bridge_after_auth, auth_state.status)
        return JSONResponse(self._docker_auth_payload(auth_state))

    async def api_docker_auth_login(self, _request: Request) -> Response:
        auth_state = await anyio.to_thread.run_sync(self._state.docker_auth.start_login)
        return JSONResponse(self._docker_auth_payload(auth_state))

    # -- System prompt --------------------------------------------------

    async def api_get_system_prompt(self, _request: Request) -> Response:
        path = self._state.system_prompt_path()
        text = await anyio.to_thread.run_sync(self._state.get_system_prompt)
        return JSONResponse(
            {
                "text": text,
                "path": str(path) if path is not None else "",
            }
        )

    async def api_put_system_prompt(self, request: Request) -> Response:
        payload, err = await read_json_object(request, check_content_length=False)
        if err is not None:
            return err
        assert payload is not None
        text = str(payload.get("text") or "")
        local_msg = await anyio.to_thread.run_sync(self._state.set_system_prompt, text)
        synced, sync_msg = await anyio.to_thread.run_sync(self._bridge.sync_system_prompt, text)
        combined = (
            f"{local_msg} {sync_msg}".strip() if synced else f"{local_msg} Warning: {sync_msg}"
        )
        path = self._state.system_prompt_path()
        text_now = await anyio.to_thread.run_sync(self._state.get_system_prompt)
        return JSONResponse(
            {
                "text": text_now,
                "path": str(path) if path is not None else "",
                "synced": synced,
                "message": combined,
            }
        )


def create_pi_web_gateway(
    state: Any,
    bridge: Any,
    *,
    health: Any | None = None,
    auth_token: str | None = None,
    allowed_hosts: tuple[str, ...] = (),
    http_client: httpx.AsyncClient | None = None,
) -> Starlette:
    """Create the unified Starlette ASGI app serving ``pi-web`` + local voice & host APIs."""
    instance_label = (
        getattr(state.settings, "display_name", None)
        or getattr(state.settings, "instance_id", None)
        or "Pi Web Voice"
    )
    proxy = PiWebProxy(
        bridge,
        bootstrap_title=f"{instance_label} — Connecting to Pi Web",
        http_client=http_client,
    )
    gw = _PiWebGateway(state, bridge, proxy)

    @asynccontextmanager
    async def _lifespan(_app: Starlette):
        yield
        await proxy.aclose()

    routes = [
        Route("/wk/assets/{name:str}", gw.serve_asset, methods=["GET"]),
        Route("/wk/api/status", gw.api_status, methods=["GET"]),
        Route("/wk/api/version", gw.api_version, methods=["GET"]),
        Route("/wk/api/settings", gw.api_get_settings, methods=["GET"]),
        Route("/wk/api/settings", gw.api_post_settings, methods=["POST"]),
        Route("/wk/api/stt/transcribe", gw.api_stt_transcribe, methods=["POST"]),
        Route("/wk/api/tts/synthesize", gw.api_tts_synthesize, methods=["POST"]),
        Route("/wk/api/tts/stream", gw.api_tts_stream, methods=["POST"]),
        Route("/wk/api/tts/compress", gw.api_tts_compress, methods=["POST"]),
        Route("/wk/api/tts/plan", gw.api_tts_plan, methods=["POST"]),
        Route("/wk/api/tts/test", gw.api_tts_test, methods=["POST"]),
        Route("/wk/api/host/browser", gw.api_host_browser, methods=["GET"]),
        Route("/wk/api/host/browser/{action:str}", gw.api_host_browser_action, methods=["POST"]),
        Route("/wk/api/host/sandboxes", gw.api_host_sandboxes, methods=["GET"]),
        Route("/wk/api/host/sandbox/connect", gw.api_host_sandbox_connect, methods=["POST"]),
        Route("/wk/api/host/sandbox/restart", gw.api_host_sandbox_restart, methods=["POST"]),
        Route("/wk/api/host/auth/docker", gw.api_docker_auth_status, methods=["GET"]),
        Route("/wk/api/host/auth/docker/login", gw.api_docker_auth_login, methods=["POST"]),
        Route("/wk/api/host/system-prompt", gw.api_get_system_prompt, methods=["GET"]),
        Route("/wk/api/host/system-prompt", gw.api_put_system_prompt, methods=["PUT"]),
    ]

    app = Starlette(routes=routes, lifespan=_lifespan)
    expected_token = (auth_token or "").strip() or None
    if expected_token is not None:
        app.add_middleware(TokenAuthMiddleware, expected_token=expected_token)
    app.add_middleware(SameOriginMutationMiddleware)
    app.add_middleware(
        HostValidationMiddleware,
        allowed_hosts=tuple(dict.fromkeys(h for h in allowed_hosts if h)),
    )

    if health is not None:

        async def _healthz(_request: Request):
            return JSONResponse(health.liveness_payload(), status_code=200)

        async def _readyz(_request: Request):
            status_code, payload = health.readiness_payload()
            return JSONResponse(payload, status_code=status_code)

        async def _metrics(_request: Request):
            return PlainTextResponse(
                health.prometheus_metrics(),
                status_code=200,
                media_type="text/plain; version=0.0.4; charset=utf-8",
            )

        app.add_route("/healthz", _healthz, methods=["GET"])
        app.add_route("/readyz", _readyz, methods=["GET"])
        app.add_route("/metrics", _metrics, methods=["GET"])
    else:

        async def _default_healthz(_request: Request):
            return JSONResponse({"status": "ok"}, status_code=200)

        async def _default_readyz(_request: Request):
            snap = await anyio.to_thread.run_sync(bridge.snapshot)
            ok = snap.status == "ready"
            return JSONResponse(
                {"status": "ready" if ok else "starting", "bridge": snap.to_dict()},
                status_code=200 if ok else 503,
            )

        app.add_route("/healthz", _default_healthz, methods=["GET"])
        app.add_route("/readyz", _default_readyz, methods=["GET"])

    app.add_route(
        "/{path:path}",
        proxy.handle,
        methods=["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"],
    )

    async def bounded_app(scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await app(scope, receive, send)
            return
        path = scope.get("path") or ""
        headers = {k.lower(): v.decode("latin-1") for k, v in scope.get("headers") or ()}
        if path == "/wk/api/stt/transcribe":
            content_type = headers.get(b"content-type", "").split(";", 1)[0].strip().lower()
            if content_type == "multipart/form-data":
                limit = _MAX_AUDIO_UPLOAD_BYTES + 1024 * 1024
            else:
                limit = (_MAX_AUDIO_UPLOAD_BYTES * 4 // 3) + 2 * _MAX_JSON_BODY_BYTES
            error_message = "Audio recording exceeds 50 MiB limit"
        elif path.startswith("/api/files/"):
            limit = _MAX_PROXY_BODY_BYTES
            error_message = "Upload too large"
        else:
            limit = 16 * 1024 * 1024
            error_message = "Request body too large"
        await enforce_request_body_limit(
            app, scope, receive, send, limit=limit, error_message=error_message
        )

    return bounded_app
