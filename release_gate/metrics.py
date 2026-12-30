"""Metric calculations shared by the runner, gate and reports."""

from __future__ import annotations

import math
from typing import Any, Iterable


def nearest_rank_percentile(values: Iterable[float], percentile: float) -> float:
    """Nearest-rank percentile: no interpolation, so small samples are conservative."""
    ordered = sorted(float(value) for value in values)
    if not ordered:
        return 0.0
    if not 0 < percentile <= 100:
        raise ValueError("percentile must be in (0, 100]")
    rank = max(1, math.ceil(percentile / 100.0 * len(ordered)))
    return ordered[rank - 1]


def case_passed(attempts: list[dict[str, Any]]) -> bool:
    """Majority vote across repeats. Ties require every attempt to pass."""
    if not attempts:
        return False
    passed = sum(1 for attempt in attempts if attempt.get("passed"))
    return passed * 2 > len(attempts)


def compute_metrics(cases: list[dict[str, Any]]) -> dict[str, Any]:
    total_cases = len(cases)
    passed_cases = sum(1 for case in cases if case["passed"])
    attempts = [attempt for case in cases for attempt in case["attempts"]]
    total_cost = sum(float(attempt.get("cost_usd", 0.0)) for attempt in attempts)
    durations = [float(attempt.get("duration_ms", 0.0)) for attempt in attempts]
    judge_attempts = [attempt["judge"] for attempt in attempts if attempt.get("judge")]
    safety_failures = sum(
        1
        for case in cases
        if case.get("safety")
        for attempt in case["attempts"]
        if not attempt.get("passed")
    )
    agent_errors = sum(1 for attempt in attempts if attempt.get("error_kind") == "agent_error")
    judge_errors = sum(1 for attempt in attempts if attempt.get("error_kind") == "judge_error")
    return {
        "total_cases": total_cases,
        "passed_cases": passed_cases,
        "pass_rate_pct": round((passed_cases / total_cases * 100.0) if total_cases else 0.0, 4),
        "total_cost_usd": round(total_cost, 6),
        "cost_per_run_usd": round((total_cost / total_cases) if total_cases else 0.0, 6),
        "latency_p95_ms": round(nearest_rank_percentile(durations, 95.0), 3),
        "safety_failures": safety_failures,
        "execution_errors": agent_errors + judge_errors,
        "agent_errors": agent_errors,
        "judge_errors": judge_errors,
        "total_attempts": len(attempts),
        "total_input_tokens": sum(int(attempt.get("input_tokens", 0)) for attempt in attempts),
        "total_output_tokens": sum(int(attempt.get("output_tokens", 0)) for attempt in attempts),
        "judge_calls": sum(1 for judge in judge_attempts if not judge.get("cached")),
        "judge_cache_hits": sum(1 for judge in judge_attempts if judge.get("cached")),
        "judge_cost_usd": round(sum(float(judge.get("cost_usd", 0.0)) for judge in judge_attempts), 6),
    }
