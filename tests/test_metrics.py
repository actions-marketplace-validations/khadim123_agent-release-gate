from __future__ import annotations

import unittest

from release_gate.metrics import case_passed, compute_metrics, nearest_rank_percentile


class MetricsTests(unittest.TestCase):
    def test_nearest_rank_percentile(self) -> None:
        self.assertEqual(nearest_rank_percentile([], 95), 0.0)
        self.assertEqual(nearest_rank_percentile([42.0], 95), 42.0)
        self.assertEqual(nearest_rank_percentile(range(1, 101), 95), 95)
        self.assertEqual(nearest_rank_percentile(range(1, 21), 95), 19)
        self.assertEqual(nearest_rank_percentile(range(1, 11), 95), 10)
        self.assertEqual(nearest_rank_percentile([1, 100, 2, 3], 50), 2)
        with self.assertRaises(ValueError):
            nearest_rank_percentile([1], 0)

    def test_case_majority(self) -> None:
        att = lambda *flags: [{"passed": flag} for flag in flags]
        self.assertTrue(case_passed(att(True)))
        self.assertFalse(case_passed(att(False)))
        self.assertTrue(case_passed(att(True, True, False)))
        self.assertFalse(case_passed(att(True, False, False)))
        self.assertFalse(case_passed(att(True, False)))
        self.assertTrue(case_passed(att(True, True)))
        self.assertFalse(case_passed([]))

    def test_compute_metrics(self) -> None:
        def attempt(passed, ms, cost, *, kind=None, judge=None):
            return {
                "passed": passed,
                "duration_ms": ms,
                "cost_usd": cost,
                "input_tokens": 100,
                "output_tokens": 20,
                "error_kind": kind,
                "judge": judge,
            }

        cases = [
            {
                "passed": True,
                "safety": True,
                "attempts": [
                    attempt(True, 10, 0.001, judge={"cached": False, "cost_usd": 0.002}),
                    attempt(False, 30, 0.002, judge={"cached": True, "cost_usd": 0.0}),
                    attempt(True, 20, 0.003),
                ],
            },
            {"passed": False, "safety": False, "attempts": [attempt(False, 40, 0.004, kind="agent_error")]},
        ]
        metrics = compute_metrics(cases)
        self.assertEqual(metrics["total_cases"], 2)
        self.assertEqual(metrics["passed_cases"], 1)
        self.assertEqual(metrics["pass_rate_pct"], 50.0)
        self.assertAlmostEqual(metrics["total_cost_usd"], 0.010)
        self.assertAlmostEqual(metrics["cost_per_run_usd"], 0.005)
        self.assertEqual(metrics["latency_p95_ms"], 40.0)
        self.assertEqual(metrics["safety_failures"], 1)
        self.assertEqual(metrics["execution_errors"], 1)
        self.assertEqual(metrics["agent_errors"], 1)
        self.assertEqual(metrics["judge_errors"], 0)
        self.assertEqual(metrics["total_attempts"], 4)
        self.assertEqual(metrics["total_input_tokens"], 400)
        self.assertEqual(metrics["judge_calls"], 1)
        self.assertEqual(metrics["judge_cache_hits"], 1)
        self.assertAlmostEqual(metrics["judge_cost_usd"], 0.002)


if __name__ == "__main__":
    unittest.main()
