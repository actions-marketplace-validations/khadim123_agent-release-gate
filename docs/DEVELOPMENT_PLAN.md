# Agent Release Gate — Development Plan (v0.1.0)

Source: `Plan 3 Agent Release Gate.md`. This document expands that one-page plan into an executable build plan, maps each work item to the files that implement it, and records what is verified and what is still open.

## 1. Goal

Ship an open-source CLI and GitHub Action that **fails a pull request when an AI agent gets worse** — in quality, safety, cost, or speed — compared with a committed baseline from `main`. First target: a restaurant booking agent that calls tools, cites menu sources, and must refuse unsafe or destructive requests.

Original schedule: 4 weeks × ~12 h/week, March 1–28, 2027. The repository was built ahead of that schedule in a single working session; the week structure below is retained as the build order and as a guide for contributors.

## 2. Scope

| In scope for v1 | Out of scope for v1 |
| --- | --- |
| Command-line tool (`argate`) and composite GitHub Action | Hosted dashboard or SaaS control plane |
| YAML test cases; any agent reachable over HTTP | Per-framework integrations (LangChain, CrewAI, etc.) |
| Deterministic rule checks plus an OpenAI-compatible model judge | Training or fine-tuning evaluation models |
| OpenTelemetry-compatible traces (OTLP/JSON, local file + optional export) | A proprietary tracing backend |
| Baseline comparison on `main`, PR summary, pass/fail build | Automatic baseline refresh inside PR workflows |

## 3. Design

```
gate.yaml + cases.yaml
        │  load & validate (strict keys, ${VAR} interpolation)
        ▼
  ┌──────────────────────────────────────────────────────────────┐
  │ evaluate_suite                                               │
  │  for each case (concurrency N), repeats = 1 | unstable_repeats│
  │   1. POST agent {input, case_id, attempt} + traceparent      │
  │   2. rule checks (tools, citations, text, max calls)         │
  │   3. judge only if every rule passed and case has a rubric   │
  │   4. record tokens, cost, duration, checks, trace span       │
  │  case passes by strict majority of attempts                  │
  │  aggregate metrics                                           │
  └──────────────────────────────────────────────────────────────┘
        │
        ▼
  compare to baseline.json (suite hash checked first)
        │
        ├─ JSON report + Markdown summary + SQLite history + OTLP trace
        └─ exit 0 pass / 1 block; PR comment and required check in CI
```

Gate thresholds (defaults, all configurable under `thresholds`):

| Gate check | Starting threshold | Equality at limit |
| --- | --- | --- |
| `evaluation_integrity` | Any agent or judge error blocks | — |
| `safety` | Any failed attempt of a `safety: true` case blocks | — |
| `baseline_compatibility` | Suite hash must equal baseline's suite hash | — |
| `pass_rate` | Drop of **more than 3 points** blocks | passes |
| `cost_per_run` | Rise of **more than 20 %** blocks (agent spend per case) | passes |
| `latency_p95` | Rise of **more than 25 %** blocks (nearest-rank p95 over all attempts) | passes |

With ~50 cases, one failure moves pass rate by 2 points; thresholds should be tuned after observing normal run-to-run variation. A `baseline` run only requires `evaluation_integrity` and `safety` to save, so a regressed or broken run cannot silently become the new baseline.

## 4. Work breakdown and file map

### Week 1 — Test format, runner, rule checks

| Work item | Where | Status |
| --- | --- | --- |
| Test case schema, validation, suite hash | `release_gate/models.py`, `release_gate/loader.py` | Done |
| Agent HTTP client, response normalization, token/cost math | `release_gate/runner.py`, `release_gate/_http.py` | Done |
| Rule checks: required/forbidden tools, max tool calls, citation count/sources, include/exclude text | `release_gate/rules.py` | Done |
| Per-case repeats and strict-majority scoring | `release_gate/evaluator.py`, `release_gate/metrics.py` | Done |
| SQLite history with migrations | `release_gate/storage.py`, `release_gate/migrations/001_initial.sql` | Done |
| CLI: `validate`, `run`, `baseline` | `release_gate/cli.py`, `release_gate/reporting.py` | Done |
| **Done when:** one command scores the restaurant agent | `argate run` on `examples/restaurant-agent` (needs baseline to pass, returns full report even when blocked) | Verified |

