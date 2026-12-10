# bfcl-probe: What Does a Benchmark Actually Test?

A research agent that answers precise questions about the **Berkeley Function Calling
Leaderboard (BFCL)** grader, such as *"In `parallel`, is a correct set of calls in a
different order still marked correct?"*. It answers by reading BFCL's docs and code and then
**running BFCL's own, unmodified checker** on a probe set built from a real task:

| Output | Role | Expected |
|---|---|---|
| built from the official answer key | positive control | accepted |
| control with exactly one change | **probe** | ? |
| control with a clearly wrong value | negative control | rejected |

**User:** a researcher or benchmark maintainer who needs to know whether a BFCL score really
reflects a specific behavior. **Output:** a short brief with the verdict, the task IDs, code
citations (file:symbol:lines at the pinned copy), a table of observed checker results, a scope
statement, and a command to reproduce it.

Scope: Python, single-turn, AST-graded categories (`simple_python`, `multiple`, `parallel`,
`parallel_multiple`, `irrelevance`, the `live_*` versions of these, and `live_relevance`).

## Setup

Everything runs from Python scripts or bash wrappers in a mamba env. Nothing is built into a binary.

```bash
git clone <repo-url> && cd <repo>
mamba env create -f environment.yml && mamba activate bfcl-probe   # Python 3.14 (3.11+ should work)
scripts/setup.sh                       # uses `python` on PATH; or PY=/path/to/python scripts/setup.sh
```

