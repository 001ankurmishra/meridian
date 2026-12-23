# Observability, Logging & Audit — Project Meridian

## Two-bank demo direction

Attribute intake, mapping confirmation, job transitions, policy versions and report generation to the bank and responsible identity. See the [project result and agreed scope](RESULT.MD) and [prioritized tasks](IMPLEMENTATION_TASKS.md). This section governs future demo work where earlier design notes differ.

Design requirements describe intended behavior. Treat unverified controls as PLANNED. See [current status](STATE.md) for implementation evidence.

**Read every coding session?** Yes, for any change to agent execution, tool calls, or case-decision workflows.

---

## 1. Purpose

Every material investigation action must be reproducible and auditable after the fact — an investigator, reviewer, or (in this project's context) a technical reviewer evaluating the portfolio project must be able to answer "why did the system produce this finding/recommendation?" from logged data alone, without needing to re-run anything or trust an unverifiable narrative.

---

## 2. Target audit fields and implemented conventions

For every agent/tool invocation and every human decision, capture (fields map to `audit_events` and `agent_runs`, `docs/DATABASE_SCHEMA.md` §4.11/§4.17):

- Case ID / Investigation Run ID
- Agent name (or "human" for human actions)
- Tool invoked (if applicable)
- Timestamp
- Input (redacted per `docs/SECURITY.md` §4)
- Query / tool invocation detail (e.g., which parameterized query, which retrieval query)
- Output (redacted, summarized if large)
- Evidence references produced
- Model identifier (which LLM/model, if any, was used)
- Prompt/template version identifier
- Policy/document version referenced (for RAG-backed findings)
- Errors (bounded codes only for hosted inference, excluding provider bodies and credentials)
- Human decisions (who, what action, when, and any required reason text)

**F8 Human Decision Audit Shape:**
For human decisions, the `input_summary` contains:
- `requested_action`: The requested action (e.g. "APPROVE", "REJECT", "REQUEST_MORE_INFO", "ESCALATE")
- `reason`: The justification text provided by the analyst (required for REJECT/REQUEST_MORE_INFO)
- `investigation_status`: Snapshot of the selected investigation run's status (or null if none)
The `output_summary` contains:
- `from_status`: The case status prior to the decision
- `to_status`: The case status after the decision
- `closed_at_action`: One of `set`, `overwritten`, `cleared`, or `unchanged`

**F9 `tool_calls` Convention:**
`agent_runs.tool_calls` is populated by the dispatch layer (`orchestration.transaction_agent_dispatch`, `orchestration.policy_agent_dispatch`, `orchestration.graph_agent_dispatch`, `orchestration.sanctions_agent_dispatch`) with a coarse, static, per-agent-run summary of the tool(s)/quer(ies) that agent is documented to invoke — not a live, per-statement trace of an individual invocation. `orchestration.agent_run_tracking.record_agent_run()` accepts this as an explicit keyword-only `tool_calls` argument (`None` default, stored as an empty object) and never fabricates a value on its own; only a caller with direct knowledge of what the wrapped function does may supply one.

**Do not log more than necessary.** PII and sensitive values are redacted at the logging boundary (`docs/SECURITY.md` §4), not left to individual call sites to decide inconsistently.

---

## 3. Logging scope

IMPLEMENTED in the [draft route](../src/meridian/api/copilot.py) is a hosted result log with model, package hash, status, attempt count and prompt version. The [quota ledger](../src/meridian/copilot/quota.py) tracks local usage. Neither is a durable case audit event. The API does not persist model output or provide complete inference replay. Distributed tracing and dashboards remain PLANNED. See [architecture](ARCHITECTURE.md).

---

## 4. Audit Log Integrity

Phase B: generic agent failures persist bounded reason codes, never raw exception
text. Audit reads suppress legacy raw error strings without rewriting append-only
records. Unexpected HTTP failures emit a JSON diagnostic containing an event,
server-generated request ID and reason code only; response bodies omit exception
text, SQL parameters and request content. Domain exceptions still propagate within
library calls for control flow, so callers must use the same boundary discipline.

- `audit_events` is append-only at the database-grant level (no `UPDATE`/`DELETE` for the application role) — see `docs/DATABASE_SCHEMA.md` §4.17.
- Every case-disposition-changing action (`docs/DESIGN.md` §5) must produce exactly one corresponding `audit_events` row before the case status is considered changed — i.e., the audit write and the state transition should be in the same transaction, not eventually-consistent, so an approval can never happen without a corresponding audit record.

---

## 5. Reproducibility

Given a `case_id`, it must be possible to reconstruct:
1. What alert triggered the case.
2. Which agents ran, in what order, with what inputs.
3. What evidence each agent produced, and what source rows that evidence points to.
4. What the ReportAgent synthesized and why (which findings, at what confidence).
5. What the human reviewer decided and when.

This reconstruction should be achievable by querying `audit_events` + `agent_runs` + `evidence` + `findings`, joined on `investigation_run_id` — this is a concrete testable property, not just an aspiration (see `docs/TESTING.md`).

**F9/F11 implementation:** points 2, 3, and 5 above are implemented by `audit.audit_trail.get_case_audit_trail(engine, case_id)` (`src/meridian/audit/audit_trail.py`), which assembles a case's `investigation_runs` (each with its nested `agent_runs`, `evidence`, and `findings`, chronologically ordered, plus its persisted F11 `screening_results` record as `screening_result`) plus the case's `audit_events` (case creation, investigation admission and human decisions), all in one read-only call. It performs no writes and no authorization check — same authentication-boundary framing as `review.decisions.record_human_decision` (`docs/SECURITY.md`): it must not be exposed as an unauthenticated API boundary. It is a best-effort, point-in-time snapshot assembled from several independent `SELECT`s, not a single transactional read, so it is not guaranteed atomic against concurrent writes.

**Coverage status and remaining gap:** `agent_runs` — and therefore this reconstruction — includes agents wrapped by `orchestration.agent_run_tracking.record_agent_run()`. `TransactionAgent` (F3), `GraphAgent` (F4), `PolicyAgent` (F5), and `SanctionsAgent` (F11) are wrapped this way (with F11 authoritative screening outcomes persisted in `screening_results` and reconstructable via `InvestigationRunEntry.screening_result`). `ReportAgent` (F7) synthesizes reports via `assemble_report()` without `record_agent_run()`, so it produces no `agent_runs` row — its execution is not recorded as an agent run in `get_case_audit_trail()`. Point 4 above (ReportAgent's synthesis) is reconstructed via persisted `findings`/`recommendations`/`evidence` on the investigation run rather than an `agent_runs` entry.

Point 1 (which alert triggered the case) is not currently included in `get_case_audit_trail()`'s output — it can be obtained separately via `cases.alert_id` — and may be folded in by a future slice if a single combined view is needed.

---

## 6. What This Enables (and doesn't)

This system makes it possible to detect *after the fact* that an unsupported claim slipped through, a permission boundary was violated, or a human decision wasn't properly recorded. It does not, by itself, prevent every possible failure — prevention comes from the combination of this logging, the evidence-sufficiency gate (`docs/AI_SAFETY_AND_GUARDRAILS.md`), tool permission enforcement (`docs/SECURITY.md`), and testing (`docs/TESTING.md`). Do not claim the audit system alone guarantees correctness.

---

## 7. Related Documents

`docs/SECURITY.md` §"Data Retention & Redaction", `docs/DATABASE_SCHEMA.md` §4.11/§4.17, `docs/AI_SAFETY_AND_GUARDRAILS.md` (what triggers a logged failure state), `docs/TESTING.md` (reproducibility test cases).


### Portfolio human-decision provenance

Human-decision events now populate the existing `investigation_run_id` foreign
key with the uniquely supported run, or the deterministic latest FAILED run when
triage follows failure. A case with no run retains null. `input_summary` snapshots
`investigation_status`; the audit API exposes the run ID alongside the event.
The case lock, run selection, eligible report validation, disposition update and
audit INSERT share one transaction. Historical ambiguous run sets fail closed.
This adds provenance without rewriting existing audit rows.


## T09 and T10 event and job lineage

Configuration activation records `INVESTIGATION_CONFIGURATION_ACTIVATED` with the version ID and initiating employee. Policy ingestion/activation records `POLICY_ACTIVATION_CHANGED` with the immutable document ID and state. Run rows reference both configuration and policy versions. The bank coverage record identifies requested history, source intervals and each check outcome including disabled.

Each job retains its submitting employee or integration identity, authorizing employee for machine submissions, verified bank, configuration, policy selection, start/end times, current stage and sanitized result/failure. Attempts are recorded individually and abandoned attempts are marked INTERRUPTED. Completed results remain linked to their run ID even if job finalization is recovered after a crash. Terminal job notifications are persisted once; employee read receipts are recorded separately. The worker emits bounded error codes when directory/database operations are interrupted. No financial rows, secrets or raw exception text are logged by the worker.
