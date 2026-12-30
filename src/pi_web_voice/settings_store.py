"""Server-side per-instance UI settings persistence.

Browser cookies are scoped by hostname, not port — so running two bot
instances on ``127.0.0.1:7860`` and ``127.0.0.1:7861`` causes cookies to
clobber each other's TTS engine, STT model, voices, and thinking level.
Storing UI settings in an instance-scoped ``settings.json`` file keeps
every bot instance completely isolated.
"""

from __future__ import annotations

import json
import logging
import threading
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from local_speech_server.core.atomic_io import atomic_write_json

logger = logging.getLogger(__name__)

VALID_SETTING_KEYS: frozenset[str] = frozenset(
    {
        "language",
        "voice",
        "speak",
        "concise_voice",
        "barge_in_mode",
        "whisper_model",
        "tts_engine",
        "en_voice",
        "de_voice",
        "ru_voice",
    }
)


class SettingsStore:
    """Thread-safe atomic JSON store for one bot instance's UI preferences."""

    def __init__(self, path: Path | None) -> None:
        self.path = Path(path) if path is not None else None
        self._lock = threading.Lock()
        self._cache: dict[str, Any] | None = None

    @property
    def enabled(self) -> bool:
        return self.path is not None

    def load(self) -> dict[str, Any]:
        """Read persisted settings (empty dict when absent or unreadable)."""
        if self.path is None:
            return {}
        with self._lock:
            if self._cache is not None:
                return dict(self._cache)
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
            except OSError, ValueError:
                self._cache = {}
                return {}
            if not isinstance(raw, dict):
                self._cache = {}
                return {}
            filtered = {k: v for k, v in raw.items() if k in VALID_SETTING_KEYS}
            self._cache = filtered
            return dict(filtered)

    def save(self, values: Mapping[str, Any]) -> dict[str, Any]:
        """Atomically persist settings to disk and return the saved mapping."""
        filtered = {k: v for k, v in values.items() if k in VALID_SETTING_KEYS}
        if self.path is None:
            return filtered
        with self._lock:
            merged = dict(self._cache or {})
            merged.update(filtered)
            self._cache = merged
            try:
                atomic_write_json(self.path, merged)
            except OSError:
                logger.warning("Failed to persist settings to %s", self.path, exc_info=True)
            return dict(merged)

    def flush(self) -> None:
        """Ensure any cached settings are flushed atomically during shutdown."""
        if self.path is None:
            return
        with self._lock:
            if not self._cache:
                return
            try:
                atomic_write_json(self.path, self._cache)
            except OSError:
                logger.debug("Failed to flush settings to %s", self.path, exc_info=True)
