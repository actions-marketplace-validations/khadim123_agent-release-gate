from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from release_gate.judge_validation import cohen_kappa, load_gold_dataset, validate_judge
from release_gate.loader import ConfigError
from tests.fakes import FakeJudge, make_chat_response, make_criteria_content, make_settings


def sample(sample_id: str, *, human: str, rubric: list[str] | None = None, output: str = "answer") -> dict:
    return {
        "id": sample_id,
        "case_id": "case",
        "input": "Question?",
        "rubric": rubric if rubric is not None else ["Criterion A", "Criterion B"],
        "candidate": {"output": output, "tool_calls": [], "citations": []},
        "human_verdict": human,
        "reviewer_note": "fixture",
    }


class CohenKappaTests(unittest.TestCase):
    def test_perfect_agreement(self) -> None:
        self.assertEqual(cohen_kappa([True, False, True, False], [True, False, True, False]), 1.0)

    def test_chance_level_agreement_is_zero(self) -> None:
        # Human 50/50, judge always pass: observed agreement 50%, expected 50% -> kappa 0.
        self.assertEqual(cohen_kappa([True, False, True, False], [True, True, True, True]), 0.0)

    def test_known_value(self) -> None:
        # TP=3, TN=1, FP=1, FN=1 -> po=4/6, both pass at 4/6
        # pe = (4/6)(4/6) + (2/6)(2/6) = 5/9 -> kappa = (2/3 - 5/9) / (4/9) = 0.25
        human = [True, True, True, False, False, True]
        judge = [True, True, True, True, False, False]
        self.assertAlmostEqual(cohen_kappa(human, judge), 0.25)

    def test_empty(self) -> None:
        self.assertEqual(cohen_kappa([], []), 0.0)


class GoldDatasetLoaderTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def write_rows(self, rows: list[dict]) -> Path:
        path = self.dir / "gold.jsonl"
        path.write_text("\n\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")
        return path

    def test_loads_valid_rows_and_skips_blank_lines(self) -> None:
        path = self.write_rows([sample("a", human="pass"), sample("b", human="fail")])
        rows = load_gold_dataset(path)
        self.assertEqual([row["id"] for row in rows], ["a", "b"])

    def test_rejects_bad_datasets(self) -> None:
        cases = {
            "missing file": None,
            "empty": [],
            "duplicate id": [sample("a", human="pass"), sample("a", human="fail")],
            "bad verdict": [sample("a", human="maybe")],
            "empty rubric": [sample("a", human="pass", rubric=[])],
            "bad candidate": [{**sample("a", human="pass"), "candidate": {"output": 5}}],
            "missing id": [{key: value for key, value in sample("a", human="pass").items() if key != "id"}],
        }
        for label, rows in cases.items():
            with self.subTest(label=label):
                if rows is None:
                    path = self.dir / "absent.jsonl"
                else:
                    path = self.write_rows(rows)
                with self.assertRaises(ConfigError):
                    load_gold_dataset(path)

    def test_rejects_bad_json_line(self) -> None:
        path = self.dir / "broken.jsonl"
        path.write_text('{"id": "a"}\nnot-json\n', encoding="utf-8")
        with self.assertRaises(ConfigError):
            load_gold_dataset(path)


class ValidateJudgeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.fake = FakeJudge()
        self.settings = make_settings(self.dir, "http://127.0.0.1:1/invoke", self.fake.url, max_spend_usd=10.0)

    def tearDown(self) -> None:
        self.fake.close()
        self.tmp.cleanup()

    def test_matches_expected_verdicts(self) -> None:
        # Judge marks criterion A met only when output contains "A"; criterion B likewise.
        def responder(body):
            payload = json.loads(body["messages"][-1]["content"])
            output = payload["candidate"]["output"]
            flags = ["A" in output, "B" in output]
            return make_chat_response(make_criteria_content(payload["rubric"], flags))

        self.fake.responder = responder
        samples = [
            sample("good", human="pass", output="AB"),
            sample("bad", human="fail", output="neither"),
            sample("partial", human="fail", output="A only"),
            sample("wrong-human", human="pass", output="none"),
        ]
        report = validate_judge(self.settings.judge, samples, db_path=self.dir / "history.db", dataset_label="fixture")
        self.assertEqual(report["samples_total"], 4)
        self.assertEqual(report["decided"], 4)
        self.assertEqual(report["errors"], 0)
        self.assertEqual(report["confusion_matrix"], {"true_pass": 1, "true_fail": 2, "false_pass": 0, "false_fail": 1})
        self.assertEqual(report["agreement"], 0.75)
        self.assertAlmostEqual(report["cohen_kappa"], 0.5)
        self.assertEqual([entry["correct"] for entry in report["results"]], [True, True, True, False])
        # All four candidates have distinct outputs, so every sample is a fresh call.
        self.assertEqual(report["judge_calls_made"], 4)
        self.assertEqual(report["judge_cache_hits"], 0)

    def test_errors_are_counted_and_not_decided(self) -> None:
        self.fake.status = 500
        samples = [sample("a", human="pass"), sample("b", human="fail")]
        report = validate_judge(self.settings.judge, samples, db_path=self.dir / "history.db")
        self.assertEqual(report["decided"], 0)
        self.assertEqual(report["errors"], 2)
        self.assertEqual(report["agreement"], 0.0)
        self.assertIn("http_error", report["results"][0]["error"])

    def test_budget_cap_produces_errors_not_crash(self) -> None:
        self.settings.judge.max_spend_usd = 0.000001
        report = validate_judge(self.settings.judge, [sample("a", human="pass")], db_path=self.dir / "history.db")
        self.assertEqual(report["errors"], 1)
        self.assertIn("budget_exceeded", report["results"][0]["error"])


if __name__ == "__main__":
    unittest.main()
