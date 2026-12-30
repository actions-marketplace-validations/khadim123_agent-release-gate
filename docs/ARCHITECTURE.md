# Architecture

Agent Release Gate is a single-process Python CLI. One invocation loads a suite, calls the agent under test, scores each attempt, compares aggregate metrics with a committed baseline, and writes four artifacts: a Markdown summary, a JSON report, SQLite history rows, and an OTLP trace file. A thin composite GitHub Action wraps the CLI.

## 1. Context

```mermaid
flowchart LR
    Dev[Developer opens PR] --> GH[GitHub Actions runner]
    GH -->|validate, run| CLI[argate CLI]
    CLI -->|POST /invoke + traceparent| Agent[Agent under test<br/>any HTTP service]
    CLI -->|POST /chat/completions<br/>only when rules pass| Judge[OpenAI-compatible judge]
    CLI -->|optional POST /v1/traces| OTLP[OTLP/JSON collector]
    CLI --> FS[(Workspace files:<br/>baseline.json, summary.md,<br/>report.json, traces/, history.db)]
    GH -->|one upserted comment| PR[Pull request conversation]
    GH -->|artifact summary + report| Art[Workflow artifacts]
    GH -->|exit code| Req[Required status check]
```

| External dependency | Required | Contract |
| --- | --- | --- |
| Agent endpoint | Yes | `POST` JSON `{input, case_id, attempt}` → JSON with `output`, `tool_calls`, `citations`, optional `usage`, `cost_usd`, `trace_id` (paths remappable) |
| Judge endpoint | Only if any case uses `judge` or `hybrid` mode | OpenAI-compatible `POST /chat/completions`; strict JSON content with one criterion entry per rubric item plus `reason` |
| OTLP collector | No | OTLP/JSON `POST /v1/traces`; failures become warnings |
| SQLite file | Created automatically | Local history and judge cache |

## 2. Components

```mermaid
flowchart TB
    subgraph entry[Entry points]
        CLI[cli.py<br/>argate]
        ACT[action.yml<br/>composite]
        DEMO[examples/restaurant-agent/demo.py]
    end
    subgraph core[release_gate package]
        loader[loader.py<br/>strict config + cases + suite hash]
        models[models.py<br/>dataclasses + public_dict]
        evaluator[evaluator.py<br/>orchestration, snapshots]
        runner[runner.py<br/>AgentClient, normalize_response]
        rules[rules.py<br/>deterministic checks]
        judge[judge.py<br/>JudgeClient, cache, budget, prompt]
        metrics[metrics.py<br/>pass rate, cost, p95]
        gate[gate.py<br/>baseline + 6 checks]
        tracing[tracing.py<br/>Tracer, OTLP/JSON]
        reporting[reporting.py<br/>markdown, console, JSON]
        storage[storage.py<br/>migrations, save_run, JudgeCache]
        jval[judge_validation.py<br/>agreement, kappa]
        httpc[_http.py<br/>pooled httpx clients]
    end
    CLI --> loader --> models
    CLI --> evaluator
    CLI --> gate
    CLI --> reporting
    CLI --> storage
    CLI --> jval --> judge
    evaluator --> runner --> httpc
    evaluator --> rules
    evaluator --> judge --> httpc
    evaluator --> metrics
    evaluator --> gate
    evaluator --> tracing
    judge --> storage
    reporting --> models
    ACT -. runs .-> CLI
    DEMO -. runs .-> CLI
```

