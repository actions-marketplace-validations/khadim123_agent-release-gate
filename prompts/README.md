# Prompts

Reusable prompts for building, calibrating, and reviewing Agent Release Gate (and, with small edits, any similar release-gate project). They are written for a coding agent working in this repository and encode the project's non-negotiables: offline-testable logic, fail-closed gating, no fabricated metrics, secrets kept out of code and artifacts.

| Prompt | Use it when | Inputs to attach |
| --- | --- | --- |
| [`00-project-master-prompt.md`](00-project-master-prompt.md) | Starting the project from scratch or re-baselining an agent build | The one-page plan, current repo state |
| [`01-week1-runner.md`](01-week1-runner.md) | Building the suite loader, agent HTTP client, rule checks, repeats, metrics, SQLite | `gate.yaml` / `cases.yaml` shape, agent response example |
| [`02-week2-judge.md`](02-week2-judge.md) | Building or changing the model judge, cache, spend cap, and validation tooling | Judge endpoint details, rubrics, hand-labelled rows |
| [`03-week3-baseline-actions.md`](03-week3-baseline-actions.md) | Adding baseline comparison, thresholds, PR summary, GitHub Action, fork safety | Existing gate checks, workflow permissions policy |
| [`04-week4-tracing-release.md`](04-week4-tracing-release.md) | Tracing, example project, docs, packaging, release | OTLP endpoint expectations, release targets |
| [`judge-system.md`](judge-system.md) | The exact system prompt the judge uses (mirrors `release_gate/prompts/judge_system.txt`) | — |
| [`test-case-author.md`](test-case-author.md) | Turning real agent failures or policies into YAML cases and rubrics | Agent description, tool list, 5–10 real transcripts |
| [`judge-calibration.md`](judge-calibration.md) | Planning and interpreting a `judge-validate` run against a real model | Dataset, judge model, agreement floor |
| [`code-reviewer.md`](code-reviewer.md) | Reviewing a PR to this repo before merge | The diff, test output |

## Tips for using them

- Paste the prompt as the first message; attach the referenced files or diff rather than describing them from memory.
- Every prompt asks the agent to report what it actually ran and what it could not verify. Keep that section — it is how claims stay honest.
- `judge-system.md` is enforced by `scripts/check_repo.py`: if you edit the judge instructions, edit `release_gate/prompts/judge_system.txt`, bump `PROMPT_VERSION` in `release_gate/judge.py`, and copy the new text between the markers in `judge-system.md`.
- These prompts target the stack actually used here (Python ≥ 3.11, `argate` CLI, stdlib `unittest`, runtime deps only PyYAML + httpx). If you port the project, adjust the stack section, not the gates.