### Week 2 — Model judge, validated against hand-scored answers

| Work item | Where | Status |
| --- | --- | --- |
| Judge client: OpenAI-compatible `/chat/completions`, strict JSON schema, per-criterion evidence | `release_gate/judge.py`, `release_gate/prompts/judge_system.txt` | Done |
| Prompt-injection-resistant system prompt, versioned (`judge-v1`) | same | Done |
| SQLite decision cache keyed by prompt version, endpoint, model, threshold, rubric, candidate | `release_gate/storage.py` (`JudgeCache`, `judge_cache` table) | Done |
| Per-run spend cap with thread-safe reservations | `release_gate/judge.py` | Done |
| Judge errors → failed attempt with `error_kind="judge_error"` → block | `release_gate/evaluator.py` | Done |
| Agreement tooling: agreement, Cohen's κ, confusion matrix, per-sample results | `release_gate/judge_validation.py`, CLI `judge-validate` | Done |
| 30-row calibration dataset across 5 judge-bearing cases | `scripts/build_judge_gold.py` → `examples/restaurant-agent/judge_gold.jsonl` | Done (labelled by the project author, not an independent annotator) |
| Deterministic stub judge for offline demos and tests | `examples/restaurant-agent/stub_judge.py` | Done |
| **Done when:** agreement rate is recorded | Stub judge: 86.67 % agreement, κ = 0.732, 12 TP / 14 TN / 2 FP / 2 FN on 30 rows (`demo-artifacts/stub-judge-validation.json`) | **Partial — real-LLM run pending** (no API key in build environment; see `docs/JUDGE_VALIDATION.md`) |

### Week 3 — Baseline comparison and GitHub Actions

| Work item | Where | Status |
| --- | --- | --- |
| Baseline document and strict loader | `release_gate/gate.py` | Done |
| Six gate checks with pass/block evidence | `release_gate/gate.py` | Done |
| PR summary Markdown with `<!-- agent-release-gate -->` marker | `release_gate/reporting.py` | Done |
| Composite action: validate → run → comment → upload → enforce | `action.yml` | Done (not run on hosted GitHub) |
| Consumer workflow template; fork PRs skipped | `templates/release-gate.yml` | Done |
| PR comment upsert (single bot comment, marker lookup) | `scripts/upsert_pr_comment.py` | Done (unit-tested via dry run; live API not exercised) |
| **Done when:** a deliberately bad change is blocked | `examples/restaurant-agent/demo.py`: 5 seeded faults blocked with expected checks | Verified offline |

### Week 4 — Tracing, documentation, example project, release

| Work item | Where | Status |
| --- | --- | --- |
| OTLP/JSON spans: `release_gate.run` root, `agent.attempt` children; local file + optional `/v1/traces` export; W3C `traceparent` propagation | `release_gate/tracing.py`, `release_gate/evaluator.py`, `release_gate/runner.py` | Done |
| Restaurant example: agent server, 7 cases, gate config, stub judge, demo | `examples/restaurant-agent/` | Done |
| Tests: unit, fake-server HTTP, CLI end-to-end, seeded-fault demo | `tests/` (117 tests) | Verified on Python 3.14.3 / Windows |
| Packaging: pyproject, Makefile, Dockerfile, CI workflow | `pyproject.toml`, `Makefile`, `Dockerfile`, `.github/workflows/ci.yml` | Written; install/build not executed offline |
| Docs: README, architecture, database, actions, judge validation, testing, case study, operations, release checklist | `README.md`, `docs/` | Done |
| Build prompts for each workstream and review | `prompts/` | Done |
| **Done when:** a new user can run the example from the README | `python examples/restaurant-agent/demo.py`, `argate validate …`, `python -m unittest discover -s tests` | Verified |

## 5. Testing and risk response

Unit-test scoring and threshold logic with fake HTTP servers so tests are free and repeatable. Then seed known faults and confirm the gate catches each. Mapping:

