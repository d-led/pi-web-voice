"""Upstream bridge snapshot and default static URL bridge for ``@agegr/pi-web``."""

from __future__ import annotations

import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any


def _probe_http_ready(url: str, *, timeout: float = 1.5) -> bool:
    req = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return 100 <= int(getattr(resp, "status", 200)) < 500
    except urllib.error.HTTPError as exc:
        return 100 <= int(exc.code) < 500
    except Exception:
        return False


@dataclass(frozen=True)
class BridgeSnapshot:
    """Immutable view of the ``pi-web`` upstream connection state."""

    mode: str  # "external" | "sandbox"
    status: str  # "ready" | "idle" | "auth_required" | "error" | "stopped" | ...
    message: str
    sandbox: str | None = None
    upstream_url: str | None = None
    sandbox_port: int = 30141
    host_port: int | None = None
    error: str | None = None
    log_tail: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "status": self.status,
            "message": self.message,
            "sandbox": self.sandbox,
            "upstream_url": self.upstream_url,
            "sandbox_port": self.sandbox_port,
            "host_port": self.host_port,
            "error": self.error,
            "log_tail": list(self.log_tail),
        }


class StaticUpstreamBridge:
    """Connects the gateway directly to a running ``@agegr/pi-web`` URL."""

    def __init__(
        self,
        upstream_url: str,
        *,
        sandbox_label: str | None = None,
        probe_fn: Callable[[str], bool] | None = None,
    ) -> None:
        cleaned = str(upstream_url or "").strip().rstrip("/")
        if not cleaned:
            raise ValueError("upstream_url must not be empty")
        self._url = cleaned
        self._sandbox_label = (sandbox_label or "").strip() or None
        self._probe_fn = probe_fn or _probe_http_ready
        self._status = "ready"
        self._message = f"Connected to pi-web at {self._url}."
        self._error: str | None = None

    @property
    def upstream_url(self) -> str | None:
        return self._url if self._status == "ready" else None

    def note_upstream_error(self, detail: str) -> None:
        """Mark upstream as starting so the bootstrap page polls until it responds."""
        self._status = "starting"
        self._message = f"Waiting for pi-web at {self._url}…"
        self._error = detail

    def snapshot(self) -> BridgeSnapshot:
        if self._status != "ready" and self._probe_fn(self._url):
            self._status = "ready"
            self._message = f"Connected to pi-web at {self._url}."
            self._error = None
        return BridgeSnapshot(
            mode="external",
            status=self._status,
            message=self._message,
            sandbox=self._sandbox_label,
            upstream_url=self._url,
            error=self._error,
        )

    def restart(self) -> BridgeSnapshot:
        if self._probe_fn(self._url):
            self._status = "ready"
            self._message = f"Connected to pi-web at {self._url}."
            self._error = None
        else:
            self._status = "error"
            self._message = f"Upstream pi-web at {self._url} is not responding."
            self._error = f"Could not reach {self._url}"
        return self.snapshot()

    def list_sandboxes(self) -> list[dict[str, Any]]:
        return []

    def connect_sandbox(self, _sandbox_name: str) -> BridgeSnapshot:
        raise ValueError("Sandbox switching is not configured in standalone mode.")

    def sync_system_prompt(self, _prompt_text: str) -> tuple[bool, str]:
        return True, "System prompt saved locally."

    def close(self) -> None:
        pass
