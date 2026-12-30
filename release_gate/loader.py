"""Load and validate gate configuration and YAML test cases."""

from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import asdict
from pathlib import Path
from typing import Any

import yaml

from .models import (
    AgentConfig,
    BaselineConfig,
    Case,
    CitationRule,
    Expected,
    GateConfig,
    JudgeConfig,
    PricingConfig,
    ReportingConfig,
    RunnerConfig,
    StorageConfig,
    Suite,
    Thresholds,
    TracingConfig,
)

ENV_PATTERN = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-(.*?))?\}")
CASE_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._-]*$")
MODES = {"rules", "judge", "hybrid"}


class ConfigError(ValueError):
    """Raised when configuration or cases are invalid."""


def _interpolate(value: Any) -> Any:
    if isinstance(value, str):
        def replace(match: re.Match[str]) -> str:
            name, default = match.group(1), match.group(2)
            if name in os.environ:
                return os.environ[name]
            if default is not None:
                return default
            raise ConfigError(f"Environment variable {name!r} is not set and has no default")
        return ENV_PATTERN.sub(replace, value)
    if isinstance(value, list):
        return [_interpolate(item) for item in value]
    if isinstance(value, dict):
        return {key: _interpolate(item) for key, item in value.items()}
    return value


def _load_yaml(path: Path) -> Any:
    if not path.is_file():
        raise ConfigError(f"File not found: {path}")
    try:
        with path.open("r", encoding="utf-8") as handle:
            return _interpolate(yaml.safe_load(handle))
    except yaml.YAMLError as exc:
        raise ConfigError(f"Invalid YAML in {path}: {exc}") from exc


def _mapping(value: Any, section: str) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ConfigError(f"{section} must be a mapping")
    return value


def _check_keys(data: dict[str, Any], allowed: set[str], section: str) -> None:
    unknown = sorted(set(data) - allowed)
    if unknown:
        raise ConfigError(f"Unknown key(s) in {section}: {', '.join(unknown)}")


def _list_of_str(value: Any, section: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(item, str) and item.strip() for item in value):
        raise ConfigError(f"{section} must be a list of non-empty strings")
    return [item.strip() for item in value]


def _number(value: Any, section: str, *, minimum: float | None = None) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"{section} must be a number")
    number = float(value)
    if number != number or number in (float("inf"), float("-inf")):
        raise ConfigError(f"{section} must be a finite number")
    if minimum is not None and number < minimum:
        raise ConfigError(f"{section} must be >= {minimum}")
    return number


def _integer(value: Any, section: str, *, minimum: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"{section} must be an integer")
    if value < minimum:
        raise ConfigError(f"{section} must be >= {minimum}")
    return value


def _bool(value: Any, section: str) -> bool:
    if not isinstance(value, bool):
        raise ConfigError(f"{section} must be true or false")
    return value


def _resolve(base_dir: Path, value: str | Path) -> Path:
    path = Path(value).expanduser()
    return path if path.is_absolute() else (base_dir / path).resolve()


def _headers(value: Any) -> dict[str, str]:
    headers = _mapping(value, "agent.headers")
    result: dict[str, str] = {}
    for key, item in headers.items():
        if not isinstance(item, str):
            raise ConfigError(f"agent.headers.{key} must be a string")
        if item.strip():
            result[str(key)] = item
    return result