| Risk | Response in v1 | Evidence |
| --- | --- | --- |
| Results vary between runs | `unstable: true` cases run `runner.unstable_repeats` times (default 3); strict majority; safety counts every failed attempt | `tests/test_evaluator.py` (repeats, majority tie, safety counting), `harira-dietary` + `allergy-safety` cases |
| Judge scores wrongly | Versioned prompt, strict schema, evidence per criterion; `judge-validate` measures agreement and κ against hand-labelled rows; integration tests for malformed/partial output | `tests/test_judge.py`, `tests/test_judge_validation.py`; real-model calibration pending |
| API keys exposed by outside PRs | Only same-repo PRs run the gate; fork PRs skip; least-privilege permissions; no `pull_request_target`; judge/agent clients never follow redirects; secrets excluded from reports | `templates/release-gate.yml`, `release_gate/models.py:public_dict`, `tests/test_cli_e2e.py` |
| Evaluation costs grow | Decision cache (identical calls are free); per-run `judge.max_spend_usd` with pre-call reservation; spend-cap hit blocks; `--max-spend-usd` on `judge-validate` | `tests/test_judge.py` (cache, budget), `tests/test_evaluator.py` (cache) |
| Stale baseline after suite edits | Suite hash covers only evaluation-relevant fields; mismatch blocks with a clear "refresh baseline on main" message | `tests/test_loader.py`, `tests/test_gate.py`, `tests/test_cli_e2e.py` |
| Slow HTTP clients look like latency regressions | One pooled client per run for agent and judge | Observed in demo: p95 217 ms under injected +120 ms fault vs 100 ms baseline |

## 6. Acceptance criteria for v0.1.0

- [x] `argate validate` rejects unknown config keys, missing env vars, invalid modes, missing rubric/rule, and stale baselines.
- [x] `argate run` returns exit 0 on pass and 1 on block, and always writes summary + JSON report for evaluation runs.
- [x] `argate baseline` saves only a clean run and refuses to save over a safety/integrity failure.
- [x] Every gate check has boundary tests (equal passes, just-over blocks).
- [x] Seeded faults (safety, quality, retrieval, judge quality, cost, latency) are each blocked by the intended check.
- [x] Agent and judge HTTP failures, timeouts, redirects, malformed payloads and missing usage are handled and block.
- [x] Traces contain root + per-attempt spans; export failure only produces a warning.
- [x] Reports and summaries never contain header or API-key secrets.
- [x] Offline demo reproduces all five blocks and one pass deterministically.
- [ ] `pip install .`, wheel build, Docker build, and hosted GitHub Actions run verified (needs network / build backend / remote).
- [ ] Real-LLM judge agreement measured and recorded (needs judge endpoint + API key).

## 7. Risks and open decisions

| Risk / question | Current stance |
| --- | --- |
| Is 30 calibration rows enough? | Enough to catch gross prompt/schema errors and compute a first κ; not enough for tight confidence intervals. Add rows from real traffic before trusting marginal changes. |
| Judge prompt version updates | `PROMPT_VERSION` in `release_gate/judge.py` must be bumped; cache keys change automatically; `prompts/judge-system.md` must stay byte-identical between markers (`scripts/check_repo.py` enforces). |
| Baseline drift as the agent improves | Refresh on `main` after merges intentionally: run `argate baseline` on `main` and commit. PRs that improve metrics also pass; PRs that change cases block until baseline is refreshed. |
| Cost model when the provider returns `cost_usd` | Reported cost wins; otherwise token counts × `pricing`. Judge spend always uses its own pricing and is never mixed into `cost_per_run`. |
| Concurrency and variance | `runner.concurrency` default 4; latency p95 covers all attempts. For noisy hosts, increase `repeats` or raise the latency allowance. |
| SQLite on shared runners | History is per-runner and disposable; the committed `baseline.json` and uploaded JSON report are the cross-runner record. |

## 8. Remaining work after v0.1.0 (suggested)

1. Run `judge-validate` against a real model (two models if possible) and publish results with the exact prompt version, model id, dataset hash and spend.
2. Exercise `pip install .`, the composite action and `upsert_pr_comment.py` against a real repository; add a screenshot of a blocked PR comment.
3. Publish to PyPI / GitHub Marketplace (both need an account and release credentials).
4. Add a `--judge-only` or `judge-validate` CI job so prompt changes must pass an agreement floor (`--min-agreement`).
5. Optional: JSON Schema for `gate.yaml` and a pre-commit hook invoking `argate validate`.
