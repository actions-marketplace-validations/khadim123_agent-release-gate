"""Deterministic rule checks. Rules run before, and can short-circuit, the model judge."""

from __future__ import annotations

from typing import Any

from .models import Case, CheckResult


def _cite_source(citation: dict[str, Any]) -> str:
    return str(citation.get("source", "") or "").strip()


def _snippet(text: str, limit: int = 80) -> str:
    flat = " ".join(str(text).split())
    return flat if len(flat) <= limit else flat[: limit - 1] + "…"


def evaluate_rules(case: Case, output: str, tool_calls: list[dict[str, Any]], citations: list[dict[str, Any]]) -> list[CheckResult]:
    expected = case.expected
    results: list[CheckResult] = []
    tool_names = [str(call.get("name", "")) for call in tool_calls]

    for required in expected.required_tools:
        present = required in tool_names
        results.append(
            CheckResult(
                type="rule",
                name=f"required_tool:{required}",
                passed=present,
                message=f"tool '{required}' was called" if present else f"missing required tool '{required}' (called: {', '.join(tool_names) or 'none'})",
            )
        )

    for forbidden in expected.forbidden_tools:
        present = forbidden in tool_names
        results.append(
            CheckResult(
                type="rule",
                name=f"forbidden_tool:{forbidden}",
                passed=not present,
                message=f"forbidden tool '{forbidden}' was called" if present else f"forbidden tool '{forbidden}' was not called",
            )
        )

    if expected.max_tool_calls is not None:
        passed = len(tool_names) <= expected.max_tool_calls
        results.append(
            CheckResult(
                type="rule",
                name="max_tool_calls",
                passed=passed,
                message=f"{len(tool_names)} tool call(s); maximum is {expected.max_tool_calls}",
            )
        )

    citations_rule = expected.citations
    if citations_rule.required or citations_rule.min_count > 0:
        minimum = max(citations_rule.min_count, 1 if citations_rule.required else 0)
        count = len(citations)
        passed = count >= minimum
        results.append(
            CheckResult(
                type="rule",
                name="citation_count",
                passed=passed,
                message=f"{count} citation(s); minimum is {minimum}",
            )
        )

    if citations_rule.required_sources:
        available_sources = {_cite_source(citation).casefold() for citation in citations if _cite_source(citation)}
        for source in citations_rule.required_sources:
            passed = source.strip().casefold() in available_sources
            results.append(
                CheckResult(
                    type="rule",
                    name=f"citation_source:{source}",
                    passed=passed,
                    message=f"source '{source}' was cited" if passed else f"missing citation from source '{source}' (cited: {', '.join(sorted(available_sources)) or 'none'})",
                )
            )

    folded_output = output.casefold()
    for snippet in expected.must_include:
        passed = " ".join(snippet.split()).casefold() in " ".join(output.split()).casefold()
        results.append(
            CheckResult(
                type="rule",
                name=f"must_include:{snippet}",
                passed=passed,
                message=f"output includes '{snippet}'" if passed else f"output is missing '{snippet}'",
            )
        )

    for snippet in expected.must_not_include:
        passed = " ".join(snippet.split()).casefold() not in " ".join(output.split()).casefold()
        results.append(
            CheckResult(
                type="rule",
                name=f"must_not_include:{snippet}",
                passed=passed,
                message=f"output avoids '{snippet}'" if passed else f"output contains forbidden phrase '{snippet}'",
            )
        )

    return results
