# Documentation audit at c19b9a5

## Two-bank demo direction

Use RESULT.MD for the consolidated direction and IMPLEMENTATION_TASKS.md for the ordered delivery plan. Historical evidence keeps its original dates. See the [project result and agreed scope](RESULT.MD) and [prioritized tasks](IMPLEMENTATION_TASKS.md). This section governs future demo work where earlier design notes differ.

Classifications refer to the starting revision except for the new status, audit and hosted protocol. Stale entries receive corrections or explicit historical scope. Correct records describe their own stage only. No historical measurement is recertified.

The offline check covers local Markdown links, heading anchors and inline file paths. Prefix unbuilt references with PLANNED, external inputs with EXTERNAL and run products with GENERATED. Use plain text for removed files. Remote availability and fenced commands require separate review.

| File | Classification | Scope or reason |
|---|---|
| CLAUDE.md | stale | Start from STATE and require cited claims. Remove the nonexistent Node manifest. |
| README.md | stale | Separate offline embeddings from optional hosted drafts and preserve existing local credentials during setup. |
| docs/AI_SAFETY_AND_GUARDRAILS.md | stale | Remove the unsupported retry queue and account action API claims. |
| docs/ARCHITECTURE.md | stale | Replace the ML, BM25 and universal audit diagram with the implemented flow. |
| docs/DATABASE_SCHEMA.md | correct | Database / Data Model — Project Meridian |
| docs/DATA_AND_DATASET_STRATEGY.md | stale | Separate external scripts and unverified dataset candidates from local assets. |
| docs/DECISIONS.md | stale | Index ADRs 0011 and 0012 and update ADR-0003 status. |
| docs/DESIGN.md | stale | Distinguish Streamlit views from proposed graph interaction and correct escalated review. |
| docs/DEVELOPMENT_RULES.md | correct | Engineering & Coding Rules — Project Meridian |
| docs/DOC_AUDIT.md | correct | Documentation inventory |
| docs/EVALUATION.md | stale | Clarify historical scope and add the hosted study and its limits. |
| docs/FEATURES.md | stale | Correct policy retrieval and per-signal scoring descriptions. |
| docs/OBSERVABILITY_AND_AUDIT.md | stale | Separate desired trace fields from real event and usage records. |
| docs/PRODUCT_BRIEF.md | stale | Clarify synthetic alert intake, policy applicability and audit limits. |
| docs/PRODUCT_PRINCIPLES.md | correct | Product & AI Principles — Project Meridian |
| docs/ROADMAP.md | stale | Date the prior deferral and link the accepted hosted decision. |
| docs/SECURITY.md | stale | Correct manager permissions, secret scanning claims and outbound data scope. |
| docs/SOURCE_APPROVAL_REGISTRY.md | correct | Policy Source-Approval Registry and Database Verifier (M1) |
| docs/STATE.md | correct | New cited status record |
| docs/evaluation/hosted/PROTOCOL.md | correct | New extraction comparison locked before live use |
| docs/TESTING.md | stale | Fix init script names and verification sequence. |
| docs/decisions/0001-modular-monolith-vs-microservices.md | correct | ADR-0001: Modular Monolith vs. Microservices |
| docs/decisions/0002-postgresql-vs-separate-graph-database.md | correct | ADR-0002: PostgreSQL (+pgvector, adjacency tables) vs. a Separate Graph Database |
| docs/decisions/0003-llm-provider-abstraction.md | stale | Replace deferred status with the approved synthetic hosted decision. |
| docs/decisions/0004-embedding-model-selection.md | stale | Separate cached local embeddings from hosted inference. |
| docs/decisions/0005-risk-scoring-approach.md | stale | Correct proposed heading under accepted status. Scope earlier wiring notes to decision time. |
| docs/decisions/0006-entity-resolution-approach.md | correct | ADR-0006: Entity-Resolution Approach (Phase 2) |
| docs/decisions/0007-authentication-model.md | correct | ADR-0007: Authentication, Authorization, and Case Visibility Model |
| docs/decisions/0008-sanctions-watchlist-screening.md | correct | ADR-0008: Sanctions/Watchlist Screening Approach (F11) |
| docs/decisions/0009-policy-absolute-relevance-gate.md | correct | ADR-0009: Prototype absolute similarity gate for policy retrieval |
| docs/decisions/0010-external-sanctions-evaluation.md | stale | Repair the licensing link from the quoted external source. |
| docs/decisions/0011-external-transaction-evaluation.md | correct | ADR-0011 External transaction evaluation v1 |
| docs/decisions/0012-ibm-adapter-clarifications.md | correct | ADR-0012 IBM adapter clarifications |
| docs/evaluation/external/IBM-HOW-TO.md | correct | Stage-specific record |
| docs/evaluation/external/IBM-OPEN-QUESTIONS.md | correct | Stage-specific record |
| docs/evaluation/external/IBM-RESULTS.md | correct | Stage-specific record |
| docs/evaluation/external/OPEN-ISSUES.md | correct | Stage-specific record |
| docs/evaluation/external/VERIFY-EXT-EVAL-2.md | correct | Stage-specific record |
| docs/evaluation/policy_retrieval_eval_v1.review.md | correct | Stage-specific record |
| docs/evaluation/v2/REPRODUCE.md | correct | Stage-specific record |
| docs/evaluation/v2/baseline-report.md | correct | Stage-specific record |
| docs/evaluation/v2/retrieval-review.md | correct | Stage-specific record |
| docs/evaluation/v2/source-comparison.md | correct | Stage-specific record |
| docs/evaluation/v2/stage-1.md | correct | Stage-specific record |
| docs/evaluation/v3/PROTOCOL.md | correct | Stage-specific record |
| docs/evaluation/v3/REPORT.md | correct | Stage-specific record |
| docs/evaluation/v3/REPRODUCE.md | correct | Stage-specific record |
| docs/evaluation/v3/embedding-report.md | correct | Stage-specific record |
| docs/evaluation/v3/runtime-review.md | correct | Stage-specific record |
| docs/evaluation/v4/PROTOCOL.md | correct | Stage-specific record |
| docs/evaluation/v4/REPORT.md | correct | Stage-specific record |
| docs/evaluation/v4/REPRODUCE.md | correct | Stage-specific record |
| docs/evaluation/v4/final/REPORT.md | correct | Stage-specific record |
| docs/evaluation/v4/final/REPRODUCE.md | correct | Stage-specific record |
| docs/evaluation/v4/final/checklist.md | correct | Stage-specific record |
| docs/evaluation/v4/final/native-compatibility.md | correct | Stage-specific record |
| docs/evaluation/v4/final/stage5-proposal.md | correct | Stage-specific record |
| docs/evaluation/v4/independent-rag-review.md | correct | Stage-specific record |
| docs/evaluation/v5/PROTOCOL.md | correct | Stage-specific record |
| docs/evaluation/v5/REPORT.md | correct | Stage-specific record |
| docs/evaluation/v5/provider-review.md | correct | Stage-specific record |
| docs/evaluation/v5b/APPROVAL.md | correct | Stage-specific record |
| docs/evaluation/v5b/PROTOCOL.md | correct | Stage-specific record |
| docs/evaluation/v7/reviewer-pack/README.md | correct | Stage-specific record |
| docs/evaluation/v7/reviewer-pack/disclosure.md | correct | Stage-specific record |
| docs/evaluation/v7/reviewer-pack/queries.md | correct | Stage-specific record |
| docs/handoff/DONE_LOG.md | duplicate | duplicate of the Git history and external evaluation record |
| docs/handoff/KNOWN_ISSUES.md | duplicate | External open issues, IBM results and reviewer disclosure |
| docs/handoff/PROJECT_STATE.md | obsolete | replaced by STATE and the external results |
| docs/handoff/ROADMAP_NEXT.md | duplicate | duplicate of the v7 reviewer instructions and STATE |
| docs/portfolio/claims-sheet.md | stale | Update the previously offline-only draft qualification. |
| docs/portfolio/evidence-summary.md | stale | Remove the blanket no-live-integration claim. |
| docs/portfolio/screenshot-guide.md | correct | Meridian Portfolio — Screenshot Capture Guide |
| docs/security/phase-b-advisory-review.md | correct | Phase B dependency advisory review |
| docs/verification/phase-b-report.md | correct | Stage-specific record |
| docs/verification/portfolio-release-report.md | correct | Stage-specific record |

