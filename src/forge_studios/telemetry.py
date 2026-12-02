from __future__ import annotations

import hashlib
import json
import os
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import psycopg
from psycopg.types.json import Jsonb

_LINEAGE_KEYS = (
    "world_id",
    "show_id",
    "episode_id",
    "production_id",
    "package_id",
    "shot_id",
    "attempt_id",
    "asset_id",
    "take_id",
    "render_id",
    "publication_id",
    "experiment_id",
    "product_id",
    "order_id",
    "conversion_id",
)

_EVIDENCE_INSERT = """
INSERT INTO public.af_evidence (
    business_id, owner_system, kind, schema_version, sha256, content_type,
    inline_text, size_bytes, sensitivity, provenance
) VALUES (
    %(business_id)s, %(owner_system)s, %(kind)s, %(schema_version)s, %(sha256)s,
    %(content_type)s, %(inline_text)s, %(size_bytes)s, %(sensitivity)s, %(provenance)s
)
ON CONFLICT (owner_system, kind, sha256) DO NOTHING
"""

_EVIDENCE_SELECT = """
SELECT id, owner_system, kind, sha256 FROM public.af_evidence
WHERE business_id = %s AND owner_system = %s AND kind = %s AND sha256 = %s
"""

_EVENT_INSERT = """
INSERT INTO public.af_events (
    business_id, source, event_type, schema_version, subject_type, subject_id,
    trace_id, span_id, correlation_id, idempotency_key, lineage, evidence_refs,
    payload, provenance, occurred_at
) VALUES (
    %(business_id)s, %(source)s, %(event_type)s, %(schema_version)s, %(subject_type)s,
    %(subject_id)s, %(trace_id)s, %(span_id)s, %(correlation_id)s,
    %(idempotency_key)s, %(lineage)s, %(evidence_refs)s, %(payload)s,
    %(provenance)s, %(occurred_at)s
)
ON CONFLICT (source, idempotency_key) WHERE idempotency_key IS NOT NULL DO NOTHING
"""


def _sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _jsonb(value: Any) -> Jsonb:
    return Jsonb(value, dumps=lambda item: json.dumps(item, ensure_ascii=False, default=str))


