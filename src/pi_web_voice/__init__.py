"""Voice Dock UI extension and local STT/TTS reverse-proxy gateway for ``@agegr/pi-web``."""

__version__ = "0.1.0"

from pi_web_voice.bridge import BridgeSnapshot, StaticUpstreamBridge
from pi_web_voice.gateway import SETTINGS_COOKIE_NAME, create_pi_web_gateway
from pi_web_voice.proxy import (
    PiWebProxy,
    inject_extension_assets,
    should_inject_html,
)
from pi_web_voice.security import validate_bind_security
from pi_web_voice.state import VoiceGatewayState

__all__ = [
    "__version__",
    "BridgeSnapshot",
    "PiWebProxy",
    "SETTINGS_COOKIE_NAME",
    "StaticUpstreamBridge",
    "VoiceGatewayState",
    "create_pi_web_gateway",
    "inject_extension_assets",
    "should_inject_html",
    "validate_bind_security",
]