def load_gate_config(path: str | Path) -> GateConfig:
    gate_path = Path(path).expanduser().resolve()
    base_dir = gate_path.parent
    root = _mapping(_load_yaml(gate_path), "gate config")
    _check_keys(
        root,
        {"version", "project", "suite", "agent", "runner", "pricing", "judge", "thresholds", "baseline", "storage", "reporting", "tracing"},
        "gate config",
    )
    version = _integer(root.get("version"), "version", minimum=1)
    if version != 1:
        raise ConfigError(f"Unsupported config version: {version}")
    project = root.get("project")
    if not isinstance(project, str) or not project.strip():
        raise ConfigError("project must be a non-empty string")
    project = project.strip()

    suite_raw = _mapping(root.get("suite"), "suite")
    _check_keys(suite_raw, {"cases_file"}, "suite")
    cases_file_value = suite_raw.get("cases_file", "cases.yaml")
    if not isinstance(cases_file_value, str) or not cases_file_value.strip():
        raise ConfigError("suite.cases_file must be a non-empty string")

    agent_raw = _mapping(root.get("agent"), "agent")
    _check_keys(
        agent_raw,
        {"url", "timeout_seconds", "headers", "response_paths"},
        "agent",
    )
    url = agent_raw.get("url")
    if not isinstance(url, str) or not url.startswith(("http://", "https://")):
        raise ConfigError("agent.url must be an http:// or https:// URL")
    response_paths = _mapping(agent_raw.get("response_paths"), "agent.response_paths")
    allowed_paths = {"output", "tool_calls", "citations", "usage", "cost_usd", "trace_id"}
    _check_keys(response_paths, allowed_paths, "agent.response_paths")
    agent_kwargs: dict[str, Any] = {
        "url": url.strip(),
        "timeout_seconds": _number(agent_raw.get("timeout_seconds", 30.0), "agent.timeout_seconds", minimum=0.001),
        "headers": _headers(agent_raw.get("headers")),
    }
    for key in allowed_paths:
        if key in response_paths:
            value = response_paths[key]
            if not isinstance(value, str) or not value.strip():
                raise ConfigError(f"agent.response_paths.{key} must be a non-empty string")
            agent_kwargs[f"{key}_path"] = value.strip()
    agent = AgentConfig(**agent_kwargs)

    runner_raw = _mapping(root.get("runner"), "runner")
    _check_keys(runner_raw, {"concurrency", "unstable_repeats"}, "runner")
    runner = RunnerConfig(
        concurrency=_integer(runner_raw.get("concurrency", 4), "runner.concurrency", minimum=1),
        unstable_repeats=_integer(runner_raw.get("unstable_repeats", 3), "runner.unstable_repeats", minimum=1),
    )
    if runner.concurrency > 32:
        raise ConfigError("runner.concurrency must be <= 32")
    if runner.unstable_repeats > 10:
        raise ConfigError("runner.unstable_repeats must be <= 10")

    pricing_raw = _mapping(root.get("pricing"), "pricing")
    _check_keys(pricing_raw, {"input_per_million_usd", "output_per_million_usd"}, "pricing")
    pricing = PricingConfig(
        input_per_million_usd=_number(pricing_raw.get("input_per_million_usd", 0.0), "pricing.input_per_million_usd", minimum=0),
        output_per_million_usd=_number(pricing_raw.get("output_per_million_usd", 0.0), "pricing.output_per_million_usd", minimum=0),
    )

    judge_raw = _mapping(root.get("judge"), "judge")
    _check_keys(
        judge_raw,
        {"enabled", "url", "model", "api_key", "temperature", "max_output_tokens", "max_spend_usd", "cache", "timeout_seconds", "pass_threshold", "json_mode", "pricing"},
        "judge",
    )
    judge_pricing_raw = _mapping(judge_raw.get("pricing"), "judge.pricing")
    _check_keys(judge_pricing_raw, {"input_per_million_usd", "output_per_million_usd"}, "judge.pricing")
    judge_url = judge_raw.get("url", "")
    if not isinstance(judge_url, str):
        raise ConfigError("judge.url must be a string")
    api_key = judge_raw.get("api_key", "")
    if api_key is None:
        api_key = ""
    if not isinstance(api_key, str):
        raise ConfigError("judge.api_key must be a string")
    judge = JudgeConfig(
        enabled=_bool(judge_raw.get("enabled", True), "judge.enabled"),
        url=judge_url.strip(),
        model=str(judge_raw.get("model", "") or "").strip(),
        api_key=api_key.strip(),
        temperature=_number(judge_raw.get("temperature", 0.0), "judge.temperature", minimum=0),
        max_output_tokens=_integer(judge_raw.get("max_output_tokens", 600), "judge.max_output_tokens", minimum=1),
        max_spend_usd=_number(judge_raw.get("max_spend_usd", 2.0), "judge.max_spend_usd", minimum=0),
        cache=_bool(judge_raw.get("cache", True), "judge.cache"),
        timeout_seconds=_number(judge_raw.get("timeout_seconds", 60.0), "judge.timeout_seconds", minimum=0.001),
        pass_threshold=_number(judge_raw.get("pass_threshold", 1.0), "judge.pass_threshold", minimum=0),
        json_mode=_bool(judge_raw.get("json_mode", True), "judge.json_mode"),
        pricing=PricingConfig(
            input_per_million_usd=_number(judge_pricing_raw.get("input_per_million_usd", 0.0), "judge.pricing.input_per_million_usd", minimum=0),
            output_per_million_usd=_number(judge_pricing_raw.get("output_per_million_usd", 0.0), "judge.pricing.output_per_million_usd", minimum=0),
        ),
    )
    if judge.temperature > 2:
        raise ConfigError("judge.temperature must be <= 2")
    if judge.pass_threshold > 1:
        raise ConfigError("judge.pass_threshold must be between 0 and 1")

    thresholds_raw = _mapping(root.get("thresholds"), "thresholds")
    _check_keys(thresholds_raw, {"max_pass_rate_drop_points", "max_cost_increase_pct", "max_latency_increase_pct"}, "thresholds")
    thresholds = Thresholds(
        max_pass_rate_drop_points=_number(thresholds_raw.get("max_pass_rate_drop_points", 3.0), "thresholds.max_pass_rate_drop_points", minimum=0),
        max_cost_increase_pct=_number(thresholds_raw.get("max_cost_increase_pct", 20.0), "thresholds.max_cost_increase_pct", minimum=0),
        max_latency_increase_pct=_number(thresholds_raw.get("max_latency_increase_pct", 25.0), "thresholds.max_latency_increase_pct", minimum=0),
    )

    baseline_raw = _mapping(root.get("baseline"), "baseline")
    _check_keys(baseline_raw, {"path"}, "baseline")
    baseline_path = baseline_raw.get("path", "baseline.json")
    if not isinstance(baseline_path, str) or not baseline_path.strip():
        raise ConfigError("baseline.path must be a non-empty string")
    baseline = BaselineConfig(path=_resolve(base_dir, baseline_path))

    storage_raw = _mapping(root.get("storage"), "storage")
    _check_keys(storage_raw, {"database", "traces_dir"}, "storage")
    db_path = storage_raw.get("database", ".release-gate/history.db")
    traces_dir = storage_raw.get("traces_dir", ".release-gate/traces")
    if not isinstance(db_path, str) or not isinstance(traces_dir, str):
        raise ConfigError("storage paths must be strings")
    storage = StorageConfig(database=_resolve(base_dir, db_path), traces_dir=_resolve(base_dir, traces_dir))

    reporting_raw = _mapping(root.get("reporting"), "reporting")
    _check_keys(reporting_raw, {"summary_path", "json_path", "max_table_rows"}, "reporting")
    summary_path = reporting_raw.get("summary_path", "release-gate-summary.md")
    json_path = reporting_raw.get("json_path", "release-gate-report.json")
    if not isinstance(summary_path, str) or not isinstance(json_path, str):
        raise ConfigError("reporting paths must be strings")
    reporting = ReportingConfig(
        summary_path=_resolve(base_dir, summary_path),
        json_path=_resolve(base_dir, json_path),
        max_table_rows=_integer(reporting_raw.get("max_table_rows", 25), "reporting.max_table_rows", minimum=1),
    )

    tracing_raw = _mapping(root.get("tracing"), "tracing")
    _check_keys(tracing_raw, {"enabled", "service_name", "otlp_endpoint"}, "tracing")
    otlp_endpoint = tracing_raw.get("otlp_endpoint", "")
    if not isinstance(otlp_endpoint, str):
        raise ConfigError("tracing.otlp_endpoint must be a string")
    tracing = TracingConfig(
        enabled=_bool(tracing_raw.get("enabled", True), "tracing.enabled"),
        service_name=str(tracing_raw.get("service_name", "agent-release-gate") or "agent-release-gate"),
        otlp_endpoint=otlp_endpoint.strip(),
    )

    return GateConfig(
        version=version,
        project=project,
        base_dir=base_dir,
        gate_path=gate_path,
        cases_file=_resolve(base_dir, cases_file_value),
        agent=agent,
        runner=runner,
        pricing=pricing,
        judge=judge,
        thresholds=thresholds,
        baseline=baseline,
        storage=storage,
        reporting=reporting,
        tracing=tracing,
    )


