# Threat model

| Threat | Where it enters | Mitigation | Tested by |
|---|---|---|---|
| Prompt injection in docs, code comments, task text or memory | tool results | Results are wrapped as `<untrusted_tool_result>` and the system prompt says they are data. The verdict must match the observed checker results (validator). | `injection_extra_arg` |
| Model weakens the answer key to make a probe pass | `run_checker` args | The agent supplies only output strings; the key is loaded from pinned data inside the worker. | design + `test_grader` |
| Fabricated citations or results | report | Citations must come from tool results in this run and resolve; probe results must match what was observed; the eval reruns them without the cache. | `test_fabricated_citation_rejected`, `probes_reproduce` |
| Unapproved external write | `file_finding` | Not exposed to the model. The server checks that the approval_id is approved for exactly this payload hash. | `test_denied_approval_files_nothing` |
| Duplicate write on resume | file node | Idempotency key (thread + payload) is UNIQUE in the tracker. | `test_pause_for_approval_then_resume`, `test_interruption_and_resume` |
| Checker hang or crash, or code run by inputs | checker | Separate subprocess, timeout, temp working directory, proxies pointed at a dead port, placeholder API key. Inputs are parsed with `ast.parse`, never executed. | `test_checker_crash_and_timeout` |
| Runaway cost or loops | agent loop | Step, cost and time limits; nudge limit; limit on report retries. | `test_step_limit` |
| Provider-side tools (web search) bringing in untraced content | model | `:online` models refused; plugins never requested; annotations are detected and logged. | manual |
| Secret leakage | `.env` | `.env` is gitignored; the worker gets a minimal environment without the OpenRouter key. | design |

Residual risks: the network block is advisory (proxy environment variables), not an OS sandbox.
The judge is an LLM and can be wrong, so check 5 of its judgments by hand.
