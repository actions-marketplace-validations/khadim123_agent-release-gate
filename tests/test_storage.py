from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from release_gate.storage import JudgeCache, connect


class MigrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "nested" / "history.db"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_connect_applies_migrations_once(self) -> None:
        conn = connect(self.db)
        try:
            versions = [row["version"] for row in conn.execute("SELECT version FROM schema_migrations ORDER BY version")]
            self.assertEqual(versions, [1])
            tables = {row["name"] for row in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            expected = {
                "runs",
                "cases",
                "attempts",
                "judge_results",
                "check_results",
                "gate_checks",
                "judge_cache",
                "schema_migrations",
            }
            self.assertTrue(expected.issubset(tables))
            self.assertEqual(conn.execute("PRAGMA foreign_keys").fetchone()[0], 1)
            self.assertEqual(conn.execute("PRAGMA journal_mode").fetchone()[0].lower(), "wal")
        finally:
            conn.close()

        again = connect(self.db)
        try:
            self.assertEqual(again.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0], 1)
        finally:
            again.close()

    def test_foreign_keys_are_enforced(self) -> None:
        conn = connect(self.db)
        try:
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO gate_checks (run_id, position, name, passed, message) VALUES ('missing', 1, 'x', 1, '')"
                )
        finally:
            conn.close()


class JudgeCacheTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "cache.db"
        self.cache = JudgeCache(self.db)

    def tearDown(self) -> None:
        self.cache.close()
        self.tmp.cleanup()

    def test_put_get_and_hit_count(self) -> None:
        payload = {"verdict": "pass", "score": 1.0, "criteria": [], "reason": "ok"}
        self.assertIsNone(self.cache.get("key-1"))
        self.cache.put("key-1", "judge-x", payload)
        self.cache.put("key-1", "judge-x", {**payload, "score": 0.0})  # DO NOTHING keeps the first value
        self.assertEqual(self.cache.get("key-1"), payload)
        self.assertEqual(self.cache.get("key-1"), payload)
        conn = connect(self.db)
        try:
            row = conn.execute("SELECT hit_count, model, verdict, score FROM judge_cache WHERE cache_key = 'key-1'").fetchone()
            self.assertEqual((row["hit_count"], row["model"], row["verdict"], row["score"]), (2, "judge-x", "pass", 1.0))
        finally:
            conn.close()

    def test_cache_survives_reopen(self) -> None:
        self.cache.put("persisted", "judge-x", {"verdict": "fail", "score": 0.5})
        self.cache.close()
        reopened = JudgeCache(self.db)
        try:
            self.assertEqual(reopened.get("persisted")["verdict"], "fail")
        finally:
            reopened.close()
        self.cache = JudgeCache(self.db)


if __name__ == "__main__":
    unittest.main()
