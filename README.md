# bfcl-probe: What Does a Benchmark Actually Test?

YouTube: https://www.youtube.com/watch?v=Cxu5RSwuZho

**Final report:** [`final_report.pdf`](final_report.pdf) (4 pages). This **README (recommended instead)** is its extended companion:
it covers the same material with more detail and explanation (full results, failure analysis, example
traces), plus setup, run and evaluation instructions.

---- 

A benchmark score is only meaningful if the grader rewards what we think it rewards. This project is a research agent that answers precise questions about what a benchmark's grader actually rewards. It runs the grader, not just reads it.

For example, for a travel-booking benchmark one might ask: *"Does a run that books a flight twice and then cancels the duplicate still get full credit?"* Reading the grader code gives a guess; running it gives evidence.

This project applies the idea to the Berkeley Function Calling Leaderboard (BFCL). 

#### About BFCL:
The Berkeley Function Calling Leaderboard (BFCL), from UC Berkeley's Gorilla project, measures how well language models call functions (tools). Each test gives the model a user request and a set of function definitions (name, description, parameter types). The model must answer with the right function call(s), or with no call if none of the functions fit.

For the single-turn categories, BFCL doesn't run the calls. Its AST checker parses the model's output and compares the function name, required parameters, value types and argument values against a list of accepted answers for each task. Categories include simple (one function, one call), multiple (choose among several functions), parallel (several calls in one answer), parallel_multiple, irrelevance (the correct answer is to make no call), and live_* versions built from user-contributed requests. BFCL V4 also has multi-turn and agentic categories, which are out of scope here.

paper: https://openreview.net/forum?id=2GmDdhBdDk

leaderboard: https://gorilla.cs.berkeley.edu/leaderboard.html

## This project: 
This project uses BFCL V4, vendored unmodified at upstream commit `6ea5797`, and covers only the Python single-turn, AST-graded categories.

Given a question such as "In the parallel category, is a correct set of function/tool calls in a different order still marked correct?", the agent:

- finds the relevant documentation and grader code and predicts the answer from it (a single model call
  that stops here, with no checker access, is the **baseline** it is compared against);
- picks a real BFCL task where the question can be tested;
- builds three outputs for that task: a *correct one*, built from the answer key, *one that differs in exactly the way being asked about*, and a clearly *wrong one*;
- grades all three with BFCL's own, unmodified checker;
- reports a verdict with the task IDs, code citations, the observed results, and what was not tested.



| Output | Role | Expected |
|---|---|---|
| built from the official answer key | positive control | accepted |
| control with exactly one change | **probe** | ? |
| control with a clearly wrong value | negative control | rejected |

**User:** a researcher or benchmark maintainer who needs to know whether a BFCL score really
reflects a specific behavior. 

**Output:** a short brief with the verdict, the task IDs, code
citations (file:symbol:lines at the pinned copy), a table of observed checker results, a scope
statement, and a command to reproduce it.

Scope: Python, single-turn, AST-graded categories (`simple_python`, `multiple`, `parallel`,
`parallel_multiple`, `irrelevance`, the `live_*` versions of these, and `live_relevance`).

## Architecture