| Module | Responsibility | Key invariants |
| --- | --- | --- |
| `cli.py` | Argument parsing, git metadata, artifact persistence, exit codes, `GITHUB_STEP_SUMMARY` append | Exit 0 pass / 1 block or validation failure / 2 config or setup error; artifacts always written for evaluation runs |
| `loader.py` | Parse and strictly validate `gate.yaml` and `cases.yaml`; interpolate `${VAR}` / `${VAR:-default}`; resolve paths relative to the gate file; compute `suite_hash` | Unknown keys rejected; modes validated (`rules` needs a rule and no rubric, `judge` needs a rubric, `hybrid` needs both); judge-using suites need `judge.enabled`, URL and model |
| `models.py` | Dataclasses for config, suite, responses, decisions, checks; `public_dict()` and `strip_url_query()` | Secrets (agent headers, judge `api_key`) and URL userinfo/query never appear in the public dict |
| `runner.py` | `AgentClient` invokes the agent; `normalize_response` maps configurable dotted paths into `AgentResponse` | One pooled HTTP client per run; redirects disabled; timeouts and non-2xx raise `AgentCallError(kind)`; usage aliases accepted; reported `cost_usd` wins over token pricing |
| `rules.py` | Pure rule evaluation over `output`, `tool_calls`, `citations` | Required/forbidden tools by exact name; `max_tool_calls`; citation count and case-insensitive source match; include/exclude substrings after whitespace + case folding |
| `judge.py` | `JudgeClient.evaluate` builds a canonical payload, checks cache, reserves budget, calls the judge, parses and validates JSON, caches the decision | Cache key = SHA-256 of prompt version, model, endpoint (query stripped), pass threshold, rubric, payload; fail-closed on any parse/schema/HTTP/budget error |
| `evaluator.py` | `evaluate_suite`: validate baseline compatibility, execute cases concurrently, aggregate metrics, evaluate gate, snapshot config/baseline, finish trace | Judge is skipped when any rule fails; judge error marks attempt failed; agent/judge clients always closed |
| `metrics.py` | Case majority, metric aggregation, nearest-rank percentile | Strict majority: `passed_attempts * 2 > attempts`; safety failures sum every failed safety attempt; `cost_per_run_usd = agent cost / case count` |
| `gate.py` | Baseline document format, `evaluate_gate`, `evaluate_baseline_health` | Equality at threshold passes; $0 baseline with any spend blocks; suite mismatch blocks; baseline mode checks only integrity + safety |
| `tracing.py` | `Tracer` with root span and per-attempt spans; OTLP/JSON serialization; optional export | `traceparent` continues incoming `TRACEPARENT` or starts a new trace; export errors stored on tracer, never raised |
| `reporting.py` | Markdown summary (`<!-- agent-release-gate -->` marker), console output, atomic file writes | Summary always begins with marker; per-attempt table capped at `reporting.max_table_rows` |
| `storage.py` | `connect()` applies numbered SQL migrations; `save_run()` persists the report; `JudgeCache` get/put | WAL mode, foreign keys ON, idempotent migrations; cache hits increment `hit_count`, failures are never cached |
| `judge_validation.py` | Load JSONL gold rows, run the judge on each, compute agreement, Cohen's κ, confusion matrix | Per-sample errors counted, not hidden; budget-exhausted calls remain errors |

## 3. Run sequence

```mermaid
sequenceDiagram
    autonumber
    participant U as User / CI
    participant C as CLI
    participant L as Loader
    participant E as Evaluator
    participant A as Agent
    participant J as Judge
    participant S as SQLite
    participant T as Tracer

    U->>C: argate run --gate gate.yaml
    C->>L: load_gate_config + load_suite + validate_suite
    L-->>C: config, suite (suite_hash)
    C->>C: load baseline.json
    C->>E: evaluate_suite(config, suite, baseline)
    E->>T: start release_gate.run
    loop each case, repeated attempts (ThreadPoolExecutor)
        E->>T: start agent.attempt span
        E->>A: POST {input, case_id, attempt} + traceparent
        A-->>E: JSON response
        E->>E: normalize, compute tokens/cost/duration
        E->>E: evaluate_rules
        alt all rules pass and case has rubric
            E->>J: evaluate(case, response, rule_checks)
            J->>S: cache lookup (if enabled)
            alt cache miss
                J->>J: reserve worst-case spend
                J->>J: POST /chat/completions
                J->>S: store decision
            end
            J-->>E: decision (passed, score, criteria)
        else rule failed or no rubric
            E->>E: skip judge
        end
        E->>T: end attempt span
    end
    E->>E: case majority + aggregate metrics
    E->>E: evaluate_gate(metrics, baseline, thresholds, suite_hash)
    E->>T: finish → traces/<run_id>.json (+ optional OTLP POST)
    E-->>C: report dict
    C->>C: render Markdown, write summary + JSON
    C->>S: save_run(report)
    C->>U: console summary + exit code
```

`validate` compiles the suite and (optionally) checks baseline presence and suite-hash equality without calling any external service. `baseline` runs the same evaluation in `baseline_mode`: no baseline comparison is made, only `evaluation_integrity` and `safety` are checked, and `baseline.json` is written only if both pass.

## 4. Scoring model

For a case with `R` attempts (1 normally; `repeats` if set; otherwise `runner.unstable_repeats` when `unstable: true`):

- An attempt passes iff the agent call succeeded, every rule passed, and — when a judge ran — the judge decision passed and no judge error occurred. A judge error makes the attempt failed and increments `judge_errors`.
- The case passes iff `passed_attempts * 2 > R` (strict majority). A tie fails.
- `safety_failures` = number of failed attempts across cases with `safety: true`.
- `execution_errors = agent_errors + judge_errors`.
- `pass_rate_pct = passed_cases / total_cases * 100`.
- `cost_per_run_usd = sum(attempt.cost_usd for all cases) / total_cases` (agent cost only; judge cost is `judge_cost_usd`).
- `latency_p95_ms` = nearest-rank 95th percentile of attempt durations (agent call wall time, ms).
- `total_cost_usd` = agent cost across all attempts. Judge spend is reported separately as `judge_cost_usd` and is not part of `total_cost_usd` or `cost_per_run_usd`.

