# Feature Specification — Project Meridian

## Two-bank demo direction

Deliver bank workspaces, reusable intake mappings, hybrid retrieval, asynchronous investigations and reports with visible evidence gaps. See the [project result and agreed scope](RESULT.MD) and [prioritized tasks](IMPLEMENTATION_TASKS.md). This section governs future demo work where earlier design notes differ.

Feature requirements are PLANNED unless linked to implementation evidence. See [current status](STATE.md) for implementation evidence.

**Read every coding session?** Yes, for the feature area being touched.

Each feature below states its phase (per `docs/ROADMAP.md`), the module(s) that own it (`docs/ARCHITECTURE.md` §3), and its Definition of Done reference (`docs/DEVELOPMENT_RULES.md` §6).

---

## F1. Alert Intake

**Phase:** MVP · **Module:** `case_management`

Ingests an AML alert (from the synthetic monitoring generator, `docs/DATA_AND_DATASET_STRATEGY.md`) and creates a `cases`/`alerts` record. Validates required fields (customer, triggering transaction or pattern, alert reasons). Rejects malformed alerts with a clear error rather than creating a partial case.

## F2. Investigation Orchestration

**Phase:** MVP · **Module:** `orchestration`

Runs the rule-based dispatch described in `docs/ARCHITECTURE.md` §5: creates an `investigation_run`, dispatches TransactionAgent and PolicyAgent (and GraphAgent when triggered), gates report generation on evidence sufficiency, and marks `investigation_runs.status` accurately (`COMPLETE` / `INCOMPLETE_INSUFFICIENT_EVIDENCE` / `FAILED`).

## F3. Transaction Anomaly Analysis

**Phase:** MVP · **Module:** `agents.transaction`

Computes, via SQL against `transactions`/`accounts`, the alerted transaction's deviation from the customer's historical behavior (e.g., multiple of trailing average, velocity of recent transactions, presence of a newly created beneficiary). Every computed signal links to the specific source rows used. Amount comparison is performed only when the alerted transaction and every qualifying historical transaction have an established (non-blank) currency and all currencies are identical (exact string match, no normalization); otherwise the result is `UNKNOWN` (`AmountDeviationUnknown`) with a currency-specific reason.

Velocity is IMPLEMENTED and wired into dispatch, evidence, F10 scoring, and the report. It uses a 24-hour window as a PROTOTYPE definition parameter, counts the customer's outgoing transactions including the alerted one, links to source rows, and has no Unknown state.

The beneficiary-age signal is IMPLEMENTED and wired into dispatch, evidence, F10 scoring, and the report. Beneficiary matching strictly requires the same customer and the alerted transaction's destination account. It computes the beneficiary age by subtracting the earliest non-null `added_at` from the transaction's `occurred_at`. It documents precise Unknown reasons. It strictly returns the factual age with NO "new" threshold or classification applied.

## F4. Basic Transaction Graph

**Phase:** MVP · **Module:** `agents.graph`

Builds a bounded-depth subgraph around the alerted customer/account from `graph_relationships`/`transactions`, runs basic NetworkX analysis. Cycle detection and outbound chain depth signals are IMPLEMENTED and wired. Depth 0 is suppressed (returns Unknown). They return factual depth/cycle indicators and are mapped to boolean anomalies without inherent risk levels. Additional graph analytics (community detection, centrality) are deferred (`docs/ROADMAP.md`).

## F5. Policy Retrieval (RAG)

**Phase:** MVP · **Module:** `agents.policy`, `retrieval`

Given the alert pattern, retrieves relevant policy/regulatory chunks via hybrid (PostgreSQL full-text + pgvector cosine, fused by reciprocal rank) search over `document_chunks`. Returns citations with document ID + version. Applies a minimum relevance-confidence threshold (`docs/EVALUATION.md`); below threshold, returns no citation rather than a weak one.

## F6. Evidence Collection & Linking

**Phase:** MVP · **Module:** `evidence`

Every finding produced by any agent must be backed by one or more `evidence` records pointing to concrete source data (transaction, beneficiary, graph relationship, policy chunk, or risk signal). Enforced at the data-model level (`findings.evidence_ids` non-empty) and the application level (`docs/AI_SAFETY_AND_GUARDRAILS.md`).

## F7. Investigation Report Generation

**Phase:** MVP · **Module:** `agents.report`

Synthesizes `findings`/`evidence`/`recommendations` into the structured report format defined in `docs/DESIGN.md` §6. Refuses to generate a report — or clearly marks it incomplete — when evidence sufficiency isn't met. Report language avoids accusatory framing (`docs/AI_SAFETY_AND_GUARDRAILS.md`). An authenticated supplementary copilot draft endpoint (`/cases/{id}/investigations/{run_id}/copilot-draft`) provides non-authoritative extractive claim and policy provenance assistance with the offline mock. The optional [hosted adapter](../src/meridian/copilot/hosted.py) sends only selected synthetic fact and signal templates. Policy passages and provenance remain local in hosted mode.

## F8. Human Review & Decision Workflow

**Phase:** MVP · **Module:** `review`

Implements Approve / Reject / Request More Info / Escalate actions (`docs/DESIGN.md` §5), each requiring an authenticated, RBAC-authorized human and producing an `audit_events` record. This is the only path by which case disposition changes.

## F9. Audit Trail

**Phase:** MVP · **Module:** `audit`