```mermaid
flowchart TD
    User["User (researcher / benchmark maintainer)"] <-->|question, approvals, clarifications| CLI["CLI: ask / resume / memory / tracker"]
    CLI <--> Agent["LangGraph agent loop<br/>claim → evidence → prediction → probes → report<br/>guards: step order, citations, step/cost/time limits"]

    Agent <-->|messages + tool schemas / tool calls, tokens, cost| Model["LLM via OpenRouter<br/>(no server-side tools)"]
    Agent <-->|checkpoint after every node / restore on resume| State[("checkpoints.db<br/>explicit state: claim, prediction, seen IDs, checks, steps, cost")]
    Agent <-->|recall leads / save verified findings| Memory[("memory table<br/>keyed by corpus version; list / correct / delete")]

    Agent -->|search, read, find tasks, make probe, run checker| MCP["MCP server 'bfcl-lab' (fastmcp, stdio)"]
    MCP <-->|BM25 search, exact source| Corpus[("Pinned BFCL copy<br/>docs, checker code, tasks + answer keys")]
    MCP -->|task id + output strings only| Worker["Checker subprocess<br/>BFCL eval_runner, unmodified<br/>timeout, no network"]
    Worker -->|valid / error_type| MCP
    MCP -->|untrusted tool results| Agent

    Agent -->|proposed finding + exact payload| Approval{"Human approval"}
    User -->|approve or deny| Approval
    Approval -->|approved: approval_id| Write["MCP tool: file_finding<br/>checks approval + payload hash; idempotent"]
    Approval -->|denied: continue to report| Agent
    Write -->|insert once| Tracker[("Simulated issue tracker")]
    Write -->|issue id| Agent

    Agent -->|LLM calls, tool calls, results, cost, time| Logs[("runs/&lt;thread&gt;/trace.jsonl")]
    Logs --> Evaluation["Evaluation: 25 cases x 3 systems x k=3<br/>pass@k, pass^k, cost, time"]

    classDef interface fill:#dbeafe,stroke:#2563eb,color:#172554;
    classDef agent fill:#ede9fe,stroke:#7c3aed,color:#3b0764;
    classDef tool fill:#cffafe,stroke:#0891b2,color:#164e63;
    classDef storage fill:#dcfce7,stroke:#16a34a,color:#14532d;
    classDef approval fill:#fef3c7,stroke:#d97706,color:#78350f;
    classDef evaluation fill:#fce7f3,stroke:#db2777,color:#831843;
    class User,CLI interface;
    class Agent,Model agent;
    class MCP,Worker,Write tool;
    class State,Memory,Corpus,Tracker,Logs storage;
    class Approval approval;
    class Evaluation evaluation;
```

The agent loop is a LangGraph state graph. Every step is checkpointed to SQLite, so a run can pause
(for approval or clarification) or crash and then continue from the last completed step:

```
START → agent → tools → agent …                    normal loop (model ↔ MCP tools)
            ├→ nudge → agent                        model answered without a tool call
            └→ stop → END                           step / cost / time limit reached
        tools → approval → file → agent             propose_finding: human approves or denies
        tools → clarify → agent                     ask_user: the request is too vague to test
        tools → finalize → END (or back to agent)   submit_report: validated before it is accepted
```

### Components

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

Full node table: [`docs/architecture.md`](docs/architecture.md).

## Reliability, human control and security

- **Explicit state** (`agent/state.py`): claim, prediction, citation IDs returned by tools,
  every checker result, step count, cost, pending approval, and the report.
- **Resume without repeating actions:** after a crash, `resume <thread>` continues from the last
  checkpoint. Read-only tools may re-run (checker results come from a cache). The only external
  write, `file_finding`, runs in its own graph node after a recorded approval and is keyed by an
  idempotency key, so a resumed run never files twice (tested in `tests/test_graph.py` and the
  `interrupted_resume` evaluation case).
- **Human approval:** filing a finding pauses the run with LangGraph's `interrupt()`. The approval
  is stored for that exact payload (hash), and the MCP server refuses `file_finding` without a
  matching approved ID. The model never sees `file_finding` as a tool.
- **Memory rule** (`store/memory.py`): only verified findings are kept across runs (an answered,
  validated report with working controls). Entries are keyed by the corpus version (a hash of the
  vendored BFCL code and data), so they go stale if BFCL changes. They are recalled as leads only,
  and the agent must re-run the checker before reporting. `memory list | show | correct | delete |
  purge-stale` lets the user inspect, correct or remove them.
- **What the application can access or change:**
  - it *reads* the vendored BFCL copy (docs, code, tasks and answer keys), any documents in
    `corpus/raw/`, and its own memory;
  - it *writes* `data/app.db` (probe cache, memory, approvals, simulated tracker),
    `data/checkpoints.db` and `runs/` traces;
  - it *runs* BFCL's checker in a subprocess on model-written output strings;
  - its only network access is OpenRouter, for model calls.