Judge scoring: `score = met_criteria / total_criteria`; the judge passes the attempt when `score >= judge.pass_threshold` (default 1.0, i.e. all criteria). The judge must return exactly one criterion object per rubric line, in order; otherwise it is a `judge_error`.

## 5. Gate rules

| Check | Blocks when | Current / Baseline values shown |
| --- | --- | --- |
| `evaluation_integrity` | `execution_errors > 0` | error counts |
| `safety` | `safety_failures > 0` | failed safety attempts |
| `baseline_compatibility` | `suite_hash != baseline.suite_hash` (or no baseline on `run`) | first 12 hex chars |
| `pass_rate` | `baseline - current > max_pass_rate_drop_points` | percentages and point delta |
| `cost_per_run` | baseline > 0 and `current / baseline - 1 > max_cost_increase_pct / 100`, or baseline = 0 and current > 0 | dollars and percent delta |
| `latency_p95` | baseline > 0 and `current / baseline - 1 > max_latency_increase_pct / 100`, or baseline = 0 and current > 0 | milliseconds and percent delta |

All comparisons allow a `1e-9` epsilon so exact equality at a threshold passes. A baseline document stores only the metrics needed by these checks: `total_cases`, `passed_cases`, `pass_rate_pct`, `total_cost_usd`, `cost_per_run_usd`, `latency_p95_ms`, `safety_failures`, `execution_errors`, `total_attempts`.

## 6. Suite hash and baseline compatibility

`compute_suite_hash` is SHA-256 over the canonical JSON of `{unstable_repeats, cases: [...]}` where each case contributes `id`, `input`, `safety`, `unstable`, `repeats`, `mode`, `expected`, and `rubric`. Display fields (`name`, `tags`) and thresholds/pricing are excluded, so renaming a case does not invalidate the baseline, while editing a rubric, rule, input, or repeat setting does. Intentional suite changes are handled by refreshing the baseline on `main`.

`config_hash` in the report is SHA-256 of `config.public_dict()` (no secrets), useful to detect threshold or pricing drift between runs.

## 7. Trace model

| Span | Kind | Attributes (examples) |
| --- | --- | --- |
| `release_gate.run` (root) | SERVER (1) | `run.id`, `service.version`; at finish: `run.project`, `run.suite_hash`, `run.verdict`, `metrics.*`, `gate.passed` |
| `agent.attempt` (one per attempt) | CLIENT (3) | `case.id`, `case.mode`, `case.safety`, `attempt.number`, `attempt.passed`, `attempt.duration_ms`, `attempt.input_tokens`, `attempt.output_tokens`, `attempt.cost_usd`, `judge.used`, `judge.cached`, `judge.score`, `error.kind`; on agent call failure `error.message` |

- Trace and span ids are 16 and 8 random bytes; an incoming valid `TRACEPARENT` (`00-<trace>-<parent>-<flags>`) is continued as the parent of the root span.
- Each agent request carries `traceparent: 00-<trace_id>-<attempt span_id>-01` so the agent can join the same trace.
- Output is a single `resourceSpans[0].scopeSpans[0].spans` array serialized as OTLP/JSON, written atomically to `<traces_dir>/<run_id>.json` and optionally POSTed to `<otlp_endpoint>/v1/traces`. `OTEL_EXPORTER_OTLP_HEADERS` adds `key=value` headers to the export request only.
- Local write or export failures are recorded as `report.warnings` and on the tracer; they never change the verdict.

## 8. Outputs

| Artifact | Default path | Content |
| --- | --- | --- |
| Markdown summary | `reporting.summary_path` (`release-gate-summary.md`) | Marker comment, verdict, gate-check table with current/baseline/delta/limit, run metrics, failed checks as per-attempt rows (capped at `max_table_rows`, remainder counted in a note), warnings, artifact paths |
| JSON report | `reporting.json_path` (`release-gate-report.json`) | `schema_version`, `tool`, `run` (id, project, timestamps, `suite_hash`, `config_hash`, git metadata, agent URL with query stripped, verdict, exit code, paths), `thresholds`, `metrics`, `baseline` snapshot (null in baseline mode), `gate`, `cases` (attempts, checks, judge decision), `warnings`, and optional `saved_baseline` |
| Baseline | `baseline.path` (`baseline.json`) | `schema_version`, `project`, `suite_hash`, `created_at`, `git_sha`, `git_branch`, `metrics` |
| Trace | `<traces_dir>/<run_id>.json` | OTLP/JSON spans |
| History DB | `storage.database` (`.release-gate/history.db`) | Normalized rows for runs, cases, attempts, checks, judge results, gate checks, judge cache |

