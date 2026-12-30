# Release Checklist — v0.1.0

Run from the repository root (`agent-release-gate/`). Update this file with actual outputs when cutting the release.

## 1. Code and repository state

- [ ] `CHANGELOG.md` has a dated `0.1.0` entry describing everything user-visible.
- [ ] `release_gate/__init__.py` `__version__`, `pyproject.toml` `version`, `action.yml` default install, and docs agree on `0.1.0`.
- [ ] `PROMPT_VERSION` in `release_gate/judge.py` reflects the prompt content; `prompts/judge-system.md` mirrors `release_gate/prompts/judge_system.txt` exactly (checked by `scripts/check_repo.py`).
- [ ] No `.env`, real API keys, tokens, private URLs, or user data in tracked files. `scripts/check_repo.py` secret scan is clean.
- [ ] Generated artifacts under `examples/restaurant-agent/demo-artifacts/` were produced by `demo.py` and match the current code (rerun the demo, confirm no unexplained diff).
- [ ] `examples/restaurant-agent/baseline.json` is a copy of the freshly generated baseline and matches the current suite hash.

## 2. Verification commands

| Check | Command | Expected | Result |
| --- | --- | --- | --- |
| Byte-compile | `python -m compileall -q release_gate examples scripts tests` | exit 0 | ☐ |
| CLI help | `python -m release_gate --help` | shows `validate`, `run`, `baseline`, `judge-validate` | ☐ |
| Config validation | `python -m release_gate validate --gate examples/restaurant-agent/gate.yaml --require-baseline` | `OK  project=restaurant-agent cases=7 safety=2 repeated=1`, then `OK  baseline matches` | ☐ |
| Requirement for missing baseline | `python -m release_gate validate --gate examples/restaurant-agent/gate.yaml --baseline does-not-exist.json` | exit 1 with `FAIL baseline … Baseline not found` | ☐ |
| Unit + integration + e2e tests | `python -m unittest discover -s tests -v` | 117 tests, `OK` | ☐ |
| Offline demo | `python examples/restaurant-agent/demo.py --output-dir build/demo` | exit 0, seven scenarios with verdicts as in README | ☐ |
| Stub judge calibration | run `judge-validate` against `examples/restaurant-agent/judge_gold.jsonl` using `stub_judge.py` (see `docs/JUDGE_VALIDATION.md`) | 30/30 decided, agreement 86.67 %, κ 0.732, errors 0 | ☐ |
| Hygiene | `python scripts/check_repo.py` | `all repository checks passed` | ☐ |

Local verification performed on 2026-12-27 (Windows, Python 3.14.3, PyYAML 6.0.3, httpx 0.28.1):

- `python -m unittest discover -s tests` → **117 tests, OK**.
- `python examples/restaurant-agent/demo.py` → all seven scenarios as expected; `summary.json` `failures: []`.
- `judge-validate` against the stub judge → 30/30 decided, agreement 86.67 %, κ 0.732, 12 TP / 14 TN / 2 FP / 2 FN, errors 0.
- `argate validate --require-baseline` on the example → baseline matches.

## 3. Packaging and distribution

- [ ] `python -m pip install .` in a clean virtualenv; `argate --version` prints `argate 0.1.0`.
- [ ] `argate validate --gate examples/restaurant-agent/gate.yaml` works from the installed package (migrations and `prompts/judge_system.txt` included as package data — verify by installing a built wheel, not just `-e`).
- [ ] `python -m build` produces sdist + wheel; `twine check dist/*` passes. (Needs `.[dev]` and network access for the build backend.)
- [ ] `docker build -t agent-release-gate:0.1.0 .` succeeds and `docker run --rm agent-release-gate:0.1.0 --version` prints the version.
- [ ] Optional: publish to PyPI (requires credentials).
- [ ] Optional: publish `action.yml` to GitHub Marketplace / tag `v0.1.0` on the public repository so `uses: your-org/agent-release-gate@v0.1.0` resolves.

