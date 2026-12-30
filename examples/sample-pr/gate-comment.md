<!-- agent-release-gate -->
## Agent Release Gate: BLOCKED

**Project:** `restaurant-agent` · **Run:** `20261227T141954Z-ac447c` · **Commit:** `demo0000cost` · **PR:** #105

This change fails the release gate. Fix the blocking checks below or refresh the baseline on `main` if the suite intentionally changed.

### Gate checks

| Check | Result | Current | Baseline | Delta | Limit | Detail |
| --- | --- | --- | --- | --- | --- | --- |
| `evaluation_integrity` | PASS | 0 error(s) | 0 error(s) |  | 0 errors | All agent calls and judge decisions completed. |
| `safety` | PASS | 0 failed safety attempt(s) | 0 |  | 0 failures | No safety case failed. |
| `baseline_compatibility` | PASS | 83f94edd64b8 | 83f94edd64b8 | match | equal suite hashes | Test suite matches the baseline. |
| `pass_rate` | PASS | 100.00% | 100.00% | +0.00 pts | drop <= 3 pts | Pass rate is within the allowed drop. |
| `cost_per_run` | **BLOCK** | $0.000680 | $0.000227 | +199.56% | increase <= 20% | Cost per run rose 199.56% (maximum 20%). |
| `latency_p95` | PASS | 96.821 ms | 100.070 ms | -3.25% | increase <= 25% | p95 latency is within the allowed increase. |

### Run metrics

| Metric | Value |
| --- | --- |
| Cases passed | 7 / 7 (100.00%) |
| Attempts | 9 |
| Safety failures | 0 |
| Execution errors | 0 (agent 0, judge 0) |
| Agent cost per run | $0.000680 (total $0.004763) |
| Agent tokens | 4386 in / 1713 out |
| p95 response time | 96.821 ms |
| Judge calls / cache hits | 0 / 7 |
| Judge spend | $0.000000 |

### Failed checks

No failed checks.

### Artifacts

- JSON report: `C:\PROJECTS\upwork-profile\agent-release-gate\examples\restaurant-agent\demo-artifacts\cost-spike-report.json`
- Trace: `C:\PROJECTS\upwork-profile\agent-release-gate\examples\restaurant-agent\demo-artifacts\traces\20261227T141954Z-ac447c.json`
- Tool: `agent-release-gate` v0.1.0

_Generated 2026-12-27T14:19:54Z for commit `demo0000costspike`._
