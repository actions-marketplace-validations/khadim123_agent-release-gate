"""Command line interface for Agent Release Gate."""

from __future__ import annotations

import argparse
import os
import sqlite3
import subprocess
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .evaluator import evaluate_suite
from .gate import BaselineError, load_baseline, write_baseline, build_baseline_document
from .judge_validation import load_gold_dataset, validate_judge
from .loader import ConfigError, load_gate_config, load_suite, validate_suite
from .models import GateConfig, Suite
from .reporting import print_console, render_markdown, write_json, write_text
from .storage import connect, save_run


def _resolve(path: str | Path) -> Path:
    return Path(path).expanduser().resolve()


def _git(args: list[str]) -> str | None:
    try:
        result = subprocess.run(
            ["git", *args],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    value = result.stdout.strip()
    return value if result.returncode == 0 and value else None


def _git_metadata(ns: argparse.Namespace) -> tuple[str | None, str | None, int | None]:
    sha = getattr(ns, "git_sha", None) or os.environ.get("GITHUB_SHA") or _git(["rev-parse", "HEAD"])
    branch = (
        getattr(ns, "git_branch", None)
        or os.environ.get("GITHUB_HEAD_REF")
        or os.environ.get("GITHUB_REF_NAME")
        or _git(["rev-parse", "--abbrev-ref", "HEAD"])
    )
    pr_number = getattr(ns, "pr_number", None)
    if pr_number is None:
        env_pr = os.environ.get("GITHUB_PR_NUMBER", "").strip()
        if env_pr.isdigit():
            pr_number = int(env_pr)
    return sha, branch, pr_number


def _apply_common_overrides(config: GateConfig, ns: argparse.Namespace) -> None:
    if getattr(ns, "db", None):
        config.storage.database = _resolve(ns.db)
    if getattr(ns, "traces_dir", None):
        config.storage.traces_dir = _resolve(ns.traces_dir)
    if getattr(ns, "cases", None):
        config.cases_file = _resolve(ns.cases)
    if getattr(ns, "summary", None):
        config.reporting.summary_path = _resolve(ns.summary)
    if getattr(ns, "json", None):
        config.reporting.json_path = _resolve(ns.json)


def _load_for_execution(ns: argparse.Namespace) -> tuple[GateConfig, Suite]:
    config = load_gate_config(ns.gate)
    _apply_common_overrides(config, ns)
    suite = load_suite(config.cases_file, unstable_repeats=config.runner.unstable_repeats)
    validate_suite(suite, config)
    return config, suite


def _append_step_summary(markdown: str) -> None:
    target = os.environ.get("GITHUB_STEP_SUMMARY", "").strip()
    if not target:
        return
    try:
        with open(target, "a", encoding="utf-8") as handle:
            handle.write(markdown.rstrip() + "\n")
    except OSError as exc:
        print(f"warning: could not append to GITHUB_STEP_SUMMARY: {exc}", file=sys.stderr)


def _persist_and_present(config: GateConfig, report: dict[str, Any]) -> None:
    json_path = config.reporting.json_path
    summary_path = config.reporting.summary_path
    report["run"]["report_path"] = str(json_path)
    report["run"]["summary_path"] = str(summary_path)
    markdown = render_markdown(report, config.reporting.max_table_rows)
    write_text(summary_path, markdown)
    write_json(json_path, report)
    conn = connect(config.storage.database)
    try:
        save_run(conn, report)
    finally:
        conn.close()
    _append_step_summary(markdown)
    print_console(report)


def command_validate(ns: argparse.Namespace) -> int:
    config = load_gate_config(ns.gate)
    _apply_common_overrides(config, ns)
    suite = load_suite(config.cases_file, unstable_repeats=config.runner.unstable_repeats)
    validate_suite(suite, config)
    modes = {mode: sum(1 for case in suite.cases if case.mode == mode) for mode in ("rules", "judge", "hybrid")}
    safety = sum(1 for case in suite.cases if case.safety)
    unstable = sum(1 for case in suite.cases if case.unstable or (case.repeats or 1) > 1)
    print(f"OK  project={config.project} cases={len(suite.cases)} safety={safety} repeated={unstable}")
    print(f"    modes: rules={modes['rules']} judge={modes['judge']} hybrid={modes['hybrid']}")
    print(f"    suite_hash={suite.suite_hash}")

    check_baseline: Path | None = None
    if ns.baseline:
        check_baseline = _resolve(ns.baseline)
    elif ns.require_baseline:
        check_baseline = config.baseline.path
    if check_baseline is None:
        if config.baseline.path.is_file():
            try:
                baseline = load_baseline(config.baseline.path)
                state = "matches" if baseline["suite_hash"] == suite.suite_hash else "STALE (run will block; refresh baseline on main)"
                print(f"    baseline: {config.baseline.path} ({state})")
            except BaselineError as exc:
                print(f"    baseline: {config.baseline.path} (invalid: {exc})")
        else:
            print(f"    baseline: not found at {config.baseline.path} (run 'argate baseline')")
        return 0

    try:
        baseline = load_baseline(check_baseline)
    except BaselineError as exc:
        print(f"FAIL baseline {check_baseline}: {exc}")
        return 1
    if baseline["suite_hash"] != suite.suite_hash:
        print(f"FAIL baseline suite_hash {baseline['suite_hash']} does not match suite_hash {suite.suite_hash}")
        return 1
    print(f"OK  baseline matches: {check_baseline}")
    return 0


def command_run(ns: argparse.Namespace) -> int:
    config, suite = _load_for_execution(ns)
    if ns.baseline:
        config.baseline.path = _resolve(ns.baseline)
    baseline = load_baseline(config.baseline.path)
    sha, branch, pr_number = _git_metadata(ns)
    report = evaluate_suite(
        config,
        suite,
        baseline=baseline,
        baseline_mode=False,
        git_sha=sha,
        git_branch=branch,
        pr_number=pr_number,
    )
    _persist_and_present(config, report)
    return int(report["run"]["exit_code"])


def command_baseline(ns: argparse.Namespace) -> int:
    config, suite = _load_for_execution(ns)
    target = _resolve(ns.out) if ns.out else config.baseline.path
    sha, branch, pr_number = _git_metadata(ns)
    report = evaluate_suite(
        config,
        suite,
        baseline=None,
        baseline_mode=True,
        git_sha=sha,
        git_branch=branch,
        pr_number=pr_number,
    )
    if report["gate"]["passed"]:
        document = build_baseline_document(
            report["metrics"],
            suite.suite_hash,
            config.project,
            git_sha=sha,
            git_branch=branch,
            created_at=report["run"]["created_at"],
        )
        write_baseline(target, document)
        report["saved_baseline"] = str(target)
    _persist_and_present(config, report)
    return int(report["run"]["exit_code"])


def command_judge_validate(ns: argparse.Namespace) -> int:
    config = load_gate_config(ns.gate)
    if ns.max_spend_usd is not None:
        if ns.max_spend_usd < 0:
            raise ConfigError("--max-spend-usd must be >= 0")
        config.judge.max_spend_usd = ns.max_spend_usd
    if not config.judge.url.startswith(("http://", "https://")) or not config.judge.model:
        raise ConfigError("judge.url and judge.model must be configured for judge validation")
    dataset_path = _resolve(ns.dataset)
    samples = load_gold_dataset(dataset_path)
    report = validate_judge(
        config.judge,
        samples,
        db_path=config.storage.database,
        dataset_label=str(dataset_path),
    )
    report["min_agreement"] = ns.min_agreement
    report["gate_passed"] = (
        report["errors"] == 0
        and report["decided"] > 0
        and (ns.min_agreement is None or report["agreement"] >= ns.min_agreement)
    )
    if ns.out:
        write_json(_resolve(ns.out), report)
    print(
        f"Judge validation · {report['decided']}/{report['samples_total']} decided · "
        f"agreement {report['agreement'] * 100:.2f}% · kappa {report['cohen_kappa']:.3f}"
    )
    cm = report["confusion_matrix"]
    print(
        f"  TP={cm['true_pass']} TN={cm['true_fail']} FP(false pass)={cm['false_pass']} "
        f"FN(false fail)={cm['false_fail']} errors={report['errors']}"
    )
    print(
        f"  judge calls={report['judge_calls_made']} cache hits={report['judge_cache_hits']} "
        f"spend=${report['judge_spend_usd']:.6f}"
    )
    if ns.min_agreement is not None:
        print(f"  minimum agreement: {ns.min_agreement * 100:.2f}% -> {'PASS' if report['gate_passed'] else 'FAIL'}")
    if ns.out:
        print(f"  report: {_resolve(ns.out)}")
    return 0 if report["gate_passed"] else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="argate",
        description="Fail an agent pull request when quality, cost or latency regresses against a baseline.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    def add_common(p: argparse.ArgumentParser) -> None:
        p.add_argument("--gate", default="gate.yaml", help="Path to gate.yaml (default: %(default)s)")
        p.add_argument("--cases", help="Override suite.cases_file")
        p.add_argument("--db", help="Override storage.database")
        p.add_argument("--traces-dir", help="Override storage.traces_dir")
        p.add_argument("--summary", help="Override reporting.summary_path")
        p.add_argument("--json", dest="json", help="Override reporting.json_path")

    validate = sub.add_parser("validate", help="Validate gate configuration and test cases")
    add_common(validate)
    validate.add_argument("--baseline", help="Baseline file to check against the current suite hash")
    validate.add_argument("--require-baseline", action="store_true", help="Fail unless the baseline exists and matches the suite")
    validate.set_defaults(func=command_validate)

    run = sub.add_parser("run", help="Evaluate the agent and enforce the release gate against a baseline")
    add_common(run)
    run.add_argument("--baseline", help="Override baseline.path")
    run.add_argument("--git-sha", help="Override git SHA recorded in the report")
    run.add_argument("--git-branch", help="Override git branch recorded in the report")
    run.add_argument("--pr-number", type=int, help="Override pull request number recorded in the report")
    run.set_defaults(func=command_run)

    baseline = sub.add_parser("baseline", help="Evaluate the agent and save a clean run as the baseline")
    add_common(baseline)
    baseline.add_argument("--out", help="Baseline output path (default: baseline.path)")
    baseline.add_argument("--git-sha", help="Override git SHA recorded in the report")
    baseline.add_argument("--git-branch", help="Override git branch recorded in the report")
    baseline.add_argument("--pr-number", type=int, help="Override pull request number recorded in the report")
    baseline.set_defaults(func=command_baseline)

    judge = sub.add_parser("judge-validate", help="Measure judge agreement against human-labelled answers")
    judge.add_argument("--gate", default="gate.yaml", help="Path to gate.yaml for judge settings")
    judge.add_argument("--dataset", required=True, help="JSONL file of hand-labelled candidate answers")
    judge.add_argument("--out", help="Write the full validation report to this JSON file")
    judge.add_argument("--min-agreement", type=float, help="Fail if agreement (0-1) is below this threshold")
    judge.add_argument("--max-spend-usd", type=float, help="Override judge.max_spend_usd for this validation")
    judge.set_defaults(func=command_judge_validate)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    ns = parser.parse_args(argv)
    if getattr(ns, "min_agreement", None) is not None and not 0 <= ns.min_agreement <= 1:
        parser.error("--min-agreement must be between 0 and 1")
    try:
        return int(ns.func(ns))
    except (ConfigError, BaselineError, sqlite3.Error, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130


def entrypoint() -> None:
    raise SystemExit(main())


if __name__ == "__main__":
    entrypoint()
