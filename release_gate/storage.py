"""SQLite persistence for run history, check evidence and the judge cache."""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import __version__

MIGRATIONS_DIR = Path(__file__).parent / "migrations"


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def connect(db_path: str | Path, *, check_same_thread: bool = True) -> sqlite3.Connection:
    """Open the database, create parent directories and apply pending migrations."""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=15.0, check_same_thread=check_same_thread)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    try:
        conn.execute("PRAGMA journal_mode = WAL")
    except sqlite3.OperationalError:
        pass
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            applied_at TEXT NOT NULL
        )
        """
    )
    applied = {row["version"] for row in conn.execute("SELECT version FROM schema_migrations")}
    for migration in sorted(MIGRATIONS_DIR.glob("*.sql")):
        try:
            version = int(migration.name.split("_", 1)[0])
        except ValueError as exc:
            raise RuntimeError(f"Migration file must start with a number: {migration.name}") from exc
        if version in applied:
            continue
        conn.executescript(migration.read_text(encoding="utf-8"))
        conn.execute(
            "INSERT INTO schema_migrations (version, name, applied_at) VALUES (?, ?, ?)",
            (version, migration.name, utc_now()),
        )
        conn.commit()
    return conn


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=True, separators=(",", ":"))


def _bool_int(value: Any) -> int:
    return 1 if value else 0


def save_run(conn: sqlite3.Connection, report: dict[str, Any]) -> None:
    """Persist one evaluation report atomically."""
    run = report["run"]
    baseline = report.get("baseline")
    gate = report["gate"]
    try:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            """
            INSERT INTO runs (
                id, project, created_at, suite_hash, config_hash, agent_url,
                git_sha, git_branch, pr_number, trace_id, verdict, exit_code,
                metrics_json, baseline_json, thresholds_json, report_path,
                summary_path, trace_file, tool_version
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run["id"],
                run["project"],
                run["created_at"],
                run["suite_hash"],
                run["config_hash"],
                run["agent_url"],
                run.get("git_sha"),
                run.get("git_branch"),
                run.get("pr_number"),
                run.get("trace_id"),
                run["verdict"],
                run["exit_code"],
                _dumps(report["metrics"]),
                _dumps(baseline) if baseline is not None else None,
                _dumps(report["thresholds"]),
                run.get("report_path"),
                run.get("summary_path"),
                run.get("trace_file"),
                __version__,
            ),
        )
        for position, check in enumerate(gate["checks"], start=1):
            conn.execute(
                """
                INSERT INTO gate_checks (
                    run_id, position, name, passed, blocking, current_value,
                    baseline_value, delta_value, limit_value, message
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run["id"],
                    position,
                    check["name"],
                    _bool_int(check.get("passed")),
                    _bool_int(check.get("blocking", True)),
                    _text(check.get("current")),
                    _text(check.get("baseline")),
                    _text(check.get("delta")),
                    _text(check.get("limit")),
                    check.get("message", ""),
                ),
            )
        for case in report["cases"]:
            cursor = conn.execute(
                """
                INSERT INTO cases (
                    run_id, case_key, name, mode, safety, unstable, repeats,
                    passed, passed_attempts, attempts_count, pass_rate_pct,
                    cost_usd, latency_p95_ms, failure_reasons_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run["id"],
                    case["id"],
                    case.get("name", ""),
                    case["mode"],
                    _bool_int(case.get("safety")),
                    _bool_int(case.get("unstable")),
                    case["repeats"],
                    _bool_int(case["passed"]),
                    case["passed_attempts"],
                    case["attempts_count"],
                    case["pass_rate_pct"],
                    case["cost_usd"],
                    case["latency_p95_ms"],
                    _dumps(case.get("failure_reasons", [])),
                ),
            )
            case_row_id = cursor.lastrowid
            for attempt in case["attempts"]:
                attempt_cursor = conn.execute(
                    """
                    INSERT INTO attempts (
                        case_id, attempt_no, passed, duration_ms, input_tokens,
                        output_tokens, cost_usd, error_kind, error_subtype,
                        error_message, output_text, tool_calls_json,
                        citations_json, trace_id, span_id, judge_skipped
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        case_row_id,
                        attempt["attempt_no"],
                        _bool_int(attempt["passed"]),
                        attempt["duration_ms"],
                        attempt.get("input_tokens", 0),
                        attempt.get("output_tokens", 0),
                        attempt.get("cost_usd", 0.0),
                        attempt.get("error_kind"),
                        attempt.get("error_subtype"),
                        attempt.get("error_message"),
                        attempt.get("output", ""),
                        _dumps(attempt.get("tool_calls", [])),
                        _dumps(attempt.get("citations", [])),
                        attempt.get("trace_id"),
                        attempt.get("span_id"),
                        _bool_int(attempt.get("judge_skipped", False)),
                    ),
                )
                attempt_row_id = attempt_cursor.lastrowid
                for check in attempt.get("checks", []):
                    conn.execute(
                        """
                        INSERT INTO check_results (attempt_id, check_type, name, passed, message)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (
                            attempt_row_id,
                            check["type"],
                            check["name"],
                            _bool_int(check["passed"]),
                            check.get("message", ""),
                        ),
                    )
                judge = attempt.get("judge")
                if judge:
                    conn.execute(
                        """
                        INSERT INTO judge_results (
                            attempt_id, model, cache_key, cached, verdict, score,
                            reason, criteria_json, prompt_tokens, completion_tokens, cost_usd
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            attempt_row_id,
                            judge["model"],
                            judge["cache_key"],
                            _bool_int(judge.get("cached")),
                            judge["verdict"],
                            judge["score"],
                            judge.get("reason", ""),
                            _dumps(judge.get("criteria", [])),
                            judge.get("prompt_tokens", 0),
                            judge.get("completion_tokens", 0),
                            judge.get("cost_usd", 0.0),
                        ),
                    )
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def _text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value
    return _dumps(value)


class JudgeCache:
    """Thread-safe cache for model judge decisions."""

    def __init__(self, db_path: str | Path):
        self._conn = connect(db_path, check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode = WAL")
        self._lock = threading.Lock()

    def get(self, cache_key: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT payload_json FROM judge_cache WHERE cache_key = ?", (cache_key,)
            ).fetchone()
            if row is None:
                return None
            self._conn.execute(
                "UPDATE judge_cache SET hit_count = hit_count + 1 WHERE cache_key = ?", (cache_key,)
            )
            self._conn.commit()
            return json.loads(row["payload_json"])

    def put(self, cache_key: str, model: str, payload: dict[str, Any]) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO judge_cache (cache_key, model, created_at, verdict, score, payload_json)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(cache_key) DO NOTHING
                """,
                (
                    cache_key,
                    model,
                    utc_now(),
                    payload["verdict"],
                    payload["score"],
                    _dumps(payload),
                ),
            )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()
