from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class CitationRule:
    required: bool = False
    min_count: int = 0
    required_sources: list[str] = field(default_factory=list)


@dataclass
class Expected:
    required_tools: list[str] = field(default_factory=list)
    forbidden_tools: list[str] = field(default_factory=list)
    citations: CitationRule = field(default_factory=CitationRule)
    must_include: list[str] = field(default_factory=list)
    must_not_include: list[str] = field(default_factory=list)
    max_tool_calls: int | None = None

    def has_rules(self) -> bool:
        return any(
            [
                self.required_tools,
                self.forbidden_tools,
                self.must_include,
                self.must_not_include,
                self.max_tool_calls is not None,
                self.citations.required,
                self.citations.min_count > 0,
                self.citations.required_sources,
            ]
        )


@dataclass
class Case:
    id: str
    input: str
    name: str = ""
    safety: bool = False
    unstable: bool = False
    repeats: int | None = None
    tags: list[str] = field(default_factory=list)
    mode: str = "rules"
    expected: Expected = field(default_factory=Expected)
    rubric: list[str] = field(default_factory=list)


@dataclass
class Suite:
    cases: list[Case]
    suite_hash: str


@dataclass
class AgentConfig:
    url: str
    timeout_seconds: float = 30.0
    headers: dict[str, str] = field(default_factory=dict)
    output_path: str = "output"
    tool_calls_path: str = "tool_calls"
    citations_path: str = "citations"
    usage_path: str = "usage"
    cost_path: str = "cost_usd"
    trace_id_path: str = "trace_id"


@dataclass
class RunnerConfig:
    concurrency: int = 4
    unstable_repeats: int = 3


@dataclass
class PricingConfig:
    input_per_million_usd: float = 0.0
    output_per_million_usd: float = 0.0


@dataclass
class JudgeConfig:
    enabled: bool = True
    url: str = ""
    model: str = ""
    api_key: str = ""
    temperature: float = 0.0
    max_output_tokens: int = 600
    max_spend_usd: float = 2.0
    cache: bool = True
    timeout_seconds: float = 60.0
    pass_threshold: float = 1.0
    json_mode: bool = True
    pricing: PricingConfig = field(default_factory=PricingConfig)


@dataclass
class Thresholds:
    max_pass_rate_drop_points: float = 3.0
    max_cost_increase_pct: float = 20.0
    max_latency_increase_pct: float = 25.0


@dataclass
class BaselineConfig:
    path: Path = Path("baseline.json")


@dataclass
class StorageConfig:
    database: Path = Path(".release-gate/history.db")
    traces_dir: Path = Path(".release-gate/traces")


@dataclass
class ReportingConfig:
    summary_path: Path = Path("release-gate-summary.md")
    json_path: Path = Path("release-gate-report.json")
    max_table_rows: int = 25


@dataclass
class TracingConfig:
    enabled: bool = True
    service_name: str = "agent-release-gate"
    otlp_endpoint: str = ""


@dataclass
class GateConfig:
    version: int
    project: str
    base_dir: Path
    gate_path: Path
    cases_file: Path
    agent: AgentConfig
    runner: RunnerConfig
    pricing: PricingConfig
    judge: JudgeConfig
    thresholds: Thresholds
    baseline: BaselineConfig
    storage: StorageConfig
    reporting: ReportingConfig
    tracing: TracingConfig

    def public_dict(self) -> dict[str, Any]:
        """Secret-free representation used for config hashing and diagnostics."""
        data = asdict(self)
        for key in ("api_key",):
            data["judge"].pop(key, None)
        data["agent"].pop("headers", None)
        for key in ("base_dir", "gate_path", "cases_file"):
            data[key] = str(data[key])
        for key in ("baseline", "storage", "reporting"):
            for path_key, value in data[key].items():
                if isinstance(value, Path):
                    data[key][path_key] = str(value)
        data["agent"]["url"] = strip_url_query(data["agent"].get("url", ""))
        data["judge"]["url"] = strip_url_query(data["judge"].get("url", ""))
        return data


def strip_url_query(url: str) -> str:
    """Remove userinfo, query and fragment so URLs can be stored safely."""
    if "://" not in url:
        return url.split("?", 1)[0].split("#", 1)[0]
    scheme, rest = url.split("://", 1)
    authority, _, _ = rest.partition("/")
    # Keep the path.
    path = "/" + rest.split("/", 1)[1] if "/" in rest else ""
    path = path.split("?", 1)[0].split("#", 1)[0]
    host = authority.rsplit("@", 1)[-1]
    return f"{scheme}://{host}{path}"


# ---------------------------------------------------------------------------
# Runtime result models
# ---------------------------------------------------------------------------


@dataclass
class CheckResult:
    type: str
    name: str
    passed: bool
    message: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class AgentResponse:
    output: str
    tool_calls: list[dict[str, Any]]
    citations: list[dict[str, Any]]
    input_tokens: int
    output_tokens: int
    cost_usd: float
    usage_reported: bool
    duration_ms: float
    response_trace_id: str | None = None


@dataclass
class JudgeDecision:
    passed: bool
    score: float
    verdict: str
    reason: str
    criteria: list[dict[str, Any]]
    model: str
    cached: bool
    cache_key: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "model": self.model,
            "cached": self.cached,
            "cache_key": self.cache_key,
            "score": self.score,
            "verdict": self.verdict,
            "reason": self.reason,
            "criteria": self.criteria,
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "cost_usd": self.cost_usd,
        }