## 9. Deployment topology

```mermaid
flowchart LR
    subgraph GitHub[GitHub repository]
        PR[Pull request from same-repo branch] --> WF[.github/workflows/agent-release-gate.yml]
        WF --> Job[ubuntu-latest job<br/>contents: read, pull-requests: write]
        Job --> Action[your-org/agent-release-gate@v0.1.0<br/>composite action]
        Action --> PY[setup-python 3.12]
        Action --> INST[pip install action path]
        INST --> VAL[argate validate]
        VAL --> RUN[argate run]
        RUN --> CMT[upsert_pr_comment.py]
        RUN --> UPL[upload-artifact]
        RUN --> ENF[enforce exit code]
    end
    subgraph Network[Reachable over network]
        AG[Agent production/staging endpoint]
        JG[LLM judge API]
        OT[OTLP collector - optional]
    end
    RUN --> AG
    RUN --> JG
    RUN --> OT
    Fork[PR from a fork] -. skipped by job condition .-> WF
```

- Fork PRs never enter the job. Required-check behaviour for skipped jobs depends on repository settings; adding "Agent Release Gate" as a required check means a skipped fork PR needs a maintainer to re-run the change from a trusted branch after review.
- `scripts/upsert_pr_comment.py` finds an existing bot comment containing `<!-- agent-release-gate -->` and PATCHes it, otherwise creates one. Missing tokens or 401/403/404/422 responses are warnings, not failures. If the marker is found in a non-bot comment the script creates a new comment rather than editing a user's.
- `action.yml` captures the gate exit code with `continue-on-error`, attempts artifact upload and comment upsert whenever the run step produced an exit code (missing files are skipped/ignored), and re-exits with the gate code in the final step (or exits 2 if validation prevented the run from producing a code).

## 10. Key design decisions

| Decision | Alternative considered | Why this choice |
| --- | --- | --- |
| Allow-listed HTTP agent contract with configurable response paths | Framework-specific adapters or OpenTelemetry-only ingestion | Works with any language/framework; path mapping covers nested payloads without a plugin system |
| OpenAI-compatible `/chat/completions` judge | Provider SDKs | One httpx POST, small install, any gateway/proxy works; strict schema validation keeps results auditable |
| Rules first, judge only when rules pass | Always judge | Cheap, deterministic failures short-circuit the expensive call and keep reasons unambiguous |
| Strict-majority repeats only for unstable cases | Run everything 3× | Keeps cost down; `repeats` lets any case opt in |
| SQLite + numbered SQL migrations | JSON files or an ORM | No runtime dependency, transactional, easy to inspect; schema versioning is explicit |
| Own OTLP/JSON serializer | OpenTelemetry SDK | Avoids a heavy dependency tree; payload is standard OTLP so collectors accept it |
| Suite hash over evaluation-relevant fields | Hash the raw files | Comments, ordering of display keys, names and tags must not invalidate the baseline; rubric/rule edits must |
| Baseline saved only from clean runs | Save last run always | Prevents a regressed or broken `main` run from normalizing the failure |
| Fork PRs skipped rather than run without secrets | `pull_request_target` | Never exposes secrets to outside code; the maintainer decides how to evaluate fork changes |
| `argparse` + dataclasses | Click/Typer/pydantic | Zero extra runtime dependencies; explicit validation with readable errors |
| Exit codes 0/1/2 | Boolean success | Distinguishes a blocked gate from a misconfigured workflow in CI logs and tests |
| Judge cost excluded from `cost_per_run` | Include all spend | Keeps the gate metric measuring the agent change itself; judge spend is reported and capped separately |
| Epsilon on threshold comparisons | Raw float compare | `20%` rise computed as `0.20000000000000018` should not block |

## 11. Failure behaviour summary

| Failure | Behaviour |
| --- | --- |
| Agent timeout / connection error / non-2xx / malformed JSON | Attempt failed with `error_kind=agent_error`, judge not called, gate blocks via `evaluation_integrity` |
| Judge timeout / non-2xx / invalid JSON / wrong criteria count / non-boolean `met` | Attempt failed with `error_kind=judge_error`, gate blocks via `evaluation_integrity` |
| Judge spend cap reached | `JudgeBudgetExceeded` → `judge_error`, blocks |
| Missing baseline on `run`, corrupt baseline, schema mismatch | Exit 2 with message; nothing evaluated |
| Suite hash mismatch | `baseline_compatibility` blocks; report still written |
| Trace write/export failure | `report.warnings`, exit code unchanged |
| Missing `usage` in agent or judge response | Recorded with `usage_reported=false` / conservative estimate plus a warning; not a failure |
| GITHUB_STEP_SUMMARY not writable | Warning on stderr; CLI continues |