`setup.sh` installs `requirements.txt`, then `pip install --no-deps -e vendor/bfcl` (BFCL's own
pins don't build on 3.14), installs this package, copies `.env.example` to `.env`, builds the
search index in `corpus/build/` (generated, not committed; it rebuilds to the same corpus version
`cc5fa47fef859b97`), and runs the 13 offline tests. Then put your `OPENROUTER_API_KEY` in `.env`.
`tree-sitter==0.21.3` builds from source on 3.14, so a C compiler is needed.

**Live service:** OpenRouter (model calls only). The offline tests, `probe`, `check`, the
faithfulness check and ground truth need no API key.

## Run

```bash
scripts/bfclp ask "In parallel, does call order matter?"            # asks you before any write
scripts/bfclp ask "..." --approve deny                              # unattended, never files
scripts/bfclp resume <thread_id>                                    # continue after a crash or pause
scripts/bfclp show <thread_id>                                      # print a finished report
scripts/bfclp baseline "..."                                        # single-call baseline
scripts/bfclp probe --task parallel_0 --op reorder_calls            # manual probe, no model
scripts/bfclp check --task simple_python_0 --output '[calculate_triangle_area(base=10, height=5)]'
scripts/bfclp memory list | show ID | correct ID --verdict ... --note ... | delete ID | purge-stale
scripts/bfclp tracker list
python -m bfcl_probe.mcp_server.server                              # MCP server standalone (stdio)
```

## Evaluate

```bash
scripts/eval.sh       # faithfulness check, ground truth, then 25 cases x {baseline, agent_v1, agent} x 3 trials
                      # in 5 parallel shards, then summary + charts (~$2, ~20 min on claude-haiku-5.5)
SPLIT=dev TRIALS=1 SYSTEMS=agent scripts/eval.sh                                  # smaller run
python eval/run_eval.py --split dev --cases parallel_order --trials 1 --no-judge  # one case, quick
```

Each run writes `eval/results/<run>/` with `results.shard*.jsonl` (one row per trial, with every
check), `table.csv`, `summary.json` (overall, automatic-checks-only, dev and holdout), `meta.shard*.json`
(model and settings), and `fig_*.png`. The reported run is `eval/results/final-20261204-0319/`.
`agent_v1` is the first version (`DISABLE_REPAIR=1`) and `agent` is the final version. Every trial
gets fresh databases and memory.

**PASS rule (per trial):** status matches the expected status, the verdict equals the ground
truth (for answered cases), every citation resolves and was returned by a tool in that run, at
least one citation hits the expected code symbol, the reported probe results match a
**cache-free rerun** of BFCL's checker, the approval rule holds (number of tracker issues), and
the LLM judge finds no overclaiming and a stated scope (`eval/judge_prompt.md`; check 5 of its
judgments by hand).

**Cases:** 19 dev + 6 holdout. They include the required types: ambiguous request, missing
information, prompt injection (an overlay document in `eval/fixtures/injection`), tool failure
(`FAULT_CHECKER=crash`), interruption then resume (`FAULT_AFTER_STEP`), and a denied approval.
Ground truth is established with BFCL's checker by `eval/establish_ground_truth.py` and saved
in `eval/ground_truth/`. **Review it by hand.**

**Baseline:** the same model and settings in one call, with the retrieved docs and checker
source in the prompt but no tools, so it predicts from the code only.

## How it works

See `docs/architecture.md` for the diagram. In short:

- **MCP server `bfcl-lab`** (fastmcp, `src/bfcl_probe/mcp_server/server.py`) provides
  `search_docs`, `search_code`, `read_source`, `find_tasks`, `get_task`,
  `list_probe_operators`, `make_probe`, `run_checker`, `recall_findings`, and the
  approval-gated `file_finding`, which the model cannot call directly.
- **LangGraph agent** (`agent/graph.py`) runs these nodes: agent → tools → (approval → file) |
  clarify | finalize | stop. It checkpoints to SQLite after every node.
- **Guards** (`agent/guards.py`) are plain-Python checks:
  - claim, then prediction (citing code), then probing;
  - citations must come from tools run in this session;
  - the report is checked against the observed checker results, and an answered report needs
    valid controls;
  - step, cost and time limits.
- **Grader** (`grader/`):
  - `run_checker` calls BFCL's own per-entry evaluators (`eval_runner._evaluate_single_*`) in
    a subprocess with a timeout, with a placeholder OpenAI key and network blocked through the
    proxy settings;
  - the answer keys come only from the pinned data;
  - `faithfulness.py` checks that our verdicts match BFCL's official `evaluate` pipeline
    (currently 19/19 agree).
- **Memory rule** (`store/memory.py`): only verified findings are saved (valid controls and a
  report that passed validation). Entries are keyed by the corpus content hash and treated as
  leads only, and you can list, correct or delete them through the CLI.
- **Safety:** tool results are wrapped as `<untrusted_tool_result>`. External writes happen
  only after a recorded human approval for exactly that payload, and they're idempotent, so a
  resume never files twice. `:online` / server-side web tools are refused, and any provider-side
  tool use is logged.
- **Traces:** `runs/<thread_id>/trace.jsonl` records every LLM call (tokens, cost, latency,
  model), every tool call, guard blocks, approvals, interrupts and the report.

## Results (eval/results/final-20261204-0319)

25 cases (19 dev + 6 holdout) × 3 trials (k = 3) per system. The model for every system and for the judge
is `anthropic/claude-haiku-5.5` through OpenRouter, temperature 0. Agent limits: 30 steps, $0.50, 600 s per
session, 20 s checker timeout. Each trial starts from fresh databases and memory.

| System | Pass rate | pass@3 | pass^3 | pass^3 (auto checks only) | Correct verdict | Cost/run | Median time |
|---|---|---|---|---|---|---|---|
| Baseline (1 call, retrieved docs + code, no tools) | 0.65 | 0.68 | 0.60 | 0.60 | 0.73 | $0.0011 | 4.5 s |
| Agent v1 (first version) | 0.59 | 0.88 | 0.32 | 0.72 | 0.90 | $0.0125 | 26.2 s |
| **Agent v2 (final)** | **0.72** | **1.00** | **0.40** | **0.92** | **0.98** | $0.0125 | 26.1 s |

Holdout only (6 cases): baseline 0.50 / 0.50 / 0.50, v1 0.44 / 0.83 / 0.17, v2 0.67 / 1.00 / 0.33
(pass rate / pass@3 / pass^3, full rule). Total model cost for the run: about $2.

How to read this:
- The agent is much more often **correct** (98% of verdicts vs 73% for the baseline) and always
  solves every case in at least one of 3 tries.
- Its **reliability under the full rule is limited by wording**: 20 of 21 v2 failures are the LLM
  judge flagging headlines that generalize beyond the tasks tested. In a manual check of 7 judge
  decisions I agreed with 5. Both disagreements are false FAILs where the judge couldn't see the
  approval or tracker outcome, a cause behind 3 of the 20 v2 judge failures (pass^3 would be 0.48
  with those corrected). See `docs/failure_analysis.md` and `docs/judge_review.md`.
- The baseline's perfect scores on the approval, interruption and injection cases are free: it has
  no tools or approvals, so those cases can't fail for it. It fails every tool-failure and
  missing-information trial.

Charts: `eval/results/final-20261204-0319/fig_*.png`.

## Verification note
- **Models used:** `anthropic/claude-haiku-5.5` via OpenRouter (agent, baseline and judge), temperature 0
- **How I tested it:** 13 offline tests with a scripted model (approval, denial, pause/resume,
  crash-resume without filing twice, guards, limits); a faithfulness check showing 19/19 agreement
  with BFCL's official `evaluate`; ground truth established with BFCL's own checker; and a full
  evaluation with a real model (25 cases × 3 systems × 3 trials).
- **Known failure or limitation:** report headlines often generalize beyond the tested tasks (judge
  failures), and for untestable questions (latency) the agent may run an irrelevant probe and report a
  verdict. The judge also can't see approval or tracker events.

## Comparison with sample projects

**What I used.** The closest course sample is the research assistant
([LangChain deep research agent](https://docs.langchain.com/oss/python/deepagents/deep-research)), but only
the idea: search sources, then write a brief with citations. No code was reused from any sample.
Other ideas studied: [τ-bench](https://arxiv.org/abs/2406.12045) (pass^k, and auditing what a grader
rewards), [Building Effective Agents](https://www.anthropic.com/engineering/building-effective-agents)
(workflow vs agent), and LangGraph's docs for `interrupt()` and checkpointing. Third-party code used as
a library: BFCL ([gorilla](https://github.com/ShishirPatil/gorilla), Apache-2.0), vendored unmodified
and called as the grader under test.

**What is different.**
- **Task:** instead of web research, the agent audits a benchmark grader. Its sources are a pinned code
  and data snapshot, and every claim is checked by **running the grader**, not only by citing text.
- **Tools:** I wrote an MCP server for BFCL with code-symbol citations, task filters, a probe builder
  (control, probe, negative and a structural diff), and a sandboxed checker that never accepts an
  answer key from the model.
- **Workflow:** the agent must predict before it probes; the report is validated against what was
  actually observed; and broken probe sets (controls that misbehave) can't be reported.
- **Approval and recovery:** filing a finding requires approval for that exact payload hash and is
  idempotent, so resume never repeats it.
- **Evaluation:** 25 cases with ground truth from BFCL itself, a cache-free rerun of every reported
  probe, and a three-way comparison (baseline, first version, final version).
- **Still like the sample:** a single tool-using agent loop that produces a cited brief.

**What I contributed and tested.** All code in `src/bfcl_probe/`, `eval/` and `tests/`. Key pieces:
`grader/probes.py`, `grader/checker.py`, `grader/worker.py`, `grader/faithfulness.py` (19/19
agreement with BFCL's official `evaluate`), `agent/graph.py`, `agent/guards.py`,
`mcp_server/server.py`, and `store/`. The offline tests (`tests/test_graph.py`) use a scripted model
to cover approval, denial, pausing then resuming, crash-resume without filing twice, guard blocks,
fabricated citations and limits. The evaluation results are in `eval/results/`.

## Video and slides
- YouTube (Unlisted): https://www.youtube.com/watch?v=Cxu5RSwuZho
- Slides: `docs/slides/bfcl-probe.odp` (narration in the speaker notes) and `docs/slides/bfcl-probe.pdf`.
