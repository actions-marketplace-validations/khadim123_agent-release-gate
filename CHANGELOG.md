# Changelog

All notable changes to this project are documented here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses [Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.1.0] - 2026-12-27

First working release of the CLI and GitHub Action.

### Added

- `argate validate | run | baseline | judge-validate` CLI (exit codes 0 pass, 1 blocked/validation failure, 2 config/setup error).
- Strict `gate.yaml` loader with `${VAR}` / `${VAR:-default}` interpolation and rejection of unknown keys; public config hash excludes secret values.
- YAML test cases with `rules`, `judge`, and `hybrid` modes, required/forbidden tools, citation count/source checks, case-insensitive include/exclude text checks, max tool calls, and safety flags.
- Strict-majority repetition for unstable cases (`unstable: true`, `repeats`, `runner.unstable_repeats`).
- OpenAI-compatible model judge with strict JSON output, adversarial system prompt, per-run spend cap, and SQLite-backed decision cache.
- Gate checks: `evaluation_integrity`, `safety`, `baseline_compatibility`, `pass_rate`, `cost_per_run`, `latency_p95`.
- Baseline document with suite hash compatibility; stale or missing baselines fail closed.
- JSON report, Markdown summary (with `<!-- agent-release-gate -->` marker), console output, and optional `GITHUB_STEP_SUMMARY` append.
- SQLite history store with numbered migrations (`runs`, `cases`, `attempts`, `judge_results`, `check_results`, `gate_checks`, `judge_cache`).
- OTLP/JSON traces written locally and optionally exported over HTTP; W3C `traceparent` propagation to the agent.
- Composite GitHub Action (`action.yml`), PR comment upsert script, and a copyable consumer workflow (`templates/release-gate.yml`) that skips fork PRs.
- Offline demo: restaurant agent + deterministic stub judge, seven scenarios including five seeded faults.
- `judge-validate` command, Cohen's kappa / agreement / confusion matrix report, and a 30-row calibration dataset builder.
- 117 stdlib `unittest` tests, repository hygiene script, CI workflow, Makefile, Dockerfile.
- Documentation: development plan, architecture, database, GitHub Actions, judge validation, testing, case study, operations, release checklist, and reusable prompts.

### Known gaps

- Real hosted-LLM judge agreement has not been measured yet (tooling + dataset ready; no API key in the build environment).
- `pip install .`, Docker build, and hosted GitHub Actions runs are unverified locally (no setuptools/build backend and no remote).
