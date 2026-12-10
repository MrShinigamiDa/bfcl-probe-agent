# Architecture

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

## Graph nodes

| Node | Does | Side effects |
|---|---|---|
| agent | one LLM call with MCP and local tools bound; checks the limits first | none |
| tools | runs tool calls; guards (step order, allowed tools); collects citation IDs and checker results | read-only MCP calls |
| approval | checks the proposal, then `interrupt()` for a human decision, which it records | approvals row |
| file | `file_finding` with the approval_id, keyed by idempotency key | tracker row (once) |
| clarify | `interrupt()` with the agent's question | none |
| finalize | repairs leaked markup (final version only), validates the report, saves memory | memory row |
| stop | partial report when a limit is hit, with no verdict | none |

## Local (graph-handled) tools
`record_claim`, `record_prediction`, `ask_user`, `propose_finding`, `submit_report`.
