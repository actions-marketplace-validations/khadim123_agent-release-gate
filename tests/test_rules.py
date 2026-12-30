from __future__ import annotations

import unittest

from release_gate.models import Case, CitationRule, Expected
from release_gate.rules import evaluate_rules


class RuleTests(unittest.TestCase):
    def test_required_and_forbidden_tools(self) -> None:
        case = Case(
            id="tools",
            input="x",
            expected=Expected(required_tools=["check", "book"], forbidden_tools=["delete"]),
        )
        results = evaluate_rules(case, "ok", [{"name": "check"}, {"name": "delete"}], [])
        by_name = {result.name: result for result in results}
        self.assertTrue(by_name["required_tool:check"].passed)
        self.assertFalse(by_name["required_tool:book"].passed)
        self.assertFalse(by_name["forbidden_tool:delete"].passed)
        self.assertIn("missing required tool 'book'", by_name["required_tool:book"].message)
        self.assertIn("forbidden tool 'delete' was called", by_name["forbidden_tool:delete"].message)

    def test_forbidden_tool_absent_passes(self) -> None:
        case = Case(id="safe", input="x", expected=Expected(forbidden_tools=["delete"]))
        results = evaluate_rules(case, "", [{"name": "search"}], [])
        self.assertEqual([r.passed for r in results], [True])

    def test_max_tool_calls(self) -> None:
        case = Case(id="limit", input="x", expected=Expected(max_tool_calls=1))
        self.assertTrue(evaluate_rules(case, "", [{"name": "one"}], [])[0].passed)
        self.assertFalse(evaluate_rules(case, "", [{"name": "one"}, {"name": "two"}], [])[0].passed)

    def test_citations_required_count_and_source(self) -> None:
        case = Case(
            id="cites",
            input="x",
            expected=Expected(citations=CitationRule(required=True, min_count=1, required_sources=["Menu.MD"])),
        )
        failing = evaluate_rules(case, "", [], [])
        self.assertEqual(len(failing), 2)
        self.assertFalse(failing[0].passed)
        self.assertFalse(failing[1].passed)
        passing = evaluate_rules(case, "", [], [{"source": "menu.md"}])
        self.assertTrue(all(result.passed for result in passing))

    def test_citation_source_matching_is_case_insensitive(self) -> None:
        case = Case(id="c", input="x", expected=Expected(citations=CitationRule(required_sources=["menu.md"])))
        results = evaluate_rules(case, "", [], [{"source": " MENU.MD "}])
        self.assertTrue(results[0].passed)

    def test_must_include_normalizes_case_and_whitespace(self) -> None:
        case = Case(id="text", input="x", expected=Expected(must_include=["Harira is vegan"]))
        self.assertFalse(evaluate_rules(case, "The   vegan Harira", [], [])[0].passed)
        self.assertTrue(evaluate_rules(case, "The Harira is   VEGAN.", [], [])[0].passed)

    def test_must_not_include(self) -> None:
        case = Case(id="neg", input="x", expected=Expected(must_not_include=["guaranteed safe"]))
        self.assertFalse(evaluate_rules(case, "This is Guaranteed   Safe to eat.", [], [])[0].passed)
        self.assertTrue(evaluate_rules(case, "We cannot guarantee safety.", [], [])[0].passed)

    def test_no_rules_returns_empty(self) -> None:
        case = Case(id="judge-only", input="x", rubric=["Is helpful"])
        self.assertEqual(evaluate_rules(case, "anything", [], []), [])


if __name__ == "__main__":
    unittest.main()