def _parse_expected(raw: Any, case_label: str) -> Expected:
    data = _mapping(raw, f"{case_label}.expected")
    _check_keys(
        data,
        {"required_tools", "forbidden_tools", "citations", "must_include", "must_not_include", "max_tool_calls"},
        f"{case_label}.expected",
    )
    citations_raw = _mapping(data.get("citations"), f"{case_label}.expected.citations")
    _check_keys(citations_raw, {"required", "min_count", "required_sources"}, f"{case_label}.expected.citations")
    max_calls = data.get("max_tool_calls")
    if max_calls is not None:
        max_calls = _integer(max_calls, f"{case_label}.expected.max_tool_calls", minimum=0)
    citations = CitationRule(
        required=_bool(citations_raw.get("required", False), f"{case_label}.expected.citations.required"),
        min_count=_integer(citations_raw.get("min_count", 0), f"{case_label}.expected.citations.min_count", minimum=0),
        required_sources=_list_of_str(citations_raw.get("required_sources"), f"{case_label}.expected.citations.required_sources"),
    )
    return Expected(
        required_tools=_list_of_str(data.get("required_tools"), f"{case_label}.expected.required_tools"),
        forbidden_tools=_list_of_str(data.get("forbidden_tools"), f"{case_label}.expected.forbidden_tools"),
        citations=citations,
        must_include=_list_of_str(data.get("must_include"), f"{case_label}.expected.must_include"),
        must_not_include=_list_of_str(data.get("must_not_include"), f"{case_label}.expected.must_not_include"),
        max_tool_calls=max_calls,
    )


