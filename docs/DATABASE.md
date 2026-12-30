# Database

Agent Release Gate stores run history and the judge decision cache in a single SQLite file (default `.release-gate/history.db`, configurable via `storage.database`). The file is disposable local state: the committed `baseline.json` and the uploaded JSON report are the durable record. Deleting the database loses history and cache hits, nothing else.

## Connection and migrations

`release_gate.storage.connect(db_path)`:

1. Creates parent directories and opens the file with `timeout=15.0`.
2. Sets `PRAGMA foreign_keys = ON` and `PRAGMA busy_timeout = 5000` on every connection, and `PRAGMA journal_mode = WAL` where supported.
3. Creates `schema_migrations` if missing, then applies every `release_gate/migrations/NNN_name.sql` whose numeric prefix is not yet recorded, in ascending order. Each migration runs in `executescript` and is recorded with name and UTC timestamp.

Current migrations:

| Version | File | Contents |
| --- | --- | --- |
| 1 | `001_initial.sql` | All tables and indexes below |

Rules for new migrations: never edit an applied file; add `002_<description>.sql`; keep each migration safe on an existing database (`CREATE TABLE IF NOT EXISTS`, additive `ALTER TABLE`). The CLI always opens the DB through `connect()`, so pending migrations are applied automatically on the next command.

`JudgeCache` opens its own connection with `check_same_thread=False` and a `threading.Lock`, because concurrent case tasks share one `JudgeClient` per run.

## Schema

```mermaid
erDiagram
    runs ||--o{ cases : "has"
    runs ||--o{ gate_checks : "has"
    cases ||--o{ attempts : "has"
    attempts ||--o{ check_results : "has"
    attempts ||--o| judge_results : "has at most one"
    judge_cache {
        TEXT cache_key PK
        TEXT model
        TEXT created_at
        TEXT verdict
        REAL score
        TEXT payload_json
        INTEGER hit_count
    }
    runs {
        TEXT id PK
        TEXT project
        TEXT created_at
        TEXT suite_hash
        TEXT config_hash
        TEXT agent_url
        TEXT git_sha
        TEXT git_branch
        INTEGER pr_number
        TEXT trace_id
        TEXT verdict "passed|blocked|baseline"
        INTEGER exit_code
        TEXT metrics_json
        TEXT baseline_json
        TEXT thresholds_json
        TEXT report_path
        TEXT summary_path
        TEXT trace_file
        TEXT tool_version
    }
    cases {
        INTEGER id PK
        TEXT run_id FK
        TEXT case_key
        TEXT name
        TEXT mode
        INTEGER safety
        INTEGER unstable
        INTEGER repeats
        INTEGER passed
        INTEGER passed_attempts
        INTEGER attempts_count
        REAL pass_rate_pct
        REAL cost_usd
        REAL latency_p95_ms
        TEXT failure_reasons_json
    }
    attempts {
        INTEGER id PK
        INTEGER case_id FK
        INTEGER attempt_no
        INTEGER passed
        REAL duration_ms
        INTEGER input_tokens
        INTEGER output_tokens
        REAL cost_usd
        TEXT error_kind
        TEXT error_subtype
        TEXT error_message
        TEXT output_text
        TEXT tool_calls_json
        TEXT citations_json
        TEXT trace_id
        TEXT span_id
        INTEGER judge_skipped
    }
    check_results {
        INTEGER id PK
        INTEGER attempt_id FK
        TEXT check_type "rule|judge_criterion"
        TEXT name
        INTEGER passed
        TEXT message
    }
    judge_results {
        INTEGER id PK
        INTEGER attempt_id FK
        TEXT model
        TEXT cache_key
        INTEGER cached
        TEXT verdict
        REAL score
        TEXT reason
        TEXT criteria_json
        INTEGER prompt_tokens
        INTEGER completion_tokens
        REAL cost_usd
    }
    gate_checks {
        INTEGER id PK
        TEXT run_id FK
        INTEGER position
        TEXT name
        INTEGER passed
        INTEGER blocking
        TEXT current_value
        TEXT baseline_value
        TEXT delta_value
        TEXT limit_value
        TEXT message
    }
```

`judge_cache` is intentionally not linked by foreign key to `judge_results`: cached decisions outlive the runs that created them, and a cache hit produces a `judge_results` row with `cached=1` and `cost_usd=0` without a new cache row.

### Constraints and indexes

- `runs.verdict` is checked against `passed | blocked | baseline`.
- `cases` has `UNIQUE (run_id, case_key)`; `attempts` has `UNIQUE (case_id, attempt_no)`.
- Every child table uses `ON DELETE CASCADE`; deleting a row from `runs` removes its cases, attempts, checks, judge results, and gate checks. `judge_cache` rows are independent.
- `check_results.check_type` is checked against `rule | judge_criterion`.
- Indexes: `idx_runs_created_at`, `idx_runs_project`, `idx_cases_run`, `idx_attempts_case`, `idx_checks_attempt`, `idx_judge_results_attempt`, `idx_gate_checks_run`, `idx_judge_results_cache_key`.

