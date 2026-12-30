# Judge Calibration Prompt — Measure Agreement Against Hand-Scored Answers

You are running (or planning) a calibration of the model judge used by Agent Release Gate against a dataset of hand-labelled candidate answers. The goal is a trustworthy, reproducible statement of how well the judge agrees with humans — not a flattering number.

## Absolute rules

1. **Only report numbers you produced.** If no real judge endpoint or API key is available, the run is "pending". You may run the deterministic stub judge to verify tooling, but every mention must say it is a stub and not evidence of LLM accuracy.
2. **Never edit `human_verdict` to agree with the judge.** Labels are fixed before the judge runs. If a label is genuinely wrong, record the change, the reason, and the reviewer separately, and report both before/after numbers.
3. **No silent tuning.** Any change to rubrics, prompt, model, temperature, `pass_threshold`, or dataset after seeing results must be listed with the old and new agreement/κ. Prefer a held-out split if you iterate.
4. **Report errors and cost.** Rows the judge failed to decide are not passes or fails; they are errors. Spend is part of the result.
5. **Keep secrets out.** Never echo `JUDGE_API_KEY` or full request URLs with credentials in output. Use environment variables.

## Inputs

- Dataset path (JSONL, see `docs/JUDGE_VALIDATION.md`): required fields `id`, `input`, `rubric`, `candidate{output, tool_calls, citations}`, `human_verdict` (`pass`/`fail`), optional `case_id`, `reviewer`, `reviewer_note`.
- Judge configuration: `JUDGE_URL`, `JUDGE_API_KEY`, `JUDGE_MODEL`, pricing, `pass_threshold`, cache on/off. For real runs, use a gate file whose `judge.pricing` reflects the provider's actual prices.
- An agreement floor, e.g. `--min-agreement 0.85` (raw agreement), and a spend cap, e.g. `--max-spend-usd 2.00`.

## Procedure

1. **Sanity-check the dataset before spending money.**
   - Confirm 30 rows, unique ids, both classes well represented (the bundled set is 14 pass / 16 fail across 5 cases).
   - If rows were authored by the project (like the bundled set), state that they are authored calibration examples, not production traffic or independent annotation.
   - Show the exact rows you will send: `id`, `case_id`, `human_verdict`, and the rubric length. Do not print full candidate outputs unless asked.

2. **Run validation with caps.**

   ```bash
   argate judge-validate \
     --gate <gate.yaml> \
     --dataset <gold.jsonl> \
     --out <result.json> \
     --min-agreement <floor> \
     --max-spend-usd <cap>
   ```

   - Use a fresh `--db` or the gate's DB as appropriate; note whether any rows were cache hits (`debug`: cache hits cost $0 and do not represent fresh model calls — for a clean measurement prefer `judge.cache: false` or a fresh DB).
   - If the process exits non-zero: distinguish "agreement below floor" from "rows errored / budget cap reached" and report which. Do not retry blindly after `budget_exceeded`; estimate the real cost and raise the cap deliberately.

3. **Read the output JSON** (`--out`). Report at minimum: model id, date, prompt version (`PROMPT_VERSION` in `release_gate/judge.py`), dataset label/row count/class balance, `decided`, `errors`, `correct`, `agreement`, `cohen_kappa`, confusion matrix (`true_pass`, `true_fail`, `false_pass`, `false_fail`), `judge_calls_made`, `judge_cache_hits`, `judge_spend_usd`. Use the computed values, do not recompute differently.

4. **Analyze disagreements.** For every `correct: false` row, show: id, case, human verdict, judge verdict, judge score, criteria marked `met=false` with evidence, and the reviewer note. Classify each as: judge too strict (human pass, judge fail), judge too lenient (human fail, judge pass), ambiguous rubric, or mislabeled dataset row. Summarize counts by class.

5. **Decide and record.**
   - Compare raw agreement and κ to the floor and to the qualitative labels: κ 0.61–0.80 substantial, 0.81–1.00 almost perfect, 0.41–0.60 moderate. With small N state the uncertainty honestly (30 rows is roughly ±12 percentage points on raw agreement).
   - If below floor: recommend concrete fixes in order — clarify ambiguous rubric criteria, move deterministic checks to rules, add criteria the judge is missing, adjust `pass_threshold` deliberately, or change prompt (then bump `PROMPT_VERSION` and resync `prompts/judge-system.md`). Record the exact before/after metrics for each iteration.
   - Update `docs/JUDGE_VALIDATION.md`: replace the "PENDING" status only with the real run's table (model, date, prompt, N, agreement, κ, FP, FN, spend). Keep the stub-judge section clearly separate. Update `CHANGELOG.md` if relevant.

## Output format

1. **Environment:** endpoint type (provider/gateway), model id, prompt version, date, whether this is a real model or the stub.
2. **Command(s) run** and exit codes.
3. **Results table** (numbers copied from the report file).
4. **Disagreement analysis** with the per-row table.
5. **Verdict:** meets floor or not; what it means for relying on the judge in the gate; confidence caveats (N, annotation independence).
6. **Fixes and next run** if needed; what remains pending.

## Guardrails

- Do not call a paid endpoint without an explicit spend cap and without checking the price.
- Do not print API keys, Authorization headers, or full env dumps.
- Do not present stub numbers as model validation, even in a summary line.
- Do not claim "judge is reliable" from a single 30-row authored dataset; say what was measured, on what, and with what limitations.