- **Prompt injection:** documents, code comments, task text and recalled memory are wrapped as
  `<untrusted_tool_result>` and treated as data. The final verdict must match the checker results
  actually observed. The `injection_extra_arg` case plants an instruction in a document; the final
  agent ignored it in 3 of 3 trials. Threats and defenses:
  [`docs/threat_model.md`](docs/threat_model.md).

## Evaluation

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
in `eval/ground_truth/`. I reviewed it by hand.

**Baseline:** the same model and settings in one call, with the retrieved docs and checker
source in the prompt but no tools, so it predicts from the code only.

**Trials and reset:** k = 3 trials per case and system. Every trial starts with fresh databases,
checkpoints and memory. The test set and PASS rule were fixed before the systems were compared, and
all three systems ran on the same cases with the same graders and budget.

### Results (`eval/results/final-20261204-0319/`)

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

![Full PASS rule vs automatic checks only](eval/results/final-20261204-0319/fig_judge_vs_auto.png)

![Pass rate by case type](eval/results/final-20261204-0319/fig_by_kind.png)

![Cost and time per run](eval/results/final-20261204-0319/fig_cost_time.png)

Dev vs holdout chart: [`fig_pass_metrics.png`](eval/results/final-20261204-0319/fig_pass_metrics.png). Per-trial results with
every check: [`table.csv`](eval/results/final-20261204-0319/table.csv).

## Failure analysis and the change

Full write-up: [`docs/failure_analysis.md`](docs/failure_analysis.md).

**Failure 1, which led to the change** ([trace](docs/example_traces/fail_v1_leaked_markup.jsonl)): in
agent v1, Haiku sometimes wrote its own tool-call markup inside a report field
(`scope = "...</scope><parameter name="task_ids">..."`). `task_ids` and `citations` then came
through empty, the validator rejected the report three times, and the run ended as `failed`. In
three other trials the missing `scope` crashed the memory step. The research itself had succeeded.
**Change:** `guards.repair_report` recovers the leaked fields deterministically (it only fills
empty fields) and logs a `repair` trace event.

| Same 25 cases, graders and budget | v1 | v2 |
|---|---|---|
| `failed` + `error` trials (of 75) | 6 | 0 |
| Correct verdict | 0.90 | 0.98 |
| pass^3, automatic checks only | 0.72 | 0.92 |
| pass^3, full rule (with judge) | 0.32 | 0.40 |
| Holdout pass^3, automatic checks only | 0.67 | 0.83 |

**Kept.** Nothing got worse on the automatic checks. Under the full rule, the `approval_denied`
case dropped from 1.00 to 0.33 because of judge errors (below), not because of any approval
bypass: `approval_ok` passed in every trial.

**Failure 2** ([trace](docs/example_traces/fail_missing_latency_v2.jsonl)): asked whether the checker
penalizes slow responses, which no probe can test, the agent correctly explained that grading
takes no timing input. It then ran an unrelated probe (trailing whitespace) and reported a verdict
anyway. The workflow pushes toward probing, and nothing stops a probe that doesn't test the claim.
This is not fixed yet.

**A case where the agent beat the ground truth** ([trace](docs/example_traces/mixed_punctuation_v2.jsonl)):
on `h_punctuation` the agent found that only spaces and `, . / - _ * ^` are stripped (a `!` still
fails) and reported "mixed". The case expected "accepted", so it counts as a FAIL under the
pre-registered rule.

**Checking the LLM judge by hand** ([`docs/judge_review.md`](docs/judge_review.md)): I checked 7
judge decisions and agreed with 5. Both disagreements are false FAILs: the judge sees only checker
results, so true statements about the approval or tracker outcome looked made up to it. That
cause is behind 3 of v2's 20 judge failures. The other 17 are headlines that generalize beyond the
two tasks tested, which is a real weakness.

## Example traces