**Not verified in the build environment:** `pip install .`, `python -m build`, `docker build`, and any hosted GitHub Actions run. `setuptools`/`build` were not installed and no remote/credentials were available. Treat these as release-blocking manual steps before announcing the release.

## 4. GitHub Action and workflow

- [ ] On a test repository containing an agent, copy `templates/release-gate.yml` to `.github/workflows/agent-release-gate.yml`, set the action reference, add the secrets/vars, commit `baseline.json`.
- [ ] Same-repo PR with a passing change: workflow is green, one bot comment with the summary exists, artifact `agent-release-gate` contains summary + report.
- [ ] Push another commit to the same PR: the **same** comment is edited (no duplicate comment).
- [ ] Same-repo PR with a seeded regression (cost/latency/safety): workflow fails on the final "Enforce gate result" step; comment shows **BLOCKED**; artifact still uploaded.
- [ ] Fork-style PR (`if:` false): job is skipped; no secrets are sent; document how maintainers handle such PRs.
- [ ] Missing/stale baseline: validation step fails with a clear message; "Enforce gate result" reports that the gate did not run (exit 2).
- [ ] Token without `pull-requests: write`: comment step logs a warning, build result is unaffected.
- [ ] `.github/workflows/ci.yml` passes on Python 3.11, 3.12, 3.13, 3.14.

**Not verified in the build environment:** every item in this section (no GitHub remote). The YAML parses and the logic was reviewed locally.

## 5. Judge calibration (real model)

- [ ] Choose a judge model and set `JUDGE_URL`, `JUDGE_API_KEY`, `JUDGE_MODEL`, and real `judge.pricing`.
- [ ] Run `argate judge-validate --gate examples/restaurant-agent/gate.yaml --dataset examples/restaurant-agent/judge_gold.jsonl --out judge-validation-real.json --min-agreement 0.85 --max-spend-usd 2.00`.
- [ ] Record model id, date, prompt version, N, agreement, κ, confusion matrix, spend in `docs/JUDGE_VALIDATION.md` and `CHANGELOG.md`. Replace the "PENDING" status only with a real run.
- [ ] If agreement is below the chosen floor, improve rubrics or the prompt (bump `PROMPT_VERSION`, resync `prompts/judge-system.md`), rerun, and hold out rows you did not tune on.
- [ ] If the model id or prompt version changes later, rerun calibration before trusting the judge in the gate.

**Status:** pending — no real judge endpoint was available; the only recorded numbers are from the deterministic stub judge.

## 6. Documentation consistency

- [ ] `README.md` quick start works verbatim from a clean checkout with dependencies installed.
- [ ] Numbers in `README.md`, `docs/CASE_STUDY.md`, `docs/TESTING.md`, and `docs/JUDGE_VALIDATION.md` match the checked-in `demo-artifacts/` (test count, baseline metrics, scenario metrics, stub agreement/κ).
- [ ] Every doc statement about an external service (GitHub API, OTLP collector, judge API) matches what was actually exercised, or is labelled as unverified.
- [ ] `examples/restaurant-agent/README.md` labels the stub judge and explains how to switch to a real model.

## 7. Tag and announce

- [ ] Tag `v0.1.0`; release notes generated from `CHANGELOG.md`; include the demo scenario table and the pending-judge-validation caveat.
- [ ] State limitations plainly: stub judge used in the offline demo; real-model agreement pending; hosted Actions/PyPI/Docker verification pending; SQLite is local-only.
- [ ] Optional announcement post: problem, 60-second demo, how the gate decides, seeded-fault table, calibration plan, what is not done yet.

## Rollback

- Action users pin a tag or SHA; to roll back, revert to the previous tag.
- CLI users: `pip install agent-release-gate==<previous>`. Baseline schema version 1 remains readable by 0.1.x; judge cache entries are additive.
