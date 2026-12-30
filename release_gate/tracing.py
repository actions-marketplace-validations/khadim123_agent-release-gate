"""OpenTelemetry-compatible trace capture.

Spans use the OpenTelemetry data model and are written as OTLP/JSON. When an OTLP
HTTP endpoint is configured the same payload is posted to /v1/traces. No vendor
SDK is required, which keeps the CLI install small.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from . import __version__
from .models import TracingConfig

TRACEPARENT_RE = re.compile(r"^[0-9a-f]{2}-([0-9a-f]{32})-([0-9a-f]{16})-[0-9a-f]{2}$")


def _now_ns() -> int:
    return time.time_ns()


def _initial_context() -> tuple[str, str | None]:
    incoming = os.environ.get("TRACEPARENT", "").strip().lower()
    match = TRACEPARENT_RE.match(incoming)
    if match and match.group(1) != "0" * 32 and match.group(2) != "0" * 16:
        return match.group(1), match.group(2)
    return secrets.token_hex(16), None


def _new_span_id() -> str:
    return secrets.token_hex(8)


def _attribute(key: str, value: Any) -> dict[str, Any] | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return {"key": key, "value": {"boolValue": value}}
    if isinstance(value, int):
        return {"key": key, "value": {"intValue": str(value)}}
    if isinstance(value, float):
        return {"key": key, "value": {"doubleValue": value}}
    if isinstance(value, str):
        return {"key": key, "value": {"stringValue": value}}
    return {"key": key, "value": {"stringValue": json.dumps(value, ensure_ascii=True, separators=(",", ":"))}}


@dataclass
class Span:
    trace_id: str
    span_id: str
    parent_span_id: str | None
    name: str
    kind: int
    start_ns: int
    end_ns: int | None = None
    attributes: dict[str, Any] = field(default_factory=dict)
    status_code: int = 0  # 0 unset, 1 ok, 2 error
    status_message: str = ""
    recorded: bool = False


class Tracer:
    def __init__(self, config: TracingConfig, run_id: str, traces_dir: Path, service_version: str = __version__):
        self.config = config
        self.enabled = config.enabled
        self.service_version = service_version
        self.run_id = run_id
        self.traces_dir = Path(traces_dir)
        self.trace_id, parent_span_id = _initial_context()
        self._lock = threading.Lock()
        self._spans: list[Span] = []
        self.root = self.start_span(
            "release_gate.run",
            parent_span_id=parent_span_id,
            attributes={"run.id": run_id, "service.version": service_version},
            kind=1,
        )
        self.export_error: str | None = None
        self.local_path: Path | None = None
        self.local_error: str | None = None

    def start_span(
        self,
        name: str,
        *,
        parent_span_id: str | None = None,
        attributes: dict[str, Any] | None = None,
        kind: int = 3,
    ) -> Span:
        span = Span(
            trace_id=self.trace_id,
            span_id=_new_span_id(),
            parent_span_id=parent_span_id if parent_span_id is not None else self.root.span_id if hasattr(self, "root") else None,
            name=name,
            kind=kind,
            start_ns=_now_ns(),
            attributes=dict(attributes or {}),
            recorded=self.enabled,
        )
        if self.enabled:
            with self._lock:
                self._spans.append(span)
        return span

    def end_span(
        self,
        span: Span,
        *,
        attributes: dict[str, Any] | None = None,
        error: bool = False,
        message: str = "",
    ) -> None:
        if attributes:
            span.attributes.update(attributes)
        span.end_ns = _now_ns()
        span.status_code = 2 if error else 1
        span.status_message = message

    def traceparent(self, span_id: str) -> str:
        return f"00-{self.trace_id}-{span_id}-01"

    def _span_payload(self, span: Span) -> dict[str, Any]:
        attrs = [item for item in (_attribute(key, value) for key, value in sorted(span.attributes.items())) if item]
        payload: dict[str, Any] = {
            "traceId": span.trace_id,
            "spanId": span.span_id,
            "name": span.name,
            "kind": span.kind,
            "startTimeUnixNano": str(span.start_ns),
            "endTimeUnixNano": str(span.end_ns if span.end_ns is not None else _now_ns()),
            "attributes": attrs,
            "status": {"code": span.status_code},
        }
        if span.parent_span_id:
            payload["parentSpanId"] = span.parent_span_id
        if span.status_message:
            payload["status"]["message"] = span.status_message[:500]
        return payload

    def payload(self) -> dict[str, Any]:
        with self._lock:
            spans = [self._span_payload(span) for span in self._spans]
        resource_attributes = [
            {"key": "service.name", "value": {"stringValue": self.config.service_name}},
            {"key": "service.version", "value": {"stringValue": self.service_version}},
        ]
        return {
            "resourceSpans": [
                {
                    "resource": {"attributes": resource_attributes},
                    "scopeSpans": [
                        {
                            "scope": {"name": "agent_release_gate", "version": self.service_version},
                            "spans": spans,
                        }
                    ],
                }
            ]
        }

    def finish(self, attributes: dict[str, Any] | None = None, *, error: bool = False, message: str = "") -> None:
        if self.root.end_ns is None:
            self.end_span(self.root, attributes=attributes, error=error, message=message)
        if not self.enabled:
            return
        payload = self.payload()
        try:
            self.traces_dir.mkdir(parents=True, exist_ok=True)
            path = self.traces_dir / f"{self.run_id}.json"
            temp = path.with_suffix(".json.tmp")
            temp.write_text(json.dumps(payload, indent=2, ensure_ascii=True), encoding="utf-8")
            os.replace(temp, path)
            self.local_path = path
        except OSError as exc:
            self.local_error = f"could not write local trace: {exc}"
        if self.config.otlp_endpoint:
            try:
                self._export(payload)
            except Exception as exc:  # tracing must never fail the gate
                self.export_error = f"OTLP export failed: {type(exc).__name__}: {exc}"

    def _export(self, payload: dict[str, Any]) -> None:
        endpoint = self.config.otlp_endpoint.rstrip("/")
        url = endpoint if endpoint.endswith("/v1/traces") else endpoint + "/v1/traces"
        headers = {"Content-Type": "application/json"}
        for item in os.environ.get("OTEL_EXPORTER_OTLP_HEADERS", "").split(","):
            if "=" in item:
                key, value = item.split("=", 1)
                headers[key.strip()] = value.strip()
        with httpx.Client(timeout=httpx.Timeout(5.0), follow_redirects=False) as client:
            response = client.post(url, headers=headers, json=payload)
            if response.status_code < 200 or response.status_code >= 300:
                raise RuntimeError(f"collector returned HTTP {response.status_code}")