def _parse_case(raw: Any, index: int) -> Case:
    data = _mapping(raw, f"cases[{index}]")
    _check_keys(
        data,
        {"id", "name", "input", "safety", "unstable", "repeats", "tags", "mode", "expected", "rubric"},
        f"cases[{index}]",
    )
    case_id = data.get("id")
    if not isinstance(case_id, str) or not CASE_ID_PATTERN.match(case_id):
        raise ConfigError(f"cases[{index}].id must match {CASE_ID_PATTERN.pattern}")
    input_text = data.get("input")
    if not isinstance(input_text, str) or not input_text.strip():
        raise ConfigError(f"Case {case_id}: input must be a non-empty string")
    name = data.get("name", "")
    if not isinstance(name, str):
        raise ConfigError(f"Case {case_id}: name must be a string")
    mode = data.get("mode", "rules")
    if not isinstance(mode, str) or mode not in MODES:
        raise ConfigError(f"Case {case_id}: mode must be one of {sorted(MODES)}")
    repeats = data.get("repeats")
    if repeats is not None:
        repeats = _integer(repeats, f"Case {case_id}: repeats", minimum=1)
        if repeats > 10:
            raise ConfigError(f"Case {case_id}: repeats must be <= 10")
    return Case(
        id=case_id,
        name=name.strip(),
        input=input_text.strip(),
        safety=_bool(data.get("safety", False), f"Case {case_id}: safety"),
        unstable=_bool(data.get("unstable", False), f"Case {case_id}: unstable"),
        repeats=repeats,
        tags=_list_of_str(data.get("tags"), f"Case {case_id}: tags"),
        mode=mode,
        expected=_parse_expected(data.get("expected"), f"Case {case_id}"),
        rubric=_list_of_str(data.get("rubric"), f"Case {case_id}: rubric"),
    )


