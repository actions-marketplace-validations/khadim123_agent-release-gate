from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

from release_gate.loader import (
    ConfigError,
    compute_suite_hash,
    load_gate_config,
    load_project,
    load_suite,
    validate_suite,
)


def base_gate() -> dict:
    return {
        "version": 1,
        "project": "p",
        "suite": {"cases_file": "cases.yaml"},
        "agent": {"url": "${TEST_AGENT_URL:-http://127.0.0.1:9999/invoke}", "headers": {"Authorization": "Bearer ${TEST_AGENT_KEY:-demo}"}},
        "judge": {"url": "http://127.0.0.1:9998/v1/chat/completions", "model": "judge-x"},
    }


def base_cases() -> dict:
    return {
        "version": 1,
        "cases": [
            {"id": "a", "input": "hi", "mode": "rules", "expected": {"must_include": ["ok"]}},
            {"id": "b", "input": "bye", "mode": "judge", "rubric": ["Is polite."]},
        ],
    }


class LoaderTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.env_patch = mock.patch.dict(os.environ, {}, clear=False)
        self.env_patch.start()
        os.environ.pop("TEST_AGENT_URL", None)
        os.environ.pop("TEST_AGENT_KEY", None)

    def tearDown(self) -> None:
        self.env_patch.stop()
        self.tmp.cleanup()

    def write(self, gate=None, cases=None) -> Path:
        gate_path = self.dir / "gate.yaml"
        gate_path.write_text(yaml.safe_dump(gate if gate is not None else base_gate()), encoding="utf-8")
        cases_path = self.dir / "cases.yaml"
        cases_path.write_text(yaml.safe_dump(cases if cases is not None else base_cases()), encoding="utf-8")
        return gate_path

    def test_load_defaults_and_env_interpolation(self) -> None:
        gate_path = self.write()
        config, suite = load_project(gate_path)
        self.assertEqual(config.agent.url, "http://127.0.0.1:9999/invoke")
        self.assertEqual(config.agent.headers["Authorization"], "Bearer demo")
        self.assertEqual(config.thresholds.max_pass_rate_drop_points, 3.0)
        self.assertEqual(config.runner.unstable_repeats, 3)
        self.assertEqual(config.judge.pass_threshold, 1.0)
        self.assertEqual(len(suite.cases), 2)
        self.assertTrue(config.storage.database.is_relative_to(self.dir.resolve()))
        self.assertTrue(config.baseline.path.is_relative_to(self.dir.resolve()))
        self.assertEqual(config.cases_file, (self.dir / "cases.yaml").resolve())

        os.environ["TEST_AGENT_URL"] = "http://example.test/agent"
        os.environ["TEST_AGENT_KEY"] = "secret-value"
        config2 = load_gate_config(gate_path)
        self.assertEqual(config2.agent.url, "http://example.test/agent")
        self.assertEqual(config2.agent.headers["Authorization"], "Bearer secret-value")
        # Secrets must not leak into the public config hash input.
        public = config2.public_dict()
        self.assertNotIn("secret-value", repr(public))
        self.assertNotIn("secret-value", repr(public))

    def test_missing_env_without_default_fails(self) -> None:
        gate = base_gate()
        gate["agent"]["headers"] = {"Authorization": "${TEST_REQUIRED_KEY}"}
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("TEST_REQUIRED_KEY", None)
            with self.assertRaises(ConfigError):
                load_gate_config(self.write(gate))

    def test_unknown_top_level_key_rejected(self) -> None:
        gate = base_gate()
        gate["typo"] = 1
        with self.assertRaises(ConfigError):
            load_gate_config(self.write(gate))

    def test_unknown_nested_key_rejected(self) -> None:
        gate = base_gate()
        gate["thresholds"] = {"max_pass_rate_drop": 1}
        with self.assertRaises(ConfigError):
            load_gate_config(self.write(gate))

    def test_invalid_urls_and_numbers(self) -> None:
        gate = base_gate()
        gate["agent"]["url"] = "ftp://example.com/agent"
        with self.assertRaises(ConfigError):
            load_gate_config(self.write(gate))

        gate = base_gate()
        gate["runner"] = {"concurrency": 0}
        with self.assertRaises(ConfigError):
            load_gate_config(self.write(gate))

        gate = base_gate()
        gate["thresholds"] = {"max_pass_rate_drop_points": -1}
        with self.assertRaises(ConfigError):
            load_gate_config(self.write(gate))

        gate = base_gate()
        gate["judge"]["pass_threshold"] = 1.5
        with self.assertRaises(ConfigError):
            load_gate_config(self.write(gate))

    def test_custom_response_paths(self) -> None:
        gate = base_gate()
        gate["agent"]["response_paths"] = {"output": "result.text", "tool_calls": "result.tools"}
        self.assertEqual(load_gate_config(self.write(gate)).agent.output_path, "result.text")

    def test_empty_header_values_are_dropped(self) -> None:
        gate = base_gate()
        gate["agent"]["headers"] = {"Authorization": "", "X-Trace": "yes"}
        config = load_gate_config(self.write(gate))
        self.assertEqual(config.agent.headers, {"X-Trace": "yes"})

    def test_duplicate_case_ids(self) -> None:
        cases = base_cases()
        cases["cases"].append({"id": "a", "input": "again", "mode": "rules", "expected": {"must_include": ["x"]}})
        self.write(cases=cases)
        with self.assertRaises(ConfigError) as ctx:
            load_project(self.dir / "gate.yaml")
        self.assertIn("Duplicate case id", str(ctx.exception))

    def test_rules_mode_requires_a_rule_and_forbids_rubric(self) -> None:
        cases = base_cases()
        cases["cases"][0] = {"id": "a", "input": "hi", "mode": "rules"}
        self.write(cases=cases)
        with self.assertRaises(ConfigError):
            load_project(self.dir / "gate.yaml")
        cases["cases"][0] = {"id": "a", "input": "hi", "mode": "rules", "expected": {"must_include": ["x"]}, "rubric": ["no"]}
        self.write(cases=cases)
        with self.assertRaises(ConfigError):
            load_project(self.dir / "gate.yaml")

    def test_judge_and_hybrid_validation(self) -> None:
        cases = base_cases()
        cases["cases"][1] = {"id": "b", "input": "bye", "mode": "judge"}
        self.write(cases=cases)
        with self.assertRaises(ConfigError):
            load_project(self.dir / "gate.yaml")

        cases["cases"][1] = {"id": "b", "input": "bye", "mode": "hybrid", "rubric": ["x"]}
        self.write(cases=cases)
        with self.assertRaises(ConfigError):
            load_project(self.dir / "gate.yaml")

        cases["cases"][1] = {"id": "b", "input": "bye", "mode": "judge", "rubric": ["x"]}
        gate = base_gate()
        gate["judge"]["enabled"] = False
        self.write(gate, cases)
        with self.assertRaises(ConfigError):
            load_project(self.dir / "gate.yaml")

    def test_judge_requires_url_and_model(self) -> None:
        gate = base_gate()
        gate["judge"] = {"enabled": True}
        self.write(gate)
        with self.assertRaises(ConfigError):
            load_project(self.dir / "gate.yaml")

    def test_rules_only_suite_does_not_require_judge(self) -> None:
        gate = base_gate()
        gate["judge"] = {"enabled": False}
        cases = {"version": 1, "cases": [{"id": "a", "input": "hi", "mode": "rules", "expected": {"must_include": ["ok"]}}]}
        self.write(gate, cases)
        _, suite = load_project(self.dir / "gate.yaml")
        self.assertEqual(len(suite.cases), 1)

    def test_suite_hash_is_stable_and_sensitive(self) -> None:
        suite1 = load_suite(self.dir / "cases.yaml", 3) if (self.dir / "cases.yaml").exists() else None
        self.write()
        first = load_suite(self.dir / "cases.yaml", 3).suite_hash
        second = load_suite(self.dir / "cases.yaml", 3).suite_hash
        self.assertEqual(first, second)
        self.assertNotEqual(first, load_suite(self.dir / "cases.yaml", 1).suite_hash)
        cases = base_cases()
        cases["cases"][0]["input"] = "changed"
        self.write(cases=cases)
        self.assertNotEqual(first, load_suite(self.dir / "cases.yaml", 3).suite_hash)

    def test_bad_case_ids_and_types(self) -> None:
        for bad in ("UpperCase", "has space", "", "a/b"):
            cases = base_cases()
            cases["cases"][0]["id"] = bad
            self.write(cases=cases)
            with self.assertRaises(ConfigError):
                load_project(self.dir / "gate.yaml")
        cases = base_cases()
        cases["cases"][0]["safety"] = "yes"
        self.write(cases=cases)
        with self.assertRaises(ConfigError):
            load_project(self.dir / "gate.yaml")
        cases = base_cases()
        cases["cases"][0]["unstable"] = True
        cases["cases"][0]["repeats"] = 11
        self.write(cases=cases)
        with self.assertRaises(ConfigError):
            load_project(self.dir / "gate.yaml")

    def test_missing_files(self) -> None:
        with self.assertRaises(ConfigError):
            load_gate_config(self.dir / "nope.yaml")
        with self.assertRaises(ConfigError):
            load_suite(self.dir / "nope.yaml")

    def test_compute_suite_hash_ignores_case_name_and_tags(self) -> None:
        from tests.fakes import make_case

        a = make_case("x", input_text="hello")
        b = make_case("x", input_text="hello")
        b.name = "different display name"
        b.tags = ["tag"]
        self.assertEqual(compute_suite_hash([a], 3), compute_suite_hash([b], 3))


if __name__ == "__main__":
    unittest.main()
