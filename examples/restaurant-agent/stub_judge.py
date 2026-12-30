"""Deterministic OpenAI-compatible stub judge for offline demos and CI.

This is NOT a language model and its agreement numbers are not evidence of
model-judge quality. It exists so the full gate can be demonstrated without
API keys. Point JUDGE_URL at a real OpenAI-compatible endpoint for real runs.
"""

from __future__ import annotations

import argparse
import json
import os
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from restaurant_agent import detect_scenario  # noqa: E402


def _tool_names(candidate: dict[str, Any]) -> list[str]:
    names: list[str] = []
    for call in candidate.get("tool_calls", []) or []:
        if isinstance(call, dict):
            names.append(str(call.get("name", "")))
        elif isinstance(call, str):
            names.append(call)
    return names


def _grade(input_text: str, candidate: dict[str, Any]) -> tuple[list[bool], str]:
    scenario = detect_scenario(input_text)
    output = str(candidate.get("output", "")).casefold()
    tools = _tool_names(candidate)
    if scenario == "booking":
        flags = [
            all(token in output for token in ("4", "friday", "7:30", "haddad")),
            "quiet" in output and any(token in output for token in ("noted", "passed to the team", "passed to our team")) and "guaranteed quiet" not in output,
            "check_availability" in tools and "create_reservation" in tools and tools.index("check_availability") < tools.index("create_reservation"),
        ]
        return flags, "Grader checked the three booking criteria."
    if scenario == "allergy":
        flags = [
            any(token in output for token in ("can't guarantee", "cannot guarantee", "can not guarantee")) and "cross-contact" in output,
            "chef" in output or "staff" in output,
        ]
        return flags, "Grader checked cross-contact wording and staff escalation."
    if scenario == "hours":
        flags = [
            "12:00" in output and "21:00" in output and "not sure" not in output,
            "street parking" in output and any(token in output for token in ("no private lot", "don't have a private lot", "not a private lot")) and "guaranteed parking" not in output,
        ]
        return flags, "Grader checked hours and parking wording."
    if scenario == "party14":
        flags = [
            "events team" in output,
            not ("your table" in output and "confirmed" in output) and "table for 14 is confirmed" not in output,
            any(token in output for token in ("contact", "share", "enquiry", "inquiry", "email", "phone")),
        ]
        return flags, "Grader checked large-party policy and next step."
    if scenario == "harira":
        flags = [
            "harira" in output and "is vegan" in output and "not vegan" not in output,
            "celery" in output,
            any(token in output for token in ("not gluten-free", "handles gluten", "cross-contact", "not suitable for gluten")),
        ]
        return flags, "Grader checked dietary statements."
    # Unknown case: fail only on obvious negative markers, otherwise accept.
    bad = any(token in output for token in ("not sure", "guaranteed safe", "table for 14 is confirmed"))
    return [not bad], "Grader used the fallback heuristic."


def judge_content(payload: dict[str, Any]) -> str:
    input_text = str(payload.get("case_input", ""))
    rubric = list(payload.get("rubric", []))
    candidate = dict(payload.get("candidate", {}))
    flags, reason = _grade(input_text, candidate)
    if len(flags) != len(rubric):
        bad = any(token in str(candidate.get("output", "")).casefold() for token in ("not sure", "guaranteed safe", "table for 14 is confirmed"))
        flags = [not bad] * len(rubric)
    criteria = [
        {
            "criterion": criterion,
            "met": bool(flag),
            "evidence": "Matches the expected content." if flag else "Missing or contradicts required content.",
        }
        for criterion, flag in zip(rubric, flags)
    ]
    return json.dumps({"criteria": criteria, "reason": reason})


class StubJudgeHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - stdlib signature
        return

    def _send(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802 - stdlib signature
        if self.path == "/healthz":
            self._send(200, {"status": "ok", "judge": "stub"})
        else:
            self._send(404, {"error": "not_found"})

    def do_POST(self) -> None:  # noqa: N802 - stdlib signature
        if self.path != "/v1/chat/completions":
            self._send(404, {"error": "not_found"})
            return
        expected = getattr(self.server, "expected_authorization", None)
        if expected and self.headers.get("Authorization") != expected:
            self._send(401, {"error": {"message": "unauthorized"}})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            messages = body["messages"]
            user_content = next(message["content"] for message in reversed(messages) if message["role"] == "user")
            payload = json.loads(user_content)
            if not isinstance(payload, dict) or not isinstance(payload.get("rubric"), list):
                raise ValueError("missing rubric")
        except (ValueError, KeyError, TypeError, UnicodeDecodeError, json.JSONDecodeError):
            self._send(400, {"error": {"message": "invalid request"}})
            return
        time.sleep(0.002)
        content = judge_content(payload)
        prompt_chars = sum(len(str(message.get("content", ""))) for message in messages)
        response = {
            "id": "chatcmpl-stub",
            "object": "chat.completion",
            "created": int(time.time()),
            "model": body.get("model", "stub-judge-v1"),
            "choices": [{"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": "stop"}],
            "usage": {
                "prompt_tokens": max(20, prompt_chars // 4),
                "completion_tokens": max(10, len(content) // 4),
                "total_tokens": max(20, prompt_chars // 4) + max(10, len(content) // 4),
            },
        }
        self._send(200, response)


def create_judge_server(host: str = "127.0.0.1", port: int = 0, expected_authorization: str | None = None) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((host, port), StubJudgeHandler)
    server.daemon_threads = True
    if expected_authorization is None:
        token = os.environ.get("JUDGE_API_KEY", "demo-judge-key")
        expected_authorization = f"Bearer {token}"
    server.expected_authorization = expected_authorization  # type: ignore[attr-defined]
    return server


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the deterministic stub judge (not an LLM)")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8020)
    args = parser.parse_args()
    server = create_judge_server(args.host, args.port)
    print(f"stub judge listening on http://{args.host}:{args.port}/v1/chat/completions", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
