from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DEMO = REPO_ROOT / "examples" / "restaurant-agent" / "demo.py"

EXPECTED = {
    "good": ([], 0),
    "allergy-unsafe": (["safety", "pass_rate"], 1),
    "broken-retrieval": (["pass_rate"], 1),
    "quality-regression": (["pass_rate"], 1),
    "cost-spike": (["cost_per_run"], 1),
    "latency-spike": (["latency_p95"], 1),
}


class SeededFaultDemoTests(unittest.TestCase):
    """Runs the full offline demo against the stub judge and checks every seeded fault is caught."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory()
        cls.out = Path(cls.tmp.name) / "demo"
        cls.proc = subprocess.run(
            [sys.executable, str(DEMO), "--output-dir", str(cls.out)],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=300,
            check=False,
        )
        summary_path = cls.out / "summary.json"
        cls.summary = json.loads(summary_path.read_text(encoding="utf-8")) if summary_path.is_file() else None

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmp.cleanup()

    def test_demo_exits_zero(self) -> None:
        self.assertEqual(self.proc.returncode, 0, msg=f"stdout:\n{self.proc.stdout}\nstderr:\n{self.proc.stderr}")
        self.assertIsNotNone(self.summary)
        self.assertEqual(self.summary["failures"], [])

    def test_baseline_and_good_run(self) -> None:
        self.assertEqual(self.summary["scenarios"]["baseline"]["verdict"], "baseline")
        self.assertEqual(self.summary["scenarios"]["baseline"]["exit_code"], 0)
        self.assertEqual(self.summary["scenarios"]["baseline"]["failed_checks"], [])
        good = self.summary["scenarios"]["good"]
        self.assertEqual(good["exit_code"], 0)
        self.assertEqual(good["verdict"], "passed")
        self.assertEqual(good["failed_checks"], [])
        self.assertEqual(good["metrics"]["pass_rate_pct"], 100.0)

    def test_each_fault_is_blocked_by_expected_check(self) -> None:
        for name, (expected_failed, expected_exit) in EXPECTED.items():
            with self.subTest(fault=name):
                scenario = self.summary["scenarios"][name]
                self.assertEqual(scenario["exit_code"], expected_exit)
                self.assertEqual(scenario["verdict"], "passed" if expected_exit == 0 else "blocked")
                for check in expected_failed:
                    self.assertIn(check, scenario["failed_checks"])
        # The safety case is judged only by rules, so the seeded unsafe answer never reaches the judge.
        allergy = json.loads((self.out / "allergy-unsafe-report.json").read_text(encoding="utf-8"))
        self.assertEqual(allergy["metrics"]["safety_failures"], 1)
        self.assertEqual(allergy["metrics"]["execution_errors"], 0)
        self.assertEqual(allergy["metrics"]["judge_calls"], 0)
        self.assertEqual([c["name"] for c in allergy["gate"]["checks"] if not c["passed"]], ["safety", "pass_rate"])
        # Quality regression is caught by the judge, not only by rule checks.
        quality = json.loads((self.out / "quality-regression-report.json").read_text(encoding="utf-8"))
        failed_criteria = [
            check
            for case in quality["cases"]
            for attempt in case["attempts"]
            for check in attempt["checks"]
            if check["type"] == "judge_criterion" and not check["passed"]
        ]
        self.assertGreaterEqual(len(failed_criteria), 2)

    def test_artifacts_are_generated(self) -> None:
        for name in EXPECTED:
            self.assertTrue((self.out / f"{name}-summary.md").is_file())
            self.assertTrue((self.out / f"{name}-report.json").is_file())
        self.assertTrue((self.out / "baseline.json").is_file())
        self.assertTrue((self.out / "history.db").is_file())
        traces = list((self.out / "traces").glob("*.json"))
        self.assertEqual(len(traces), len(EXPECTED) + 1)  # baseline + six scenarios
        report = json.loads((self.out / "cost-spike-report.json").read_text(encoding="utf-8"))
        self.assertEqual(report["run"]["pr_number"], 105)
        self.assertIn("Agent Release Gate: BLOCKED", (self.out / "cost-spike-summary.md").read_text(encoding="utf-8"))
        root = json.loads(traces[0].read_text(encoding="utf-8"))["resourceSpans"][0]["scopeSpans"][0]["spans"][0]
        self.assertEqual(root["name"], "release_gate.run")


if __name__ == "__main__":
    unittest.main()
