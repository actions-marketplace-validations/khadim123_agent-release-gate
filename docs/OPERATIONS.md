# Operations

How to run Agent Release Gate day to day, keep evaluation spend bounded, and diagnose problems.

## Running modes

| Mode | Command | When | Calls agent? | Calls judge? | Writes baseline? |
| --- | --- | --- | --- | --- | --- |
| Config check | `argate validate --gate gate.yaml` | Pre-commit, CI before the gate, after editing YAML | No | No | No |
| Baseline check | `argate validate --gate gate.yaml --require-baseline` | Start of every CI gate job | No | No | No |
| Gate run | `argate run --gate gate.yaml` | Every PR that touches agent, prompts, tools, or models | Yes | Only when rules pass and case has a rubric | No |
| Baseline | `argate baseline --gate gate.yaml` | First setup, and deliberately on `main` after accepted changes | Yes | Yes | Yes, only if no errors/safety failures |
| Judge calibration | `argate judge-validate --gate gate.yaml --dataset gold.jsonl` | Before trusting a judge, and after any judge prompt/model change | No | Yes, one call per unique row | No |

No daemon runs between invocations. All state is files: `gate.yaml`, `cases.yaml`, `baseline.json`, `.release-gate/history.db`, `.release-gate/traces/`, `release-gate-summary.md`, `release-gate-report.json`.

## Environment variables

| Variable | Used by | Notes |
| --- | --- | --- |
| Any `${VAR}` referenced in `gate.yaml` | `loader.py` | Missing variable without `:-default` → exit 2 before any call |
| `GITHUB_SHA`, `GITHUB_HEAD_REF`, `GITHUB_REF_NAME`, `GITHUB_PR_NUMBER` | CLI git metadata | Overridden by `--git-sha`, `--git-branch`, `--pr-number`; falls back to local `git` |
| `GITHUB_STEP_SUMMARY` | CLI | Markdown summary is appended when set and writable |
| `GITHUB_TOKEN`, `GITHUB_REPOSITORY`, `GITHUB_API_URL`, `GITHUB_RUN_ID` | `scripts/upsert_pr_comment.py` | Token needs `pull-requests: write` (or `issues: write`) on the PR repo |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | `gate.yaml` via interpolation | Optional collector base URL; `tracing.otlp_endpoint` in YAML is authoritative once resolved |
| `OTEL_EXPORTER_OTLP_HEADERS` | `tracing.py` | `key=value,key2=value2` headers for OTLP export requests only |
| `TRACEPARENT` | `tracing.py` | Valid `00-<32hex>-<16hex>-<2hex>` continues that trace as parent of `release_gate.run` |
| `ARGATE_DEMO_FAULT` | `examples/restaurant-agent/serve.py` only | Demo fault selection |

Run logs and reports never print the values of `agent.headers` or `judge.api_key`.

## Cost control

Evaluation cost has two parts, both visible in every report:

1. **Agent calls** — `R` attempts per case where `R = 1` (normal), `repeats` if set, or `runner.unstable_repeats` (default 3) for `unstable: true` cases. Cost per attempt = reported `cost_usd` if present, otherwise tokens × `pricing`.
2. **Judge calls** — at most one per passing-rule attempt for `judge`/`hybrid` cases. Defense layers:
   - **Rules first:** failed rules skip the judge entirely (`judge_skipped: true` in the report).
   - **Caching (default on):** key = prompt version, model, endpoint (query stripped), `pass_threshold`, rubric, candidate `{output, tool_calls, citations}`. Repeats of identical attempts, reruns of unchanged suites, and repeated prompts with identical answers are free and make no HTTP call. Failed judge calls are never cached. `judge_calls` and `judge_cache_hits` in every report show how often it worked.
   - **Spend cap:** `judge.max_spend_usd` (per process/run). Before each network call the client reserves the worst-case cost (`estimated prompt tokens × input price + max_output_tokens × output price`); if spent + reserved + worst case would exceed the cap, it raises `budget_exceeded` without making the call. Reservations are released if the call fails. A cap hit is recorded as a judge error, so the gate blocks rather than silently skipping evaluation.
   - **Missing usage:** if a judge gateway omits `usage`, the client charges the conservative estimate (3 characters/token) instead of guessing zero.

Sizing rules of thumb (using your real prices):

- Estimate prompt tokens per judge call as `(system prompt + rubric + candidate JSON) / 3` (upper bound), and set `max_output_tokens` close to the real need (rubric length × ~60 tokens).
- Example: 30 judge cases × 1 attempt, 800 prompt tokens + 250 completion tokens at $0.50 / $2.00 per million → $0.012 + $0.015 = ~$0.027 per run. Repeated unstable cases that produce identical output cost $0 after the first.
- Set `judge.max_spend_usd` to roughly 2–3× the expected run cost so an unexpected rubric explosion or retry storm blocks instead of draining budget.
- To disable caching for a calibration run, set `judge.cache: false` or pass a fresh `--db`; for `judge-validate` prefer a fresh DB over disabling cache when measuring latency.
- The cache lives in `storage.database`. It is safe to delete `judge_cache` rows or the DB at any time.

Spend is visible as `judge_spend_usd` in `judge-validate` reports and `metrics.judge_cost_usd` / `judge_calls` / `judge_cache_hits` in run reports. `cost_per_run_usd` and `total_cost_usd` are agent spend only and deliberately exclude judge spend.

## Interpreting the verdict

Console output ends with each gate check marked `[PASS ]` or `[BLOCK]`, then the verdict. Exit code 0 = pass, 1 = blocked, 2 = configuration/setup error (the gate did not evaluate).

