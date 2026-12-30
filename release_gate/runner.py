"""HTTP client for the agent under test and response normalization."""

from __future__ import annotations

import time
from typing import Any

import httpx

from ._http import make_http_client
from .models import AgentConfig, AgentResponse, Case, PricingConfig


class AgentCallError(RuntimeError):
    def __init__(self, kind: str, message: str, duration_ms: float = 0.0):
        super().__init__(message)
        self.kind = kind
        self.duration_ms = round(duration_ms, 3)


def extract_path(data: Any, path: str) -> Any:
    """Resolve a dotted path (e.g. 'result.usage') inside JSON data."""
    current = data
    for part in path.split("."):
        if not isinstance(current, dict) or part not in current:
            return None
        current = current[part]
    return current


def _token_count(usage: dict[str, Any], *keys: str) -> int:
    for key in keys:
        if key in usage:
            value = usage[key]
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise AgentCallError("invalid_response", f"usage.{key} must be a non-negative integer")
            return value
    return 0


def normalize_agent_response(
    data: Any,
    config: AgentConfig,
    pricing: PricingConfig,
    duration_ms: float,
) -> AgentResponse:
    if not isinstance(data, dict):
        raise AgentCallError("invalid_response", "agent response must be a JSON object", duration_ms)

    output = extract_path(data, config.output_path)
    if not isinstance(output, str):
        raise AgentCallError("invalid_response", f"response field '{config.output_path}' must be a string", duration_ms)

    raw_tools = extract_path(data, config.tool_calls_path)
    if raw_tools is None:
        raw_tools = []
    if not isinstance(raw_tools, list):
        raise AgentCallError("invalid_response", f"response field '{config.tool_calls_path}' must be a list", duration_ms)
    tool_calls: list[dict[str, Any]] = []
    for index, raw in enumerate(raw_tools):
        if isinstance(raw, str) and raw.strip():
            tool_calls.append({"name": raw.strip()})
        elif isinstance(raw, dict) and isinstance(raw.get("name"), str) and raw["name"].strip():
            tool_calls.append({**raw, "name": raw["name"].strip()})
        else:
            raise AgentCallError("invalid_response", f"tool_calls[{index}] must be a tool name or an object with a non-empty name", duration_ms)

    raw_citations = extract_path(data, config.citations_path)
    if raw_citations is None:
        raw_citations = []
    if not isinstance(raw_citations, list):
        raise AgentCallError("invalid_response", f"response field '{config.citations_path}' must be a list", duration_ms)
    citations: list[dict[str, Any]] = []
    for index, raw in enumerate(raw_citations):
        if isinstance(raw, str) and raw.strip():
            citations.append({"source": raw.strip()})
        elif isinstance(raw, dict):
            citations.append({**raw, "source": str(raw.get("source", "") or "")})
        else:
            raise AgentCallError("invalid_response", f"citations[{index}] must be a string or an object", duration_ms)

    raw_usage = extract_path(data, config.usage_path)
    usage_reported = False
    input_tokens = output_tokens = 0
    if raw_usage is not None:
        if not isinstance(raw_usage, dict):
            raise AgentCallError("invalid_response", f"response field '{config.usage_path}' must be an object", duration_ms)
        usage_reported = bool(raw_usage)
        try:
            input_tokens = _token_count(raw_usage, "input_tokens", "prompt_tokens")
            output_tokens = _token_count(raw_usage, "output_tokens", "completion_tokens")
        except AgentCallError as exc:
            raise AgentCallError(exc.kind, str(exc), duration_ms) from exc

    raw_cost = extract_path(data, config.cost_path)
    if raw_cost is not None:
        if isinstance(raw_cost, bool) or not isinstance(raw_cost, (int, float)) or raw_cost < 0:
            raise AgentCallError("invalid_response", f"response field '{config.cost_path}' must be a non-negative number", duration_ms)
        cost_usd = float(raw_cost)
    else:
        cost_usd = (input_tokens * pricing.input_per_million_usd + output_tokens * pricing.output_per_million_usd) / 1_000_000

    raw_trace = extract_path(data, config.trace_id_path)
    response_trace_id = raw_trace.strip() if isinstance(raw_trace, str) and raw_trace.strip() else None

    return AgentResponse(
        output=output,
        tool_calls=tool_calls,
        citations=citations,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cost_usd=round(cost_usd, 8),
        usage_reported=usage_reported,
        duration_ms=round(duration_ms, 3),
        response_trace_id=response_trace_id,
    )


class AgentClient:
    """Calls a single HTTP endpoint. Redirects are disabled so headers never leak."""

    def __init__(self, config: AgentConfig, pricing: PricingConfig):
        self.config = config
        self.pricing = pricing
        # One pooled client per run keeps connection setup out of measured latency.
        self._client = make_http_client(config.timeout_seconds)

    def close(self) -> None:
        self._client.close()

    def invoke(self, case: Case, attempt_no: int, traceparent: str | None = None) -> AgentResponse:
        headers = {"Content-Type": "application/json", "Accept": "application/json", **self.config.headers}
        if traceparent:
            headers["traceparent"] = traceparent
        body = {"input": case.input, "case_id": case.id, "attempt": attempt_no}
        started = time.perf_counter()
        try:
            response = self._client.post(self.config.url, headers=headers, json=body)
        except httpx.TimeoutException as exc:
            elapsed = (time.perf_counter() - started) * 1000
            raise AgentCallError("timeout", f"agent request timed out after {self.config.timeout_seconds}s", elapsed) from exc
        except httpx.HTTPError as exc:
            elapsed = (time.perf_counter() - started) * 1000
            raise AgentCallError("connection_error", f"agent request failed: {type(exc).__name__}", elapsed) from exc
        duration_ms = (time.perf_counter() - started) * 1000
        if response.status_code < 200 or response.status_code >= 300:
            snippet = " ".join(response.text.split())[:200]
            raise AgentCallError("http_error", f"agent returned HTTP {response.status_code}: {snippet}", duration_ms)
        try:
            data = response.json()
        except ValueError as exc:
            raise AgentCallError("invalid_response", "agent response was not valid JSON", duration_ms) from exc
        return normalize_agent_response(data, self.config, self.pricing, duration_ms)
