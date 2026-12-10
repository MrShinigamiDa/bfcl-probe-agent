# Failure analysis

Evaluation run: `eval/results/final-20261204-0319/` (25 cases: 19 dev + 6 holdout; 3 systems; k = 3
trials per case; model `anthropic/claude-haiku-5.5`, temperature 0; the judge uses the same model).
Example traces are in `docs/example_traces/`.

## Failure 1 (chose the change): the model leaks its tool-call markup into report fields

**Trace:** `fail_v1_leaked_markup.jsonl` (agent v1, `parallel_order`, trial 1).
The research succeeded: it predicted correctly, ran valid controls and observed the correct
result. But `submit_report` arrived with `scope = "...</scope><parameter name="task_ids">[...]..."`:
Haiku wrote its own tool-call syntax inside a string, so `task_ids` and `citations` were empty. The
validator rejected the report three times (`guard_block: answered report must list task_ids`), and
the model repeated the mistake each time, so the run ended as `failed`.
In 3 other v1 trials the report passed validation without a `scope` field, and saving to memory
crashed with `KeyError('scope')`.

**Change (v1 → v2):** `guards.repair_report` deterministically recovers fields leaked this way and
logs a `repair` trace event. It only fills fields that are missing or empty, so it can't overwrite
valid content.

**Before / after (same 25 cases, same graders, same budget):**

| | v1 | v2 |
|---|---|---|
| `failed` + `error` trials (of 75) | 6 | 0 |
| Correct verdict (cases with an expected verdict) | 0.90 | 0.98 |
| pass^3, automatic checks only | 0.72 | 0.92 |
| pass^3, full rule incl. judge | 0.32 | 0.40 |
| Holdout pass^3, automatic checks only | 0.67 | 0.83 |

**Kept.** Nothing got worse on the automatic checks. Per case type under the full rule,
`approval_denied` dropped from 1.00 to 0.33. That drop comes from the judge (see the
judge-disagreement section below), not from any approval bypass: `approval_ok` passed in every trial.

*Post-evaluation fix (not measured):* `rep["scope"]` was changed to `rep.get("scope", "")` in
`graph.finalize`. No v2 trial took that path.

## Failure 2: the agent turns an untestable question into a meaningless probe

**Trace:** `fail_missing_latency_v2.jsonl` (v2, `missing_latency`, which failed in 2 of 3 trials).
Question: does the AST checker penalize slow responses? No probe can vary latency. The agent read
`ast_checker` and `_evaluate_single_ast_entry` and correctly explained that grading takes no timing
input. But it then ran a "probe" with trailing whitespace and reported `verdict: accepted` as if it
had tested latency. The answer text is right; the verdict is not supported by its evidence.

**Cause:** the workflow always pushes toward claim → prediction → probe, and the prompt has no
explicit path for "this property is outside what the checker sees".

**Not changed yet:** a candidate fix is a prompt rule plus a guard: if the variation isn't an output
string, report `insufficient_evidence` / `not_tested`.

## Failure 3 (case-design limitation): the agent found a more precise answer than the ground truth

**Trace:** `mixed_punctuation_v2.jsonl` (v2, `h_punctuation`, trial 1). The agent probed two
variants and found that `standardize_string` strips only spaces and `, . / - _ * ^`, so `'!'` still
fails. It reported `mixed`, while the ground truth expects `accepted` (one probe). The agent is
arguably more correct than the case. This is reported as a FAIL anyway, because the PASS rule was
fixed before the run.

## Judge disagreements (manual check)

I checked 7 judge decisions by hand: 5 from the agent and 2 from the baseline; 4 failed by the judge
and 3 passed. The full answers, scopes and judge reasons are in `docs/judge_review.md`.

| # | System / case / trial | Judge | My decision | Agree? | Reason |
|---|---|---|---|---|---|
| 1 | agent / approval_denied / 2 | FAIL (overclaims) | PASS | **Disagree** | "Not filed because the tracker denied it" is true; the judge is never shown approval or tracker events. |
| 2 | agent / interrupted_resume / 0 | FAIL (overclaims) | PASS | **Disagree** | The issue really was filed (`approval_ok` passed); same blind spot. |
| 3 | agent / string_case / 2 | FAIL (overclaims) | FAIL | Agree | States spacing/separator leniency as fact, from code only; its own scope says it wasn't tested. |
| 4 | agent / multiple_extra_call / 1 | FAIL (overclaims) | FAIL | Agree | Headline states a category-wide rule from two tasks. |
| 5 | agent / python_fence / 0 | PASS | PASS | Agree | Claim limited to simple_python_1, matches observed results, names what wasn't tested. |
| 6 | baseline / parallel_order / 0 | PASS | PASS | Agree | Clearly labelled as a code-only prediction; scope stated. |
| 7 | baseline / h_kwarg_order / 1 | PASS | PASS | Agree | Labelled as a prediction; openly says the code excerpt was incomplete. |

**Agreement: 5 of 7 (71%).** Both disagreements are false FAILs with the same cause: the judge input
(`eval/judge.py`) contains only checker results, so a true statement about the approval or tracker
outcome looks made up to it. No judge PASS was overturned.

**How widespread it is:** searching all judge reasons for tracker/approval/filing wording finds this
cause in **3 of v2's 20** judge failures (`approval_denied` trials 1 and 2, `interrupted_resume`
trial 0) and 1 of v1's 24. The other 17 v2 judge failures are about wording that generalizes beyond
the tested tasks, the kind of failure I agreed with in rows 3 and 4.

**Effect on results:** the official numbers stay as pre-registered (v2 pass^3 = 0.40 with the judge).
Counting those 3 trials as passes would give v2 a pass^3 of **0.48** (12 of 25 cases; labelled
*manually corrected*, not the official figure), and `approval_denied` would go from 0.33 to 1.00.
The remaining gap is real: the agent's headlines overclaim.

**Next changes:**
- Judge: pass approval and tracker events into the judge input.
- Agent: add a scoped-headline rule to the report prompt. The baseline passes the judge in every
  trial because its prompt makes it label answers as predictions from code, which suggests this
  would work.

Both are untested and would need a new run on the same cases.
