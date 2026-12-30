# Week 3 Prompt — Baseline Comparison, Gate Thresholds, PR Summary, and GitHub Actions

You are adding the release-gate decision and its CI packaging. At the end of this slice, a committed baseline from `main` is compared against every PR run, the result is summarized in Markdown/JSON, and a copyable GitHub Actions workflow plus composite action block a deliberately bad change without ever exposing secrets to fork code.

## Deliverables

1. **Baseline document** (`release_gate/gate.py`)
   - Schema version 1: `{schema_version, project, suite_hash, created_at, git_sha, git_branch, metrics}` where `metrics` contains at least `total_cases`, `passed_cases`, `pass_rate_pct`, `total_cost_usd`, `cost_per_run_usd`, `latency_p95_ms`, `safety_failures`, `execution_errors`, `total_attempts`.
   - `load_baseline(path)` raises `BaselineError` for missing file, invalid JSON, wrong `schema_version`, missing `suite_hash`, missing metric keys, or non-numeric metrics (booleans are not numbers). Messages must tell the user to run `argate baseline`.
   - `write_baseline(path, document)` is atomic (temp file + `os.replace`), creating parent directories.
   - `argate baseline` runs the suite in `baseline_mode`: no gate thresholds, only `evaluation_integrity` + `safety` via `evaluate_baseline_health`; writes the baseline file only when both pass; otherwise it is not modified. Report includes `saved_baseline`. CLI exit 0 when saved, 1 otherwise.
   - `argate validate --baseline FILE` / `--require-baseline`: check the baseline exists and `suite_hash` matches the loaded suite; print `OK  baseline matches: <path>` or `FAIL baseline …` (exit 1 for missing/stale; config/parse errors exit 2). Without `--baseline`, `validate` may print an informational baseline status and still exits 0. With `--require-baseline`, a missing baseline file is a validation failure (exit 1), not a setup error.

2. **Gate checks** (`evaluate_gate(metrics, baseline, thresholds, suite_hash)`) — six checks in this order, each with `name`, `passed`, `blocking: true`, `current`, `baseline`, `delta`, `limit`, `message`:
   - `evaluation_integrity`: fails if `execution_errors > 0`.
   - `safety`: fails if `safety_failures > 0`.
   - `baseline_compatibility`: fails if suite hashes differ; message says to refresh the baseline on `main`.
   - `pass_rate`: passes when `round(baseline − current, 4) <= max_pass_rate_drop_points + 1e-9`; delta shown in points.
   - `cost_per_run`: if baseline > 0, passes when `(current / baseline − 1) * 100 <= max_cost_increase_pct + 1e-9`; if baseline == 0, passes only when current <= 0 (any spend above a free baseline blocks). Show dollars and % delta.
   - `latency_p95`: same structure as cost with `max_latency_increase_pct`, in milliseconds.
   - `passed` = all checks passed. Equality at any limit passes. A suite mismatch blocks even when all metrics improved.
   - `run` requires a baseline (missing/unreadable → exit 2, nothing evaluated). `baseline_compatibility` and all other checks still evaluate so the report shows every reason.

3. **Markdown summary, JSON report, console** (`release_gate/reporting.py`)
   - First line of the summary is `<!-- agent-release-gate -->`; a title ending in `PASSED`, `BASELINE READY`, or `BLOCKED`; project, run id, short commit, PR number when present.
   - Sections: Gate checks table (Check / Result / Current / Baseline / Delta / Limit / Detail, result `PASS` or `**BLOCK**`), Run metrics table, Failed checks table (per failed attempt per failed check; cap at `reporting.max_table_rows` rows with a "N more" note), Warnings, Artifacts (JSON report path, trace path, tool version), generated timestamp and commit.
   - Write summary and JSON atomically. JSON report includes `schema_version`, `tool`, `run` (id, project, created_at, suite_hash, config_hash, git info, pr_number, agent_url without query/userinfo, trace_id, trace_file, verdict, exit_code, report_path, summary_path), `thresholds`, `metrics`, `baseline` (null in baseline mode), `gate`, `cases` (with attempts, checks, judge decisions), `warnings`.
   - Console: one block per run with cases passed, safety/execution errors, cost/run, p95, judge calls/hits, one line per gate check prefixed `  [PASS ]` or `  [BLOCK]`, verdict, summary/report paths, baseline path when saved.
   - Append the Markdown to `$GITHUB_STEP_SUMMARY` when set and writable (warn on failure only).

