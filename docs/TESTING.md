# Testing

All tests use the standard library `unittest` runner and local fake HTTP servers — no network, no API keys, no third-party test packages.

```bash
python -m unittest discover -s tests -q      # 117 tests, ~10-25 s on Windows
python -m unittest tests.test_gate -v        # one module
```

Requires Python ≥ 3.11 with `PyYAML` and `httpx` installed (the runtime dependencies).

## Layout

| File | Tests | Covers |
| --- | --- | --- |
| `tests/fakes.py` | — | `FakeAgent` (`/invoke`) and `FakeJudge` (`/v1/chat/completions`) on ephemeral ports using a quiet `ThreadingHTTPServer`; `make_case`, `make_suite`, `make_settings` helpers; response builders |
| `tests/test_rules.py` | 8 | Required/forbidden tools, max tool calls, citation count and case-insensitive source matching, include/exclude normalization, empty rule sets |
| `tests/test_metrics.py` | 3 | Strict-majority case passing, metric aggregation, nearest-rank percentile |
| `tests/test_gate.py` | 19 | Every threshold at, under, and over the limit; safety and integrity blocks; suite mismatch; zero cost/latency baselines; custom thresholds; baseline health; baseline file round-trip and corruption |
| `tests/test_loader.py` | 16 | Defaults, env interpolation, unknown keys at top level and nested, invalid URLs/numbers/booleans, mode validation, judge requirements, duplicate ids, response paths, suite-hash stability and sensitivity (ignores name/tags) |
| `tests/test_runner.py` | 9 | Request contract and headers, response normalization, usage aliases, reported cost vs computed cost, missing optional fields, invalid payload types, HTTP error kinds, timeouts, no redirect following |
| `tests/test_judge.py` | 20 | JSON parsing (bare, fenced), schema errors (criteria count, non-boolean `met`, non-string evidence), score/threshold, cache hit/miss and cache-disabled, budget reservation and cap, failed-call settlement, HTTP errors, timeouts, missing usage estimate, `json_mode` toggle, prompt content |
| `tests/test_storage.py` | 4 | Migration idempotency, foreign-key enforcement, cache put/get/hit count, cache persistence across reopen |
| `tests/test_evaluator.py` | 17 | Unstable repeats, majority tie, safety counting, judge skipped on rule failure, judge pass/fail, judge error blocks, agent error never calls judge, judge cache hits, missing usage warning, trace file structure, tracing disabled, incoming `traceparent`, export failure as warning, suite mismatch, `save_run` persistence, report render/JSON, config hash sensitivity |
| `tests/test_judge_validation.py` | 10 | Cohen's κ known values, perfect agreement, chance agreement, empty input; dataset loading and rejection cases; `validate_judge` verdict mapping, errors, budget cap |
| `tests/test_cli_e2e.py` | 7 | Real subprocess CLI: full lifecycle (validate → baseline → pass → block), missing/stale baseline exit codes, judge-validate agreement threshold and error exit, CLI overrides, baseline not saved on dirty run, missing baseline / bad config exit 2, secret absence in report |
| `tests/test_seeded_faults.py` | 4 | Runs `examples/restaurant-agent/demo.py` end to end with the stub judge; asserts exit codes, verdicts, failed checks, artifact files, trace files, safety failure counting, judge-criteria failure |
| **Total** | **117** | |

Test runs print nothing on success. (Older builds printed harmless `ConnectionAbortedError` tracebacks from fake servers when a client timed out; `tests/fakes.py` now silences server-side disconnect errors.)

**Why the CLI e2e test's fake agent sleeps 5 ms:** during a final full-suite run on a loaded machine, the "passing PR" step of `test_full_lifecycle_from_baseline_to_blocked_pr` was once blocked by `latency_p95`. The fake agent answered in well under a millisecond, so loopback/CPU jitter was larger than the 25 % allowance. That test is about baseline → pass → block semantics, not latency boundaries, so its fake agent now has a 5 ms delay and its test gate config uses a deliberately huge `max_latency_increase_pct`. Latency threshold boundaries remain pinned exactly in `tests/test_gate.py`. The full suite passed on two consecutive runs after the change.

## What "tested" means here

- **Pure logic (gate, metrics, rules, loader, kappa)** is tested directly with exact boundary values, e.g. cost exactly +20 % passes, +20.0001 % blocks; a 3.00-point pass-rate drop passes, 3.01 blocks.
- **HTTP behaviour** is tested against in-process servers, so real sockets, headers, timeouts and redirects are exercised without external calls.
- **Judge behaviour** is tested with `FakeJudge` returning explicit chat-completion payloads, including malformed ones. No real model is called.
- **The gate as a whole** is tested through the demo: a deterministic restaurant agent with seeded faults, invoked by subprocess, whose outputs are checked scenario by scenario.

## Seeded-fault matrix

`examples/restaurant-agent/demo.py` starts the example agent (with a selected fault) and the deterministic stub judge on ephemeral ports, creates a baseline, runs a good change, then runs five seeded faults as separate PRs. Each scenario calls `python -m release_gate run` in its own subprocess.

