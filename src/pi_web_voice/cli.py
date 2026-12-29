"""CLI entrypoint for ``pi-web-voice``."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from local_speech_server.tts.engines import parse_engine_id, tts_engine_ids

from pi_web_voice.bridge import StaticUpstreamBridge
from pi_web_voice.gateway import create_pi_web_gateway
from pi_web_voice.security import validate_bind_security
from pi_web_voice.state import VoiceGatewayState


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pi-web-voice",
        description="Reverse-proxy @agegr/pi-web with local EN/DE/RU Voice Dock controls.",
    )
    parser.add_argument(
        "--pi-web-url",
        default=os.environ.get("PI_WEB_URL", "http://127.0.0.1:30141"),
        help="Upstream @agegr/pi-web base URL (default: $PI_WEB_URL or http://127.0.0.1:30141)",
    )
    parser.add_argument(
        "--host",
        default=os.environ.get("PI_WEB_VOICE_HOST", "127.0.0.1"),
        help="Gateway bind host (default: 127.0.0.1)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("PI_WEB_VOICE_PORT", "7860")),
        help="Gateway bind port (default: 7860)",
    )
    parser.add_argument(
        "--allow-remote",
        action="store_true",
        default=os.environ.get("PI_WEB_VOICE_ALLOW_REMOTE", "").strip().lower()
        in ("1", "true", "yes", "on"),
        help="Explicitly allow binding --host outside loopback",
    )
    parser.add_argument(
        "--auth-token",
        default=os.environ.get("PI_WEB_VOICE_AUTH_TOKEN") or None,
        help="Optional Bearer / ?token= authentication token",
    )
    parser.add_argument(
        "--speech-server-url",
        default=os.environ.get("LOCAL_SPEECH_SERVER_URL") or None,
        help="Optional shared local-speech-server URL (e.g. http://127.0.0.1:7900)",
    )
    parser.add_argument(
        "--stt-model",
        default=os.environ.get("LOCAL_SPEECH_STT_MODEL", "small"),
        help="In-process STT model name when --speech-server-url is not set",
    )
    parser.add_argument(
        "--stt-device",
        default=os.environ.get("LOCAL_SPEECH_STT_DEVICE", "auto"),
        choices=("auto", "cuda", "cpu"),
    )
    parser.add_argument(
        "--tts-engine",
        type=parse_engine_id,
        choices=tts_engine_ids(),
        default=parse_engine_id(os.environ.get("LOCAL_SPEECH_TTS_ENGINE", "piper")),
    )
    parser.add_argument("--voices-dir", type=Path, default=None)
    parser.add_argument("--settings-file", type=Path, default=None)
    parser.add_argument("--title", default="Pi Web Voice")
    return parser


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    try:
        warning = validate_bind_security(
            args.host,
            allow_remote=args.allow_remote,
            auth_token=args.auth_token,
        )
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    if warning:
        print(warning, file=sys.stderr, flush=True)

    state = VoiceGatewayState(
        stt_model=args.stt_model,
        stt_device=args.stt_device,
        tts_engine=args.tts_engine,
        voices_dir=args.voices_dir,
        speech_server_url=args.speech_server_url,
        settings_path=args.settings_file,
        display_name=args.title,
    )
    bridge = StaticUpstreamBridge(args.pi_web_url)
    app = create_pi_web_gateway(state, bridge, auth_token=args.auth_token)

    print(f"pi-web-voice gateway: http://{args.host}:{args.port}")
    print(f"  Upstream pi-web : {args.pi_web_url}")
    if args.speech_server_url:
        print(f"  Speech server   : {args.speech_server_url}")
    else:
        print(
            f"  Speech (local)  : STT={args.stt_model} ({args.stt_device}), TTS={args.tts_engine}"
        )

    import uvicorn

    try:
        uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
    finally:
        state.close()
        bridge.close()


if __name__ == "__main__":
    main()
