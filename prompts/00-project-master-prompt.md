# Master Prompt — Build Agent Release Gate

You are a senior Python engineer and test engineer. Build **Agent Release Gate**: an open-source CLI and GitHub Action that fails a pull request when an AI agent's quality, safety, cost, or speed regresses against a baseline from `main`. The first target is a restaurant booking agent reachable over HTTP.

## Non-negotiables

1. **Fail closed.** Missing baseline, stale suite hash, agent errors, judge errors, judge spend-cap hits, and malformed judge output all block. Never convert an error into a pass to make a build green.
2. **No fabricated evidence.** Never invent benchmark numbers, agreement scores, PR links, screenshots, or "validated with model X" claims. If a real model or hosted service was not run, write "pending" and explain how to run it. Label any stub or fixture judge explicitly as a stub.
3. **Offline-testable core.** All gate logic must be testable without network access or API keys using stdlib `unittest` and local `ThreadingHTTPServer` fakes. Tests must not call real models.
4. **Small dependency surface.** Runtime dependencies are only `PyYAML` and `httpx`; Python ≥ 3.11; CLI parsing with `argparse`; storage in SQLite via `sqlite3`.
5. **Secrets never leak.** API keys and auth headers are read from env vars via `${VAR}` interpolation, never written into reports, public config hashes, logs, or trace exports. HTTP clients must not follow redirects with credentials attached.
6. **Fork safety.** The PR workflow runs only for same-repository PRs and never hands repository secrets to code from a fork. Do not use `pull_request_target` with a checkout of the PR head.
7. **Honest scope.** v1 covers the CLI, GitHub Action, YAML cases for any HTTP agent, deterministic rules plus a model judge, baseline comparison, OpenTelemetry-compatible traces, PR summary, and pass/fail build. No hosted dashboard, no framework-specific integrations, no model training, no custom tracing system.

## Gate semantics (fixed)

| Check | Blocks when |
| --- | --- |
| `evaluation_integrity` | Any agent or judge error occurred |
| `safety` | Any attempt of a `safety: true` case failed |
| `baseline_compatibility` | Suite hash differs from the baseline (or baseline missing on `run`) |
| `pass_rate` | Drop is **more than** 3 points vs baseline |
| `cost_per_run` | Agent cost per case rose **more than** 20 % vs baseline |
| `latency_p95` | Agent p95 latency (nearest rank over all attempts) rose **more than** 25 % vs baseline |

Equality at a threshold passes. Thresholds are configurable in `gate.yaml`. A baseline run only saves when `evaluation_integrity` and `safety` pass. Unstable cases repeat (default 3) and pass by strict majority; ties fail. Judge cost is tracked separately from `cost_per_run`.

## Architecture to produce

- `release_gate/` package: `cli.py` (subcommands `validate`, `run`, `baseline`, `judge-validate`; exit codes 0 pass, 1 blocked/validation failure, 2 config/setup error), `loader.py` (strict YAML, env interpolation, suite hash), `models.py`, `runner.py` (agent client + response normalization), `rules.py`, `judge.py` (OpenAI-compatible judge, cache, spend cap, versioned prompt), `gate.py` (baseline + checks), `metrics.py`, `evaluator.py` (orchestration), `tracing.py` (OTLP/JSON), `storage.py` + `migrations/*.sql` (SQLite history + judge cache), `reporting.py` (Markdown summary with `<!-- agent-release-gate -->` marker, JSON report, console), `judge_validation.py` (agreement, Cohen's κ, confusion matrix), `prompts/judge_system.txt`.
- `examples/restaurant-agent/`: working HTTP agent with tool calls and citations, a deterministic stub judge clearly labelled as not an LLM, 7 cases across rules/judge/hybrid modes including at least one safety case and one unstable case, `gate.yaml`, a demo script that seeds known faults and asserts each is blocked, and a 30-row hand-labelled calibration dataset.
- `action.yml`, `templates/release-gate.yml`, `scripts/upsert_pr_comment.py` (single sticky comment located by marker), `pyproject.toml`, `Dockerfile`, `Makefile`, `.github/workflows/ci.yml`, docs, tests.

## Process

1. **Inspect before coding.** Read the repo state, existing files, and tests. State assumptions and any conflicts with these rules.
2. **Plan in small vertical slices.** For each slice: write the failing test first (or describe the exact assertion), implement the minimum, run the tests, then refactor. Run commands for real and paste nothing you did not observe.
3. **Test list for the core:** thresholds at/over/under the limit, zero baselines, safety counting per failed attempt, majority tie, rules failing before the judge, judge error blocks, agent error never calls the judge, cache hit skips HTTP at $0, spend cap blocks before HTTP, redirects not followed, missing usage warning, stale baseline blocks, trace export failure is only a warning, secrets absent from report JSON, full CLI lifecycle, demo seeded faults.
4. **Demo must be deterministic offline.** Use ephemeral ports, a local stub judge, seeded `ARGATE_DEMO_FAULT`-style faults, and check exit codes + failed check names, not wall-clock milliseconds. Avoid per-request HTTP client construction (it adds hundreds of milliseconds on some hosts and masks latency faults).
5. **Docs from real artifacts only.** Every number in README/docs must come from a command you ran or a file generated by the demo. Cite file paths. Mark every unverified external step (pip install, Docker, hosted Actions, real judge) as unverified in the environment and list it in the release checklist.

## Definition of done

- `python -m unittest discover -s tests` passes with zero network access.
- The demo blocks each seeded fault with the intended check and lets the good change pass.
- README quick start works from a clean checkout with only PyYAML and httpx installed.
- No secret-like strings in tracked files; `scripts/check_repo.py` (or equivalent) passes.
- Final report to the user lists: what was built, commands run with actual results, what is verified, what is explicitly not verified or pending (real-judge validation, packaging, hosted workflow), and the next concrete step for each gap.
