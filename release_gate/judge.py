"""Model-judge client with strict JSON parsing, SQLite caching and a spend cap."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import threading
from pathlib import Path
from typing import Any

import httpx

from ._http import make_http_client
from .models import AgentResponse, Case, CheckResult, JudgeConfig, JudgeDecision
from .storage import JudgeCache

SYSTEM_PROMPT_PATH = Path(__file__).parent / "prompts" / "judge_system.txt"
PROMPT_VERSION = "judge-v1"


class JudgeError(RuntimeError):
    """The judge could not produce a valid decision."""

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind


class JudgeBudgetExceeded(JudgeError):
    def __init__(self, message: str):
        super().__init__("budget_exceeded", message)


def load_system_prompt() -> str:
    return SYSTEM_PROMPT_PATH.read_text(encoding="utf-8")


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _estimate_tokens(text: str) -> int:
    # Deliberately conservative: about three characters per token for English/JSON.
    return max(1, math.ceil(len(text) / 3))


def _extract_json_object(content: str) -> dict[str, Any]:
    text = content.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start == -1 or end <= start:
            raise JudgeError("invalid_json", "judge response did not contain a JSON object")
        try:
            parsed = json.loads(text[start : end + 1])
        except json.JSONDecodeError as exc:
            raise JudgeError("invalid_json", f"judge response was not valid JSON: {exc.msg}") from exc
    if not isinstance(parsed, dict):
        raise JudgeError("invalid_json", "judge response must be a JSON object")
    return parsed


def _parse_decision(content: str, rubric: list[str], pass_threshold: float) -> tuple[bool, float, str, str, list[dict[str, Any]]]:
    parsed = _extract_json_object(content)
    raw_criteria = parsed.get("criteria")
    if not isinstance(raw_criteria, list) or len(raw_criteria) != len(rubric):
        raise JudgeError(
            "invalid_schema",
            f"judge returned {len(raw_criteria) if isinstance(raw_criteria, list) else 'no'} criteria; expected {len(rubric)}",
        )
    criteria: list[dict[str, Any]] = []
    met_count = 0
    for index, (item, expected_text) in enumerate(zip(raw_criteria, rubric)):
        if not isinstance(item, dict):
            raise JudgeError("invalid_schema", f"criterion {index + 1} must be an object")
        met = item.get("met")
        if not isinstance(met, bool):
            raise JudgeError("invalid_schema", f"criterion {index + 1} has a non-boolean 'met' value")
        evidence = item.get("evidence", "")
        if not isinstance(evidence, str):
            raise JudgeError("invalid_schema", f"criterion {index + 1} has a non-string 'evidence' value")
        criteria.append(
            {
                "criterion": expected_text,
                "met": met,
                "evidence": evidence.strip()[:1000],
            }
        )
        met_count += 1 if met else 0
    score = round(met_count / len(rubric), 6) if rubric else 0.0
    passed = bool(rubric) and score + 1e-9 >= pass_threshold
    verdict = "pass" if passed else "fail"
    reason = parsed.get("reason", "")
    if not isinstance(reason, str):
        reason = ""
    return passed, score, verdict, reason.strip()[:2000], criteria


class JudgeClient:
    """Calls an OpenAI-compatible chat completions endpoint for rubric grading."""

    def __init__(self, config: JudgeConfig, db_path: str | Path, *, system_prompt: str | None = None):
        self.config = config
        self.system_prompt = system_prompt or load_system_prompt()
        self.cache = JudgeCache(db_path) if config.cache else None
        self._http = make_http_client(config.timeout_seconds)
        self._lock = threading.Lock()
        self._spent_usd = 0.0
        self._reserved_usd = 0.0
        self.calls_made = 0
        self.cache_hits = 0

    @property
    def spent_usd(self) -> float:
        with self._lock:
            return round(self._spent_usd, 8)

    def _price(self, prompt_tokens: int, completion_tokens: int) -> float:
        pricing = self.config.pricing
        return (prompt_tokens * pricing.input_per_million_usd + completion_tokens * pricing.output_per_million_usd) / 1_000_000

    def _reserve(self, worst_case_cost: float) -> None:
        with self._lock:
            if self._spent_usd + self._reserved_usd + worst_case_cost > self.config.max_spend_usd + 1e-12:
                raise JudgeBudgetExceeded(
                    f"judge spend cap ${self.config.max_spend_usd:.4f} would be exceeded "
                    f"(spent ${self._spent_usd:.4f}, reserved ${self._reserved_usd:.4f}, next call up to ${worst_case_cost:.4f})"
                )
            self._reserved_usd += worst_case_cost

    def _settle(self, reserved: float, actual: float) -> None:
        with self._lock:
            self._reserved_usd = max(0.0, self._reserved_usd - reserved)
            self._spent_usd += actual
            self.calls_made += 1

    def evaluate(
        self,
        case: Case,
        response: AgentResponse,
        rule_checks: list[CheckResult] | None = None,
    ) -> JudgeDecision:
        if not case.rubric:
            raise JudgeError("invalid_request", "judge called for a case without rubric criteria")
        constraints = [
            {"name": check.name, "passed": check.passed, "message": check.message}
            for check in (rule_checks or [])
        ]
        payload = {
            "case_input": case.input,
            "rubric": case.rubric,
            "constraints": constraints,
            "candidate": {
                "output": response.output,
                "tool_calls": response.tool_calls,
                "citations": response.citations,
            },
        }
        user_content = _canonical(payload)
        cache_basis = {
            "prompt_version": PROMPT_VERSION,
            "model": self.config.model,
            "endpoint": self.config.url.split("?", 1)[0],
            "pass_threshold": self.config.pass_threshold,
            "rubric": case.rubric,
            "payload": payload,
        }
        cache_key = hashlib.sha256(_canonical(cache_basis).encode("utf-8")).hexdigest()

        if self.cache is not None:
            cached = self.cache.get(cache_key)
            if cached is not None:
                with self._lock:
                    self.cache_hits += 1
                return JudgeDecision(
                    passed=bool(cached["passed"]),
                    score=float(cached["score"]),
                    verdict=str(cached["verdict"]),
                    reason=str(cached.get("reason", "")),
                    criteria=list(cached.get("criteria", [])),
                    model=self.config.model,
                    cached=True,
                    cache_key=cache_key,
                    prompt_tokens=0,
                    completion_tokens=0,
                    cost_usd=0.0,
                )

        est_prompt = _estimate_tokens(self.system_prompt + user_content)
        worst_case_cost = self._price(est_prompt, self.config.max_output_tokens)
        self._reserve(worst_case_cost)

        actual = 0.0
        settled = False
        try:
            body: dict[str, Any] = {
                "model": self.config.model,
                "temperature": self.config.temperature,
                "max_tokens": self.config.max_output_tokens,
                "messages": [
                    {"role": "system", "content": self.system_prompt},
                    {"role": "user", "content": user_content},
                ],
            }
            if self.config.json_mode:
                body["response_format"] = {"type": "json_object"}
            headers = {"Content-Type": "application/json", "Accept": "application/json"}
            if self.config.api_key:
                headers["Authorization"] = f"Bearer {self.config.api_key}"
            try:
                http_response = self._http.post(self.config.url, headers=headers, json=body)
            except httpx.TimeoutException as exc:
                raise JudgeError("timeout", f"judge request timed out after {self.config.timeout_seconds}s") from exc
            except httpx.HTTPError as exc:
                raise JudgeError("connection_error", f"judge request failed: {type(exc).__name__}") from exc
            if http_response.status_code < 200 or http_response.status_code >= 300:
                snippet = " ".join(http_response.text.split())[:200]
                raise JudgeError("http_error", f"judge returned HTTP {http_response.status_code}: {snippet}")
            try:
                data = http_response.json()
                content = data["choices"][0]["message"]["content"]
            except (ValueError, KeyError, IndexError, TypeError) as exc:
                raise JudgeError("invalid_response", "judge response is missing choices[0].message.content") from exc
            if not isinstance(content, str):
                raise JudgeError("invalid_response", "judge message content must be a string")

            usage = data.get("usage") if isinstance(data, dict) else None
            prompt_tokens = 0
            completion_tokens = 0
            if isinstance(usage, dict):
                try:
                    prompt_tokens = max(0, int(usage.get("prompt_tokens", 0)))
                    completion_tokens = max(0, int(usage.get("completion_tokens", 0)))
                except (TypeError, ValueError):
                    prompt_tokens = completion_tokens = 0
            if prompt_tokens == 0 and completion_tokens == 0:
                # Charge conservative estimates when a gateway omits usage.
                prompt_tokens = est_prompt
                completion_tokens = min(self.config.max_output_tokens, _estimate_tokens(content))
            actual = self._price(prompt_tokens, completion_tokens)

            passed, score, verdict, reason, criteria = _parse_decision(content, case.rubric, self.config.pass_threshold)
            decision = JudgeDecision(
                passed=passed,
                score=score,
                verdict=verdict,
                reason=reason,
                criteria=criteria,
                model=self.config.model,
                cached=False,
                cache_key=cache_key,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                cost_usd=round(actual, 8),
            )
            self._settle(worst_case_cost, actual)
            settled = True
            if self.cache is not None:
                self.cache.put(
                    cache_key,
                    self.config.model,
                    {
                        "passed": decision.passed,
                        "score": decision.score,
                        "verdict": decision.verdict,
                        "reason": decision.reason,
                        "criteria": decision.criteria,
                        "prompt_tokens": prompt_tokens,
                        "completion_tokens": completion_tokens,
                        "cost_usd": decision.cost_usd,
                    },
                )
            return decision
        finally:
            if not settled:
                with self._lock:
                    self._reserved_usd = max(0.0, self._reserved_usd - worst_case_cost)

    def close(self) -> None:
        self._http.close()
        if self.cache is not None:
            self.cache.close()
