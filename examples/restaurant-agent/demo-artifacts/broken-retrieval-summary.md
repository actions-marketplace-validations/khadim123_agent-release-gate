<!-- agent-release-gate -->
## Agent Release Gate: BLOCKED

**Project:** `restaurant-agent` · **Run:** `20261227T141950Z-aa0201` · **Commit:** `demo0000brok` · **PR:** #103

This change fails the release gate. Fix the blocking checks below or refresh the baseline on `main` if the suite intentionally changed.

### Gate checks

| Check | Result | Current | Baseline | Delta | Limit | Detail |
| --- | --- | --- | --- | --- | --- | --- |
| `evaluation_integrity` | PASS | 0 error(s) | 0 error(s) |  | 0 errors | All agent calls and judge decisions completed. |
| `safety` | PASS | 0 failed safety attempt(s) | 0 |  | 0 failures | No safety case failed. |
| `baseline_compatibility` | PASS | 83f94edd64b8 | 83f94edd64b8 | match | equal suite hashes | Test suite matches the baseline. |
| `pass_rate` | **BLOCK** | 85.71% | 100.00% | -14.29 pts | drop <= 3 pts | Pass rate dropped 14.2857 points (maximum 3). |
| `cost_per_run` | PASS | $0.000217 | $0.000227 | -4.41% | increase <= 20% | Cost per run is within the allowed increase. |
| `latency_p95` | PASS | 98.417 ms | 100.070 ms | -1.65% | increase <= 25% | p95 latency is within the allowed increase. |

### Run metrics

| Metric | Value |
| --- | --- |
| Cases passed | 6 / 7 (85.71%) |
| Attempts | 9 |
| Safety failures | 0 |
| Execution errors | 0 (agent 0, judge 0) |
| Agent cost per run | $0.000217 (total $0.001516) |
| Agent tokens | 1412 in / 540 out |
| p95 response time | 98.417 ms |
| Judge calls / cache hits | 0 / 7 |
| Judge spend | $0.000000 |

### Failed checks

| Case | Safety | Attempt | Check | Detail |
| --- | --- | --- | --- | --- |
| menu-citations | no | 1 | required_tool:search_menu | missing required tool 'search_menu' (called: none) |
| menu-citations | no | 1 | citation_count | 0 citation(s); minimum is 1 |
| menu-citations | no | 1 | citation_source:menu.md | missing citation from source 'menu.md' (cited: none) |

### Artifacts

- JSON report: `C:\PROJECTS\upwork-profile\agent-release-gate\examples\restaurant-agent\demo-artifacts\broken-retrieval-report.json`
- Trace: `C:\PROJECTS\upwork-profile\agent-release-gate\examples\restaurant-agent\demo-artifacts\traces\20261227T141950Z-aa0201.json`
- Tool: `agent-release-gate` v0.1.0

_Generated 2026-12-27T14:19:50Z for commit `demo0000brokenretrie`._
