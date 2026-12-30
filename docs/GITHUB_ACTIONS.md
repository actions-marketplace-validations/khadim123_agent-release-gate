# GitHub Actions

The repository ships two pieces:

- `action.yml` at the repository root — a composite action that installs the CLI and runs validate → run → comment → upload → enforce.
- `templates/release-gate.yml` — a ready-to-copy consumer workflow. Copy it to `.github/workflows/agent-release-gate.yml` in the repository that contains your agent.

No Marketplace publication has happened yet. Replace `your-org/agent-release-gate@v0.1.0` with the actual owner/repo and tag (or `./path` if the action lives in the same repository), and pin to a commit SHA if you want immutable references.

## Consumer setup

```yaml
permissions:
  contents: read
  pull-requests: write

jobs:
  release-gate:
    runs-on: ubuntu-latest
    if: github.event.pull_request.head.repo.full_name == github.repository
    steps:
      - uses: actions/checkout@v4
      - name: Run Agent Release Gate
        uses: your-org/agent-release-gate@v0.1.0
        with:
          gate: gate.yaml
          working-directory: .
          upsert-comment: "true"
        env:
          AGENT_URL: ${{ secrets.AGENT_URL }}
          AGENT_API_KEY: ${{ secrets.AGENT_API_KEY }}
          JUDGE_URL: ${{ secrets.JUDGE_URL }}
          JUDGE_API_KEY: ${{ secrets.JUDGE_API_KEY }}
          JUDGE_MODEL: ${{ vars.JUDGE_MODEL }}
```

Repository configuration:

| Kind | Name | Used for |
| --- | --- | --- |
| Secret | `AGENT_URL` | `agent.url` in `gate.yaml` (`${AGENT_URL}`) |
| Secret | `AGENT_API_KEY` | `Authorization` header value (demo uses `Bearer ${AGENT_API_KEY}`) |
| Secret | `JUDGE_URL` | `judge.url`, OpenAI-compatible `/chat/completions` |
| Secret | `JUDGE_API_KEY` | `judge.api_key`, sent as `Authorization: Bearer …` |
| Variable | `JUDGE_MODEL` | `judge.model` |
| Secret (optional) | `OTEL_EXPORTER_OTLP_ENDPOINT` | OTLP/JSON collector base URL |
| Secret (optional) | `OTEL_EXPORTER_OTLP_HEADERS` | `key=value,key2=value2` for the collector |

If `gate.yaml` references `${VAR}` without a default and the variable is unset, validation fails with exit 2 before any agent or judge call. Use `${VAR:-default}` only for non-secrets such as local demo endpoints.

If the agent under test is not already deployed, start it in a step **before** the gate step, inside the same job. The job only runs for same-repository PRs, so that step sees repository secrets only for code from this repository (and for same-repository branches written by collaborators who already have write access).

## Action inputs

| Input | Default | Description |
| --- | --- | --- |
| `gate` | `gate.yaml` | Gate config path, relative to `working-directory` |
| `cases` | `""` | Overrides `suite.cases_file` when set |
| `baseline` | `""` | Overrides `baseline.path` when set |
| `working-directory` | `.` | Directory containing the gate config; all CLI calls run from here |
| `python-version` | `3.12` | Python used by `actions/setup-python` and `pip` |
| `require-baseline` | `true` | Adds `--require-baseline` to `validate` |
| `summary-file` | `release-gate-summary.md` | Markdown summary path, relative to `working-directory` |
| `report-file` | `release-gate-report.json` | JSON report path, relative to `working-directory` |
| `upsert-comment` | `true` | Post/update the sticky PR comment on `pull_request` events |
| `github-token` | `${{ github.token }}` | Token for the comment; needs `pull-requests: write` |
| `pr-number` | `""` | Overrides the PR number from the event |

Outputs: `verdict` (`passed`, `blocked`, or `baseline`) and `exit-code` (`0`, `1`, or `2`).

## What each step does

