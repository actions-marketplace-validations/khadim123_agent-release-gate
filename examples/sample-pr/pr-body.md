# Include the full menu, allergen matrix and policy handbook in every agent request

> **Simulated PR description** for the `cost-spike` scenario of the offline demo (`examples/restaurant-agent/demo.py`, evaluated as PR #105). No remote pull request exists. In the demo the "change" is the `cost_spike` fault in `restaurant_agent.py`, which reports 3× input and output tokens per call; this body shows how a plausible-sounding change would be described by its author.

## What changed

- The system prompt now embeds the complete menu, the allergen matrix and the full 40-page front-of-house policy handbook, so the agent "never has to rely on retrieval".
- Added three worked examples for quiet-table requests and large parties to the prompt.
- No tool definitions, routing or output format changed.

## Why

We saw occasional vague answers on menu and policy questions. Embedding the source documents directly in the prompt was the quickest way to ground answers without waiting for the retrieval index change.

## Expected impact

- Answers to menu, dietary and policy questions should be at least as good as before, and retrieval latency for those questions may drop slightly.
- Input tokens per request will increase substantially because every request now carries the full documents instead of only the retrieved sections.

## Author checklist

- [x] Tested common booking, allergy and menu questions locally — answers look correct.
- [x] No tool or API schema changes.
- [ ] Cost impact reviewed with the team (expected to be significant).
- [ ] Release-gate result: **blocked** — `cost_per_run` (+199.56 % vs baseline; limit +20 %). See `gate-comment.md`.