class PlatformTelemetryMirror:
    """Best-effort mirror of Studios-owned telemetry into Platform Postgres.

    Local JSONL remains the complete Studios event record. The central event is
    intentionally smaller: repeated prompt bodies become content-addressed
    evidence references while stable lineage remains directly queryable.

    Each write runs in its own short transaction as the `evidence_writer` login.
    """

    def __init__(
        self,
        *,
        database_url: str | None = None,
        organization_id: str | None = None,
        connect_timeout_seconds: int = 15,
        connect: Callable[..., Any] = psycopg.connect,
    ) -> None:
        self.database_url = (
            database_url
            if database_url is not None
            else os.getenv("PLATFORM_DATABASE_URL", "")
        ).strip()
        self.organization_id = (
            organization_id
            if organization_id is not None
            else os.getenv("PLATFORM_ORGANIZATION_ID", "")
        ).strip()
        self.enabled = bool(self.database_url and self.organization_id)
        self.connect_timeout_seconds = connect_timeout_seconds
        self._connect = connect

    def _transaction(self) -> Any:
        # psycopg connections commit on clean exit, roll back on error and close.
        return self._connect(
            self.database_url,
            connect_timeout=self.connect_timeout_seconds,
        )

    def _persist_prompt(self, prompt: str) -> dict[str, Any]:
        sha256 = _sha256_text(prompt)
        business_id = uuid.UUID(self.organization_id)
        with self._transaction() as conn, conn.cursor() as cur:
            cur.execute(
                _EVIDENCE_INSERT,
                {
                    "business_id": business_id,
                    "owner_system": "forge-studios",
                    "kind": "provider_prompt",
                    "schema_version": "1",
                    "sha256": sha256,
                    "content_type": "text/plain",
                    "inline_text": prompt,
                    "size_bytes": len(prompt.encode("utf-8")),
                    "sensitivity": "private",
                    "provenance": _jsonb(
                        {
                            "producer": "forge-studios",
                            "semantic_owner": "upstream-package",
                        }
                    ),
                },
            )
            cur.execute(
                _EVIDENCE_SELECT,
                (business_id, "forge-studios", "provider_prompt", sha256),
            )
            row = cur.fetchone()
        if row is None:
            raise RuntimeError("Platform evidence row missing after insert")
        return {
            "id": row[0],
            "owner_system": row[1],
            "kind": row[2],
            "sha256": row[3],
        }

    def _strip_prompts(
        self,
        value: Any,
        *,
        path: str = "payload",
        refs: list[dict[str, Any]],
    ) -> Any:
        if isinstance(value, dict):
            result: dict[str, Any] = {}
            for key, item in value.items():
                child_path = f"{path}.{key}"
                if key == "prompt" and isinstance(item, str):
                    evidence = self._persist_prompt(item)
                    refs.append(
                        {
                            "role": child_path,
                            "evidence_id": str(evidence["id"]),
                            "owner_system": "forge-studios",
                            "kind": "provider_prompt",
                            "sha256": str(evidence["sha256"]),
                        }
                    )
                    continue
                result[key] = self._strip_prompts(
                    item,
                    path=child_path,
                    refs=refs,
                )
            return result
        if isinstance(value, list):
            return [
                self._strip_prompts(
                    item,
                    path=f"{path}[{index}]",
                    refs=refs,
                )
                for index, item in enumerate(value)
            ]
        return value

    @staticmethod
    def _lineage(event: dict[str, Any]) -> dict[str, str]:
        return {
            key: str(event[key])
            for key in _LINEAGE_KEYS
            if event.get(key) not in (None, "")
        }

    @staticmethod
    def _subject(event: dict[str, Any]) -> tuple[str, str]:
        for key in (
            "attempt_id",
            "asset_id",
            "render_id",
            "shot_id",
            "production_id",
            "episode_id",
        ):
            if event.get(key) not in (None, ""):
                return key.removesuffix("_id"), str(event[key])
        return "telemetry_event", str(event["event_id"])

    def mirror(self, event: dict[str, Any]) -> None:
        if not self.enabled:
            return

        event_id = str(event["event_id"])
        business_id = uuid.UUID(self.organization_id)
        evidence_refs: list[dict[str, Any]] = []
        central_payload = {
            key: value
            for key, value in event.items()
            if key not in {"event_type", "recorded_at", "event_id"}
        }
        central_payload = self._strip_prompts(
            central_payload,
            refs=evidence_refs,
        )
        lineage = self._lineage(event)
        production_id = lineage.get("production_id")
        episode_id = lineage.get("episode_id")
        trace_id = (
            f"production:{production_id}"
            if production_id
            else f"episode:{episode_id}"
            if episode_id
            else f"studios:{event_id}"
        )
        subject_type, subject_id = self._subject(event)
        params = {
            "business_id": business_id,
            "source": "forge-studios",
            "event_type": str(event["event_type"]),
            "schema_version": "1",
            "subject_type": subject_type,
            "subject_id": subject_id,
            "trace_id": trace_id,
            "span_id": f"studios:{event_id}",
            "correlation_id": trace_id,
            "idempotency_key": event_id,
            "lineage": _jsonb(lineage),
            "evidence_refs": _jsonb(evidence_refs),
            "payload": _jsonb(central_payload),
            "provenance": _jsonb(
                {
                    "producer": "forge-studios",
                    "local_event_id": event_id,
                    "local_sink": "jsonl",
                }
            ),
            "occurred_at": datetime.fromisoformat(str(event["recorded_at"])),
        }
        # A duplicate (source, idempotency_key) is a silent no-op; nothing
        # consumes the inserted id, so no follow-up select is needed.
        with self._transaction() as conn, conn.cursor() as cur:
            cur.execute(_EVENT_INSERT, params)

    def safe_mirror(self, event: dict[str, Any]) -> Exception | None:
        if not self.enabled:
            return None
        try:
            self.mirror(event)
        except Exception as exc:  # noqa: BLE001 - central telemetry is best-effort
            return exc
        return None


class TelemetrySink:
    def __init__(
        self,
        path: str | Path = ".agenticforge/telemetry.jsonl",
        *,
        platform_mirror: PlatformTelemetryMirror | None = None,
    ):
        self.path = Path(path)
        self.platform_mirror = platform_mirror or PlatformTelemetryMirror()

    def emit(self, event_type: str, **payload: Any) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        event = {
            "event_id": f"studios_{uuid4().hex}",
            "event_type": event_type,
            "recorded_at": datetime.now(UTC).isoformat(),
            **payload,
        }
        with self.path.open("a") as handle:
            handle.write(json.dumps(event, ensure_ascii=False, default=str) + "\n")

        # Local Studios telemetry is authoritative. Shared Platform storage may be
        # temporarily unavailable without changing production behavior.
        self.platform_mirror.safe_mirror(event)


__all__ = ["PlatformTelemetryMirror", "TelemetrySink"]
