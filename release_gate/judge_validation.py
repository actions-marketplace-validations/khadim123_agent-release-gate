"""Offline judge validation against human-labelled answers."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .judge import JudgeClient, JudgeError
from .loader import ConfigError
from .models import AgentResponse, Case


def load_gold_dataset(path: str | Path) -> list[dict[str, Any]]:
    dataset_path = Path(path)
    if not dataset_path.is_file():
        raise ConfigError(f"Judge validation dataset not found: {dataset_path}")
    samples: list[dict[str, Any]] = []
    seen: set[str] = set()
    for line_number, line in enumerate(dataset_path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            raw = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ConfigError(f"{dataset_path}:{line_number}: invalid JSON: {exc.msg}") from exc
        if not isinstance(raw, dict):
            raise ConfigError(f"{dataset_path}:{line_number}: sample must be an object")
        sample_id = raw.get("id")
        if not isinstance(sample_id, str) or not sample_id.strip():
            raise ConfigError(f"{dataset_path}:{line_number}: id is required")
        if sample_id in seen:
            raise ConfigError(f"{dataset_path}:{line_number}: duplicate id {sample_id}")
        seen.add(sample_id)
        if not isinstance(raw.get("input"), str) or not raw["input"].strip():
            raise ConfigError(f"{dataset_path}:{line_number}: input is required")
        rubric = raw.get("rubric")
        if not isinstance(rubric, list) or not rubric or not all(isinstance(item, str) and item.strip() for item in rubric):
            raise ConfigError(f"{dataset_path}:{line_number}: rubric must be a non-empty list of strings")
        if raw.get("human_verdict") not in ("pass", "fail"):
            raise ConfigError(f"{dataset_path}:{line_number}: human_verdict must be 'pass' or 'fail'")
        candidate = raw.get("candidate")
        if not isinstance(candidate, dict) or not isinstance(candidate.get("output"), str):
            raise ConfigError(f"{dataset_path}:{line_number}: candidate.output is required")
        if not isinstance(candidate.get("tool_calls", []), list) or not isinstance(candidate.get("citations", []), list):
            raise ConfigError(f"{dataset_path}:{line_number}: candidate tool_calls and citations must be lists")
        samples.append(raw)
    if not samples:
        raise ConfigError(f"No samples found in {dataset_path}")
    return samples


def cohen_kappa(human: list[bool], judge: list[bool]) -> float:
    n = len(human)
    if n == 0:
        return 0.0
    agreed = sum(1 for a, b in zip(human, judge) if a == b) / n
    human_pass = sum(1 for value in human if value) / n
    judge_pass = sum(1 for value in judge if value) / n
    expected = human_pass * judge_pass + (1 - human_pass) * (1 - judge_pass)
    if abs(1.0 - expected) < 1e-12:
        return 1.0 if agreed >= 1.0 else 0.0
    return (agreed - expected) / (1.0 - expected)


def validate_judge(
    judge_config: Any,
    samples: list[dict[str, Any]],
    *,
    db_path: str | Path,
    dataset_label: str = "",
) -> dict[str, Any]:
    client = JudgeClient(judge_config, db_path)
    results: list[dict[str, Any]] = []
    try:
        for sample in samples:
            case = Case(
                id=sample["id"],
                input=sample["input"],
                mode="judge",
                rubric=list(sample["rubric"]),
            )
            candidate = sample["candidate"]
            response = AgentResponse(
                output=candidate["output"],
                tool_calls=list(candidate.get("tool_calls", [])),
                citations=list(candidate.get("citations", [])),
                input_tokens=0,
                output_tokens=0,
                cost_usd=0.0,
                usage_reported=True,
                duration_ms=0.0,
            )
            entry: dict[str, Any] = {
                "id": sample["id"],
                "case_id": sample.get("case_id", ""),
                "human_verdict": sample["human_verdict"],
                "judge_verdict": None,
                "score": None,
                "correct": None,
                "cached": None,
                "reason": "",
                "error": None,
                "judge_cost_usd": 0.0,
            }
            try:
                decision = client.evaluate(case, response, [])
            except JudgeError as exc:
                entry["error"] = f"{exc.kind}: {exc}"
            else:
                entry["judge_verdict"] = decision.verdict
                entry["score"] = decision.score
                entry["correct"] = (decision.verdict == sample["human_verdict"])
                entry["cached"] = decision.cached
                entry["reason"] = decision.reason
                entry["judge_cost_usd"] = decision.cost_usd
            results.append(entry)
    finally:
        client.close()

    decided = [entry for entry in results if entry["judge_verdict"] is not None]
    human = [entry["human_verdict"] == "pass" for entry in decided]
    predicted = [entry["judge_verdict"] == "pass" for entry in decided]
    correct = sum(1 for a, b in zip(human, predicted) if a == b)
    agreement = round(correct / len(decided), 6) if decided else 0.0
    confusion = {
        "true_pass": sum(1 for h, j in zip(human, predicted) if h and j),
        "true_fail": sum(1 for h, j in zip(human, predicted) if not h and not j),
        "false_pass": sum(1 for h, j in zip(human, predicted) if not h and j),
        "false_fail": sum(1 for h, j in zip(human, predicted) if h and not j),
    }
    return {
        "schema_version": 1,
        "created_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "dataset": dataset_label,
        "judge_model": judge_config.model,
        "samples_total": len(samples),
        "decided": len(decided),
        "errors": len(results) - len(decided),
        "correct": correct,
        "agreement": agreement,
        "cohen_kappa": round(cohen_kappa(human, predicted), 6),
        "confusion_matrix": confusion,
        "judge_spend_usd": client.spent_usd,
        "judge_calls_made": client.calls_made,
        "judge_cache_hits": client.cache_hits,
        "results": results,
    }
