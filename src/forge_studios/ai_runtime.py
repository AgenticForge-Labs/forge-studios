from __future__ import annotations

import base64
import mimetypes
import os
from pathlib import Path
from typing import Any, Self
from urllib.parse import urlparse

import httpx

from .media_types import sniff_image_bytes


class AIRuntimeError(RuntimeError):
    """Shared AI Runtime request failed."""


def studios_trace(
    *,
    production_id: str | None = None,
    episode_id: str | None = None,
    show_id: str | None = None,
    shot_id: str | None = None,
    attempt_id: str | None = None,
    role: str | None = None,
    purpose: str | None = None,
) -> dict[str, Any] | None:
    """Build caller-owned Runtime attribution without adding creative semantics."""
    if not any((production_id, episode_id, shot_id, attempt_id)):
        return None
    if production_id:
        trace_id = f"production:{production_id}"
    elif episode_id:
        trace_id = f"episode:{episode_id}"
    else:
        trace_id = f"studios-shot:{shot_id or attempt_id}"
    lineage = {
        key: value
        for key, value in {
            "show_id": show_id,
            "episode_id": episode_id,
            "production_id": production_id,
            "shot_id": shot_id,
            "attempt_id": attempt_id,
        }.items()
        if value
    }
    return {
        "source_system": "forge-studios",
        "trace_id": trace_id,
        "role": role,
        "purpose": purpose,
        "lineage": lineage,
    }


class AIRuntimeMediaClient:
    def __init__(
        self,
        *,
        base_url: str | None = None,
        token: str | None = None,
        timeout_seconds: float | None = None,
        client: httpx.Client | None = None,
    ) -> None:
        self.base_url = (
            base_url or os.getenv("AI_RUNTIME_URL", "http://127.0.0.1:8090")
        ).rstrip("/")
        self.token = token or os.getenv("AI_RUNTIME_TOKEN", "local-development-token")
        if not self.base_url:
            raise ValueError("AI_RUNTIME_URL cannot be blank")
        if not self.token:
            raise ValueError("AI_RUNTIME_TOKEN cannot be blank")
        timeout = timeout_seconds or float(os.getenv("AI_RUNTIME_REQUEST_TIMEOUT_SECONDS", "900"))
        self._owns_client = client is None
        self.client = client or httpx.Client(timeout=httpx.Timeout(timeout, connect=10.0))

    def close(self) -> None:
        if self._owns_client:
            self.client.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def speech(
        self,
        *,
        model: str,
        words: str,
        voice: str,
        response_format: str,
        speed: float | None = None,
        trace: dict[str, Any] | None = None,
    ) -> httpx.Response:
        body: dict[str, Any] = {
            "model": model,
            "input": words,
            "voice": voice,
            "response_format": response_format,
        }
        if speed is not None:
            body["speed"] = speed
        if trace is not None:
            body["trace"] = trace
        try:
            response = self.client.post(
                f"{self.base_url}/v1/audio/speech",
                headers={"Authorization": f"Bearer {self.token}"},
                json=body,
            )
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            raise AIRuntimeError(f"AI Runtime speech returned HTTP {exc.response.status_code}") from exc
        except httpx.HTTPError as exc:
            raise AIRuntimeError(f"AI Runtime speech request failed: {type(exc).__name__}") from exc
        content_type = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        if not response.content or (content_type and content_type != "application/octet-stream"
                                    and not content_type.startswith("audio/")):
            raise AIRuntimeError("AI Runtime speech did not return audio")
        return response

    def generate(
        self,
        *,
        model: str,
        arguments: dict[str, Any],
        assets: dict[str, dict[str, str]] | None = None,
        metadata: dict[str, Any] | None = None,
        trace: dict[str, Any] | None = None,
        client_timeout_seconds: float | None = None,
        poll_interval_seconds: float | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "provider": "fal",
            "model": model,
            "arguments": arguments,
            "assets": assets or {},
            "metadata": metadata or {},
        }
        if trace is not None:
            body["trace"] = trace
        if client_timeout_seconds is not None:
            body["client_timeout_seconds"] = client_timeout_seconds
        if poll_interval_seconds is not None:
            body["poll_interval_seconds"] = poll_interval_seconds
        try:
            response = self.client.post(
                f"{self.base_url}/v1/media/generate",
                headers={"Authorization": f"Bearer {self.token}"},
                json=body,
            )
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            detail = exc.response.text[:4000]
            raise AIRuntimeError(
                f"AI Runtime returned HTTP {exc.response.status_code}: {detail}"
            ) from exc
        except httpx.HTTPError as exc:
            raise AIRuntimeError(f"AI Runtime request failed: {exc}") from exc
        try:
            value = response.json()
        except ValueError as exc:
            raise AIRuntimeError("AI Runtime returned non-JSON media response") from exc
        if not isinstance(value, dict) or not isinstance(value.get("result"), dict):
            raise AIRuntimeError("AI Runtime media response omitted provider result")
        return value


def runtime_asset(
    value: str | None,
    *,
    assets: dict[str, dict[str, str]],
    asset_id: str,
) -> str | None:
    """Convert one local path to an explicit Runtime asset placeholder."""
    if not value:
        return None
    parsed = urlparse(value)
    if parsed.scheme in {"http", "https", "data"}:
        return value
    path = Path(value).expanduser()
    if not path.exists() or not path.is_file():
        return value
    data = path.read_bytes()
    signature = sniff_image_bytes(data)
    content_type = signature[1] if signature else (
        mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    )
    # Filename is a transport hint. Keep the canonical file and asset ID intact.
    filename = path.with_suffix(signature[0]).name if signature else path.name
    assets[asset_id] = {
        "filename": filename,
        "content_type": content_type,
        "data_base64": base64.b64encode(data).decode("ascii"),
    }
    return f"asset://{asset_id}"


__all__ = ["AIRuntimeError", "AIRuntimeMediaClient", "runtime_asset", "studios_trace"]
