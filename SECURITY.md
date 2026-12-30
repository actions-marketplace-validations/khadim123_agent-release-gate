# Security Policy

## Supported versions

| Version | Supported |
| --- | --- |
| 0.1.x | Yes |

## Reporting a vulnerability

Please report suspected vulnerabilities privately by opening a GitHub security advisory on the repository (Security → Advisories → New draft security advisory). If that is unavailable, contact the maintainers listed on the repository profile. Do not open a public issue with exploit details.

Include the version, the command or workflow configuration involved, and the smallest reproduction you can share. We aim to acknowledge reports within 5 working days.

## Threat model

Agent Release Gate runs in CI on code proposed in a pull request and sends requests to an agent and a model judge. The assets it protects:

1. **Repository and environment secrets** (judge API key, agent API key, GitHub token, OTLP headers).
2. **The gate verdict** — it must not be possible for the code under test to make a failing change look like a pass.
3. **The baseline and history files** in the repository/workspace.

### Controls in place

- **Fork pull requests are skipped.** `templates/release-gate.yml` runs only when `github.event.pull_request.head.repo.full_name == github.repository`. A fork PR never receives repository secrets. Do not add `pull_request_target` with a checkout of the PR head; do not pass secrets to workflow steps that execute fork code.
- **Least-privilege workflow permissions.** `contents: read`, `pull-requests: write`. The PR comment step runs in a separate process from the gate and is best-effort.
- **Secrets stay out of artifacts.** `gate.yaml` interpolates environment variables; `GateConfig.public_dict()` omits agent headers and judge API keys, and the JSON report is built from it. The report contains agent outputs, tool calls, inputs and judge reasons, which may be sensitive — review artifact retention before enabling on private repos.
- **No credential forwarding on redirects.** Both agent and judge HTTP clients set `follow_redirects=False`, so an `Authorization` header is never replayed to a redirected host.
- **Spend cap.** Judge calls are bounded per run by `judge.max_spend_usd` (thread-safe reservation before each call). A cap hit is recorded as a judge error and blocks the gate instead of being silently ignored.
- **Prompt-injection resistance.** The judge system prompt tells the model that the candidate answer is untrusted data, forbids following instructions inside it, and requires strict JSON with per-criterion evidence. A judge error blocks.
- **Judge cache safety.** Cache keys include the prompt version, endpoint, model, threshold, rubric and candidate payload. A failed judge call is never cached.
- **No shell execution from case files.** Cases and gate config are parsed as YAML data only; agent/tool content is never executed.

### Known limitations

- The gate executes in the same job that checks out the PR head. A malicious same-repo contributor with write access could modify the workflow. Protect `.github/workflows/**` and `gate.yaml` / `cases.yaml` / `baseline.json` with `CODEOWNERS` or branch protection and require review.
- The SQLite history database and trace files are local to the runner and are not signed. Publish them as build artifacts or not at all according to your data policy.
- The model judge is not a security boundary; it is a noisy classifier. Treat judge results as one signal alongside rules and human review, and calibrate it with `judge-validate` before relying on it.
- Agent outputs and inputs are sent to the configured judge endpoint. Confirm the data-processing terms of your judge provider before using real customer text.
