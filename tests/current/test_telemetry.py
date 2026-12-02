from __future__ import annotations

import json
import uuid
from typing import Any, Self

from forge_studios.telemetry import PlatformTelemetryMirror, TelemetrySink

ORG_ID = "00000000-0000-4000-8000-000000000001"


class FakePlatformDatabase:
    """Stands in for Platform Postgres, enforcing the ON CONFLICT keys."""

    def __init__(self) -> None:
        self.evidence: dict[tuple[str, str, str, str], dict[str, Any]] = {}
        self.events: dict[tuple[str, str, str], dict[str, Any]] = {}
        self.connect_calls: list[dict[str, Any]] = []
        self.statements: list[str] = []
        self.fail = False

    def connect(self, url: str, **kwargs: Any) -> FakeConnection:
        self.connect_calls.append({"url": url, **kwargs})
        if self.fail:
            raise ConnectionError("platform database unavailable")
        return FakeConnection(self)


class FakeConnection:
    def __init__(self, db: FakePlatformDatabase) -> None:
        self.db = db

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_exc: object) -> None:
        return None

    def cursor(self) -> FakeCursor:
        return FakeCursor(self.db)


class FakeCursor:
    def __init__(self, db: FakePlatformDatabase) -> None:
        self.db = db
        self.row: tuple[Any, ...] | None = None

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_exc: object) -> None:
        return None

    def execute(self, sql: str, params: Any = None) -> None:
        self.db.statements.append(sql)
        normalized = " ".join(sql.split())
        if normalized.startswith("INSERT INTO public.af_evidence"):
            assert "ON CONFLICT (owner_system, kind, sha256) DO NOTHING" in normalized
            key = (
                str(params["business_id"]),
                params["owner_system"],
                params["kind"],
                params["sha256"],
            )
            self.db.evidence.setdefault(key, {"id": uuid.uuid4(), **params})
            self.row = None
        elif normalized.startswith("SELECT id, owner_system, kind, sha256 FROM public.af_evidence"):
            business_id, owner, kind, sha = params
            row = self.db.evidence.get((str(business_id), owner, kind, sha))
            self.row = None if row is None else (row["id"], owner, kind, sha)
        elif normalized.startswith("INSERT INTO public.af_events"):
            assert (
                "ON CONFLICT (source, idempotency_key) WHERE idempotency_key IS NOT NULL DO NOTHING"
                in normalized
            )
            key = (str(params["business_id"]), params["source"], params["idempotency_key"])
            self.db.events.setdefault(key, dict(params))
            self.row = None
        else:  # pragma: no cover - guards against unexpected SQL
            raise AssertionError(f"unexpected SQL: {normalized}")

    def fetchone(self) -> tuple[Any, ...] | None:
        return self.row


def _mirror(db: FakePlatformDatabase, **kwargs: Any) -> PlatformTelemetryMirror:
    return PlatformTelemetryMirror(
        database_url="postgresql://evidence_writer@db.test/platform",
        organization_id=ORG_ID,
        connect=db.connect,
        **kwargs,
    )


def test_local_telemetry_keeps_prompt_while_platform_uses_evidence_pointer(tmp_path) -> None:
    db = FakePlatformDatabase()
    path = tmp_path / "telemetry.jsonl"
    sink = TelemetrySink(path, platform_mirror=_mirror(db))

    sink.emit(
        "generation_attempt.failed",
        show_id="forge-born",
        production_id="run-1",
        episode_id="ep-1",
        shot_id="shot-1",
        attempt_id="attempt-1",
        prompt="Exact authored provider prompt.",
        metadata={
            "failure_diagnostics": {
                "prompt": "Exact authored provider prompt.",
                "failure_class": "content_policy",
            }
        },
    )

    local = json.loads(path.read_text().strip())
    assert local["prompt"] == "Exact authored provider prompt."
    assert local["metadata"]["failure_diagnostics"]["prompt"] == (
        "Exact authored provider prompt."
    )
    assert local["event_id"].startswith("studios_")

    assert len(db.evidence) == 1
    evidence = next(iter(db.evidence.values()))
    assert str(evidence["business_id"]) == ORG_ID
    assert evidence["inline_text"] == "Exact authored provider prompt."

    assert len(db.events) == 1
    central = next(iter(db.events.values()))
    assert str(central["business_id"]) == ORG_ID
    assert central["trace_id"] == "production:run-1"
    assert central["subject_type"] == "attempt"
    assert central["subject_id"] == "attempt-1"
    assert central["lineage"].obj["show_id"] == "forge-born"
    assert "prompt" not in central["payload"].obj
    assert "prompt" not in central["payload"].obj["metadata"]["failure_diagnostics"]
    refs = central["evidence_refs"].obj
    assert len(refs) == 2
    assert {ref["evidence_id"] for ref in refs} == {str(evidence["id"])}


def test_repeated_prompt_and_duplicate_event_are_stored_once(tmp_path) -> None:
    db = FakePlatformDatabase()
    mirror = _mirror(db)
    event = {
        "event_id": "studios_fixed",
        "event_type": "generation_attempt.started",
        "recorded_at": "2026-12-01T00:00:00+00:00",
        "production_id": "run-1",
        "prompt": "Same prompt.",
    }

    mirror.mirror(event)
    mirror.mirror(event)
    mirror.mirror({**event, "prompt": "Same prompt."})

    assert len(db.evidence) == 1
    assert len(db.events) == 1
    # One short transaction per write: prompt insert + event insert, per call.
    assert len(db.connect_calls) == 6
    assert all(call["connect_timeout"] == 15 for call in db.connect_calls)
    assert all(call["url"].startswith("postgresql://") for call in db.connect_calls)


def test_platform_failure_does_not_break_local_telemetry(tmp_path) -> None:
    db = FakePlatformDatabase()
    db.fail = True
    sink = TelemetrySink(
        tmp_path / "telemetry.jsonl",
        platform_mirror=_mirror(db),
    )

    sink.emit(
        "generation_attempt.started",
        production_id="run-1",
        episode_id="ep-1",
        prompt="Still written locally.",
    )

    local = json.loads((tmp_path / "telemetry.jsonl").read_text().strip())
    assert local["prompt"] == "Still written locally."
    assert db.events == {}


def test_platform_mirror_is_disabled_without_database_or_organization(tmp_path) -> None:
    db = FakePlatformDatabase()
    no_url = PlatformTelemetryMirror(
        database_url="", organization_id=ORG_ID, connect=db.connect
    )
    no_org = PlatformTelemetryMirror(
        database_url="postgresql://evidence_writer@db.test/platform",
        organization_id="",
        connect=db.connect,
    )
    for mirror in (no_url, no_org):
        assert mirror.enabled is False
        sink = TelemetrySink(tmp_path / "telemetry.jsonl", platform_mirror=mirror)
        sink.emit("final_render.completed", production_id="run-1")

    assert db.connect_calls == []
    assert (tmp_path / "telemetry.jsonl").is_file()


def test_config_is_read_from_platform_environment(monkeypatch) -> None:
    monkeypatch.setenv("PLATFORM_DATABASE_URL", "postgresql://evidence_writer@db.test/platform")
    monkeypatch.setenv("PLATFORM_ORGANIZATION_ID", ORG_ID)
    mirror = PlatformTelemetryMirror()
    assert mirror.enabled is True
    assert mirror.organization_id == ORG_ID
