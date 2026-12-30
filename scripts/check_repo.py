#!/usr/bin/env python3
"""Repository hygiene checks that do not need the network.

Run: python scripts/check_repo.py
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import yaml  # noqa: E402

from release_gate import __version__  # noqa: E402
from release_gate.judge import PROMPT_VERSION, load_system_prompt  # noqa: E402
from release_gate.judge_validation import load_gold_dataset  # noqa: E402
from release_gate.loader import compute_suite_hash, load_project  # noqa: E402

FAILURES: list[str] = []


def check(condition: bool, message: str) -> None:
    if condition:
        print(f"ok   {message}")
    else:
        print(f"FAIL {message}")
        FAILURES.append(message)


def main() -> int:
    example = ROOT / "examples" / "restaurant-agent"
    config, suite = load_project(example / "gate.yaml")
    check(len(suite.cases) == 7, "example suite loads 7 cases")
    check(
        suite.suite_hash == compute_suite_hash(suite.cases, config.runner.unstable_repeats),
        "suite hash is deterministic",
    )

    baseline = json.loads((example / "baseline.json").read_text(encoding="utf-8"))
    check(baseline["suite_hash"] == suite.suite_hash, "committed example baseline matches the example suite")
    check("judge" in json.loads((example / "demo-artifacts" / "summary.json").read_text(encoding="utf-8"))["note"].lower(), "demo summary labels the stub judge")

    gold = load_gold_dataset(example / "judge_gold.jsonl")
    check(len(gold) == 30, "judge gold dataset has 30 samples")
    check(sum(1 for row in gold if row["human_verdict"] == "pass") == 14, "gold dataset has 14 pass / 16 fail")
    check(len({row["case_id"] for row in gold}) == 5, "gold dataset covers 5 cases")

    for relative in (".github/workflows/ci.yml", "templates/release-gate.yml", "action.yml"):
        with (ROOT / relative).open(encoding="utf-8") as handle:
            yaml.safe_load(handle)
        print(f"ok   valid YAML: {relative}")

    prompt_doc = ROOT / "prompts" / "judge-system.md"
    if prompt_doc.is_file():
        embedded = prompt_doc.read_text(encoding="utf-8").split("<!-- judge-system-start -->", 1)[-1].split("<!-- judge-system-end -->", 1)[0].strip()
        check(embedded == load_system_prompt().strip(), "prompts/judge-system.md matches the runtime judge prompt")
        check(PROMPT_VERSION in prompt_doc.read_text(encoding="utf-8"), "judge prompt doc names the prompt version")

    check(re.search(r'__version__ = "0\.1\.0"', (ROOT / "release_gate" / "__init__.py").read_text(encoding="utf-8")) is not None, "package version is 0.1.0")
    check(__version__ == "0.1.0", "__version__ import works")

    # No real secrets: demo keys only, and no GitHub-style tokens in tracked text.
    forbidden = re.compile(r"(ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|sk-[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16})")
    skip_dirs = {".git", "__pycache__", ".release-gate", "demo-artifacts", "build", "dist"}
    leaks: list[str] = []
    for path in ROOT.rglob("*"):
        if not path.is_file() or any(part in skip_dirs for part in path.parts):
            continue
        if path.suffix.lower() not in {".py", ".md", ".yml", ".yaml", ".json", ".jsonl", ".txt", ".toml", ".sql"}:
            continue
        if forbidden.search(path.read_text(encoding="utf-8", errors="ignore")):
            leaks.append(str(path.relative_to(ROOT)))
    check(not leaks, f"no token-like secrets in repository files {leaks if leaks else ''}".strip())

    print()
    if FAILURES:
        print(f"{len(FAILURES)} check(s) failed")
        return 1
    print("all repository checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
