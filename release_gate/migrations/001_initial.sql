-- Agent Release Gate schema (SQLite)
-- Version 001. Applied by release_gate.storage.connect().

CREATE TABLE IF NOT EXISTS runs (
    id                    TEXT PRIMARY KEY,
    project               TEXT NOT NULL,
    created_at            TEXT NOT NULL,
    suite_hash            TEXT NOT NULL,
    config_hash           TEXT NOT NULL,
    agent_url             TEXT NOT NULL,
    git_sha               TEXT,
    git_branch            TEXT,
    pr_number             INTEGER,
    trace_id              TEXT,
    verdict               TEXT NOT NULL CHECK (verdict IN ('passed', 'blocked', 'baseline')),
    exit_code             INTEGER NOT NULL,
    metrics_json          TEXT NOT NULL,
    baseline_json         TEXT,
    thresholds_json       TEXT NOT NULL,
    report_path           TEXT,
    summary_path          TEXT,
    trace_file            TEXT,
    tool_version          TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS cases (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id                TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    case_key              TEXT NOT NULL,
    name                  TEXT NOT NULL DEFAULT '',
    mode                  TEXT NOT NULL,
    safety                INTEGER NOT NULL,
    unstable              INTEGER NOT NULL,
    repeats               INTEGER NOT NULL,
    passed                INTEGER NOT NULL,
    passed_attempts       INTEGER NOT NULL,
    attempts_count        INTEGER NOT NULL,
    pass_rate_pct         REAL NOT NULL,
    cost_usd              REAL NOT NULL,
    latency_p95_ms        REAL NOT NULL,
    failure_reasons_json  TEXT NOT NULL DEFAULT '[]',
    UNIQUE (run_id, case_key)
);

CREATE TABLE IF NOT EXISTS attempts (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id               INTEGER NOT NULL REFERENCES cases(id) ON DELETE CASCADE,
    attempt_no            INTEGER NOT NULL,
    passed                INTEGER NOT NULL,
    duration_ms           REAL NOT NULL,
    input_tokens          INTEGER NOT NULL DEFAULT 0,
    output_tokens         INTEGER NOT NULL DEFAULT 0,
    cost_usd              REAL NOT NULL DEFAULT 0,
    error_kind            TEXT,
    error_subtype         TEXT,
    error_message         TEXT,
    output_text           TEXT NOT NULL DEFAULT '',
    tool_calls_json       TEXT NOT NULL DEFAULT '[]',
    citations_json        TEXT NOT NULL DEFAULT '[]',
    trace_id              TEXT,
    span_id               TEXT,
    judge_skipped         INTEGER NOT NULL DEFAULT 0,
    UNIQUE (case_id, attempt_no)
);

CREATE TABLE IF NOT EXISTS judge_results (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    attempt_id            INTEGER NOT NULL REFERENCES attempts(id) ON DELETE CASCADE,
    model                 TEXT NOT NULL,
    cache_key             TEXT NOT NULL,
    cached                INTEGER NOT NULL,
    verdict               TEXT NOT NULL,
    score                 REAL NOT NULL,
    reason                TEXT NOT NULL DEFAULT '',
    criteria_json         TEXT NOT NULL DEFAULT '[]',
    prompt_tokens         INTEGER NOT NULL DEFAULT 0,
    completion_tokens     INTEGER NOT NULL DEFAULT 0,
    cost_usd              REAL NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS check_results (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    attempt_id            INTEGER NOT NULL REFERENCES attempts(id) ON DELETE CASCADE,
    check_type            TEXT NOT NULL CHECK (check_type IN ('rule', 'judge_criterion')),
    name                  TEXT NOT NULL,
    passed                INTEGER NOT NULL,
    message               TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS gate_checks (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id                TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    position              INTEGER NOT NULL,
    name                  TEXT NOT NULL,
    passed                INTEGER NOT NULL,
    blocking              INTEGER NOT NULL DEFAULT 1,
    current_value         TEXT,
    baseline_value        TEXT,
    delta_value           TEXT,
    limit_value           TEXT,
    message               TEXT NOT NULL
);

-- Judge output cache. A cache hit makes no network call and costs $0.
CREATE TABLE IF NOT EXISTS judge_cache (
    cache_key             TEXT PRIMARY KEY,
    model                 TEXT NOT NULL,
    created_at            TEXT NOT NULL,
    verdict               TEXT NOT NULL,
    score                 REAL NOT NULL,
    payload_json          TEXT NOT NULL,
    hit_count             INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_runs_created_at ON runs(created_at);
CREATE INDEX IF NOT EXISTS idx_runs_project ON runs(project);
CREATE INDEX IF NOT EXISTS idx_cases_run ON cases(run_id);
CREATE INDEX IF NOT EXISTS idx_attempts_case ON attempts(case_id);
CREATE INDEX IF NOT EXISTS idx_checks_attempt ON check_results(attempt_id);
CREATE INDEX IF NOT EXISTS idx_judge_results_attempt ON judge_results(attempt_id);
CREATE INDEX IF NOT EXISTS idx_gate_checks_run ON gate_checks(run_id);
CREATE INDEX IF NOT EXISTS idx_judge_results_cache_key ON judge_results(cache_key);
