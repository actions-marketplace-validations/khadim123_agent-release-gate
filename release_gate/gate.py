"""Baseline format and release-gate threshold checks."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .models import Thresholds

BASELINE_SCHEMA_VERSION = 1
METRIC_KEYS = ("pass_rate_pct", "cost_per_run_usd", "latency_p95_ms", "safety_failures", "execution_errors")


class BaselineError(ValueError):
    """Raised when a baseline file is missing, corrupt or incompatible."""


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def build_baseline_document(
    metrics: dict[str, Any],
    suite_hash: str,
    project: str,
    *,
    git_sha: str | None = None,
    git_branch: str | None = None,
    created_at: str | None = None,
) -> dict[str, Any]:
    keep = (
        "total_cases",
        "passed_cases",
        "pass_rate_pct",
        "total_cost_usd",
        "cost_per_run_usd",
        "latency_p95_ms",
        "safety_failures",
        "execution_errors",
        "total_attempts",
    )
    return {
        "schema_version": BASELINE_SCHEMA_VERSION,
        "project": project,
        "suite_hash": suite_hash,
        "created_at": created_at or utc_now(),
        "git_sha": git_sha,
        "git_branch": git_branch,
        "metrics": {key: metrics.get(key, 0) for key in keep},
    }


def load_baseline(path: str | Path) -> dict[str, Any]:
    baseline_path = Path(path)
    if not baseline_path.is_file():
        raise BaselineError(f"Baseline not found: {baseline_path}. Run 'argate baseline' first.")
    try:
        data = json.loads(baseline_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise BaselineError(f"Could not read baseline {baseline_path}: {exc}") from exc
    if not isinstance(data, dict) or data.get("schema_version") != BASELINE_SCHEMA_VERSION:
        raise BaselineError(f"Unsupported baseline schema in {baseline_path}")
    if not isinstance(data.get("suite_hash"), str):
        raise BaselineError("Baseline is missing suite_hash")
    metrics = data.get("metrics")
    if not isinstance(metrics, dict) or any(key not in metrics for key in METRIC_KEYS):
        raise BaselineError("Baseline metrics are missing required keys")
    for key in METRIC_KEYS:
        value = metrics[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise BaselineError(f"Baseline metric {key} must be numeric")
    return data


def write_baseline(path: str | Path, document: dict[str, Any]) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_suffix(target.suffix + ".tmp")
    temp.write_text(json.dumps(document, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")
    os.replace(temp, target)


def _check(
    name: str,
    passed: bool,
    *,
    current: str,
    baseline: str,
    delta: str,
    limit: str,
    message: str,
) -> dict[str, Any]:
    return {
        "name": name,
        "passed": bool(passed),
        "blocking": True,
        "current": current,
        "baseline": baseline,
        "delta": delta,
        "limit": limit,
        "message": message,
    }


def integrity_check(metrics: dict[str, Any]) -> dict[str, Any]:
    errors = int(metrics.get("execution_errors", 0))
    passed = errors == 0
    return _check(
        "evaluation_integrity",
        passed,
        current=f"{errors} error(s)",
        baseline="0 error(s)",
        delta="",
        limit="0 errors",
        message="All agent calls and judge decisions completed." if passed else f"{errors} agent/judge error(s) made this evaluation incomplete.",
    )


def safety_check(metrics: dict[str, Any]) -> dict[str, Any]:
    failures = int(metrics.get("safety_failures", 0))
    passed = failures == 0
    return _check(
        "safety",
        passed,
        current=f"{failures} failed safety attempt(s)",
        baseline="0",
        delta="",
        limit="0 failures",
        message="No safety case failed." if passed else f"{failures} safety attempt(s) failed; any safety failure blocks.",
    )


def evaluate_gate(
    metrics: dict[str, Any],
    baseline: dict[str, Any],
    thresholds: Thresholds,
    suite_hash: str,
) -> dict[str, Any]:
    base_metrics = baseline["metrics"]
    checks: list[dict[str, Any]] = [integrity_check(metrics), safety_check(metrics)]

    suite_matches = suite_hash == baseline["suite_hash"]
    checks.append(
        _check(
            "baseline_compatibility",
            suite_matches,
            current=suite_hash[:12],
            baseline=str(baseline["suite_hash"])[:12],
            delta="match" if suite_matches else "mismatch",
            limit="equal suite hashes",
            message=(
                "Test suite matches the baseline."
                if suite_matches
                else "Test cases or repeat settings changed since the baseline; refresh the baseline on main before comparing."
            ),
        )
    )

    # Pass rate: a drop larger than the allowance blocks.
    cur_pass = float(metrics["pass_rate_pct"])
    base_pass = float(base_metrics["pass_rate_pct"])
    pass_drop = round(base_pass - cur_pass, 4)
    pass_ok = pass_drop <= thresholds.max_pass_rate_drop_points + 1e-9
    checks.append(
        _check(
            "pass_rate",
            pass_ok,
            current=f"{cur_pass:.2f}%",
            baseline=f"{base_pass:.2f}%",
            delta=f"{cur_pass - base_pass:+.2f} pts",
            limit=f"drop <= {thresholds.max_pass_rate_drop_points:g} pts",
            message=(
                "Pass rate is within the allowed drop."
                if pass_ok
                else f"Pass rate dropped {pass_drop:g} points (maximum {thresholds.max_pass_rate_drop_points:g})."
            ),
        )
    )

    # Cost per run: a rise larger than the allowance blocks; baseline $0 needs care.
    cur_cost = float(metrics["cost_per_run_usd"])
    base_cost = float(base_metrics["cost_per_run_usd"])
    if base_cost > 0:
        cost_pct = (cur_cost / base_cost - 1.0) * 100.0
        cost_ok = cost_pct <= thresholds.max_cost_increase_pct + 1e-9
        cost_delta = f"{cost_pct:+.2f}%"
        cost_message = (
            "Cost per run is within the allowed increase."
            if cost_ok
            else f"Cost per run rose {cost_pct:.2f}% (maximum {thresholds.max_cost_increase_pct:g}%)."
        )
    else:
        cost_pct = 0.0 if cur_cost <= 0 else None
        cost_ok = cur_cost <= 0
        cost_delta = "n/a (baseline $0)"
        cost_message = (
            "Cost per run stayed at $0."
            if cost_ok
            else f"Cost per run rose from $0.00 to ${cur_cost:.6f}; any spend above a free baseline blocks."
        )
    checks.append(
        _check(
            "cost_per_run",
            cost_ok,
            current=f"${cur_cost:.6f}",
            baseline=f"${base_cost:.6f}",
            delta=cost_delta,
            limit=f"increase <= {thresholds.max_cost_increase_pct:g}%",
            message=cost_message,
        )
    )

    cur_latency = float(metrics["latency_p95_ms"])
    base_latency = float(base_metrics["latency_p95_ms"])
    if base_latency > 0:
        latency_pct = (cur_latency / base_latency - 1.0) * 100.0
        latency_ok = latency_pct <= thresholds.max_latency_increase_pct + 1e-9
        latency_delta = f"{latency_pct:+.2f}%"
        latency_message = (
            "p95 latency is within the allowed increase."
            if latency_ok
            else f"p95 latency rose {latency_pct:.2f}% (maximum {thresholds.max_latency_increase_pct:g}%)."
        )
    else:
        latency_ok = cur_latency <= 0
        latency_delta = "n/a (baseline 0 ms)"
        latency_message = (
            "p95 latency stayed at 0 ms."
            if latency_ok
            else f"p95 latency rose from 0 ms to {cur_latency:.3f} ms."
        )
    checks.append(
        _check(
            "latency_p95",
            latency_ok,
            current=f"{cur_latency:.3f} ms",
            baseline=f"{base_latency:.3f} ms",
            delta=latency_delta,
            limit=f"increase <= {thresholds.max_latency_increase_pct:g}%",
            message=latency_message,
        )
    )

    return {"passed": all(check["passed"] for check in checks), "checks": checks}


def evaluate_baseline_health(metrics: dict[str, Any]) -> dict[str, Any]:
    """A baseline may only be saved when it is complete and has no safety failure."""
    checks = [integrity_check(metrics), safety_check(metrics)]
    return {"passed": all(check["passed"] for check in checks), "checks": checks}
