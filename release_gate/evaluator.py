"""Evaluate a suite, apply the release gate and assemble an auditable report."""

from __future__ import annotations

import hashlib
import json
import secrets
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any

from . import __version__
from .gate import evaluate_baseline_health, evaluate_gate
from .judge import JudgeClient, JudgeError
from .metrics import case_passed, compute_metrics, nearest_rank_percentile
from .models import AgentResponse, Case, CheckResult, GateConfig, GateConfig as Settings, Suite, strip_url_query
from .rules import evaluate_rules
from .runner import AgentCallError, AgentClient
from .tracing import Tracer

BASELINE_EXIT_OK = 0


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def make_run_id() -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return f"{stamp}-{secrets.token_hex(3)}"


def config_hash(config: Settings) -> str:
    canonical = json.dumps(config.public_dict(), sort_keys=True, separators=(",", ":"), ensure_ascii=True, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _judge_check_results(judge_dict: dict[str, Any]) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    for index, criterion in enumerate(judge_dict.get("criteria", []), start=1):
        met = bool(criterion.get("met"))
        evidence = str(criterion.get("evidence", "")).strip()
        if met:
            message = evidence or "Criterion met."
        else:
            message = f"Criterion not met: {evidence}" if evidence else "Criterion not met."
        checks.append(
            CheckResult(
                type="judge_criterion",
                name=f"criterion_{index}",
                passed=met,
                message=message,
            ).to_dict()
        )
    return checks


def _attempt_dict(
    *,
    attempt_no: int,
    passed: bool,
    duration_ms: float,
    trace: Tracer,
    span_id: str,
    response: AgentResponse | None = None,
    error_kind: str | None = None,
    error_subtype: str | None = None,
    error_message: str | None = None,
    checks: list[dict[str, Any]] | None = None,
    judge: dict[str, Any] | None = None,
    judge_skipped: bool = False,
) -> dict[str, Any]:
    return {
        "attempt_no": attempt_no,
        "passed": bool(passed),
        "duration_ms": round(float(duration_ms), 3),
        "input_tokens": response.input_tokens if response else 0,
        "output_tokens": response.output_tokens if response else 0,
        "cost_usd": response.cost_usd if response else 0.0,
        "usage_reported": bool(response.usage_reported) if response else False,
        "error_kind": error_kind,
        "error_subtype": error_subtype,
        "error_message": error_message,
        "output": response.output if response else "",
        "tool_calls": response.tool_calls if response else [],
        "citations": response.citations if response else [],
        "trace_id": trace.trace_id,
        "span_id": span_id,
        "judge_skipped": bool(judge_skipped),
        "checks": checks or [],
        "judge": judge,
    }


def evaluate_attempt(
    case: Case,
    attempt_no: int,
    config: GateConfig,
    agent: AgentClient,
    judge: JudgeClient | None,
    tracer: Tracer,
) -> dict[str, Any]:
    need_judge = case.mode in ("judge", "hybrid")
    span = tracer.start_span(
        "agent.attempt",
        parent_span_id=tracer.root.span_id,
        attributes={
            "case.id": case.id,
            "case.mode": case.mode,
            "case.safety": case.safety,
            "attempt.number": attempt_no,
        },
    )
    try:
        response = agent.invoke(case, attempt_no, traceparent=tracer.traceparent(span.span_id))
    except AgentCallError as exc:
        tracer.end_span(
            span,
            attributes={"attempt.passed": False, "attempt.duration_ms": exc.duration_ms, "error.kind": exc.kind, "error.message": str(exc)[:300]},
            error=True,
            message=str(exc),
        )
        return _attempt_dict(
            attempt_no=attempt_no,
            passed=False,
            duration_ms=exc.duration_ms,
            trace=tracer,
            span_id=span.span_id,
            error_kind="agent_error",
            error_subtype=exc.kind,
            error_message=str(exc),
            judge_skipped=need_judge,
        )

    rule_results = evaluate_rules(case, response.output, response.tool_calls, response.citations)
    checks = [check.to_dict() for check in rule_results]
    rules_ok = all(check.passed for check in rule_results)
    passed = rules_ok
    judge_dict: dict[str, Any] | None = None
    judge_skipped = False
    error_kind: str | None = None
    error_subtype: str | None = None
    error_message: str | None = None

    if need_judge:
        if not rules_ok:
            judge_skipped = True
            passed = False
        elif judge is None:
            passed = False
            error_kind = "judge_error"
            error_subtype = "unavailable"
            error_message = "judge client is not available"
        else:
            try:
                decision = judge.evaluate(case, response, rule_results)
            except JudgeError as exc:
                passed = False
                error_kind = "judge_error"
                error_subtype = exc.kind
                error_message = str(exc)
            else:
                judge_dict = decision.to_dict()
                checks.extend(_judge_check_results(judge_dict))
                passed = decision.passed

    failed_messages = [check["message"] for check in checks if not check["passed"]]
    span_error = bool(error_kind) or not passed
    summary = error_message or (failed_messages[0] if failed_messages else "")
    tracer.end_span(
        span,
        attributes={
            "attempt.passed": passed,
            "attempt.duration_ms": response.duration_ms,
            "attempt.input_tokens": response.input_tokens,
            "attempt.output_tokens": response.output_tokens,
            "attempt.cost_usd": response.cost_usd,
            "judge.used": judge_dict is not None,
            "judge.cached": bool(judge_dict and judge_dict.get("cached")),
            "judge.score": judge_dict.get("score") if judge_dict else None,
            "error.kind": error_kind,
        },
        error=span_error,
        message=summary,
    )
    return _attempt_dict(
        attempt_no=attempt_no,
        passed=passed,
        duration_ms=response.duration_ms,
        trace=tracer,
        span_id=span.span_id,
        response=response,
        error_kind=error_kind,
        error_subtype=error_subtype,
        error_message=error_message,
        checks=checks,
        judge=judge_dict,
        judge_skipped=judge_skipped,
    )


def _failure_reasons(attempts: list[dict[str, Any]]) -> list[str]:
    reasons: list[str] = []
    for attempt in attempts:
        if attempt.get("error_kind"):
            if attempt.get("error_message"):
                reasons.append(attempt["error_message"])
            continue
        for check in attempt.get("checks", []):
            if not check.get("passed"):
                reasons.append(f"{check['name']}: {check['message']}")
    # Preserve order, remove duplicates.
    return list(dict.fromkeys(reasons))


def evaluate_case(
    case: Case,
    config: GateConfig,
    agent: AgentClient,
    judge: JudgeClient | None,
    tracer: Tracer,
) -> dict[str, Any]:
    repeats = case.repeats if case.repeats is not None else (config.runner.unstable_repeats if case.unstable else 1)
    attempts = [evaluate_attempt(case, number, config, agent, judge, tracer) for number in range(1, repeats + 1)]
    passed = case_passed(attempts)
    passed_attempts = sum(1 for attempt in attempts if attempt["passed"])
    durations = [attempt["duration_ms"] for attempt in attempts]
    cost = sum(float(attempt["cost_usd"]) for attempt in attempts)
    return {
        "id": case.id,
        "name": case.name,
        "mode": case.mode,
        "safety": case.safety,
        "unstable": case.unstable,
        "repeats": repeats,
        "passed": passed,
        "passed_attempts": passed_attempts,
        "attempts_count": len(attempts),
        "pass_rate_pct": round(passed_attempts / len(attempts) * 100.0, 4),
        "cost_usd": round(cost, 6),
        "latency_p95_ms": round(nearest_rank_percentile(durations, 95.0), 3),
        "failure_reasons": _failure_reasons(attempts),
        "attempts": attempts,
    }


def evaluate_suite(
    config: GateConfig,
    suite: Suite,
    *,
    baseline: dict[str, Any] | None = None,
    baseline_mode: bool = False,
    git_sha: str | None = None,
    git_branch: str | None = None,
    pr_number: int | None = None,
    run_id: str | None = None,
    created_at: str | None = None,
) -> dict[str, Any]:
    run_id = run_id or make_run_id()
    created_at = created_at or utc_now()
    if not baseline_mode and baseline is None:
        raise ValueError("baseline is required for a gate run")

    tracer = Tracer(config.tracing, run_id, config.storage.traces_dir)
    agent = AgentClient(config.agent, config.pricing)
    needs_judge = any(case.mode in ("judge", "hybrid") for case in suite.cases)
    judge = JudgeClient(config.judge, config.storage.database) if (needs_judge and config.judge.enabled) else None

    try:
        def task(case: Case) -> dict[str, Any]:
            return evaluate_case(case, config, agent, judge, tracer)

        if config.runner.concurrency == 1 or len(suite.cases) == 1:
            case_results = [task(case) for case in suite.cases]
        else:
            with ThreadPoolExecutor(max_workers=config.runner.concurrency) as pool:
                case_results = list(pool.map(task, suite.cases))
    finally:
        if judge is not None:
            judge.close()
        agent.close()

    metrics = compute_metrics(case_results)
    if baseline_mode:
        gate = evaluate_baseline_health(metrics)
        verdict = "baseline" if gate["passed"] else "blocked"
    else:
        assert baseline is not None
        gate = evaluate_gate(metrics, baseline, config.thresholds, suite.suite_hash)
        verdict = "passed" if gate["passed"] else "blocked"
    exit_code = 0 if gate["passed"] else 1

    warnings: list[str] = []
    missing_usage = sum(
        1
        for case_result in case_results
        for attempt in case_result["attempts"]
        if attempt["error_kind"] is None and not attempt["usage_reported"]
    )
    if missing_usage:
        warnings.append(f"{missing_usage} agent response(s) omitted usage tokens; their token counts are recorded as 0.")
    if tracer.local_error:
        warnings.append(tracer.local_error)

    tracer.finish(
        attributes={
            "run.project": config.project,
            "run.suite_hash": suite.suite_hash,
            "run.verdict": verdict,
            "metrics.pass_rate_pct": metrics["pass_rate_pct"],
            "metrics.cost_per_run_usd": metrics["cost_per_run_usd"],
            "metrics.latency_p95_ms": metrics["latency_p95_ms"],
            "metrics.safety_failures": metrics["safety_failures"],
            "metrics.execution_errors": metrics["execution_errors"],
            "gate.passed": gate["passed"],
        },
        error=not gate["passed"],
        message="Release gate passed." if gate["passed"] else "Release gate blocked.",
    )
    if tracer.export_error:
        warnings.append(tracer.export_error)

    run = {
        "id": run_id,
        "project": config.project,
        "created_at": created_at,
        "suite_hash": suite.suite_hash,
        "config_hash": config_hash(config),
        "git_sha": git_sha,
        "git_branch": git_branch,
        "pr_number": pr_number,
        "agent_url": strip_url_query(config.agent.url),
        "trace_id": tracer.trace_id,
        "trace_file": str(tracer.local_path) if tracer.local_path else None,
        "verdict": verdict,
        "exit_code": exit_code,
        "report_path": None,
        "summary_path": None,
    }
    return {
        "schema_version": 1,
        "tool": {"name": "agent-release-gate", "version": __version__},
        "run": run,
        "thresholds": {
            "max_pass_rate_drop_points": config.thresholds.max_pass_rate_drop_points,
            "max_cost_increase_pct": config.thresholds.max_cost_increase_pct,
            "max_latency_increase_pct": config.thresholds.max_latency_increase_pct,
        },
        "metrics": metrics,
        "baseline": baseline if not baseline_mode else None,
        "gate": gate,
        "cases": case_results,
        "warnings": warnings,
    }
