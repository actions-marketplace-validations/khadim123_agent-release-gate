"""Local HTTP fakes and object factories for tests."""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

from release_gate.models import (
    AgentConfig,
    BaselineConfig,
    Case,
    Expected,
    GateConfig,
    JudgeConfig,
    PricingConfig,
    ReportingConfig,
    RunnerConfig,
    StorageConfig,
    Suite,
    Thresholds,
    TracingConfig,
)
from release_gate.loader import compute_suite_hash


class _QuietHTTPServer(ThreadingHTTPServer):
    """Threaded test server that stays silent when a client disconnects early."""

    def handle_error(self, request: Any, client_address: Any) -> None:  # noqa: ARG002
        return


class _Server:
    def __init__(self, handler_cls: type[BaseHTTPRequestHandler]) -> None:
        self.httpd = _QuietHTTPServer(("127.0.0.1", 0), handler_cls)
        self.httpd.daemon_threads = True
        self.thread = threading.Thread(target=lambda: self.httpd.serve_forever(poll_interval=0.02), daemon=True)
        self.thread.start()

    @property
    def port(self) -> int:
        return int(self.httpd.server_address[1])

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)


def default_agent_reply(body: dict[str, Any]) -> dict[str, Any]:
    return {
        "output": "ok",
        "tool_calls": [],
        "citations": [],
        "usage": {"input_tokens": 100, "output_tokens": 50},
    }


class FakeAgent(_Server):
    """Configurable /invoke server. Set .responder(body)->dict or (status, dict)."""

    def __init__(
        self,
        responder: Callable[[dict[str, Any]], Any] | None = None,
        *,
        status: int = 200,
        delay: float = 0.0,
    ) -> None:
        self.responder = responder or default_agent_reply
        self.status = status
        self.delay = delay
        self.requests: list[dict[str, Any]] = []
        self.headers_seen: list[dict[str, str]] = []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length).decode("utf-8")
                try:
                    body = json.loads(raw)
                except json.JSONDecodeError:
                    body = {"_raw": raw}
                fake.requests.append(body)
                fake.headers_seen.append({key.lower(): value for key, value in self.headers.items()})
                if fake.delay:
                    time.sleep(fake.delay)
                if self.path == "/redirect":
                    self.send_response(307)
                    self.send_header("Location", "/invoke")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                try:
                    result = fake.responder(body)
                    status, payload = result if isinstance(result, tuple) else (fake.status, result)
                except Exception as exc:  # pragma: no cover - defensive test server
                    status, payload = 500, {"error": str(exc)}
                data = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                try:
                    self.wfile.write(data)
                except OSError:
                    pass  # client timed out or disconnected first

        super().__init__(Handler)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/invoke"


def make_criteria_content(rubric: list[str], flags: list[bool], reason: str = "test judgement") -> str:
    assert len(flags) == len(rubric)
    payload = {
        "criteria": [
            {"criterion": text, "met": flag, "evidence": "evidence" if flag else "missing required detail"}
            for text, flag in zip(rubric, flags)
        ],
        "reason": reason,
    }
    return json.dumps(payload)


def make_chat_response(
    content: str,
    *,
    prompt_tokens: int = 120,
    completion_tokens: int = 40,
    model: str = "test-judge",
) -> dict[str, Any]:
    return {
        "id": "chatcmpl-test",
        "object": "chat.completion",
        "model": model,
        "choices": [{"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens, "total_tokens": prompt_tokens + completion_tokens},
    }


def evaluate_payload(body: dict[str, Any]) -> dict[str, Any]:
    return json.loads(body["messages"][-1]["content"])


def default_judge_reply(body: dict[str, Any]) -> dict[str, Any]:
    payload = evaluate_payload(body)
    return make_chat_response(make_criteria_content(payload["rubric"], [True] * len(payload["rubric"])))


class FakeJudge(_Server):
    """OpenAI-compatible /v1/chat/completions fake."""

    def __init__(
        self,
        responder: Callable[[dict[str, Any]], Any] | None = None,
        *,
        status: int = 200,
        delay: float = 0.0,
    ) -> None:
        self.responder = responder or default_judge_reply
        self.status = status
        self.delay = delay
        self.requests: list[dict[str, Any]] = []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length).decode("utf-8")
                body = json.loads(raw)
                fake.requests.append(body)
                if fake.delay:
                    time.sleep(fake.delay)
                if self.path != "/v1/chat/completions":
                    status, payload = 404, {"error": "not found"}
                elif fake.status != 200:
                    status, payload = fake.status, {"error": {"message": "fake failure"}}
                else:
                    result = fake.responder(body)
                    status, payload = result if isinstance(result, tuple) else (200, result)
                data = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                try:
                    self.wfile.write(data)
                except OSError:
                    pass  # client timed out or disconnected first

        super().__init__(Handler)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/v1/chat/completions"


def make_case(
    case_id: str = "case-1",
    *,
    input_text: str = "hello",
    mode: str = "rules",
    expected: Expected | None = None,
    rubric: list[str] | None = None,
    safety: bool = False,
    unstable: bool = False,
    repeats: int | None = None,
) -> Case:
    if mode == "rules" and expected is None:
        expected = Expected(must_include=["ok"])
    return Case(
        id=case_id,
        input=input_text,
        mode=mode,
        expected=expected or Expected(),
        rubric=rubric or [],
        safety=safety,
        unstable=unstable,
        repeats=repeats,
    )


def make_settings(
    tmp_path: str | Path,
    agent_url: str,
    judge_url: str = "",
    *,
    judge_enabled: bool = True,
    concurrency: int = 2,
    unstable_repeats: int = 3,
    judge_cache: bool = True,
    max_spend_usd: float = 5.0,
    max_output_tokens: int = 200,
    thresholds: Thresholds | None = None,
    tracing_enabled: bool = False,
    agent_headers: dict[str, str] | None = None,
    otlp_endpoint: str = "",
    judge_pass_threshold: float = 1.0,
) -> GateConfig:
    base = Path(tmp_path)
    return GateConfig(
        version=1,
        project="test-project",
        base_dir=base,
        gate_path=base / "gate.yaml",
        cases_file=base / "cases.yaml",
        agent=AgentConfig(url=agent_url, timeout_seconds=2.0, headers=agent_headers or {}),
        runner=RunnerConfig(concurrency=concurrency, unstable_repeats=unstable_repeats),
        pricing=PricingConfig(input_per_million_usd=1.0, output_per_million_usd=2.0),
        judge=JudgeConfig(
            enabled=judge_enabled,
            url=judge_url,
            model="test-judge",
            api_key="test-judge-key",
            temperature=0.0,
            max_output_tokens=max_output_tokens,
            max_spend_usd=max_spend_usd,
            cache=judge_cache,
            timeout_seconds=2.0,
            pass_threshold=judge_pass_threshold,
            json_mode=True,
            pricing=PricingConfig(input_per_million_usd=1.0, output_per_million_usd=1.0),
        ),
        thresholds=thresholds or Thresholds(),
        baseline=BaselineConfig(path=base / "baseline.json"),
        storage=StorageConfig(database=base / "history.db", traces_dir=base / "traces"),
        reporting=ReportingConfig(summary_path=base / "release-gate-summary.md", json_path=base / "release-gate-report.json"),
        tracing=TracingConfig(enabled=tracing_enabled, service_name="test-service", otlp_endpoint=otlp_endpoint),
    )


def make_suite(cases: list[Case], unstable_repeats: int = 3) -> Suite:
    return Suite(cases=cases, suite_hash=compute_suite_hash(cases, unstable_repeats))