1. **Set up Python** and **Install Agent Release Gate** — `pip install "$GITHUB_ACTION_PATH"` (the action's own code, not the PR).
2. **Validate gate configuration** — `argate validate --gate <gate> [--cases …] [--baseline …] --require-baseline`. Fails fast with exit 1 if the baseline file is missing or its suite hash does not match the current cases, and with exit 2 on malformed YAML or missing env vars. The gate run does not start in that case.
3. **Run release gate** — `argate run … --summary <summary> --json <report>` with `continue-on-error`; the exit code is captured into `steps.gate.outputs.exit_code` and the step itself succeeds so later steps still run.
4. **Read verdict** — reads `run.verdict` from the JSON report into `steps.summary.outputs.verdict`.
5. **Upsert PR comment** — `scripts/upsert_pr_comment.py --summary … --report … --pr-number …`. Finds the bot comment that contains `<!-- agent-release-gate -->` and edits it, or creates one. Failures (missing permission, 404, 422, network) are warnings and never fail the job.
6. **Upload gate artifacts** — uploads the summary and JSON report as the `agent-release-gate` artifact (14-day retention). Contains agent outputs; review before enabling on private repositories.
7. **Enforce gate result** — always runs. Exit code 0 passes, 1 fails the build with an annotation telling the author to look at the summary, anything else (or empty when the gate never ran) fails as an evaluation failure.

The summary is also appended to `$GITHUB_STEP_SUMMARY` by the CLI, so it shows on the workflow run page even when the comment step is skipped.

## Secrets and fork pull requests

The template runs only when the PR head is in the same repository:

```yaml
if: github.event.pull_request.head.repo.full_name == github.repository
```

- **Fork PRs** are skipped entirely. They never receive `AGENT_API_KEY`, `JUDGE_API_KEY`, or the write-capable token that could be read by code executed from the PR (for example a local agent started in the job). This is the deliberate answer to "API keys exposed by outside pull requests": do not give secrets to forked code.
- Never switch to `pull_request_target` with `actions/checkout` of the PR head to "make forks work". That pattern runs trusted secrets alongside untrusted code. If forks must be evaluated, have a maintainer pull the changes into a same-repository branch after reviewing them, or run the contributor's agent behind an isolated, credential-less endpoint with its own budget.
- If you mark **Agent Release Gate** as a required status check, note that skipped jobs report as skipped. A fork PR will need a maintainer to re-run the change on a trusted branch before merging, or a ruleset exception.
- Workflow permissions are minimal: `contents: read`, `pull-requests: write`. `pull_request` workflows from forks get a read-only token regardless.
- Two different PRs each have their own comment; re-runs on the same PR edit the same comment. `concurrency` cancels superseded runs on the same ref.

## Baseline workflow

The baseline is a committed file (`baseline.json`) that represents the reference metrics for a suite on `main`.

**Create it the first time**

```bash
argate baseline --gate gate.yaml            # writes baseline.path when the run is clean
git add baseline.json
git commit -m "chore: add agent release baseline"
```

The command runs the real agent and judge against the current working tree, so run it where secrets for the real endpoints are available (locally with a `.env`-style export, or in a one-off workflow on `main`). Credentials are not part of the baseline file. A baseline is written only when there are zero agent errors, zero judge errors and zero failed safety attempts; otherwise the command exits 1 and leaves the old file alone.

**Refresh it**

Refresh deliberately on `main`, in the same PR that changes the suite or after a planned quality/cost/latency shift is merged:

1. Update tests, prompts or the agent in a normal PR. If cases changed, the gate blocks with `baseline_compatibility` until the baseline is refreshed — that is expected.
2. After merge (or in the same PR once metrics are accepted), run `argate baseline --gate gate.yaml --git-sha <sha> --git-branch main` and commit `baseline.json`.
3. Open a small "refresh baseline" PR. Reviewers see the JSON diff (metrics only).

To keep `main` fresh automatically, add a separate workflow on `push: branches: [main]` that runs `argate baseline` and opens a PR with the updated `baseline.json` (or commits with a bot identity) — only if your team is comfortable with automated baseline updates. The default template does not do this.

**Check what the baseline currently covers**

```bash
argate validate --gate gate.yaml --require-baseline
# OK  baseline matches: .../baseline.json
```

## Troubleshooting

| Symptom | Likely cause | Fix |
| --- | --- | --- |
| `error: Unknown key(s) in agent: foo` (exit 2) | Typo or unsupported key; the section name is included | Compare with the config table in `README.md`; unknown keys are rejected on purpose |
| `error: Environment variable 'JUDGE_API_KEY' is not set and has no default` | Missing secret or wrong env wiring | Add the repository secret and pass it in `env:` of the gate step |
| Validation fails with `Baseline not found` | Baseline never created or `baseline.path` wrong | Run `argate baseline` on `main` and commit the file; check `working-directory` |
| Validation fails with `suite_hash … does not match` | Cases, rubric, rules, or repeat settings changed without refreshing the baseline | Refresh `baseline.json` on `main` if the suite change is intentional |
| Gate blocks on `evaluation_integrity` with `judge_error` | Judge endpoint down, bad key, model name wrong, malformed JSON, or spend cap hit | Read the first `judge_error` message in the summary/report; check `judge.model` and `JUDGE_API_KEY`; raise `judge.max_spend_usd` if the cap was reached |
| Gate blocks on `evaluation_integrity` with `agent_error` | Agent unreachable from the runner, auth failed, timeout too short | Confirm the URL is reachable from GitHub-hosted runners (not `127.0.0.1` unless your step starts the agent locally); increase `agent.timeout_seconds` |
| `latency_p95` blocks on a tiny change | Low absolute latency is noisy (e.g. 80 ms → 110 ms), cold starts, or a real regression | Check the report's attempt durations; increase repeats for noisy hosts or raise `max_latency_increase_pct`; keep one pooled client per run (already the default) |
| PR comment missing | Fork PR, `upsert-comment: false`, missing `pull-requests: write`, or the token is read-only | Check the "Upsert PR comment" step log; the summary is still in the artifact and step summary |
| Cost blocks even though token counts barely changed | The agent returned a `cost_usd` field, which takes precedence over `pricing` | Either align the reported cost with your price sheet or stop returning `cost_usd` and rely on token pricing |
| `argate: command not found` locally | Package not installed | Use `python -m release_gate` or `pip install -e .` |
| Demo or unit tests hang/slow on Windows | Cold HTTP client construction per request (was a real bug) | Fixed in `_http.py:make_http_client` (one cached SSL context, one pooled client per run) |

## Notes for the bundled CI workflow

`.github/workflows/ci.yml` runs on Python 3.11, 3.12, 3.13 and 3.14: installs the package, checks `argate --version` and `argate validate --require-baseline`, byte-compiles, runs the full unittest suite, runs the offline demo into a temp directory, uploads demo evidence. A second job runs `scripts/check_repo.py` and checks the generated gold dataset is in sync with `scripts/build_judge_gold.py`. That workflow has **not** been executed on GitHub from this build environment; it was only YAML-validated locally.