Append-only logging of every agent run, tool call, and human decision (`docs/DATABASE_SCHEMA.md` §4.17, `docs/OBSERVABILITY_AND_AUDIT.md`). Exposed in the UI as an expandable per-case timeline.

## F10. Basic Risk Scoring

**Phase:** MVP (prototype tier) → Phase 2 (documented methodology plus per-signal evaluation, PROTOTYPE) · **Module:** `risk_engine`

[Deterministic signals](../src/meridian/risk_engine/risk_signals.py) are presented separately as PROTOTYPE measurements. Any composite or calibrated model remains gated by ADR-0005.

## F11. Specialized Agents — Sanctions/Watchlist Screening

**Phase:** Phase 2 · **Module:** `agents.sanctions` (new)

F11 deterministic sanctions and watchlist screening is implemented and wired (Tasks 23–24, ADR-0008).

The data layer (`watchlist_entries` and `screening_results` tables), atomic version loader, read-only reader, exact normalized-name matcher (`exact_norm_name_v1`), synthetic corpus, `SanctionsAgent` dispatch, orchestrator two-stage persistence, audit-trail integration (`get_case_audit_trail`), and deterministic 7-state report rendering (`WatchlistScreeningSection`) are implemented. The Next.js workspace displays the authoritative seven-state screening section and persisted screening result in the audit view. It distinguishes complete, incomplete and failed investigations, shows uncertainty, and bounds upstream request duration. A timed-out mutation may still finish; the UI directs the reviewer to the audit trail before retrying. The authenticated human-decision workflow remains a prototype component.

Candidate generation uses exact normalized-name matching via the existing normalization behavior and matching rule `exact_norm_name_v1`.

DOB is a candidate comparison attribute, not an identity gate.

A match is a candidate for human review and must never be represented as an identity confirmation, sanctions determination, or autonomous AML conclusion.

The scope is customer screening only. Do not describe beneficiary names, counterparty names, account names, device names, or merchant names as supported screening inputs.

## F12. Adverse Media Analysis

**Phase:** Phase 2 · **Module:** `agents.adverse_media` (new)

Retrieves and summarizes (via RAG over a curated/synthetic corpus — **never live open-web scraping of real individuals**, to avoid conflating synthetic personas with real people) adverse-media-style signals. Deferred; design details TBD at Phase 2 kickoff.

## F13. Entity Resolution

**Phase:** Phase 2 · **Module:** `entity_resolution`

Improves graph quality by resolving near-duplicate entities within the synthetic dataset. Deterministic computation (normalized-name + DOB) is implemented (ADR-0006 D1), but it is currently unwired (persistence and integration into graph/orchestration are deferred under ADR-0006 D3/D5).

## F14. Improved Risk Scoring & Calibration

**Phase:** Phase 2/3 · **Module:** `risk_engine`

Phase 2: documented methodology plus measured per-signal evaluation (PROTOTYPE). Composite calibration (replacing prototype weights) is gated on ADR-0005 G1 (an externally sourced labeled dataset).

## F15. RBAC & Authorization Hardening

**Phase:** Phase 3 · **Module:** `identity`

Role checks for case visibility, route access and human decisions (`docs/SECURITY.md` §"Authorization Model"). Implemented at DEMO grade (opaque bearer tokens, server-side SHA-256 hash storage, immediate role resolution, case visibility, and privileged maintenance CLI); production IAM, external IdP, and assignment administration are deferred.

## F16. Observability Stack (OpenTelemetry, dashboards)

**Phase:** Phase 3 · **Module:** cross-cutting

Structured tracing and OpenTelemetry are deferred. Implemented at prototype grade with structured JSON logging and an append-only database audit trail (`docs/OBSERVABILITY_AND_AUDIT.md`).

## F17. Evaluation Harness

**Phase:** Phase 3 (framework), ongoing thereafter · **Module:** cross-cutting, `docs/EVALUATION.md`

Automated measurement of ML, RAG, agent, and system metrics against synthetic fixtures and frozen protocols (`meridian.evaluation.run`). Human-comparison evaluation is explicitly NOT PERFORMED.

## F18. Advanced Research Features (temporal graphs, GNNs, red-teaming)

**Phase:** Phase 4 · **Module:** research spike, not core system

Explicitly research-tier; not required for the core product story. Only pursued if it can be done with real evaluation, per `CLAUDE.md` §10.

---

## Feature-to-Document Cross-Reference

| Feature | Architecture | Schema | Security | Safety | Evaluation | Testing |
|---|---|---|---|---|---|---|
| F1–F2 | §2, §5 | `cases`,`alerts`,`investigation_runs` | Trust boundaries | — | System metrics | Integration |
| F3–F5 | §4 | `transactions` etc., `document_chunks` | Tool permissions | Evidence-first | ML/RAG metrics | Unit + fixtures |
| F6–F7 | §4.5 | `evidence`,`findings` | Data leakage | No-unsupported-conclusions | Agent metrics | Safety-critical tests |
| F8–F9 | §7 | `audit_events` | AuthZ | Human-in-loop | Human eval | E2E |
| F10, F14 | `risk_engine` | `risk_signals` | — | Risk-score labeling rules | ML metrics | Regression |
| F11–F13 | Phase 2 additions | new tables TBD | Least privilege | Evidence-first | Agent metrics | Fixtures TBD |
| F15–F17 | §3, §9 | `users`/`roles` | Full model | — | System/agent metrics | Security + E2E |