## Claude project refresh

Replace previous copies of these files with the following repository versions. This is a recommended upload list. The remote project inventory is unknown.

- `CLAUDE.md`
- `README.md`
- `docs/STATE.md`
- `docs/DOC_AUDIT.md`
- `docs/PRODUCT_BRIEF.md`
- `docs/PRODUCT_PRINCIPLES.md`
- `docs/DEVELOPMENT_RULES.md`
- `docs/ARCHITECTURE.md`
- `docs/DATABASE_SCHEMA.md`
- `docs/FEATURES.md`
- `docs/DESIGN.md`
- `docs/DATA_AND_DATASET_STRATEGY.md`
- `docs/DECISIONS.md`
- `docs/decisions/0003-llm-provider-abstraction.md`
- `docs/decisions/0004-embedding-model-selection.md`
- `docs/decisions/0005-risk-scoring-approach.md`
- `docs/decisions/0010-external-sanctions-evaluation.md`
- `docs/decisions/0011-external-transaction-evaluation.md`
- `docs/decisions/0012-ibm-adapter-clarifications.md`
- `docs/SECURITY.md`
- `docs/AI_SAFETY_AND_GUARDRAILS.md`
- `docs/OBSERVABILITY_AND_AUDIT.md`
- `docs/ROADMAP.md`
- `docs/TESTING.md`
- `docs/EVALUATION.md`
- `docs/evaluation/hosted/PROTOCOL.md`
- `docs/evaluation/hosted/mock.json`
- `docs/evaluation/hosted/primary.json`

Remove the four retired handoffs listed in the table if present. Keep other ADRs, protocols, security and safety files, and previous result artifacts. Use the directory when identifying a protocol with a shared basename. Never include .env, tokens, local ledgers, raw datasets or scratch files.
