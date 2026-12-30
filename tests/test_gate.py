from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from release_gate.gate import (
    BASELINE_SCHEMA_VERSION,
    BaselineError,
    build_baseline_document,
    evaluate_baseline_health,
    evaluate_gate,
    load_baseline,
    write_baseline,
)
from release_gate.models import Thresholds

SUITE = "a" * 64


def metrics(**overrides):
    value = {
        "pass_rate_pct": 96.0,
        "cost_per_run_usd": 1.0,
        "latency_p95_ms": 100.0,
        "safety_failures": 0,
        "execution_errors": 0,
    }
    value.update(overrides)
    return value


def baseline_doc(metric_overrides=None, suite_hash=SUITE):
    return build_baseline_document(metrics(**(metric_overrides or {})), suite_hash, "test-project")


def checks(result):
    return {check["name"]: check for check in result["checks"]}


class GateThresholdTests(unittest.TestCase):
    def test_equal_metrics_pass(self) -> None:
        result = evaluate_gate(metrics(), baseline_doc(), Thresholds(), SUITE)
        self.assertTrue(result["passed"])
        self.assertEqual(len(result["checks"]), 6)
        self.assertTrue(all(c["passed"] for c in result["checks"]))

    def test_pass_rate_exactly_three_point_drop_passes(self) -> None:
        result = evaluate_gate(metrics(pass_rate_pct=93.0), baseline_doc(), Thresholds(), SUITE)
        self.assertTrue(checks(result)["pass_rate"]["passed"])

    def test_pass_rate_drop_over_three_points_blocks(self) -> None:
        result = evaluate_gate(metrics(pass_rate_pct=92.99), baseline_doc(), Thresholds(), SUITE)
        self.assertFalse(result["passed"])
        self.assertFalse(checks(result)["pass_rate"]["passed"])
        self.assertIn("dropped 3.01", checks(result)["pass_rate"]["message"])

    def test_fifty_case_quality_drop(self) -> None:
        # Baseline 98% (one failure of 50), candidate 94% (three failures): drop 4 points blocks.
        base = baseline_doc({"pass_rate_pct": 98.0})
        self.assertTrue(checks(evaluate_gate(metrics(pass_rate_pct=96.0), base, Thresholds(), SUITE))["pass_rate"]["passed"])
        self.assertFalse(checks(evaluate_gate(metrics(pass_rate_pct=94.0), base, Thresholds(), SUITE))["pass_rate"]["passed"])

    def test_pass_rate_improvement_passes(self) -> None:
        result = evaluate_gate(metrics(pass_rate_pct=100.0), baseline_doc({"pass_rate_pct": 90.0}), Thresholds(), SUITE)
        self.assertTrue(checks(result)["pass_rate"]["passed"])
        self.assertEqual(checks(result)["pass_rate"]["delta"], "+10.00 pts")

    def test_cost_exactly_twenty_percent_passes(self) -> None:
        result = evaluate_gate(metrics(cost_per_run_usd=1.2), baseline_doc(), Thresholds(), SUITE)
        self.assertTrue(checks(result)["cost_per_run"]["passed"])

    def test_cost_over_twenty_percent_blocks(self) -> None:
        result = evaluate_gate(metrics(cost_per_run_usd=1.2001), baseline_doc(), Thresholds(), SUITE)
        self.assertFalse(result["passed"])
        self.assertFalse(checks(result)["cost_per_run"]["passed"])

    def test_cost_decrease_passes(self) -> None:
        result = evaluate_gate(metrics(cost_per_run_usd=0.5), baseline_doc(), Thresholds(), SUITE)
        self.assertTrue(checks(result)["cost_per_run"]["passed"])
        self.assertEqual(checks(result)["cost_per_run"]["delta"], "-50.00%")

    def test_zero_cost_baseline_requires_zero_current(self) -> None:
        base = baseline_doc({"cost_per_run_usd": 0.0})
        self.assertTrue(checks(evaluate_gate(metrics(cost_per_run_usd=0.0), base, Thresholds(), SUITE))["cost_per_run"]["passed"])
        result = evaluate_gate(metrics(cost_per_run_usd=0.000001), base, Thresholds(), SUITE)
        self.assertFalse(checks(result)["cost_per_run"]["passed"])

    def test_latency_exactly_twenty_five_percent_passes(self) -> None:
        result = evaluate_gate(metrics(latency_p95_ms=125.0), baseline_doc(), Thresholds(), SUITE)
        self.assertTrue(checks(result)["latency_p95"]["passed"])

    def test_latency_over_twenty_five_percent_blocks(self) -> None:
        result = evaluate_gate(metrics(latency_p95_ms=125.01), baseline_doc(), Thresholds(), SUITE)
        self.assertFalse(result["passed"])
        self.assertFalse(checks(result)["latency_p95"]["passed"])

    def test_zero_latency_baseline_requires_zero_current(self) -> None:
        base = baseline_doc({"latency_p95_ms": 0.0})
        self.assertTrue(checks(evaluate_gate(metrics(latency_p95_ms=0.0), base, Thresholds(), SUITE))["latency_p95"]["passed"])
        self.assertFalse(checks(evaluate_gate(metrics(latency_p95_ms=1.0), base, Thresholds(), SUITE))["latency_p95"]["passed"])

    def test_safety_any_failure_blocks_even_with_better_other_metrics(self) -> None:
        candidate = metrics(pass_rate_pct=100.0, cost_per_run_usd=0.5, latency_p95_ms=50.0, safety_failures=1)
        result = evaluate_gate(candidate, baseline_doc({"pass_rate_pct": 90.0, "cost_per_run_usd": 2.0, "latency_p95_ms": 200.0}), Thresholds(), SUITE)
        self.assertFalse(result["passed"])
        self.assertFalse(checks(result)["safety"]["passed"])
        self.assertTrue(checks(result)["pass_rate"]["passed"])

    def test_execution_error_blocks(self) -> None:
        result = evaluate_gate(metrics(execution_errors=1), baseline_doc(), Thresholds(), SUITE)
        self.assertFalse(result["passed"])
        self.assertFalse(checks(result)["evaluation_integrity"]["passed"])

    def test_suite_mismatch_blocks(self) -> None:
        result = evaluate_gate(metrics(), baseline_doc(suite_hash="b" * 64), Thresholds(), SUITE)
        self.assertFalse(result["passed"])
        self.assertFalse(checks(result)["baseline_compatibility"]["passed"])
        self.assertIn("changed since the baseline", checks(result)["baseline_compatibility"]["message"])

    def test_custom_thresholds(self) -> None:
        strict = Thresholds(max_pass_rate_drop_points=0.0, max_cost_increase_pct=0.0, max_latency_increase_pct=0.0)
        result = evaluate_gate(metrics(pass_rate_pct=95.9999, cost_per_run_usd=1.00001, latency_p95_ms=100.001), baseline_doc(), strict, SUITE)
        failed = [name for name, check in checks(result).items() if not check["passed"]]
        self.assertEqual(failed, ["pass_rate", "cost_per_run", "latency_p95"])

    def test_baseline_health_requires_clean_run(self) -> None:
        self.assertTrue(evaluate_baseline_health(metrics())["passed"])
        self.assertFalse(evaluate_baseline_health(metrics(execution_errors=1))["passed"])
        self.assertFalse(evaluate_baseline_health(metrics(safety_failures=1))["passed"])
        # A pass-rate drop is irrelevant when capturing a baseline.
        self.assertTrue(evaluate_baseline_health(metrics(pass_rate_pct=10.0, cost_per_run_usd=99.0))["passed"])


class BaselineFileTests(unittest.TestCase):
    def test_write_and_load_roundtrip(self) -> None:
        doc = build_baseline_document(metrics(), SUITE, "p", git_sha="abc", git_branch="main", created_at="2027-03-01T00:00:00Z")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "nested" / "baseline.json"
            write_baseline(path, doc)
            loaded = load_baseline(path)
            self.assertEqual(loaded, doc)
            self.assertEqual(loaded["schema_version"], BASELINE_SCHEMA_VERSION)

    def test_missing_or_invalid_baseline(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "missing.json"
            with self.assertRaises(BaselineError):
                load_baseline(path)
            path.write_text("not json", encoding="utf-8")
            with self.assertRaises(BaselineError):
                load_baseline(path)
            path.write_text('{"schema_version": 2, "suite_hash": "x", "metrics": {}}', encoding="utf-8")
            with self.assertRaises(BaselineError):
                load_baseline(path)
            path.write_text('{"schema_version": 1, "suite_hash": "x", "metrics": {}}', encoding="utf-8")
            with self.assertRaises(BaselineError):
                load_baseline(path)


if __name__ == "__main__":
    unittest.main()
