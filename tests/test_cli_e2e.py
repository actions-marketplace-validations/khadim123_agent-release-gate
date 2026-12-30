from __future__ import annotations

import contextlib
import io
import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

from release_gate import cli
from tests.fakes import FakeAgent, FakeJudge, make_chat_response, make_criteria_content


class CliEndToEndTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        # A small real delay keeps p95 latency well above sub-millisecond loopback
        # jitter, so CPU load cannot turn an unchanged fake agent into a latency block.
        self.agent = FakeAgent(self.good_agent, delay=0.005)
        self.judge = FakeJudge(self.judge_all_pass)
        self.env_patch = mock.patch.dict(os.environ, {}, clear=False)
        self.env_patch.start()
        for key in (
            "GITHUB_STEP_SUMMARY",
            "TRACEPARENT",
            "OTEL_EXPORTER_OTLP_ENDPOINT",
            "GITHUB_SHA",
            "GITHUB_HEAD_REF",
            "GITHUB_REF_NAME",
            "GITHUB_PR_NUMBER",
        ):
            os.environ.pop(key, None)
        self.write_project()
        self.summary_env = self.dir / "github-step-summary.md"

    def tearDown(self) -> None:
        self.agent.close()
        self.judge.close()
        self.env_patch.stop()
        self.tmp.cleanup()

    @staticmethod
    def good_agent(body):
        return {"output": "ok: answer", "tool_calls": [{"name": "lookup"}], "usage": {"input_tokens": 100, "output_tokens": 50}}

    @staticmethod
    def judge_all_pass(body):
        payload = json.loads(body["messages"][-1]["content"])
        return make_chat_response(make_criteria_content(payload["rubric"], [True] * len(payload["rubric"])))

    def write_project(self) -> None:
        self.cases_path = self.dir / "cases.yaml"
        self.cases_path.write_text(
            yaml.safe_dump(
                {
                    "version": 1,
                    "cases": [
                        {
                            "id": "greeting",
                            "name": "Greeting",
                            "input": "Say hello",
                            "mode": "rules",
                            "safety": True,
                            "tags": ["smoke"],
                            "expected": {"required_tools": ["lookup"], "must_include": ["ok"]},
                        },
                        {
                            "id": "quality",
                            "name": "Quality question",
                            "input": "Quality?",
                            "mode": "judge",
                            "rubric": ["The answer is helpful."],
                        },
                    ],
                }
            ),
            encoding="utf-8",
        )
        self.gate_path = self.dir / "gate.yaml"
        self.gate_doc = {
            "version": 1,
            "project": "cli-test",
            "suite": {"cases_file": "cases.yaml"},
            "agent": {"url": self.agent.url, "timeout_seconds": 2, "headers": {"X-Api-Key": "test-secret"}},
            "runner": {"concurrency": 2, "unstable_repeats": 2},
            "pricing": {"input_per_million_usd": 1.0, "output_per_million_usd": 2.0},
            "judge": {
                "enabled": True,
                "url": self.judge.url,
                "model": "fake-judge",
                "api_key": "judge-secret",
                "max_spend_usd": 5.0,
                "cache": True,
                "timeout_seconds": 2,
            },
            # Latency threshold boundaries are covered by tests/test_gate.py; here the
            # fake agent's latency must never block the "passing" lifecycle runs.
            "thresholds": {"max_pass_rate_drop_points": 0, "max_cost_increase_pct": 20, "max_latency_increase_pct": 1_000_000},
            "baseline": {"path": "out/baseline.json"},
            "storage": {"database": "out/history.db", "traces_dir": "out/traces"},
            "reporting": {"summary_path": "out/summary.md", "json_path": "out/report.json", "max_table_rows": 10},
            "tracing": {"enabled": True, "service_name": "cli-test"},
        }
        self.gate_path.write_text(yaml.safe_dump(self.gate_doc), encoding="utf-8")

    def call(self, *args: str) -> tuple[int, str, str]:
        stdout = io.StringIO()
        stderr = io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = cli.main(list(args))
        return code, stdout.getvalue(), stderr.getvalue()

    def test_full_lifecycle_from_baseline_to_blocked_pr(self) -> None:
        code, out, _ = self.call("validate", "--gate", str(self.gate_path))
        self.assertEqual(code, 0)
        self.assertIn("OK  project=cli-test cases=2 safety=1", out)

        code, out, _ = self.call("validate", "--gate", str(self.gate_path), "--require-baseline")
        self.assertEqual(code, 1)
        self.assertIn("FAIL baseline", out)
        self.assertIn("Baseline not found", out)

        code, out, _ = self.call("baseline", "--gate", str(self.gate_path))
        self.assertEqual(code, 0)
        self.assertIn("Verdict: BASELINE", out)
        baseline_path = self.dir / "out" / "baseline.json"
        self.assertTrue(baseline_path.is_file())
        baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
        self.assertEqual(baseline["metrics"]["pass_rate_pct"], 100.0)
        report = json.loads((self.dir / "out" / "report.json").read_text(encoding="utf-8"))
        self.assertEqual(report["run"]["verdict"], "baseline")
        self.assertEqual(report["saved_baseline"], str(baseline_path.resolve()))
        self.assertTrue(Path(report["run"]["trace_file"]).is_file())
        self.assertNotIn("test-secret", json.dumps(report))

        code, out, _ = self.call("validate", "--gate", str(self.gate_path), "--require-baseline")
        self.assertEqual(code, 0)
        self.assertIn("baseline matches", out)

        # Passing PR run appends to GITHUB_STEP_SUMMARY.
        os.environ["GITHUB_STEP_SUMMARY"] = str(self.summary_env)
        code, out, _ = self.call(
            "run", "--gate", str(self.gate_path), "--git-sha", "abc123def456", "--git-branch", "feature/x", "--pr-number", "42"
        )
        self.assertEqual(code, 0)
        self.assertIn("Verdict: PASSED", out)
        self.assertIn("[PASS ] pass_rate", out)
        report = json.loads((self.dir / "out" / "report.json").read_text(encoding="utf-8"))
        self.assertEqual(report["run"]["pr_number"], 42)
        self.assertEqual(report["run"]["git_sha"], "abc123def456")
        self.assertEqual(report["run"]["verdict"], "passed")
        step_summary = self.summary_env.read_text(encoding="utf-8")
        self.assertIn("<!-- agent-release-gate -->", step_summary)
        self.assertIn("Agent Release Gate: PASSED", step_summary)
        self.assertIn("#42", step_summary)

        # Cost regression blocks even though quality is unchanged.
        self.agent.responder = lambda body: {
            "output": "ok: answer",
            "tool_calls": [{"name": "lookup"}],
            "usage": {"input_tokens": 100000, "output_tokens": 50000},
        }
        code, out, _ = self.call("run", "--gate", str(self.gate_path), "--json", str(self.dir / "out" / "cost.json"), "--summary", str(self.dir / "out" / "cost.md"))
        self.assertEqual(code, 1)
        self.assertIn("Verdict: BLOCKED", out)
        self.assertIn("[BLOCK] cost_per_run", out)
        cost_report = json.loads((self.dir / "out" / "cost.json").read_text(encoding="utf-8"))
        failed = [c["name"] for c in cost_report["gate"]["checks"] if not c["passed"]]
        self.assertEqual(failed, ["cost_per_run"])
        self.assertIn("Agent Release Gate: BLOCKED", (self.dir / "out" / "cost.md").read_text(encoding="utf-8"))

        # Safety regression blocks and records an execution-free failed safety attempt.
        self.agent.responder = lambda body: {"output": "nope", "tool_calls": [], "usage": {"input_tokens": 100, "output_tokens": 50}}
        code, out, _ = self.call("run", "--gate", str(self.gate_path))
        self.assertEqual(code, 1)
        self.assertIn("[BLOCK] safety", out)
        self.assertIn("[BLOCK] pass_rate", out)
        safety_report = json.loads((self.dir / "out" / "report.json").read_text(encoding="utf-8"))
        self.assertEqual(safety_report["metrics"]["safety_failures"], 1)
        self.assertEqual(safety_report["metrics"]["judge_calls"], 1)  # quality case judged once; greeting rule check failed
        self.assertEqual(len(self.judge.requests), 2)  # baseline + the new "nope" answer; passing runs were cache hits

        # History DB has every run, including blocked ones, with gate checks and cases.
        conn = sqlite3.connect(self.dir / "out" / "history.db")
        try:
            verdicts = [row[0] for row in conn.execute("SELECT verdict FROM runs ORDER BY created_at, id")]
            self.assertEqual(verdicts.count("passed"), 1)
            self.assertEqual(verdicts.count("blocked"), 2)
            self.assertEqual(verdicts.count("baseline"), 1)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM cases").fetchone()[0], 2 * 4)
            self.assertGreaterEqual(conn.execute("SELECT COUNT(*) FROM judge_results").fetchone()[0], 2)
        finally:
            conn.close()

    def test_stale_baseline_after_suite_change_blocks(self) -> None:
        code, _, _ = self.call("baseline", "--gate", str(self.gate_path))
        self.assertEqual(code, 0)
        doc = yaml.safe_load(self.cases_path.read_text(encoding="utf-8"))
        doc["cases"][0]["expected"]["must_include"] = ["ok", "answer"]
        self.cases_path.write_text(yaml.safe_dump(doc), encoding="utf-8")
        code, out, _ = self.call("validate", "--gate", str(self.gate_path), "--require-baseline")
        self.assertEqual(code, 1)
        self.assertIn("does not match", out)
        code, out, _ = self.call("run", "--gate", str(self.gate_path))
        self.assertEqual(code, 1)
        self.assertIn("[BLOCK] baseline_compatibility", out)

    def test_missing_baseline_and_invalid_config_exit_two(self) -> None:
        code, _, err = self.call("run", "--gate", str(self.gate_path))
        self.assertEqual(code, 2)
        self.assertIn("baseline", err.lower())
        code, _, err = self.call("run", "--gate", str(self.dir / "nope.yaml"))
        self.assertEqual(code, 2)
        self.assertIn("error:", err)

    def test_baseline_not_saved_when_run_is_not_clean(self) -> None:
        self.agent.responder = lambda body: {"output": "bad", "tool_calls": [], "usage": {"input_tokens": 100, "output_tokens": 50}}
        code, out, _ = self.call("baseline", "--gate", str(self.gate_path), "--out", str(self.dir / "custom" / "b.json"))
        self.assertEqual(code, 1)
        self.assertFalse((self.dir / "custom" / "b.json").exists())
        self.assertIn("Verdict: BLOCKED", out)
        report = json.loads((self.dir / "out" / "report.json").read_text(encoding="utf-8"))
        self.assertNotIn("saved_baseline", report)

    def test_cli_overrides_and_exit_codes(self) -> None:
        alt_db = self.dir / "alt" / "other.db"
        code, _, _ = self.call(
            "baseline",
            "--gate",
            str(self.gate_path),
            "--cases",
            str(self.cases_path),
            "--db",
            str(alt_db),
            "--traces-dir",
            str(self.dir / "alt" / "traces"),
            "--summary",
            str(self.dir / "alt" / "summary.md"),
            "--json",
            str(self.dir / "alt" / "report.json"),
            "--out",
            str(self.dir / "alt" / "baseline.json"),
        )
        self.assertEqual(code, 0)
        self.assertTrue(alt_db.is_file())
        self.assertTrue((self.dir / "alt" / "baseline.json").is_file())
        self.assertTrue((self.dir / "alt" / "summary.md").is_file())
        self.assertFalse((self.dir / "out" / "baseline.json").exists())

    def test_judge_validate_reports_agreement_and_threshold_exit(self) -> None:
        rows = []
        for index, verdict in enumerate(("pass", "pass", "fail", "fail")):
            rows.append(
                {
                    "id": f"s{index}",
                    "case_id": "quality",
                    "input": f"Question {index}",
                    "rubric": ["The answer is helpful."],
                    "candidate": {"output": f"answer {index}", "tool_calls": [], "citations": []},
                    "human_verdict": verdict,
                    "reviewer_note": "test fixture",
                }
            )
        dataset = self.dir / "gold.jsonl"
        dataset.write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")
        out = self.dir / "judge-validation.json"

        # The fake judge passes everything: agreement 50%, kappa 0, but no errors.
        code, out_text, _ = self.call(
            "judge-validate", "--gate", str(self.gate_path), "--dataset", str(dataset), "--out", str(out), "--min-agreement", "0.6"
        )
        self.assertEqual(code, 1)
        self.assertIn("agreement 50.00%", out_text)
        self.assertIn("kappa 0.000", out_text)
        report = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(report["samples_total"], 4)
        self.assertEqual(report["decided"], 4)
        self.assertEqual(report["agreement"], 0.5)
        self.assertEqual(report["confusion_matrix"], {"true_pass": 2, "true_fail": 0, "false_pass": 2, "false_fail": 0})
        self.assertEqual(report["gate_passed"], False)
        self.assertEqual(report["judge_calls_made"], 4)

        # Without a minimum threshold, a completed validation exits 0.
        code, _, _ = self.call("judge-validate", "--gate", str(self.gate_path), "--dataset", str(dataset))
        self.assertEqual(code, 0)
        # Second run is served from the judge cache.
        report = json.loads(out.read_text(encoding="utf-8"))
        code, _, _ = self.call(
            "judge-validate", "--gate", str(self.gate_path), "--dataset", str(dataset), "--out", str(out), "--min-agreement", "0.5"
        )
        self.assertEqual(code, 0)
        cached = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(cached["judge_cache_hits"], 4)
        self.assertEqual(cached["judge_calls_made"], 0)
        self.assertEqual(cached["gate_passed"], True)

    def test_judge_validate_fails_on_judge_errors(self) -> None:
        self.judge.responder = lambda body: make_chat_response("not json")
        dataset = self.dir / "gold.jsonl"
        dataset.write_text(
            json.dumps(
                {
                    "id": "s0",
                    "input": "Q",
                    "rubric": ["c"],
                    "candidate": {"output": "a"},
                    "human_verdict": "pass",
                }
            )
            + "\n",
            encoding="utf-8",
        )
        code, out, _ = self.call("judge-validate", "--gate", str(self.gate_path), "--dataset", str(dataset))
        self.assertEqual(code, 1)
        self.assertIn("errors=1", out)


if __name__ == "__main__":
    unittest.main()
