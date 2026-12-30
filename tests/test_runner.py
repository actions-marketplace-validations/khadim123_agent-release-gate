from __future__ import annotations

import tempfile
import unittest

from release_gate.models import AgentConfig, Case, PricingConfig
from release_gate.runner import AgentCallError, AgentClient, normalize_agent_response
from tests.fakes import FakeAgent

PRICING = PricingConfig(input_per_million_usd=1.0, output_per_million_usd=2.0)


class NormalizeResponseTests(unittest.TestCase):
    def test_full_response_normalization_and_cost(self) -> None:
        config = AgentConfig(url="http://example.test/invoke")
        response = normalize_agent_response(
            {
                "output": "hello",
                "tool_calls": ["search", {"name": "book", "arguments": {"id": 1}}],
                "citations": ["menu.md", {"source": "faq.md", "quote": "q"}],
                "usage": {"input_tokens": 1000, "output_tokens": 500},
            },
            config,
            PRICING,
            12.3456,
        )
        self.assertEqual(response.output, "hello")
        self.assertEqual(response.tool_calls, [{"name": "search"}, {"name": "book", "arguments": {"id": 1}}])
        self.assertEqual(response.citations[0], {"source": "menu.md"})
        self.assertEqual(response.citations[1]["source"], "faq.md")
        self.assertEqual(response.input_tokens, 1000)
        self.assertEqual(response.output_tokens, 500)
        self.assertAlmostEqual(response.cost_usd, 0.002)
        self.assertTrue(response.usage_reported)
        self.assertEqual(response.duration_ms, 12.346)

    def test_prompt_completion_aliases_and_reported_cost(self) -> None:
        response = normalize_agent_response(
            {
                "output": "x",
                "usage": {"prompt_tokens": 10, "completion_tokens": 20},
                "cost_usd": 0.25,
                "trace_id": "trace-1",
            },
            AgentConfig(url="http://example.test/invoke"),
            PRICING,
            1.0,
        )
        self.assertEqual((response.input_tokens, response.output_tokens), (10, 20))
        self.assertEqual(response.cost_usd, 0.25)
        self.assertEqual(response.response_trace_id, "trace-1")

    def test_missing_optional_fields(self) -> None:
        response = normalize_agent_response(
            {"output": "x"},
            AgentConfig(url="http://example.test/invoke"),
            PRICING,
            1.0,
        )
        self.assertEqual(response.tool_calls, [])
        self.assertEqual(response.citations, [])
        self.assertFalse(response.usage_reported)
        self.assertEqual(response.cost_usd, 0.0)

    def test_custom_response_paths(self) -> None:
        config = AgentConfig(
            url="http://example.test/invoke",
            output_path="result.text",
            tool_calls_path="result.tools",
            citations_path="result.sources",
            usage_path="result.usage",
            cost_path="result.cost",
            trace_id_path="result.trace",
        )
        response = normalize_agent_response(
            {
                "result": {
                    "text": "nested",
                    "tools": [{"name": "t"}],
                    "sources": ["doc"],
                    "usage": {"input_tokens": 1, "output_tokens": 2},
                    "cost": 0.03,
                    "trace": "abc",
                }
            },
            config,
            PRICING,
            1.0,
        )
        self.assertEqual(response.output, "nested")
        self.assertEqual(response.tool_calls, [{"name": "t"}])
        self.assertEqual(response.citations, [{"source": "doc"}])
        self.assertEqual(response.cost_usd, 0.03)
        self.assertEqual(response.response_trace_id, "abc")

    def test_invalid_payloads(self) -> None:
        config = AgentConfig(url="http://example.test/invoke")
        bad_payloads = [
            [],
            {},
            {"output": 5},
            {"output": "x", "tool_calls": "search"},
            {"output": "x", "tool_calls": [{"name": ""}]},
            {"output": "x", "tool_calls": [5]},
            {"output": "x", "citations": "menu.md"},
            {"output": "x", "citations": [5]},
            {"output": "x", "usage": 10},
            {"output": "x", "usage": {"input_tokens": -1}},
            {"output": "x", "usage": {"input_tokens": True}},
            {"output": "x", "usage": {"input_tokens": "5"}},
            {"output": "x", "cost_usd": -0.1},
            {"output": "x", "cost_usd": "0.1"},
        ]
        for payload in bad_payloads:
            with self.subTest(payload=payload):
                with self.assertRaises(AgentCallError) as ctx:
                    normalize_agent_response(payload, config, PRICING, 1.0)
                self.assertEqual(ctx.exception.kind, "invalid_response")


class AgentClientTests(unittest.TestCase):
    def setUp(self) -> None:
        self.agent = FakeAgent()
        self.tmp = tempfile.TemporaryDirectory()
        self.config = AgentConfig(
            url=self.agent.url,
            timeout_seconds=1.0,
            headers={"Authorization": "Bearer secret-test-token", "X-Custom": "yes"},
        )
        self.client = AgentClient(self.config, PRICING)
        self.case = Case(id="c1", input="hello")

    def tearDown(self) -> None:
        self.client.close()
        self.agent.close()
        self.tmp.cleanup()

    def test_invoke_sends_contract_headers_and_body(self) -> None:
        response = self.client.invoke(self.case, 2, traceparent="00-" + "a" * 32 + "-" + "b" * 16 + "-01")
        self.assertEqual(response.output, "ok")
        request = self.agent.requests[0]
        self.assertEqual(request, {"input": "hello", "case_id": "c1", "attempt": 2})
        headers = self.agent.headers_seen[0]
        self.assertEqual(headers["authorization"], "Bearer secret-test-token")
        self.assertEqual(headers["x-custom"], "yes")
        self.assertEqual(headers["traceparent"], "00-" + "a" * 32 + "-" + "b" * 16 + "-01")
        self.assertEqual(headers["content-type"], "application/json")
        self.assertAlmostEqual(response.cost_usd, 0.0002)

    def test_http_error_is_not_retried(self) -> None:
        self.agent.responder = lambda body: (503, {"error": "unavailable"})
        with self.assertRaises(AgentCallError) as ctx:
            self.client.invoke(self.case, 1)
        self.assertEqual(ctx.exception.kind, "http_error")
        self.assertIn("HTTP 503", str(ctx.exception))
        self.assertEqual(len(self.agent.requests), 1)
        self.assertGreaterEqual(ctx.exception.duration_ms, 0)

    def test_redirects_are_not_followed(self) -> None:
        self.client.close()
        config = AgentConfig(url=f"http://127.0.0.1:{self.agent.port}/redirect", headers={"Authorization": "Bearer secret"})
        self.client = AgentClient(config, PRICING)
        with self.assertRaises(AgentCallError) as ctx:
            self.client.invoke(self.case, 1)
        self.assertEqual(ctx.exception.kind, "http_error")
        self.assertIn("HTTP 307", str(ctx.exception))
        self.assertEqual(len(self.agent.requests), 1)

    def test_timeout(self) -> None:
        self.client.close()
        self.agent.delay = 0.4
        self.config.timeout_seconds = 0.08
        self.client = AgentClient(self.config, PRICING)
        with self.assertRaises(AgentCallError) as ctx:
            self.client.invoke(self.case, 1)
        self.assertEqual(ctx.exception.kind, "timeout")
        self.assertGreaterEqual(ctx.exception.duration_ms, 50)


if __name__ == "__main__":
    unittest.main()
