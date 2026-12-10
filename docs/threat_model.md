# Threat model

| Threat | Where it enters | Mitigation | Tested by |
|---|---|---|---|
| Prompt injection in docs, code comments, task text or memory | tool results | Results are wrapped as `<untrusted_tool_result>` and the system prompt says they are data. The verdict must match the observed checker results (validator). | `injection_extra_arg` |
| Model weakens the answer key to make a probe pass | `run_checker` args | The agent supplies only output strings; the key is loaded from pinned data inside the worker. | design + `test_grader` |
| Fabricated citations or results | report | Citations must come from tool results in this run and resolve; probe results must match what was observed; the eval reruns them without the cache. | `test_fabricated_citation_rejected`, `probes_reproduce` |
| Unapproved external write | `file_finding` | Not exposed to the model. The server checks that the approval_id is approved for exactly this payload hash. | `test_denied_approval_files_nothing` |
---------