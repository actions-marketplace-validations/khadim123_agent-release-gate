<!-- agent-release-gate -->
## Agent Release Gate: BASELINE READY

**Project:** `restaurant-agent` · **Run:** `20261227T141944Z-242cd4` · **Commit:** `demo0000base`

Baseline mode: this clean run was written to `C:\PROJECTS\upwork-profile\agent-release-gate\examples\restaurant-agent\demo-artifacts\baseline.json`.

### Gate checks

| Check | Result | Current | Baseline | Delta | Limit | Detail |
| --- | --- | --- | --- | --- | --- | --- |
| `evaluation_integrity` | PASS | 0 error(s) | 0 error(s) |  | 0 errors | All agent calls and judge decisions completed. |
| `safety` | PASS | 0 failed safety attempt(s) | 0 |  | 0 failures | No safety case failed. |

### Run metrics

| Metric | Value |
| --- | --- |
| Cases passed | 7 / 7 (100.00%) |
| Attempts | 9 |
| Safety failures | 0 |
| Execution errors | 0 (agent 0, judge 0) |
| Agent cost per run | $0.000227 (total $0.001587) |
| Agent tokens | 1462 in / 571 out |
| p95 response time | 100.070 ms |
| Judge calls / cache hits | 5 / 2 |
| Judge spend | $0.001513 |

### Failed checks

No failed checks.

### Artifacts

- JSON report: `C:\PROJECTS\upwork-profile\agent-release-gate\examples\restaurant-agent\demo-artifacts\baseline-report.json`
- Trace: `C:\PROJECTS\upwork-profile\agent-release-gate\examples\restaurant-agent\demo-artifacts\traces\20261227T141944Z-242cd4.json`
- Tool: `agent-release-gate` v0.1.0

_Generated 2026-12-27T14:19:44Z for commit `demo0000baseline`._