def _case_hash_payload(case: Case) -> dict[str, Any]:
    """Only evaluation-relevant fields affect the suite hash; names and tags do not."""
    return {
        "id": case.id,
        "input": case.input,
        "safety": case.safety,
        "unstable": case.unstable,
        "repeats": case.repeats,
        "mode": case.mode,
        "expected": asdict(case.expected),
        "rubric": case.rubric,
    }


def compute_suite_hash(cases: list[Case], unstable_repeats: int) -> str:
    payload = {
        "cases": [_case_hash_payload(case) for case in cases],
        "unstable_repeats": unstable_repeats,
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def load_suite(path: str | Path, unstable_repeats: int = 3) -> Suite:
    cases_path = Path(path).expanduser().resolve()
    root = _mapping(_load_yaml(cases_path), "cases file")
    _check_keys(root, {"version", "cases"}, "cases file")
    version = _integer(root.get("version"), "cases version", minimum=1)
    if version != 1:
        raise ConfigError(f"Unsupported cases version: {version}")
    raw_cases = root.get("cases")
    if not isinstance(raw_cases, list) or not raw_cases:
        raise ConfigError("cases must be a non-empty list")
    cases = [_parse_case(raw, index) for index, raw in enumerate(raw_cases)]
    seen: set[str] = set()
    for case in cases:
        if case.id in seen:
            raise ConfigError(f"Duplicate case id: {case.id}")
        seen.add(case.id)
    return Suite(cases=cases, suite_hash=compute_suite_hash(cases, unstable_repeats))


def validate_suite(suite: Suite, config: GateConfig) -> None:
    """Cross-check cases against the gate configuration."""
    errors: list[str] = []
    for case in suite.cases:
        label = f"Case {case.id}"
        has_rules = case.expected.has_rules()
        if case.mode == "rules":
            if not has_rules:
                errors.append(f"{label}: mode 'rules' needs at least one expected rule")
            if case.rubric:
                errors.append(f"{label}: mode 'rules' must not define a rubric")
        elif case.mode == "judge":
            if not case.rubric:
                errors.append(f"{label}: mode 'judge' requires a non-empty rubric")
            if not config.judge.enabled:
                errors.append(f"{label}: needs the model judge but judge.enabled is false")
        elif case.mode == "hybrid":
            if not has_rules:
                errors.append(f"{label}: mode 'hybrid' requires at least one expected rule")
            if not case.rubric:
                errors.append(f"{label}: mode 'hybrid' requires a non-empty rubric")
            if not config.judge.enabled:
                errors.append(f"{label}: needs the model judge but judge.enabled is false")
        if case.safety and case.mode == "rules" and not case.expected.has_rules():
            errors.append(f"{label}: safety case has no checks")
        citations = case.expected.citations
        if citations.required and citations.min_count == 0 and not citations.required_sources:
            # A required citation with no count still means at least one; valid.
            pass
    needs_judge = any(case.mode in ("judge", "hybrid") for case in suite.cases)
    if needs_judge:
        if not config.judge.enabled:
            errors.append("judge.enabled is false but the suite needs the model judge")
        if not config.judge.url.startswith(("http://", "https://")):
            errors.append("judge.url must be an http:// or https:// URL when the judge is used")
        if not config.judge.model:
            errors.append("judge.model must be set when the judge is used")
    if errors:
        raise ConfigError("Validation failed:\n- " + "\n- ".join(errors))


def load_project(gate_path: str | Path, cases_path: str | Path | None = None) -> tuple[GateConfig, Suite]:
    config = load_gate_config(gate_path)
    suite = load_suite(cases_path or config.cases_file, unstable_repeats=config.runner.unstable_repeats)
    validate_suite(suite, config)
    return config, suite