`save_run(conn, report)` inserts the entire report inside one `BEGIN IMMEDIATE` transaction and rolls back on any error, so a run is either fully recorded or absent.

### What is stored where

| Report field | Table / column |
| --- | --- |
| `run.*` | `runs` (`id`, `project`, `created_at`, `suite_hash`, `config_hash`, `agent_url` query-stripped, git fields, `trace_id`, `verdict`, `exit_code`, paths, `tool_version`) |
| `metrics`, `baseline`, `thresholds` | `runs.metrics_json`, `runs.baseline_json` (null in baseline mode), `runs.thresholds_json` |
| `gate.checks[]` | `gate_checks` with `position` preserving order |
| `cases[]` | `cases` (one row per case; `passed` is the majority result) |
| `cases[].attempts[]` | `attempts` (one row per attempt, including raw `output_text`, `tool_calls_json`, `citations_json`, error fields, judge-skip flag) |
| `attempts[].checks[]` | `check_results` (`rule` and `judge_criterion`) |
| `attempts[].judge` | `judge_results` (criteria JSON, score, verdict, cache key, token counts, cost) |

## Retention and privacy

- The database stores **full agent outputs, tool calls and judge reasoning**. Treat it like logs: add `.release-gate/` to `.gitignore` (already done in this repo), set artifact retention deliberately, and avoid uploading the DB from private repositories.
- `judge_cache` can grow with unique rubric × answer combinations. It is safe to delete at any time; the next run simply makes fresh judge calls.
- Suggested retention: keep the last 90 days of runs for trend analysis, or keep only the latest run per branch. Example:

  ```sql
  DELETE FROM runs WHERE created_at < strftime('%Y-%m-%dT%H:%M:%SZ', 'now', '-90 days');
  VACUUM;
  ```

- SQLite file size stays small (a run with 10 cases and 15 attempts is a few tens of KiB). WAL creates `history.db-wal` and `history.db-shm` beside the file while connections are open; both are ignored by git.

## Useful queries

Recent runs for a project with their verdicts:

```sql
SELECT id, created_at, git_branch, git_sha, pr_number, verdict, exit_code
FROM runs
WHERE project = 'restaurant-agent'
ORDER BY created_at DESC
LIMIT 20;
```

Pass rate, cost and p95 over time (for tuning thresholds from observed variation):

```sql
SELECT created_at, verdict,
       json_extract(metrics_json, '$.pass_rate_pct')   AS pass_rate_pct,
       json_extract(metrics_json, '$.cost_per_run_usd') AS cost_per_run,
       json_extract(metrics_json, '$.latency_p95_ms')   AS p95_ms
FROM runs
WHERE project = 'restaurant-agent' AND verdict != 'baseline'
ORDER BY created_at;
```

Blocking checks per run:

```sql
SELECT r.id, r.created_at, g.name, g.current_value, g.baseline_value, g.message
FROM runs r
JOIN gate_checks g ON g.run_id = r.id
WHERE g.passed = 0
ORDER BY r.created_at DESC;
```

Failing attempts with their checks for the latest run:

```sql
SELECT c.case_key, a.attempt_no, a.error_kind, k.name AS check_name, k.message
FROM runs r
JOIN cases c ON c.run_id = r.id
JOIN attempts a ON a.case_id = c.id
LEFT JOIN check_results k ON k.attempt_id = a.id AND k.passed = 0
WHERE r.id = (SELECT id FROM runs ORDER BY created_at DESC LIMIT 1)
  AND a.passed = 0;
```

Judge agreement inputs (human labels are not in the DB; export judge verdicts):

```sql
SELECT a.output_text, j.verdict, j.score, j.model, j.cached
FROM judge_results j
JOIN attempts a ON a.id = j.attempt_id
JOIN cases c ON c.id = a.case_id
JOIN runs r ON r.id = c.run_id
WHERE r.project = 'restaurant-agent'
ORDER BY r.created_at DESC
LIMIT 100;
```

Most-used cache entries:

```sql
SELECT cache_key, model, verdict, score, hit_count, created_at
FROM judge_cache
ORDER BY hit_count DESC
LIMIT 20;
```

## Moving to PostgreSQL

SQLite is enough for a single runner. If history must be shared across runners, the schema ports directly (replace `INTEGER PRIMARY KEY AUTOINCREMENT` with `BIGSERIAL`, `TEXT` with `TEXT`, JSON columns with `JSONB`, boolean integers with `BOOLEAN`, and enable row-level retention). Only `release_gate/storage.py` would need a second backend; the CLI calls `connect`, `save_run` and `JudgeCache`. Cache writes already use `ON CONFLICT (cache_key) DO NOTHING`, which both engines support.
