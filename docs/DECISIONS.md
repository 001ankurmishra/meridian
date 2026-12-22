# Architecture Decision Records — Index & Process

## Two-bank demo direction

The target is a Meridian-hosted copilot with one investigator role, dedicated bank databases, bank-specific policies and employee-confirmed AI mapping. See the [project result and agreed scope](RESULT.MD) and [prioritized tasks](IMPLEMENTATION_TASKS.md). This section governs future demo work where earlier design notes differ.

**Read every coding session?** Conditionally — yes when a change touches an area with an existing ADR, or when a change is itself architecturally significant.

---

## 1. Purpose

Important, hard-to-reverse decisions are recorded as ADRs under `docs/decisions/` so that future sessions (human or AI) understand *why* something is the way it is, not just what it currently is. This directly supports `CLAUDE.md`'s anti-drift goal: an agent must not silently make a major architectural decision — it proposes, the human decides, and the decision is recorded.

---

## 2. When to Write an ADR

Write one for decisions such as: modular monolith vs. microservices, choice of (or against) a separate graph database, vector-search architecture, orchestration framework choice, LLM provider abstraction approach, the evidence data model, risk-scoring approach, event-driven vs. request/response architecture, authentication model — and any other decision that would be expensive to reverse or that materially changes a `docs/ARCHITECTURE.md` position.

Do **not** write an ADR for routine implementation choices (variable naming, which test framework helper to use, minor refactors).

---

## 3. ADR Format

```
# ADR-XXXX: <Title>

Status: Proposed | Accepted | Superseded by ADR-YYYY
Date: <date>

## Context
What situation/problem prompted this decision.

## Decision
What was decided.

## Alternatives Considered
What else was evaluated and why it was not chosen.

## Consequences
What this makes easier, harder, or what it forecloses.
```

---

## 4. Current ADRs

| ADR | Title | Status |
|---|---|---|
| [ADR-0001](decisions/0001-modular-monolith-vs-microservices.md) | Modular monolith vs. microservices | Accepted |
| [ADR-0002](decisions/0002-postgresql-vs-separate-graph-database.md) | PostgreSQL (+pgvector, adjacency tables) vs. a separate graph database | Accepted |
| [ADR-0003](decisions/0003-llm-provider-abstraction.md) | LLM provider abstraction | Accepted for synthetic drafts, mock by default |
| [ADR-0004](decisions/0004-embedding-model-selection.md) | Embedding model selection | Proposed — Ankur’s approval is not recorded. |
| [ADR-0005](decisions/0005-risk-scoring-approach.md) | Risk-scoring approach (Phase 2) | Accepted |
| [ADR-0006](decisions/0006-entity-resolution-approach.md) | Entity-resolution approach (Phase 2) | Accepted (D5 deferred) |
| [ADR-0007](decisions/0007-authentication-model.md) | Authentication, authorization, and case visibility | Accepted (demo-grade scope; assignment administration deferred) |
| [ADR-0008](decisions/0008-sanctions-watchlist-screening.md) | Sanctions/Watchlist Screening Approach (F11) | Accepted |
| [ADR-0009](decisions/0009-policy-absolute-relevance-gate.md) | Prototype absolute similarity gate for policy retrieval | Accepted |
| [ADR-0010](decisions/0010-external-sanctions-evaluation.md) | External sanctions evaluation protocol (OpenSanctions Pairs) | Accepted (Ankur, 2026-12-21) |
| [ADR-0011](decisions/0011-external-transaction-evaluation.md) | External transaction evaluation | Accepted |
| [ADR-0012](decisions/0012-ibm-adapter-clarifications.md) | IBM adapter | Accepted |
| [ADR-0013](decisions/0013-investigation-workspace.md) | Next.js investigation workspace and browser sessions | Accepted for the synthetic prototype |

Future ADRs (evidence model, orchestration-framework revisit, event-driven-architecture reconsideration) should be added under `docs/decisions/` and listed here as they are written, following `docs/ROADMAP.md` phase triggers.

---

## 5. Documentation Inventory

| File | Purpose | Read Every Coding Session? |
|---|---|---|
| `CLAUDE.md` | Master AI coding-agent instructions, anti-hallucination rules, session protocol | **Mandatory, always** |
| `docs/ARCHITECTURE.md` | System architecture, agent roles, tech selection | **Mandatory** for the relevant component |
| `docs/DATABASE_SCHEMA.md` | Data model | **Mandatory** for any data-touching change |
| `docs/DEVELOPMENT_RULES.md` | Engineering/coding rules | **Mandatory, always** |
| `docs/FEATURES.md` | Feature specification | **Mandatory** for the relevant feature area |
| `docs/SECURITY.md` | Security & trust boundaries | **Mandatory** for auth/data-access/agent-tool changes |
| `docs/AI_SAFETY_AND_GUARDRAILS.md` | Agent/report behavioral constraints | **Mandatory** for agent/report/risk-scoring changes |
| `docs/DECISIONS.md` + `docs/decisions/*` | ADR index and records | **Conditional** — check when touching an area with an existing ADR |
| `docs/PRODUCT_BRIEF.md` | Product definition | Conditional — product/feature work |
| `docs/PRODUCT_PRINCIPLES.md` | Product & AI principles | **Mandatory** for agent/report/risk-scoring changes |
| `docs/ROADMAP.md` | Phased implementation plan | Reference — check current phase before proposing new scope |
| `docs/DESIGN.md` | UX/interaction/report-format design | Conditional — frontend/report-formatting work |
| `docs/EVALUATION.md` | Evaluation strategy for ML/RAG/agent/system/human | Conditional — risk scoring, retrieval, or agent logic changes |
| `docs/OBSERVABILITY_AND_AUDIT.md` | Logging, tracing, audit requirements | **Mandatory** for agent execution / case-decision workflow changes |
| `docs/TESTING.md` | Full testing taxonomy and safety-critical tests | **Mandatory, always** (to determine required coverage) |
| `docs/DATA_AND_DATASET_STRATEGY.md` | Dataset sourcing, synthetic data rules, governance | Conditional — data ingestion/generation/fixture work |
| [Current status](STATE.md) | Cited implementation and gaps | First |
| `docs/SOURCE_APPROVAL_REGISTRY.md` | Policy source-approval registry, canonical byte framing, and DB verifier contract (M1) | Conditional — policy ingestion/registry/copilot provenance work |

---

## 6. Related Documents

`CLAUDE.md` §1 and §9 (when ADRs are required as part of change management).
