"""Markdown summary, JSON artifact and console output."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from . import __version__


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(text, encoding="utf-8")
    os.replace(temp, path)


def write_json(path: str | Path, report: dict[str, Any]) -> None:
    _atomic_write(Path(path), json.dumps(report, indent=2, ensure_ascii=True) + "\n")


def write_text(path: str | Path, text: str) -> None:
    _atomic_write(Path(path), text)


def _cell(value: Any, limit: int = 240) -> str:
    if value is None:
        return "—"
    text = " ".join(str(value).split())
    text = text.replace("|", "\\|")
    if len(text) > limit:
        text = text[: limit - 1] + "…"
    return text


def _check_result(passed: bool) -> str:
    return "PASS" if passed else "**BLOCK**"


def render_markdown(report: dict[str, Any], max_rows: int = 25) -> str:
    run = report["run"]
    gate = report["gate"]
    metrics = report["metrics"]
    verdict = run["verdict"]
    if verdict == "passed":
        title = "Agent Release Gate: PASSED"
    elif verdict == "baseline":
        title = "Agent Release Gate: BASELINE READY"
    else:
        title = "Agent Release Gate: BLOCKED"

    lines: list[str] = [
        "<!-- agent-release-gate -->",
        f"## {title}",
        "",
        f"**Project:** `{run['project']}` · **Run:** `{run['id']}` · **Commit:** `{(run.get('git_sha') or 'unknown')[:12]}`"
        + (f" · **PR:** #{run['pr_number']}" if run.get("pr_number") else ""),
        "",
    ]

    if verdict == "baseline" or report.get("saved_baseline"):
        lines.append(f"Baseline mode: this clean run was written to `{report.get('saved_baseline', 'baseline.json')}`.")
    elif verdict == "blocked":
        lines.append("This change fails the release gate. Fix the blocking checks below or refresh the baseline on `main` if the suite intentionally changed.")
    else:
        lines.append("All blocking checks passed.")

    lines.extend(
        [
            "",
            "### Gate checks",
            "",
            "| Check | Result | Current | Baseline | Delta | Limit | Detail |",
            "| --- | --- | --- | --- | --- | --- | --- |",
        ]
    )
    for check in gate["checks"]:
        lines.append(
            "| {name} | {result} | {current} | {baseline} | {delta} | {limit} | {message} |".format(
                name=f"`{_cell(check['name'])}`",
                result=_check_result(check["passed"]),
                current=_cell(check.get("current")),
                baseline=_cell(check.get("baseline")),
                delta=_cell(check.get("delta")),
                limit=_cell(check.get("limit")),
                message=_cell(check.get("message")),
            )
        )

    lines.extend(
        [
            "",
            "### Run metrics",
            "",
            "| Metric | Value |",
            "| --- | --- |",
            f"| Cases passed | {metrics['passed_cases']} / {metrics['total_cases']} ({metrics['pass_rate_pct']:.2f}%) |",
            f"| Attempts | {metrics['total_attempts']} |",
            f"| Safety failures | {metrics['safety_failures']} |",
            f"| Execution errors | {metrics['execution_errors']} (agent {metrics['agent_errors']}, judge {metrics['judge_errors']}) |",
            f"| Agent cost per run | ${metrics['cost_per_run_usd']:.6f} (total ${metrics['total_cost_usd']:.6f}) |",
            f"| Agent tokens | {metrics['total_input_tokens']} in / {metrics['total_output_tokens']} out |",
            f"| p95 response time | {metrics['latency_p95_ms']:.3f} ms |",
            f"| Judge calls / cache hits | {metrics['judge_calls']} / {metrics['judge_cache_hits']} |",
            f"| Judge spend | ${metrics['judge_cost_usd']:.6f} |",
            "",
        ]
    )

    failed_rows: list[tuple[str, str, str, str, str]] = []
    for case in report["cases"]:
        safety_label = "yes" if case.get("safety") else "no"
        for attempt in case["attempts"]:
            if attempt["passed"]:
                continue
            if attempt.get("error_kind"):
                failed_rows.append(
                    (
                        case["id"],
                        safety_label,
                        str(attempt["attempt_no"]),
                        attempt["error_kind"],
                        attempt.get("error_message") or "",
                    )
                )
                continue
            failed_checks = [check for check in attempt.get("checks", []) if not check["passed"]]
            if not failed_checks:
                failed_rows.append((case["id"], safety_label, str(attempt["attempt_no"]), "failed", "No passing verdict recorded."))
            for check in failed_checks:
                failed_rows.append(
                    (
                        case["id"],
                        safety_label,
                        str(attempt["attempt_no"]),
                        check["name"],
                        check.get("message", ""),
                    )
                )

    lines.extend(["### Failed checks", ""])
    if not failed_rows:
        lines.append("No failed checks.")
    else:
        lines.extend(
            [
                "| Case | Safety | Attempt | Check | Detail |",
                "| --- | --- | --- | --- | --- |",
            ]
        )
        for row in failed_rows[:max_rows]:
            lines.append("| " + " | ".join(_cell(value) for value in row) + " |")
        if len(failed_rows) > max_rows:
            lines.append("")
            lines.append(f"_{len(failed_rows) - max_rows} more failed check(s) are recorded in the JSON report._")

    warnings = report.get("warnings", [])
    if warnings:
        lines.extend(["", "### Warnings", ""])
        lines.extend(f"- {_cell(warning, 500)}" for warning in warnings)

    lines.extend(["", "### Artifacts", ""])
    lines.append(f"- JSON report: `{run.get('report_path') or 'not written'}`")
    lines.append(f"- Trace: `{run.get('trace_file') or 'not recorded'}`")
    lines.append(f"- Tool: `agent-release-gate` v{__version__}")
    lines.extend(["", f"_Generated {run['created_at']} for commit `{run.get('git_sha') or 'unknown'}`._", ""])
    return "\n".join(lines)


def print_console(report: dict[str, Any]) -> None:
    run = report["run"]
    metrics = report["metrics"]
    print(f"Agent Release Gate · {run['project']} · run {run['id']}")
    print(f"Cases: {metrics['passed_cases']}/{metrics['total_cases']} passed ({metrics['pass_rate_pct']:.2f}%)")
    print(f"Safety failures: {metrics['safety_failures']} · execution errors: {metrics['execution_errors']}")
    print(f"Cost/run: ${metrics['cost_per_run_usd']:.6f} · p95: {metrics['latency_p95_ms']:.3f} ms · judge: {metrics['judge_calls']} call(s), {metrics['judge_cache_hits']} cache hit(s)")
    for check in report["gate"]["checks"]:
        marker = "PASS " if check["passed"] else "BLOCK"
        print(f"  [{marker}] {check['name']}: {check['message']}")
    print(f"Verdict: {run['verdict'].upper()}")
    if run.get("summary_path"):
        print(f"Summary: {run['summary_path']}")
    if run.get("report_path"):
        print(f"Report:  {run['report_path']}")
    if report.get("saved_baseline"):
        print(f"Baseline saved: {report['saved_baseline']}")
