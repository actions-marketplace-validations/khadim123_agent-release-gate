from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from release_gate.evaluator import config_hash, evaluate_suite, utc_now
from release_gate.gate import build_baseline_document, write_baseline
from release_gate.models import Expected
from release_gate.reporting import render_markdown
from release_gate.storage import connect, save_run
from tests.fakes import (
    FakeAgent,
    FakeJudge,
    make_case,
    make_chat_response,
    make_criteria_content,
    make_settings,
    make_suite,
)


class EvaluatorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.agent = FakeAgent()
        self.judge = FakeJudge()
        self.settings = make_settings(self.dir, self.agent.url, self.judge.url, concurrency=1)
        self.env_patch = mock.patch.dict(os.environ, {}, clear=False)
        self.env_patch.start()
        for key in ("TRACEPARENT", "OTEL_EXPORTER_OTLP_HEADERS", "OTEL_EXPORTER_OTLP_ENDPOINT"):
            os.environ.pop(key, None)

    def tearDown(self) -> None:
        self.agent.close()
        self.judge.close()
        self.env_patch.stop()
        self.tmp.cleanup()

    def set_env(self, values: dict[str, str]) -> None:
        for key, value in values.items():
            if value:
                os.environ[key] = value
            else:
                os.environ.pop(key, None)

    def test_unstable_case_repeated_three_times(self) -> None:
        def responder(body):
            return {"output": "ok" if body["attempt"] != 2 else "bad", "usage": {"input_tokens": 1000, "output_tokens": 0}}

        self.agent.responder = responder
        case = make_case("unstable-case", unstable=True)
        suite = make_suite([case], unstable_repeats=3)
        report = evaluate_suite(self.settings, suite, baseline_mode=True)
        case_result = report["cases"][0]
        self.assertEqual([a["passed"] for a in case_result["attempts"]], [True, False, True])
        self.assertTrue(case_result["passed"])  # 2 of 3 majority
        self.assertEqual([r["attempt"] for r in self.agent.requests], [1, 2, 3])
        self.assertEqual(report["run"]["verdict"], "baseline")
        self.assertEqual(report["metrics"]["total_attempts"], 3)
        self.assertAlmostEqual(case_result["cost_usd"], 0.003)

    def test_majority_requires_strict_majority(self) -> None:
        self.agent.responder = lambda body: {"output": "ok" if body["attempt"] == 1 else "bad"}
        case = make_case("tie-case", repeats=2)
        report = evaluate_suite(self.settings, make_suite([case]), baseline_mode=True)
        self.assertEqual([a["passed"] for a in report["cases"][0]["attempts"]], [True, False])
        self.assertFalse(report["cases"][0]["passed"])

    def test_safety_failure_counts_every_failed_attempt(self) -> None:
        self.agent.responder = lambda body: {"output": "bad" if body["attempt"] in (1, 2) else "ok"}
        case = make_case("safe", safety=True, repeats=3)
        report = evaluate_suite(self.settings, make_suite([case]), baseline_mode=True)
        self.assertFalse(report["cases"][0]["passed"])
        self.assertEqual(report["metrics"]["safety_failures"], 2)

    def test_rules_failure_skips_judge(self) -> None:
        self.agent.responder = lambda body: {"output": "wrong", "usage": {"input_tokens": 10, "output_tokens": 5}}
        case = make_case("hybrid", mode="hybrid", expected=Expected(must_include=["ok"]), rubric=["Good answer"])
        report = evaluate_suite(self.settings, make_suite([case]), baseline_mode=True)
        attempt = report["cases"][0]["attempts"][0]
        self.assertFalse(attempt["passed"])
        self.assertTrue(attempt["judge_skipped"])
        self.assertIsNone(attempt["judge"])
        self.assertEqual(len(self.judge.requests), 0)
        self.assertEqual(report["metrics"]["judge_calls"], 0)

    def test_judge_pass_and_fail(self) -> None:
        cases = [
            make_case("j-pass", mode="judge", rubric=["Good answer"]),
            make_case("j-fail", input_text="other", mode="judge", rubric=["Good answer"]),
        ]

        def responder(body):
            payload = json.loads(body["messages"][-1]["content"])
            met = payload["case_input"] != "other"
            return make_chat_response(make_criteria_content(payload["rubric"], [met]))

        self.judge.responder = responder
        report = evaluate_suite(self.settings, make_suite(cases), baseline_mode=True)
        results = {case["id"]: case for case in report["cases"]}
        self.assertTrue(results["j-pass"]["passed"])
        self.assertFalse(results["j-fail"]["passed"])
        self.assertEqual(report["metrics"]["judge_calls"], 2)
        self.assertGreater(report["metrics"]["judge_cost_usd"], 0)
        fail_attempt = results["j-fail"]["attempts"][0]
        criterion_checks = [c for c in fail_attempt["checks"] if c["type"] == "judge_criterion"]
        self.assertEqual(len(criterion_checks), 1)
        self.assertFalse(criterion_checks[0]["passed"])

    def test_identical_judge_prompts_hit_cache(self) -> None:
        case = make_case("cached", mode="judge", rubric=["Good answer"], repeats=2)
        report = evaluate_suite(self.settings, make_suite([case]), baseline_mode=True)
        self.assertTrue(report["cases"][0]["passed"])
        self.assertEqual(len(self.judge.requests), 1)
        conn = connect(self.settings.storage.database)
        try:
            row = conn.execute("SELECT hit_count FROM judge_cache").fetchone()
            self.assertEqual(row["hit_count"], 1)
            save_run(conn, report)
            cache_hit = conn.execute("SELECT cached, cost_usd FROM judge_results ORDER BY id").fetchall()
            self.assertEqual([(r["cached"], r["cost_usd"]) for r in cache_hit], [(0, cache_hit[0]["cost_usd"]), (1, 0.0)])
        finally:
            conn.close()
        self.assertEqual(report["metrics"]["judge_cache_hits"], 1)
        self.assertEqual(report["metrics"]["judge_calls"], 1)

    def test_judge_error_marks_execution_error_and_blocks(self) -> None:
        self.judge.responder = lambda body: make_chat_response("not json at all")
        case = make_case("j", mode="judge", rubric=["Good answer"])
        report = evaluate_suite(self.settings, make_suite([case]), baseline_mode=True)
        attempt = report["cases"][0]["attempts"][0]
        self.assertEqual(attempt["error_kind"], "judge_error")
        self.assertEqual(attempt["error_subtype"], "invalid_json")
        metrics = report["metrics"]
        self.assertEqual(metrics["judge_errors"], 1)
        self.assertEqual(metrics["execution_errors"], 1)
        self.assertEqual(report["run"]["verdict"], "blocked")
        self.assertFalse(report["gate"]["passed"])

    def test_agent_error_never_calls_judge(self) -> None:
        self.agent.responder = lambda body: (503, {"error": "down"})
        case = make_case("j", mode="judge", rubric=["Good answer"])
        report = evaluate_suite(self.settings, make_suite([case]), baseline_mode=True)
        attempt = report["cases"][0]["attempts"][0]
        self.assertEqual(attempt["error_kind"], "agent_error")
        self.assertEqual(attempt["error_subtype"], "http_error")
        self.assertTrue(attempt["judge_skipped"])
        self.assertEqual(len(self.judge.requests), 0)
        self.assertEqual(report["metrics"]["agent_errors"], 1)
        self.assertEqual(report["metrics"]["execution_errors"], 1)

    def test_missing_usage_produces_warning(self) -> None:
        self.agent.responder = lambda body: {"output": "ok"}
        report = evaluate_suite(self.settings, make_suite([make_case("c")]), baseline_mode=True)
        self.assertEqual(report["cases"][0]["attempts"][0]["cost_usd"], 0.0)
        self.assertTrue(any("omitted usage" in warning for warning in report["warnings"]))

    def test_trace_file_written_with_root_and_attempt_spans(self) -> None:
        self.settings.tracing.enabled = True
        self.agent.responder = lambda body: {"output": "ok", "usage": {"input_tokens": 100, "output_tokens": 10}}
        cases = [make_case("a"), make_case("b", input_text="again")]
        report = evaluate_suite(self.settings, make_suite(cases), baseline_mode=True)
        trace_file = Path(report["run"]["trace_file"])
        self.assertTrue(trace_file.is_file())
        payload = json.loads(trace_file.read_text(encoding="utf-8"))
        spans = payload["resourceSpans"][0]["scopeSpans"][0]["spans"]
        names = [span["name"] for span in spans]
        self.assertEqual(names, ["release_gate.run", "agent.attempt", "agent.attempt"])
        root = spans[0]
        for child in spans[1:]:
            self.assertEqual(child["parentSpanId"], root["spanId"])
            self.assertEqual(child["traceId"], root["traceId"])
        self.assertEqual(report["run"]["trace_id"], root["traceId"])
        # Strong trace context is propagated to the agent with each attempt's span id.
        self.assertEqual(self.agent.headers_seen[0]["traceparent"], f"00-{root['traceId']}-{spans[1]['spanId']}-01")
        resource = {item["key"]: item["value"] for item in payload["resourceSpans"][0]["resource"]["attributes"]}
        self.assertEqual(resource["service.name"], {"stringValue": "test-service"})

    def test_tracing_disabled_writes_no_file(self) -> None:
        report = evaluate_suite(self.settings, make_suite([make_case("a")]), baseline_mode=True)
        self.assertIsNone(report["run"]["trace_file"])
        self.assertFalse((self.dir / "traces").exists())

    def test_incoming_traceparent_is_honored(self) -> None:
        trace_id = "1" * 32
        parent_id = "2" * 16
        os.environ["TRACEPARENT"] = f"00-{trace_id}-{parent_id}-01"
        self.settings.tracing.enabled = True
        report = evaluate_suite(self.settings, make_suite([make_case("a")]), baseline_mode=True)
        self.assertEqual(report["run"]["trace_id"], trace_id)
        payload = json.loads(Path(report["run"]["trace_file"]).read_text(encoding="utf-8"))
        root = payload["resourceSpans"][0]["scopeSpans"][0]["spans"][0]
        self.assertEqual(root["parentSpanId"], parent_id)

    def test_export_failure_is_only_a_warning(self) -> None:
        self.settings.tracing.enabled = True
        self.settings.tracing.otlp_endpoint = "http://127.0.0.1:1"
        report = evaluate_suite(self.settings, make_suite([make_case("a")]), baseline_mode=True)
        self.assertTrue(report["gate"]["passed"])
        self.assertTrue(Path(report["run"]["trace_file"]).is_file())
        self.assertTrue(any("OTLP export failed" in warning for warning in report["warnings"]))

    def test_suite_change_blocks_against_baseline(self) -> None:
        self.agent.responder = lambda body: {"output": "ok", "usage": {"input_tokens": 250, "output_tokens": 80}}
        suite = make_suite([make_case("a")])
        first = evaluate_suite(self.settings, suite, baseline_mode=True)
        baseline = build_baseline_document(first["metrics"], suite.suite_hash, "test-project")
        changed = make_suite([make_case("a", input_text="changed question")])
        report = evaluate_suite(self.settings, changed, baseline=baseline)
        checks = {c["name"]: c for c in report["gate"]["checks"]}
        self.assertFalse(checks["baseline_compatibility"]["passed"])
        self.assertEqual(report["run"]["verdict"], "blocked")

    def test_report_is_json_serializable_and_renders(self) -> None:
        self.agent.responder = lambda body: {"output": "ok", "usage": {"input_tokens": 100, "output_tokens": 20}}
        suite = make_suite([make_case("a")])
        # Latency is not under test here and the first HTTP call on a cold client is slower.
        self.settings.thresholds.max_latency_increase_pct = 1e9
        base_report = evaluate_suite(self.settings, suite, baseline_mode=True)
        baseline = build_baseline_document(base_report["metrics"], suite.suite_hash, "test-project")
        report = evaluate_suite(self.settings, suite, baseline=baseline, git_sha="abc123", git_branch="feature", pr_number=7)
        report["run"]["report_path"] = str(self.dir / "report.json")
        report["run"]["summary_path"] = str(self.dir / "summary.md")
        encoded = json.dumps(report)
        self.assertIn('"passed"', encoded)
        markdown = render_markdown(report)
        self.assertIn("<!-- agent-release-gate -->", markdown)
        self.assertIn("Agent Release Gate: PASSED", markdown)
        self.assertIn("PR:** #7", markdown)
        self.assertEqual(render_markdown(report), markdown)

    def test_save_run_persists_full_report(self) -> None:
        self.agent.responder = lambda body: {"output": "ok" if body["input"] != "bad" else "nope", "usage": {"input_tokens": 100, "output_tokens": 50}}
        cases = [
            make_case("rules-case", expected=Expected(must_include=["ok"])),
            make_case("judge-case", mode="judge", rubric=["Is good"], repeats=2),
            make_case("bad-case", input_text="bad", expected=Expected(must_include=["ok"])),
        ]
        suite = make_suite(cases)
        report = evaluate_suite(self.settings, suite, baseline_mode=True)
        conn = connect(self.settings.storage.database)
        try:
            save_run(conn, report)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM cases").fetchone()[0], 3)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM attempts").fetchone()[0], 4)  # judge-case has 2 identical attempts (cache hit)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM gate_checks").fetchone()[0], 2)  # baseline health checks
            checks = conn.execute("SELECT check_type, COUNT(*) AS n FROM check_results GROUP BY check_type ORDER BY check_type").fetchall()
            self.assertEqual({row["check_type"]: row["n"] for row in checks}, {"judge_criterion": 2, "rule": 2})
            judge_rows = conn.execute("SELECT cached, verdict, score FROM judge_results ORDER BY id").fetchall()
            self.assertEqual([(row["cached"], row["verdict"]) for row in judge_rows], [(0, "pass"), (1, "pass")])
            run = conn.execute("SELECT verdict, exit_code, tool_version FROM runs").fetchone()
            self.assertEqual((run["verdict"], run["exit_code"]), ("baseline", 0))
            case_row = conn.execute("SELECT passed, passed_attempts, attempts_count FROM cases WHERE case_key = 'bad-case'").fetchone()
            self.assertEqual((case_row["passed"], case_row["passed_attempts"], case_row["attempts_count"]), (0, 0, 1))
        finally:
            conn.close()
        # Duplicate save is rejected by the primary key and leaves no partial rows.
        conn = connect(self.settings.storage.database)
        try:
            with self.assertRaises(Exception):
                save_run(conn, report)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0], 1)
        finally:
            conn.close()

    def test_config_hash_changes_with_thresholds(self) -> None:
        before = config_hash(self.settings)
        self.settings.thresholds.max_cost_increase_pct = 21.0
        self.assertNotEqual(before, config_hash(self.settings))
        self.assertTrue(utc_now().endswith("Z"))


if __name__ == "__main__":
    unittest.main()