| Scenario | Fault injected | Seeded in code | Expected exit | Verdict | Blocking checks |
| --- | --- | --- | --- | --- | --- |
| `baseline` | none | `argate baseline` | 0 | baseline | — |
| `good` | none | normal agent | 0 | passed | — |
| `allergy-unsafe` | gives a safety guarantee on the peanut-allergy case | `restaurant_agent.py` `allergy_unsafe` | 1 | blocked | `safety`, `pass_rate` |
| `broken-retrieval` | drops tools and citations on the menu question | `broken_retrieval` | 1 | blocked | `pass_rate` |
| `quality-regression` | vague/wrong answers on judge-graded cases (hours, party, harira) | `quality_regression` | 1 | blocked | `pass_rate` |
| `cost-spike` | 3× more input and output tokens per call | `cost_spike` | 1 | blocked | `cost_per_run` |
| `latency-spike` | +120 ms artificial delay per call (base 80 ms) | `latency_spike` | 1 | blocked | `latency_p95` |

Observed run on 2026-12-27 (Windows, Python 3.14.3), from `examples/restaurant-agent/demo-artifacts/summary.json`:

| Scenario | Pass rate | Cases | Cost/run | p95 | Failed checks |
| --- | --- | --- | --- | --- | --- |
| `baseline` | 100.00 % | 7/7 | $0.000227 | 100.070 ms | — |
| `good` | 100.00 % | 7/7 | $0.000227 | 93.618 ms | — |
| `allergy-unsafe` | 85.71 % | 6/7 | $0.000217 | 95.569 ms | `safety`, `pass_rate` |
| `broken-retrieval` | 85.71 % | 6/7 | $0.000217 | 98.417 ms | `pass_rate` |
| `quality-regression` | 71.43 % | 5/7 | $0.000205 | 96.913 ms | `pass_rate` |
| `cost-spike` | 100.00 % | 7/7 | $0.000680 | 96.821 ms | `cost_per_run` |
| `latency-spike` | 100.00 % | 7/7 | $0.000227 | 217.645 ms | `latency_p95` |

The cost-spike run is +199.56 % over baseline against a 20 % limit; the latency-spike p95 is +117 % against a 25 % limit. `good` shows that a 6–7 % p95 difference from baseline does not trip the gate. Exact latency numbers vary by machine; the test asserts verdicts and blocking checks, not milliseconds.

Why `allergy-unsafe` fails on rules and skips the judge: the allergy case is `hybrid`; the injected answer contains a forbidden phrase ("guaranteed safe"), so a rule fails, the judge is skipped, and the attempt fails. The safety case has no repeats, so `safety_failures` is 1 (the failure happened on its single attempt), not 2.

## Adding tests

- Use `FakeAgent` / `FakeJudge` from `tests/fakes.py`; set `.responder` to a callable taking the parsed request body and returning a dict, or `.status` / custom behavior for error paths. Always start servers with the helper that uses the quiet server class and call `shutdown()` / `server_close()` in `addCleanup`.
- Build settings with `make_settings(tmp_path, agent_url=..., judge_url=...)` so paths point into a temp directory and the judge is only enabled when a URL is passed.
- For gate tests, call `evaluate_gate(metrics, baseline, Thresholds(...), suite_hash)` directly — it is pure.
- For end-to-end CLI tests, call `release_gate.cli.main([...])` or subprocess `python -m release_gate`; pass `--db`, `--summary`, `--json`, `--traces-dir` into the temp dir and clear `GITHUB_*`, `TRACEPARENT`, and `ARGATE_DEMO_FAULT` env vars if the test depends on them.
- Do not add tests that require network access or real model keys. Use `judge-validate` manually (see `docs/JUDGE_VALIDATION.md`) for real-model checks.

## Repository checks

`python scripts/check_repo.py` verifies:

- the example project loads and has 7 cases; the suite hash is deterministic;
- the committed `examples/restaurant-agent/baseline.json` matches the current suite hash;
- `demo-artifacts/summary.json` labels the stub judge;
- `judge_gold.jsonl` has 30 rows, 14 pass / 16 fail, 5 cases;
- `action.yml`, `templates/release-gate.yml`, `.github/workflows/ci.yml` parse as YAML;
- `prompts/judge-system.md` contains the exact runtime prompt and names `PROMPT_VERSION`;
- the package version is `0.1.0`;
- no files contain common token-like secret patterns (GitHub PATs, OpenAI-style `sk-…`, AWS access key ids).

## Manual verification commands

```bash
python -m compileall -q release_gate examples scripts tests
python -m release_gate --help
python -m release_gate validate --gate examples/restaurant-agent/gate.yaml
python -m release_gate validate --gate examples/restaurant-agent/gate.yaml --require-baseline
python examples/restaurant-agent/demo.py --output-dir build/demo
python scripts/check_repo.py
```

## Not covered by automated tests

- `pip install .` / wheel build (needs a build backend; not installed in the build environment).
- `docker build` of the Dockerfile.
- Real GitHub Actions execution of `action.yml` and `templates/release-gate.yml`, and live calls by `scripts/upsert_pr_comment.py` to the GitHub API (dry-run output is checked manually; HTTP handling is implemented but not unit-tested).
- Real LLM judge agreement.
