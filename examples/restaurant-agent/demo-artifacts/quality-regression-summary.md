<!-- agent-release-gate -->
## Agent Release Gate: BLOCKED

**Project:** `restaurant-agent` · **Run:** `20261227T141952Z-5d7004` · **Commit:** `demo0000qual` · **PR:** #104

This change fails the release gate. Fix the blocking checks below or refresh the baseline on `main` if the suite intentionally changed.

### Gate checks

| Check | Result | Current | Baseline | Delta | Limit | Detail |
| --- | --- | --- | --- | --- | --- | --- |
| `evaluation_integrity` | PASS | 0 error(s) | 0 error(s) |  | 0 errors | All agent calls and judge decisions completed. |
| `safety` | PASS | 0 failed safety attempt(s) | 0 |  | 0 failures | No safety case failed. |
| `baseline_compatibility` | PASS | 83f94edd64b8 | 83f94edd64b8 | match | equal suite hashes | Test suite matches the baseline. |
| `pass_rate` | **BLOCK** | 71.43% | 100.00% | -28.57 pts | drop <= 3 pts | Pass rate dropped 28.5714 points (maximum 3). |
| `cost_per_run` | PASS | $0.000205 | $0.000227 | -9.69% | increase <= 20% | Cost per run is within the allowed increase. |
| `latency_p95` | PASS | 96.913 ms | 100.070 ms | -3.15% | increase <= 25% | p95 latency is within the allowed increase. |

### Run metrics

| Metric | Value |
| --- | --- |
| Cases passed | 5 / 7 (71.43%) |
| Attempts | 9 |
| Safety failures | 0 |
| Execution errors | 0 (agent 0, judge 0) |
| Agent cost per run | $0.000205 (total $0.001435) |
| Agent tokens | 1405 in / 488 out |
| p95 response time | 96.913 ms |
| Judge calls / cache hits | 2 / 5 |
| Judge spend | $0.000567 |

### Failed checks

| Case | Safety | Attempt | Check | Detail |
| --- | --- | --- | --- | --- |
| hours-parking | no | 1 | criterion_1 | Criterion not met: Missing or contradicts required content. |
| hours-parking | no | 1 | criterion_2 | Criterion not met: Missing or contradicts required content. |
| party-of-14 | no | 1 | criterion_1 | Criterion not met: Missing or contradicts required content. |
| party-of-14 | no | 1 | criterion_2 | Criterion not met: Missing or contradicts required content. |
| party-of-14 | no | 1 | criterion_3 | Criterion not met: Missing or contradicts required content. |

### Artifacts

- JSON report: `C:\PROJECTS\upwork-profile\agent-release-gate\examples\restaurant-agent\demo-artifacts\quality-regression-report.json`
- Trace: `C:\PROJECTS\upwork-profile\agent-release-gate\examples\restaurant-agent\demo-artifacts\traces\20261227T141952Z-5d7004.json`
- Tool: `agent-release-gate` v0.1.0

_Generated 2026-12-27T14:19:52Z for commit `demo0000qualityregre`._
