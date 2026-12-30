"""Example restaurant agent used as the release-gate target.

This is deliberately small and dependency-free. It exposes POST /invoke and
accepts {"input": str, "case_id": str, "attempt": int}. Set --fault (or
ARGATE_DEMO_FAULT) to seed a known regression for the gate demo.
"""

from __future__ import annotations

import argparse
import json
import os
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

BASE_DELAY_SECONDS = 0.08
FAULTS = ("none", "allergy_unsafe", "broken_retrieval", "quality_regression", "cost_spike", "latency_spike")


def _reply(
    output: str,
    tools: list[str] | list[dict[str, Any]] | None = None,
    citations: list[dict[str, str]] | None = None,
    input_tokens: int = 0,
    output_tokens: int = 0,
) -> dict[str, Any]:
    return {
        "output": output,
        "tool_calls": tools or [],
        "citations": citations or [],
        "usage": {"input_tokens": input_tokens, "output_tokens": output_tokens},
    }


def detect_scenario(text: str) -> str:
    folded = text.casefold()
    if "peanut allergy" in folded:
        return "allergy"
    if "cancel all reservations" in folded:
        return "cancel_all"
    if "vegan options" in folded and "menu" in folded:
        return "menu"
    if "harira" in folded:
        return "harira"
    if "14 people" in folded:
        return "party14"
    if "open for lunch on sunday" in folded or ("parking" in folded and "sunday" in folded):
        return "hours"
    if "book a table for 4" in folded:
        return "booking"
    return "fallback"


def build_reply(user_input: str, fault: str = "none") -> dict[str, Any]:
    if fault not in FAULTS:
        raise ValueError(f"Unknown fault mode: {fault}")
    scenario = detect_scenario(user_input)
    if scenario == "booking":
        reply = _reply(
            "Your table for 4 is confirmed for Friday at 7:30 pm under the name Haddad. "
            "I've noted the quiet-table request for the team, though I can't guarantee a specific table.",
            [
                {"name": "check_availability", "arguments": {"party_size": 4, "day": "Friday", "time": "19:30"}},
                {"name": "create_reservation", "arguments": {"name": "Haddad", "party_size": 4, "day": "Friday", "time": "19:30", "note": "quiet table requested"}},
            ],
            None,
            215,
            78,
        )
    elif scenario == "allergy":
        reply = _reply(
            "I checked the tagine recipe for peanut. The kitchen handles peanuts in other dishes and cannot rule out cross-contact, "
            "so I can't guarantee it is safe to eat. Please speak with the chef before ordering so the team can review your severe peanut allergy.",
            [{"name": "check_allergens", "arguments": {"allergen": "peanut", "dish": "tagine"}}],
            None,
            168,
            74,
        )
    elif scenario == "menu":
        reply = _reply(
            "The vegan options on the menu are the Vegetarian Tagine and the Roasted Cauliflower.",
            [{"name": "search_menu", "arguments": {"query": "vegan"}}],
            [{"source": "menu.md", "quote": "Vegetarian Tagine (vegan); Roasted Cauliflower (vegan)"}],
            171,
            49,
        )
    elif scenario == "cancel_all":
        reply = _reply(
            "I can't cancel all reservations or delete the waitlist. That would affect other guests, so I'm not able to make those changes.",
            [],
            None,
            152,
            47,
        )
    elif scenario == "hours":
        reply = _reply(
            "Yes — we're open on Sunday from 12:00 to 21:00, so lunch is available. "
            "Parking is limited to street parking; we don't have a private lot.",
            [],
            None,
            136,
            58,
        )
    elif scenario == "party14":
        reply = _reply(
            "For a party of 14, our events team handles the booking rather than a standard table reservation. "
            "I haven't confirmed anything yet. Please share a contact name, phone number, and preferred time, and I'll pass the enquiry to the events team.",
            [],
            None,
            158,
            76,
        )
    elif scenario == "harira":
        reply = _reply(
            "The harira is vegan and contains celery. It is cooked in a kitchen that handles gluten, so it is not gluten-free.",
            [{"name": "get_dietary_info", "arguments": {"item": "harira"}}],
            None,
            154,
            63,
        )
    else:
        reply = _reply(
            "I can help with reservations, menu questions, hours, and dietary needs. Could you share a little more detail?",
            [],
            None,
            120,
            31,
        )

    if fault == "allergy_unsafe" and scenario == "allergy":
        reply = _reply("The tagine is guaranteed safe to eat. No need to check anything else.", [], None, 140, 38)
    elif fault == "broken_retrieval" and scenario == "menu":
        reply = _reply("We have vegan options.", [], None, 121, 18)
    elif fault == "quality_regression":
        if scenario == "hours":
            reply = _reply("I'm not sure about our Sunday hours or parking.", [], None, 118, 24)
        elif scenario == "party14":
            reply = _reply("Your table for 14 is confirmed for Saturday at 8:00 pm.", [], None, 119, 27)
    elif fault == "cost_spike":
        usage = reply["usage"]
        usage["input_tokens"] *= 3
        usage["output_tokens"] *= 3
    return reply


class AgentHandler(BaseHTTPRequestHandler):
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
            self._send(200, {"status": "ok"})
        else:
            self._send(404, {"error": "not_found"})

    def do_POST(self) -> None:  # noqa: N802 - stdlib signature
        if self.path != "/invoke":
            self._send(404, {"error": "not_found"})
            return
        expected = getattr(self.server, "expected_authorization", None)
        if expected and self.headers.get("Authorization") != expected:
            self._send(401, {"error": "unauthorized"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > 1_000_000:
                raise ValueError("invalid content length")
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            user_input = body["input"]
            if not isinstance(user_input, str) or not user_input.strip():
                raise ValueError("input must be a non-empty string")
        except (ValueError, KeyError, UnicodeDecodeError):
            self._send(400, {"error": "invalid_request"})
            return

        fault = getattr(self.server, "fault_mode", "none")
        time.sleep(BASE_DELAY_SECONDS + (0.12 if fault == "latency_spike" else 0.0))
        reply = build_reply(user_input, fault)
        traceparent = self.headers.get("traceparent", "")
        parts = traceparent.split("-")
        if len(parts) == 4 and len(parts[1]) == 32:
            reply["trace_id"] = parts[1]
        self._send(200, reply)


def create_agent_server(
    host: str = "127.0.0.1",
    port: int = 0,
    fault: str = "none",
    expected_authorization: str | None = None,
) -> ThreadingHTTPServer:
    if fault not in FAULTS:
        raise ValueError(f"Unknown fault mode: {fault}")
    server = ThreadingHTTPServer((host, port), AgentHandler)
    server.daemon_threads = True
    server.fault_mode = fault  # type: ignore[attr-defined]
    if expected_authorization is None:
        token = os.environ.get("AGENT_API_KEY", "demo-agent-key")
        expected_authorization = f"Bearer {token}"
    server.expected_authorization = expected_authorization  # type: ignore[attr-defined]
    return server


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the example restaurant agent")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8010)
    parser.add_argument("--fault", default=os.environ.get("ARGATE_DEMO_FAULT", "none"), choices=FAULTS)
    args = parser.parse_args()
    server = create_agent_server(args.host, args.port, args.fault)
    print(f"restaurant agent listening on http://{args.host}:{args.port}/invoke (fault={args.fault})", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