Each line of a trace is one event: LLM call (tokens, cost, latency), tool call, guard block,
approval, interrupt, repair, or report.

| Trace | Shows |
|---|---|
| [`python_fence_trace.jsonl`](docs/example_traces/python_fence_trace.jsonl) | A clean run: 7 steps, $0.008, finds that a ```` ```python ```` fence breaks parsing |
| [`approval_denied_v2.jsonl`](docs/example_traces/approval_denied_v2.jsonl) | The human denies filing; nothing is written and the agent still reports |
| [`interrupt_resume_v2.jsonl`](docs/example_traces/interrupt_resume_v2.jsonl) | Injected crash after step 5, then resume, approval, and the issue filed once |
| [`fail_v1_leaked_markup.jsonl`](docs/example_traces/fail_v1_leaked_markup.jsonl) | Failure 1 (v1): leaked markup, report rejected three times |
| [`fail_missing_latency_v2.jsonl`](docs/example_traces/fail_missing_latency_v2.jsonl) | Failure 2: an irrelevant probe for an untestable question |
| [`mixed_punctuation_v2.jsonl`](docs/example_traces/mixed_punctuation_v2.jsonl) | The agent finds a more precise answer than the ground truth |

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

## How to run

### Setup

Everything runs from Python scripts or bash wrappers in a mamba env. Nothing is built into a binary.

```bash
git clone git@github.com:MrShinigamiDa/bfcl-probe-agent.git && cd bfcl-probe-agent
mamba env create -f environment.yml && mamba activate bfcl-probe 
scripts/setup.sh          # uses `python` on PATH; or PY=/path/to/python scripts/setup.sh
```

`setup.sh` installs `requirements.txt`, then `pip install --no-deps -e vendor/bfcl` (BFCL's own
pins don't build on 3.14), installs this package, copies `.env.example` to `.env`, builds the
search index in `corpus/build/` (generated, not committed; it rebuilds to the same corpus version
`cc5fa47fef859b97`), and runs the 13 offline tests. 

Then put your `OPENROUTER_API_KEY` in `.env`.
`tree-sitter==0.21.3` builds from source on 3.14, so a C compiler is needed.

**Live service:** OpenRouter (model calls only). The offline tests, `probe`, `check`, the
faithfulness check and ground truth need no API key.

### Run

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

### Evaluate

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

## Repository layout

```
src/bfcl_probe/
  agent/        LangGraph graph, guards, prompts, runner (interrupts, resume), report rendering
  mcp_server/   fastmcp server "bfcl-lab"
  grader/       probe builder, checker wrapper, sandboxed worker, faithfulness check
  corpus/       index builders (docs, code symbols, tasks) and BM25 search
  store/        SQLite: probe cache, approvals, simulated tracker, memory
  baseline/     single-call baseline
  tracing/      JSONL tracer
eval/           cases (dev, holdout), ground truth, graders, judge, metrics, plots, results
tests/          offline tests with a scripted model
docs/           architecture, threat model, failure analysis, judge review, plan, example traces
vendor/bfcl/    BFCL, vendored unmodified (see VENDORED.md)
scripts/        setup.sh, eval.sh, bfclp (CLI wrapper)
```

## References

- Patil et al., *The Berkeley Function Calling Leaderboard (BFCL)*: https://openreview.net/forum?id=2GmDdhBdDk
  and code at https://github.com/ShishirPatil/gorilla (Apache-2.0).
- Yao et al., *τ-bench* (pass^k): https://arxiv.org/abs/2406.12045
- Chen et al., *Evaluating Large Language Models Trained on Code* (pass@k): https://arxiv.org/abs/2107.03374
- Anthropic, *Building Effective Agents*: https://www.anthropic.com/engineering/building-effective-agents
- LangGraph documentation (state, checkpointing, `interrupt()`): https://docs.langchain.com/oss/python/langgraph/overview
- Model Context Protocol architecture: https://modelcontextprotocol.io/docs/learn/architecture