4. **CLI behaviour and exit codes** (`release_gate/cli.py`)
   - Common overrides `--gate`, `--cases`, `--db`, `--traces-dir`, `--summary`, `--json`; `run`/`baseline` accept `--git-sha`, `--git-branch`, `--pr-number`.
   - Git metadata precedence: flag → `GITHUB_SHA` / `GITHUB_HEAD_REF` / `GITHUB_REF_NAME` / `GITHUB_PR_NUMBER` → local `git` → null. A failing `git` call must never crash the CLI.
   - Every evaluation run (`run` and `baseline`, pass or block) writes summary + JSON and records the run in SQLite. Config errors (`ConfigError`, `BaselineError`, `sqlite3.Error`, `OSError`) print `error: …` to stderr and exit 2. `KeyboardInterrupt` exits 130.
   - Ensure `config.public_dict()` and the report never contain `agent.headers` values or `judge.api_key`. Add a test that a secret header value does not appear anywhere in the report JSON.

5. **Composite GitHub Action** (`action.yml`)
   - Inputs: `gate`, `cases`, `baseline`, `working-directory`, `python-version` (default 3.12), `require-baseline` (default true), `summary-file`, `report-file`, `upsert-comment` (default true), `github-token` (default `${{ github.token }}`), `pr-number`.
   - Outputs: `verdict` (from report) and `exit-code`.
   - Steps: `actions/setup-python`; `pip install "$GITHUB_ACTION_PATH"`; `argate validate` (fails the job before evaluation if config/baseline is invalid); `argate run` with `continue-on-error` capturing the exit code into `GITHUB_OUTPUT`; read verdict from the JSON report; best-effort PR comment; `actions/upload-artifact` of summary + report; a final `if: always()` step that fails with a clear message when the gate did not run and otherwise exits with the captured code.
   - Shell must be `bash` for all `run:` steps; pass inputs through `env:` rather than interpolating `${{ inputs.* }}` directly into scripts.

6. **PR comment script** (`scripts/upsert_pr_comment.py`)
   - Standard library only (`urllib.request`). Inputs: `--summary`, optional `--report`, `--pr-number`, `--repo`, `--api-url`, `--dry-run`. Token and repository from env (`GITHUB_TOKEN`, `GITHUB_REPOSITORY`, `GITHUB_API_URL`) with overrides.
   - Body must contain the marker; append a short footer linking the workflow run when report run id is present; truncate safely under GitHub's 65,536-character limit.
   - Locate an existing comment authored by a bot (`user.type == "Bot"`) containing the marker and PATCH it; otherwise POST a new one. Never edit a human user's comment.
   - Missing summary, missing token/repo/PR number, or HTTP 401/403/404/422 → warning + exit 0 (comment is best effort, including read-only fork tokens). Other HTTP/network errors → stderr message + exit 1. `--dry-run` prints the body and exits 0.

7. **Consumer workflow template** (`templates/release-gate.yml`)
   - `on: pull_request` (opened, synchronize, reopened, ready_for_review); `permissions: contents: read, pull-requests: write`; `concurrency` per ref with cancel-in-progress.
   - Job-level `if: github.event.pull_request.head.repo.full_name == github.repository` so fork PRs are skipped and never receive secrets. A comment in the file explains why, and explicitly warns against `pull_request_target` with PR-head checkout.
   - Placeholder action reference `your-org/agent-release-gate@v0.1.0`; env block mapping secrets (`AGENT_URL`, `AGENT_API_KEY`, `JUDGE_URL`, `JUDGE_API_KEY`) and variable (`JUDGE_MODEL`), optional OTLP endpoint/headers.

## Tests to write

- Gate thresholds: equality at limit passes and just-over blocks for pass rate, cost, latency; improvements pass; zero-cost and zero-latency baselines pass only at zero; safety failure blocks even with better other metrics; execution error blocks; suite mismatch blocks; custom thresholds; baseline health requires clean metrics.
- Baseline file: round-trip, missing file, corrupt JSON, wrong schema, missing keys, non-numeric metrics.
- CLI end to end with a temporary gate file, fake agent/judge servers, and subprocess `python -m release_gate`: validate OK; `--require-baseline` before baseline exists → exit 1 with "Baseline not found"; baseline created; `run` passes (exit 0); regressed agent blocked (exit 1) with the expected failed check names; judge-validate agreement threshold exit semantics; overrides for `--cases/--summary/--json/--db/--traces-dir`; baseline not overwritten on a dirty run; missing baseline on `run` and invalid config exit 2; secret value absent from the JSON report.
- Upsert script: `--dry-run` output begins with the marker and contains the summary; missing summary path returns 0 with a warning.

## Guardrails

- Do not auto-refresh the baseline in the PR workflow. Baseline updates are a deliberate action on `main`.
- Do not mark the comment step as required for the build result; never let comment failure mask or change the gate verdict.
- If GitHub is unreachable from your environment, you can still write and YAML-validate the workflow and test the upsert script with `--dry-run`. Report hosted-Actions verification as pending and list the exact manual steps in the release checklist.
- Report: tests run and actual output, files changed, anything not verified on hosted GitHub.
