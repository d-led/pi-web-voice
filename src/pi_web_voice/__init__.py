"""Voice Dock UI extension and local STT/TTS reverse-proxy gateway for ``@agegr/pi-web``."""

__version__ = "0.1.0"

from pi_web_voice.bridge import BridgeSnapshot, StaticUpstreamBridge
from pi_web_voice.docker_auth import (
    DockerAuthState,
    DockerSandboxAuthManager,
    extract_device_login_info,
)
from pi_web_voice.gateway import SETTINGS_COOKIE_NAME, create_pi_web_gateway
from pi_web_voice.proxy import (
    PiWebProxy,
    inject_extension_assets,
    should_inject_html,
)
from pi_web_voice.sandbox_bridge import (
    DEFAULT_PI_WEB_SANDBOX_PORT,
    SandboxPiWebBridge,
    list_docker_sandboxes,
    validate_sandbox_name,
)
from pi_web_voice.security import validate_bind_security
from pi_web_voice.state import VoiceGatewayState

__all__ = [
    "__version__",
    "BridgeSnapshot",
    "DEFAULT_PI_WEB_SANDBOX_PORT",
    "DockerAuthState",
    "DockerSandboxAuthManager",
    "PiWebProxy",
    "SETTINGS_COOKIE_NAME",
    "SandboxPiWebBridge",
    "StaticUpstreamBridge",
    "VoiceGatewayState",
    "create_pi_web_gateway",
    "extract_device_login_info",
    "inject_extension_assets",
    "list_docker_sandboxes",
    "should_inject_html",
    "validate_bind_security",
    "validate_sandbox_name",
]
