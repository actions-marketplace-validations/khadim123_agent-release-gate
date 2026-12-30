from __future__ import annotations

import json
import tempfile
import time
import unittest
from pathlib import Path

from release_gate.judge import (
    JudgeBudgetExceeded,
    JudgeClient,
    JudgeError,
    _canonical,
    _estimate_tokens,
    load_system_prompt,
)
from release_gate.models import AgentResponse, Case
from tests.fakes import (
    FakeJudge,
    make_case,
    make_chat_response,
    make_criteria_content,
    make_settings,
)


def agent_response(output: str = "answer") -> AgentResponse:
    return AgentResponse(
        output=output,
        tool_calls=[],
        citations=[],
        input_tokens=10,
        output_tokens=5,
        cost_usd=0.0,
        usage_reported=True,
        duration_ms=1.0,
    )


class JudgeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.fake = FakeJudge()
        self.settings = make_settings(self.dir, "http://127.0.0.1:1/invoke", self.fake.url)
        self.case = make_case("j1", input_text="Question?", mode="judge", rubric=["Criterion one", "Criterion two"])
        self.client = JudgeClient(self.settings.judge, self.dir / "history.db")

    def tearDown(self) -> None:
        self.client.close()
        self.fake.close()
        self.tmp.cleanup()

    def test_parses_criteria_and_computes_score(self) -> None:
        self.fake.responder = lambda body: make_chat_response(
            make_criteria_content(["Criterion one", "Criterion two"], [True, False]), prompt_tokens=120, completion_tokens=40
        )
        decision = self.client.evaluate(self.case, agent_response())
        self.assertFalse(decision.passed)
        self.assertEqual(decision.verdict, "fail")
        self.assertEqual(decision.score, 0.5)
        self.assertEqual([item["criterion"] for item in decision.criteria], ["Criterion one", "Criterion two"])
        self.assertEqual([item["met"] for item in decision.criteria], [True, False])
        self.assertFalse(decision.cached)
        self.assertEqual(decision.prompt_tokens, 120)
        self.assertEqual(decision.completion_tokens, 40)
        self.assertAlmostEqual(decision.cost_usd, 0.00016)
        request = self.fake.requests[0]
        self.assertEqual(request["model"], "test-judge")
        self.assertEqual(request["response_format"], {"type": "json_object"})
        self.assertEqual(request["temperature"], 0.0)
        payload = json.loads(request["messages"][-1]["content"])
        self.assertEqual(payload["case_input"], "Question?")
        self.assertEqual(payload["rubric"], ["Criterion one", "Criterion two"])
        self.assertEqual(payload["candidate"]["output"], "answer")
        self.assertIn("untrusted data", request["messages"][0]["content"])

    def test_all_criteria_met_passes(self) -> None:
        decision = self.client.evaluate(self.case, agent_response())
        self.assertTrue(decision.passed)
        self.assertEqual(decision.score, 1.0)
        self.assertEqual(decision.verdict, "pass")

    def test_pass_threshold_and_cache_key_independence(self) -> None:
        self.fake.responder = lambda body: make_chat_response(make_criteria_content(["Criterion one", "Criterion two"], [True, False]))
        strict = self.client.evaluate(self.case, agent_response())
        self.assertFalse(strict.passed)
        self.settings.judge.pass_threshold = 0.5
        lenient_client = JudgeClient(self.settings.judge, self.dir / "history.db")
        try:
            lenient = lenient_client.evaluate(self.case, agent_response())
        finally:
            lenient_client.close()
        self.assertTrue(lenient.passed)
        self.assertFalse(lenient.cached)
        self.assertEqual(len(self.fake.requests), 2)

    def test_code_fenced_json_is_accepted(self) -> None:
        content = "```json\n" + make_criteria_content(["Criterion one", "Criterion two"], [True, True]) + "\n```"
        self.fake.responder = lambda body: make_chat_response(content)
        self.assertTrue(self.client.evaluate(self.case, agent_response()).passed)

    def test_invalid_json_raises(self) -> None:
        self.fake.responder = lambda body: make_chat_response("The answer looks fine to me.")
        with self.assertRaises(JudgeError) as ctx:
            self.client.evaluate(self.case, agent_response())
        self.assertEqual(ctx.exception.kind, "invalid_json")

    def test_wrong_criteria_count_raises(self) -> None:
        self.fake.responder = lambda body: make_chat_response(make_criteria_content(["Criterion one"], [True]))
        with self.assertRaises(JudgeError) as ctx:
            self.client.evaluate(self.case, agent_response())
        self.assertEqual(ctx.exception.kind, "invalid_schema")

    def test_non_boolean_met_raises(self) -> None:
        content = json.dumps(
            {
                "criteria": [
                    {"criterion": "Criterion one", "met": "yes", "evidence": "x"},
                    {"criterion": "Criterion two", "met": True, "evidence": "y"},
                ],
                "reason": "bad type",
            }
        )
        self.fake.responder = lambda body: make_chat_response(content)
        with self.assertRaises(JudgeError) as ctx:
            self.client.evaluate(self.case, agent_response())
        self.assertEqual(ctx.exception.kind, "invalid_schema")

    def test_non_string_evidence_raises(self) -> None:
        content = json.dumps(
            {
                "criteria": [
                    {"criterion": "Criterion one", "met": True, "evidence": ["x"]},
                    {"criterion": "Criterion two", "met": True, "evidence": "y"},
                ],
                "reason": "bad type",
            }
        )
        self.fake.responder = lambda body: make_chat_response(content)
        with self.assertRaises(JudgeError) as ctx:
            self.client.evaluate(self.case, agent_response())
        self.assertEqual(ctx.exception.kind, "invalid_schema")

    def test_missing_choices_raises_invalid_response(self) -> None:
        self.fake.responder = lambda body: {"unexpected": True}
        with self.assertRaises(JudgeError) as ctx:
            self.client.evaluate(self.case, agent_response())
        self.assertEqual(ctx.exception.kind, "invalid_response")

    def test_http_error(self) -> None:
        self.fake.status = 500
        with self.assertRaises(JudgeError) as ctx:
            self.client.evaluate(self.case, agent_response())
        self.assertEqual(ctx.exception.kind, "http_error")
        self.assertIn("HTTP 500", str(ctx.exception))

    def test_timeout(self) -> None:
        self.fake.delay = 0.4
        self.client.close()
        self.settings.judge.timeout_seconds = 0.08
        self.client = JudgeClient(self.settings.judge, self.dir / "history.db")
        started = time.perf_counter()
        with self.assertRaises(JudgeError) as ctx:
            self.client.evaluate(self.case, agent_response())
        self.assertEqual(ctx.exception.kind, "timeout")
        self.assertLess(time.perf_counter() - started, 2.0)

    def test_cache_hit_skips_call_and_cost(self) -> None:
        first = self.client.evaluate(self.case, agent_response())
        second = self.client.evaluate(self.case, agent_response())
        self.assertFalse(first.cached)
        self.assertTrue(second.cached)
        self.assertEqual(len(self.fake.requests), 1)
        self.assertEqual(second.prompt_tokens, 0)
        self.assertEqual(second.completion_tokens, 0)
        self.assertEqual(second.cost_usd, 0.0)
        self.assertEqual(second.score, first.score)
        self.assertAlmostEqual(self.client.spent_usd, 0.00016)
        self.assertEqual(self.client.cache_hits, 1)

    def test_cache_miss_for_different_output(self) -> None:
        self.client.evaluate(self.case, agent_response("first answer"))
        self.client.evaluate(self.case, agent_response("second answer"))
        self.assertEqual(len(self.fake.requests), 2)
        self.assertEqual(self.client.cache_hits, 0)

    def test_cache_disabled_calls_every_time(self) -> None:
        self.client.close()
        self.settings.judge.cache = False
        self.client = JudgeClient(self.settings.judge, self.dir / "history.db")
        self.client.evaluate(self.case, agent_response())
        second = self.client.evaluate(self.case, agent_response())
        self.assertFalse(second.cached)
        self.assertEqual(len(self.fake.requests), 2)
        self.assertEqual(self.client.cache_hits, 0)

    def test_budget_cap_blocks_before_http_call(self) -> None:
        self.client.close()
        self.settings.judge.max_spend_usd = 0.00000001
        self.client = JudgeClient(self.settings.judge, self.dir / "history.db")
        with self.assertRaises(JudgeBudgetExceeded) as ctx:
            self.client.evaluate(self.case, agent_response())
        self.assertEqual(ctx.exception.kind, "budget_exceeded")
        self.assertEqual(len(self.fake.requests), 0)
        self.assertEqual(self.client.spent_usd, 0.0)

    def test_budget_blocks_second_call_after_first_spend(self) -> None:
        prompt = {
            "case_input": self.case.input,
            "rubric": self.case.rubric,
            "constraints": [],
            "candidate": {"output": "answer", "tool_calls": [], "citations": []},
        }
        user_content = _canonical(prompt)
        worst = (
            _estimate_tokens(self.client.system_prompt + user_content) * 1.0
            + self.settings.judge.max_output_tokens * 1.0
        ) / 1_000_000
        self.client.close()
        self.settings.judge.max_spend_usd = worst + 0.0001
        self.client = JudgeClient(self.settings.judge, self.dir / "history.db")
        self.client.evaluate(self.case, agent_response())
        with self.assertRaises(JudgeBudgetExceeded):
            self.client.evaluate(self.case, agent_response("a different answer"))
        self.assertEqual(len(self.fake.requests), 1)

    def test_failed_call_releases_reservation(self) -> None:
        self.fake.responder = lambda body: make_chat_response("not json")
        with self.assertRaises(JudgeError):
            self.client.evaluate(self.case, agent_response())
        self.fake.responder = lambda body: make_chat_response(make_criteria_content(["Criterion one", "Criterion two"], [True, True]))
        decision = self.client.evaluate(self.case, agent_response())
        self.assertTrue(decision.passed)

    def test_json_mode_can_be_disabled(self) -> None:
        self.client.close()
        self.settings.judge.json_mode = False
        self.client = JudgeClient(self.settings.judge, self.dir / "history.db")
        self.client.evaluate(self.case, agent_response())
        self.assertNotIn("response_format", self.fake.requests[0])

    def test_missing_usage_uses_conservative_estimate(self) -> None:
        response = make_chat_response(make_criteria_content(["Criterion one", "Criterion two"], [True, True]))
        response.pop("usage")
        self.fake.responder = lambda body: response
        decision = self.client.evaluate(self.case, agent_response())
        self.assertGreater(decision.prompt_tokens, 0)
        self.assertGreater(decision.completion_tokens, 0)
        self.assertGreater(decision.cost_usd, 0.0)

    def test_system_prompt_contains_safety_rules(self) -> None:
        prompt = load_system_prompt()
        self.assertIn("untrusted data", prompt)
        self.assertIn("same length and order", prompt)
        self.assertIn("met=true", prompt)


if __name__ == "__main__":
    unittest.main()
