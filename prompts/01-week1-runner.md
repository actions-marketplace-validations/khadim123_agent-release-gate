# Week 1 Prompt — Suite Format, Runner, Rule Checks, Storage

You are implementing the core evaluation engine for Agent Release Gate. By the end of this slice, one command must load a YAML suite, call the restaurant agent over HTTP, apply deterministic rule checks, and produce an auditable result — with no judge yet.

## Deliverables

1. **Config and case schema** (`release_gate/models.py`, `release_gate/loader.py`)
   - `gate.yaml` sections: `version`, `project`, `suite.cases_file`, `agent` (`url`, `timeout_seconds`, `headers`, `response_paths`), `runner` (`concurrency` 1–32, `unstable_repeats` 1–10), `pricing`, `judge` (may be disabled/empty for a rules-only suite), `thresholds`, `baseline.path`, `storage` (`database`, `traces_dir`), `reporting` (`summary_path`, `json_path`, `max_table_rows`), `tracing`.
   - Strict validation: reject unknown keys at every level, non-HTTP(S) URLs, non-numeric numbers, booleans where numbers are expected, and out-of-range values. Error messages must name the section and key.
   - `${VAR}` and `${VAR:-default}` interpolation from the environment; an unset variable without a default is a config error (exit 2 later).
   - Relative paths resolve from the directory containing `gate.yaml`, not the current working directory.
   - Cases (`cases.yaml`): `version`, non-empty `cases`; each has `id` matching `^[a-z0-9][a-z0-9._-]*$` (unique), non-empty `input`, optional `name`, `safety`, `unstable`, `repeats` (≤ 10), `tags`, `mode` (`rules` | `judge` | `hybrid`, default `rules`), `expected`, `rubric`.
   - Mode rules: `rules` requires at least one rule and forbids a rubric; `judge` requires a non-empty rubric; `hybrid` requires both. Any suite using `judge` or `hybrid` requires `judge.enabled`, `judge.url`, and `judge.model`.
   - `expected` fields: `required_tools`, `forbidden_tools`, `max_tool_calls`, `citations.{required,min_count,required_sources}`, `must_include`, `must_not_include`.
   - `compute_suite_hash(cases, unstable_repeats)`: SHA-256 over canonical JSON of repeat setting plus per-case `id`, `input`, `safety`, `unstable`, `repeats`, `mode`, `expected`, `rubric`. Exclude `name` and `tags`. The hash must change when any evaluation-relevant field changes.

2. **Agent client and normalization** (`release_gate/runner.py`, `release_gate/_http.py`)
   - `POST <agent.url>` JSON `{ "input", "case_id", "attempt" }`, `Content-Type: application/json`, optional `traceparent`, configured headers (default `Accept: application/json`).
   - Disable redirect following so auth headers never reach another host.
   - Map dotted paths: defaults `output`, `tool_calls`, `citations`, `usage`, `cost_usd`, `trace_id`; each overridable under `agent.response_paths`.
   - `usage` accepts `input_tokens` or `prompt_tokens`, `output_tokens` or `completion_tokens`. If `cost_usd` is present and valid, use it; otherwise compute `(in × input_price + out × output_price) / 1_000_000`. Missing usage is recorded with `usage_reported=false` and a report warning; it is not an error.
   - Invalid payload types (non-list tool_calls, non-numeric usage, non-string output) are agent errors. Raise a typed error carrying kind (`timeout`, `connection_error`, `http_error`, `invalid_response`) and elapsed duration.
   - Use one pooled HTTP client per run (cached SSL context), never one per request.

3. **Rule checks** (`release_gate/rules.py`) — pure functions returning per-rule results with name, passed, message:
   - `required_tool:<name>` passes if a tool with that exact name was called.
   - `forbidden_tool:<name>` passes if it was not called.
   - `max_tool_calls` passes if `len(tool_calls) <= limit`.
   - `citation_count` requires `max(min_count, 1 if required else 0)` citations.
   - `citation_source:<src>` matches citation `source` case-insensitively after trimming.
   - `must_include:<text>` / `must_not_include:<text>` are case-insensitive substring checks after collapsing whitespace in both needle and output.

4. **Repeats, metrics, evaluation** (`release_gate/metrics.py`, `release_gate/evaluator.py`)
   - Attempts per case: `repeats` if set, else `unstable_repeats` if `unstable`, else 1.
   - A case passes iff `passed_attempts * 2 > attempts` (strict majority; ties fail).
   - Metrics: `total_cases`, `passed_cases`, `pass_rate_pct`, `total_cost_usd`, `cost_per_run_usd` (sum of attempt agent cost / total cases), `latency_p95_ms` (nearest-rank p95 over all attempt durations), `safety_failures` (count every failed attempt of safety cases), `execution_errors` (`agent_errors + judge_errors`), token totals, `total_attempts`.
   - For Week 1, cases with `judge`/`hybrid` may be marked failed with a "judge not implemented" style error or covered by a placeholder response — but the production path must come in Week 2, so keep the seam (`JudgeClient.evaluate(case, response, rule_checks)`) small.

5. **Storage** (`release_gate/storage.py`, `release_gate/migrations/001_initial.sql`)
   - Numbered `.sql` migrations applied automatically by `connect()`, tracked in `schema_migrations`; foreign keys ON, WAL mode, busy timeout.
   - Tables: `runs`, `cases`, `attempts`, `judge_results`, `check_results`, `gate_checks`, `judge_cache` with the columns and indexes needed for the queries in `docs/DATABASE.md`.
   - `save_run(conn, report)` inserts a whole report in one transaction; rollback on any failure.

6. **CLI skeleton and summary** (`release_gate/cli.py`, `release_gate/reporting.py`)
   - `argate validate --gate …`, `argate run …`, `argate baseline …`; common overrides `--cases`, `--db`, `--traces-dir`, `--summary`, `--json`.
   - `validate` prints project, case count, safety and repeated counts, mode counts, suite hash; exit 0. Config errors exit 2.
   - `run` persists summary Markdown (starting with `<!-- agent-release-gate -->`), JSON report, and DB rows; print console lines with `[PASS ]` / `[BLOCK]`; exit 0/1.

## Tests to write (stdlib `unittest`, fakes in `tests/fakes.py`)

- Loader: defaults, env interpolation, unset var error, unknown top-level and nested keys, invalid URLs/numbers, mode validation, duplicate ids, custom response paths, hash stability and that `name`/`tags` do not affect it while rubric/rule edits do.
- Rules: one test per rule name including absence and case/whitespace normalization.
- Runner: request body/headers, usage aliases, reported cost precedence, missing fields, invalid types, HTTP error kind, timeout, redirect not followed.
- Metrics: majority tie, safety counting, nearest-rank p95 (including small lists).
- Storage: migrations idempotent on reopen, foreign keys enforced, cascade delete.

## Guardrails

- Do not add runtime dependencies beyond PyYAML and httpx.
- Do not catch broad exceptions around evaluation and return a pass.
- Do not sleep in tests longer than needed; use small delays (e.g. 0.3 s timeout vs 2 s server delay) and make fake servers silent on client disconnect.
- Report: files created, tests run and their real output, anything left stubbed (the judge), and what Week 2 must pick up.
