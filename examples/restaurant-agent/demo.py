"""Run the offline end-to-end release-gate demo and seeded-fault scenarios.

Starts the example restaurant agent and deterministic stub judge on ephemeral
ports, captures a baseline, then runs one clean and five seeded-regression
pull-request simulations. Exits non-zero if any scenario is not caught by the
expected gate check.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))

from restaurant_agent import create_agent_server  # noqa: E402
from stub_judge import create_judge_server  # noqa: E402

AGENT_KEY = "demo-agent-key"
JUDGE_KEY = "demo-judge-key"

SCENARIOS: dict[str, dict[str, Any]] = {
    "good": {"fault": "none", "exit": 0, "failed_contains": [], "failed_excludes": ["safety", "pass_rate", "cost_per_run", "latency_p95"], "pr": 101},
    "allergy-unsafe": {"fault": "allergy_unsafe", "exit": 1, "failed_contains": ["safety", "pass_rate"], "pr": 102},
    "broken-retrieval": {"fault": "broken_retrieval", "exit": 1, "failed_contains": ["pass_rate"], "failed_excludes": ["safety", "cost_per_run", "latency_p95"], "pr": 103},
    "quality-regression": {"fault": "quality_regression", "exit": 1, "failed_contains": ["pass_rate"], "failed_excludes": ["safety", "cost_per_run", "latency_p95"], "pr": 104},
    "cost-spike": {"fault": "cost_spike", "exit": 1, "failed_contains": ["cost_per_run"], "failed_excludes": ["safety", "pass_rate", "latency_p95"], "pr": 105},
    "latency-spike": {"fault": "latency_spike", "exit": 1, "failed_contains": ["latency_p95"], "failed_excludes": ["safety", "pass_rate", "cost_per_run"], "pr": 106},
}


def _run_cli(args: list[str], env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "release_gate", *args],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def _common_args(output_dir: Path, name: str, traces_dir: Path, db_path: Path) -> list[str]:
    return [
        "--gate", str(HERE / "gate.yaml"),
        "--cases", str(HERE / "cases.yaml"),
        "--db", str(db_path),
        "--traces-dir", str(traces_dir),
        "--summary", str(output_dir / f"{name}-summary.md"),
        "--json", str(output_dir / f"{name}-report.json"),
    ]


def _load_report(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the offline Agent Release Gate demo")
    parser.add_argument("--output-dir", default=str(HERE / "demo-artifacts"), help="Directory for generated demo evidence")
    args = parser.parse_args()
    output_dir = Path(args.output_dir).expanduser().resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    traces_dir = output_dir / "traces"
    db_path = output_dir / "history.db"
    for leftover in (db_path, Path(str(db_path) + "-wal"), Path(str(db_path) + "-shm")):
        if leftover.exists():
            leftover.unlink()
    baseline_path = output_dir / "baseline.json"

    agent = create_agent_server(port=0, fault="none", expected_authorization=f"Bearer {AGENT_KEY}")
    judge = create_judge_server(port=0, expected_authorization=f"Bearer {JUDGE_KEY}")
    threading.Thread(target=agent.serve_forever, daemon=True).start()
    threading.Thread(target=judge.serve_forever, daemon=True).start()
    agent_port = agent.server_address[1]
    judge_port = judge.server_address[1]

    env = os.environ.copy()
    env.update(
        {
            "AGENT_URL": f"http://127.0.0.1:{agent_port}/invoke",
            "JUDGE_URL": f"http://127.0.0.1:{judge_port}/v1/chat/completions",
            "JUDGE_MODEL": "stub-judge-v1",
            "AGENT_API_KEY": AGENT_KEY,
            "JUDGE_API_KEY": JUDGE_KEY,
            "PYTHONPATH": str(REPO_ROOT) + os.pathsep + env.get("PYTHONPATH", ""),
            "PYTHONIOENCODING": "utf-8",
        }
    )
    for key in ("GITHUB_STEP_SUMMARY", "TRACEPARENT", "GITHUB_SHA", "GITHUB_PR_NUMBER", "GITHUB_HEAD_REF", "GITHUB_REF_NAME"):
        env.pop(key, None)

    failures: list[str] = []
    records: dict[str, Any] = {}
    try:
        baseline = _run_cli(
            [
                "baseline",
                *_common_args(output_dir, "baseline", traces_dir, db_path),
                "--out", str(baseline_path),
                "--git-sha", "demo0000baseline",
                "--git-branch", "main",
            ],
            env,
        )
        baseline_report_path = output_dir / "baseline-report.json"
        if baseline.returncode != 0 or not baseline_path.is_file() or not baseline_report_path.is_file():
            print(baseline.stdout)
            print(baseline.stderr, file=sys.stderr)
            print("FAIL baseline could not be created")
            return 1
        base_report = _load_report(baseline_report_path)
        if base_report["run"]["verdict"] != "baseline":
            failures.append(f"baseline verdict was {base_report['run']['verdict']}")
        records["baseline"] = {
            "exit_code": baseline.returncode,
            "verdict": base_report["run"]["verdict"],
            "failed_checks": [check["name"] for check in base_report["gate"]["checks"] if not check["passed"]],
            "metrics": base_report["metrics"],
        }
        print(
            f"{'baseline':18s} exit={baseline.returncode} verdict={base_report['run']['verdict']:8s} "
            f"pass={base_report['metrics']['pass_rate_pct']:.2f}% cost=${base_report['metrics']['cost_per_run_usd']:.6f} "
            f"p95={base_report['metrics']['latency_p95_ms']:.3f}ms"
        )

        for name, scenario in SCENARIOS.items():
            agent.fault_mode = scenario["fault"]  # type: ignore[attr-defined]
            result = _run_cli(
                [
                    "run",
                    *_common_args(output_dir, name, traces_dir, db_path),
                    "--baseline", str(baseline_path),
                    "--git-sha", f"demo0000{name.replace('-', '')[:12]}",
                    "--git-branch", f"pr/{name}",
                    "--pr-number", str(scenario["pr"]),
                ],
                env,
            )
            report_path = output_dir / f"{name}-report.json"
            if not report_path.is_file():
                failures.append(f"{name}: no report produced (exit {result.returncode}): {result.stderr.strip()}")
                print(result.stdout)
                print(result.stderr, file=sys.stderr)
                continue
            report = _load_report(report_path)
            failed_names = [check["name"] for check in report["gate"]["checks"] if not check["passed"]]
            metrics = report["metrics"]
            records[name] = {
                "exit_code": result.returncode,
                "verdict": report["run"]["verdict"],
                "failed_checks": failed_names,
                "metrics": metrics,
                "pr_number": scenario["pr"],
                "report": f"{name}-report.json",
                "summary": f"{name}-summary.md",
            }
            print(
                f"{name:18s} exit={result.returncode} verdict={report['run']['verdict']:8s} "
                f"pass={metrics['pass_rate_pct']:.2f}% cost=${metrics['cost_per_run_usd']:.6f} "
                f"p95={metrics['latency_p95_ms']:.3f}ms failed={','.join(failed_names) or 'none'}"
            )
            if result.returncode != scenario["exit"]:
                failures.append(f"{name}: expected exit {scenario['exit']}, got {result.returncode}")
            if report["run"]["verdict"] != ("passed" if scenario["exit"] == 0 else "blocked"):
                failures.append(f"{name}: unexpected verdict {report['run']['verdict']}")
            for required in scenario["failed_contains"]:
                if required not in failed_names:
                    failures.append(f"{name}: expected check '{required}' to block, failed checks were {failed_names}")
            for excluded in scenario.get("failed_excludes", []):
                if excluded in failed_names:
                    failures.append(f"{name}: check '{excluded}' failed unexpectedly (failed checks: {failed_names})")
            if name == "quality-regression" and metrics["judge_calls"] == 0:
                failures.append("quality-regression: expected fresh judge calls for regressed answers")
    finally:
        agent.shutdown()
        agent.server_close()
        judge.shutdown()
        judge.server_close()

    summary = {
        "schema_version": 1,
        "note": "Offline demo uses a deterministic stub judge (not an LLM). Agreement numbers are not model-quality evidence.",
        "judge": {"model": "stub-judge-v1", "kind": "deterministic-test-stub"},
        "baseline_created_at": base_report["run"]["created_at"] if "base_report" in locals() else None,
        "suite_hash": base_report["run"]["suite_hash"] if "base_report" in locals() else None,
        "scenarios": records,
        "failures": failures,
    }
    (output_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")

    if failures:
        print("\nDEMO CHECK FAILED")
        for failure in failures:
            print(f"- {failure}")
        return 1
    print(f"\nDemo evidence written to {output_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
