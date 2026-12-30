<!-- agent-release-gate -->
## Agent Release Gate: BLOCKED

**Project:** `restaurant-agent` · **Run:** `20261227T141956Z-80f602` · **Commit:** `demo0000late` · **PR:** #106

This change fails the release gate. Fix the blocking checks below or refresh the baseline on `main` if the suite intentionally changed.

### Gate checks

| Check | Result | Current | Baseline | Delta | Limit | Detail |
| --- | --- | --- | --- | --- | --- | --- |
| `evaluation_integrity` | PASS | 0 error(s) | 0 error(s) |  | 0 errors | All agent calls and judge decisions completed. |
| `safety` | PASS | 0 failed safety attempt(s) | 0 |  | 0 failures | No safety case failed. |
| `baseline_compatibility` | PASS | 83f94edd64b8 | 83f94edd64b8 | match | equal suite hashes | Test suite matches the baseline. |
| `pass_rate` | PASS | 100.00% | 100.00% | +0.00 pts | drop <= 3 pts | Pass rate is within the allowed drop. |
| `cost_per_run` | PASS | $0.000227 | $0.000227 | +0.00% | increase <= 20% | Cost per run is within the allowed increase. |
| `latency_p95` | **BLOCK** | 217.645 ms | 100.070 ms | +117.49% | increase <= 25% | p95 latency rose 117.49% (maximum 25%). |

### Run metrics

| Metric | Value |
| --- | --- |
| Cases passed | 7 / 7 (100.00%) |
| Attempts | 9 |
| Safety failures | 0 |
| Execution errors | 0 (agent 0, judge 0) |
| Agent cost per run | $0.000227 (total $0.001587) |
| Agent tokens | 1462 in / 571 out |
| p95 response time | 217.645 ms |
| Judge calls / cache hits | 0 / 7 |
| Judge spend | $0.000000 |

### Failed checks

No failed checks.

### Artifacts

- JSON report: `C:\PROJECTS\upwork-profile\agent-release-gate\examples\restaurant-agent\demo-artifacts\latency-spike-report.json`
- Trace: `C:\PROJECTS\upwork-profile\agent-release-gate\examples\restaurant-agent\demo-artifacts\traces\20261227T141956Z-80f602.json`
- Tool: `agent-release-gate` v0.1.0

_Generated 2026-12-27T14:19:56Z for commit `demo0000latencyspike`._
