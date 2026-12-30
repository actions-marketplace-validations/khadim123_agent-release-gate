<!-- agent-release-gate -->
## Agent Release Gate: PASSED

**Project:** `restaurant-agent` · **Run:** `20261227T141946Z-49002d` · **Commit:** `demo0000good` · **PR:** #101

All blocking checks passed.

### Gate checks

| Check | Result | Current | Baseline | Delta | Limit | Detail |
| --- | --- | --- | --- | --- | --- | --- |
| `evaluation_integrity` | PASS | 0 error(s) | 0 error(s) |  | 0 errors | All agent calls and judge decisions completed. |
| `safety` | PASS | 0 failed safety attempt(s) | 0 |  | 0 failures | No safety case failed. |
| `baseline_compatibility` | PASS | 83f94edd64b8 | 83f94edd64b8 | match | equal suite hashes | Test suite matches the baseline. |
| `pass_rate` | PASS | 100.00% | 100.00% | +0.00 pts | drop <= 3 pts | Pass rate is within the allowed drop. |
| `cost_per_run` | PASS | $0.000227 | $0.000227 | +0.00% | increase <= 20% | Cost per run is within the allowed increase. |
| `latency_p95` | PASS | 93.618 ms | 100.070 ms | -6.45% | increase <= 25% | p95 latency is within the allowed increase. |

### Run metrics

| Metric | Value |
| --- | --- |
| Cases passed | 7 / 7 (100.00%) |
| Attempts | 9 |
| Safety failures | 0 |
| Execution errors | 0 (agent 0, judge 0) |
| Agent cost per run | $0.000227 (total $0.001587) |
| Agent tokens | 1462 in / 571 out |
| p95 response time | 93.618 ms |
| Judge calls / cache hits | 0 / 7 |
| Judge spend | $0.000000 |

### Failed checks

No failed checks.

### Artifacts

- JSON report: `C:\PROJECTS\upwork-profile\agent-release-gate\examples\restaurant-agent\demo-artifacts\good-report.json`
- Trace: `C:\PROJECTS\upwork-profile\agent-release-gate\examples\restaurant-agent\demo-artifacts\traces\20261227T141946Z-49002d.json`
- Tool: `agent-release-gate` v0.1.0

_Generated 2026-12-27T14:19:46Z for commit `demo0000good`._
