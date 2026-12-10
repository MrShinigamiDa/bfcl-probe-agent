# One-page plan: bfcl-probe: What Does a Benchmark Actually Test?

**Question type:** "Does BFCL's grader give credit when a model output differs from the answer
key in one specific way?"

**User:** a researcher or benchmark maintainer deciding whether a BFCL score supports a
claim about a model's behavior.

**Approach:**
1. Scope the question to one claim.
2. Gather evidence from docs and code.
3. Predict from the code.
4. Select a task.
5. Build a probe set (positive control, probe, negative control).
6. Run BFCL's own checker.
7. Interpret the results and loop if needed.
8. Optionally file the finding, with approval.
9. Write a scoped report.

**Why an agent:** choosing what to read and which task fits the variation, writing
custom probes, repairing broken probe sets, testing a second task when the results disagree, and
asking for clarification are all decisions a fixed pipeline can't make well.

**Baseline:** one call with the retrieved docs and code, and no tools.

**Evaluation:** 19 dev + 6 holdout cases with ground truth from BFCL's checker. Metrics:
pass@k, pass^k, cost and latency. PASS rule as described in the README.

**Feasibility (done):** BFCL's checker grades hand-written outputs offline, and our wrapper
agrees with the official `evaluate` pipeline (19/19).

**Risks:** model formatting failures (handled by the report repair step and validator retries);
cases that are too easy for the baseline (add harder cases where the code is misleading, such as
the ```` ```python ```` fence); cost (about $0.01 per agent run on claude-haiku-5.5).