| Blocking check | First things to look at |
| --- | --- |
| `evaluation_integrity` | `execution_errors` split into `agent_errors` and `judge_errors`; find attempts with `error_kind` in the JSON report: `agent_error` → reachability/timeout/auth/response shape; `judge_error` → judge endpoint, model id, key, output schema, or spend cap (`budget_exceeded`) |
| `safety` | Failed attempts on `safety: true` cases; every failed attempt counts, even if the case still passes majority. Treat as a release blocker; fix the agent, do not relax the case |
| `baseline_compatibility` | Intentional suite change → refresh baseline on `main`. Unintentional → someone edited cases/rubric/rules; review that diff |
| `pass_rate` | Failed checks table in the summary: `required_tool:*`, `forbidden_tool:*`, `citation_*`, `must_include:*`, `must_not_include:*`, `max_tool_calls`, or `judge_criterion` rows with the judge's evidence. For an unstable case, a tie (e.g. 1/2) fails |
| `cost_per_run` | Token totals vs pricing; check for prompt bloat, more tool calls, caching changes, longer outputs. If the agent reports `cost_usd`, compare against `pricing` |
| `latency_p95` | Attempt durations; nearest-rank p95 over all attempts. Check for added synchronous calls, cold starts, or a single slow outlier among 9 attempts. For noisy hosts, raise repeats or the latency allowance after observing variation |

A blocked run always writes its report and summary before exiting, and the report's `cases` section is the source of truth for per-attempt evidence.

## Tuning thresholds from observed variation

The defaults (3 points, 20 %, 25 %) are starting points, not universal truths. To tune them:

1. Run the suite on `main` several times (or collect runs via the history DB) with the same commit and no changes.
2. Query the spread of `pass_rate_pct`, `cost_per_run_usd` and `latency_p95_ms` (query examples in `DATABASE.md`).
3. Set allowances comfortably above normal spread so genuine regressions block and noise does not. With N cases, one case is `100/N` points: at 7 cases that is 14.29 points, at 50 cases it is 2 points. If a single failure should always block, mark the case `safety: true` or rely on the separate safety check rather than shrinking the pass-rate allowance.
4. For cost and latency, remember the gate compares *current run* to *baseline file*. If baseline latency was measured on a noisy day, refresh the baseline on a quiet one.
5. Re-run `argate baseline` on `main` after any threshold or pricing change (thresholds do not change the suite hash, but the stored baseline metrics should come from the same conditions).

## Trace operations

- Local trace files are written for every evaluation run when `tracing.enabled` is true (default): `<traces_dir>/<run_id>.json`. One file per run; baseline saves and gate runs both produce one.
- Spans: root `release_gate.run` (kind SERVER) and one `agent.attempt` child per attempt (kind CLIENT), with attributes listed in `ARCHITECTURE.md`. Spans are OTLP/JSON, so they can be POSTed to any OTLP/HTTP JSON collector (Jaeger, Tempo, Collector, vendor gateways) by setting `tracing.otlp_endpoint`.
- Header handling for the collector comes only from `OTEL_EXPORTER_OTLP_HEADERS`; the judge/agent credentials are never added to trace export.
- Agents can join the trace by reading the `traceparent` request header; set `TRACEPARENT` in the gate's environment to continue a CI pipeline trace.
- Failures to write or export traces are report warnings (`warnings[]` in the JSON report and a Warnings section in Markdown). They never change the verdict.
- Trace files contain case ids, timings, token counts, costs and error messages — not full outputs. Report JSON and SQLite do contain outputs; handle them accordingly.

## Upgrading

- Schema changes ship as new numbered files in `release_gate/migrations/`; `connect()` applies them on first use. Back up `.release-gate/history.db` only if history matters to you.
- The baseline schema version is `1`; a baseline with another `schema_version` is rejected with exit 2. Regenerate with `argate baseline`.
- If a new release changes `PROMPT_VERSION`, judge cache keys change automatically; old cache rows stay but are never hit.
- Check `CHANGELOG.md` before upgrading in CI; pin the action to a tag or SHA.

## Backup and reset

| Want to | Do |
| --- | --- |
| Reset judge cache | `DELETE FROM judge_cache;` in `history.db`, or delete `history.db*` when no run is active |
| Start history fresh | Delete `.release-gate/` (DB + traces); baseline file is separate and unaffected |
| Keep artifacts out of git | `.gitignore` already excludes `.release-gate/`, `release-gate-summary.md`, `release-gate-report.json`, `*.db*` |
| Reproduce someone's failure | Take their `gate.yaml`, `cases.yaml`, `baseline.json`, and commit SHA; rerun `argate run --git-sha <sha>` against the same agent and judge configuration |

## Incident checklist: the gate is blocking everything

1. Run `argate validate --gate gate.yaml --require-baseline` — if it fails, it is a config/baseline problem, not an agent regression.
2. If all runs fail `evaluation_integrity`, check judge spend (`budget_exceeded`), judge credentials/endpoint, and agent reachability from the runner.
3. If runs fail `baseline_compatibility` after a merge, refresh the baseline on `main` from the current commit.
4. If `latency_p95` or `cost_per_run` flakes across unrelated PRs, collect a few runs and tune thresholds or repeats; refresh the baseline from a representative run.
5. Do not bypass by lowering `pass_threshold`, deleting failing cases, or marking safety cases non-safety to get a merge through. Fix the agent or refresh the baseline deliberately with reviewer-visible diff.
