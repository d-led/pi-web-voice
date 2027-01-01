"""Ordered pure-Python bundler for the Wilhelm browser extension assets."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

ASSETS_DIR = Path(__file__).resolve().parent / "assets"
EXTENSION_MODULES_DIR = ASSETS_DIR / "ext"

# Explicit dependency order; modules are wrapped in one classic-script IIFE so
# /wk/assets/wilhelm-extension.js stays a single zero-build HTTP response.
EXTENSION_MODULE_ORDER: tuple[str, ...] = (
    "dom-utils.js",
    "sentence-splitter.js",
    "message-text.js",
    "tts-queue.js",
    "continuous-vad.js",
    "pi-web-adapter.js",
    "composer-dictation.js",
    "voice-recorder.js",
    "host-drawer.js",
    "version-modal.js",
    "chrome-mount.js",
    "main.js",
)

_ALLOWED_MODULES = frozenset(EXTENSION_MODULE_ORDER)

_BUNDLE_HEADER = (
    "/* Wilhelm Künstlich — Voice Control, Streaming Local TTS & Host Services Extension for Pi Web */\n"
    "(() => {\n"
    "  if (window.__wkExtensionLoaded) return;\n"
    "  window.__wkExtensionLoaded = true;\n"
)
_BUNDLE_FOOTER = "})();\n"


def build_extension_js(module_names: Sequence[str] | None = None) -> bytes:
    """Assemble extension JS modules into a single classic IIFE script."""
    selected = EXTENSION_MODULE_ORDER if module_names is None else tuple(module_names)
    parts: list[str] = [_BUNDLE_HEADER]
    for name in selected:
        if name not in _ALLOWED_MODULES:
            raise ValueError(f"Unknown extension module: {name!r}")
        module_path = EXTENSION_MODULES_DIR / name
        if not module_path.is_file():
            raise FileNotFoundError(f"Extension module missing: {module_path}")
        source = module_path.read_text(encoding="utf-8")
        parts.append(f"\n  // --- {name} ---\n")
        parts.append(source if source.endswith("\n") else source + "\n")
    parts.append(_BUNDLE_FOOTER)
    return "".join(parts).encode("utf-8")
