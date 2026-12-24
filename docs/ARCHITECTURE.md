# System Architecture — Project Meridian

## Two-bank demo direction

Route each request and durable job through verified bank membership to its dedicated database. Share the FastAPI application and investigation code across banks. See the [project result and agreed scope](RESULT.MD) and [prioritized tasks](IMPLEMENTATION_TASKS.md). T03/T04 implement this bank boundary for current requests and T10 implements durable background job routing.

**Read every coding session?** Yes, for the relevant component(s).

---

## 1. Architecture Philosophy

Meridian is built as a **modular monolith** for the MVP and Phase 2, not a microservices/event-streaming system. This is a deliberate deviation from the original brief's suggested stack (see `docs/DECISIONS.md` and ADR-0001). Rationale:

- A single deployable backend with clearly separated internal modules is easier to reason about, test, and audit for a project of this scope.
- Kafka and container-orchestrated microservices add operational complexity that isn't justified until there's a demonstrated throughput/scaling requirement (there isn't one — this is a single-analyst-workbench-scale portfolio system).
- Module boundaries are kept clean enough (see §3) that a future split into services is possible without a rewrite, if ever justified (see `docs/ROADMAP.md` Phase 4).

Implemented modular-monolith layout below (§3 documents what is implemented vs. deferred).

---

## 2. High-Level Architecture

The [React workspace](../frontend/src/app) calls same-origin Next.js routes. The [gateway](../frontend/src/lib/gateway.ts) unwraps the encrypted session and calls FastAPI over the private Compose network. The frontend receives no database URL or LLM key. See [ADR-0013](decisions/0013-investigation-workspace.md).

The gateway allows identity lookup, case creation, investigation, report retrieval, audit retrieval, draft generation and human decisions. Its login, enrollment, SSO callback and sign-out paths call the backend identity API; it retains opaque sessions in an encrypted cookie. The browser uses POST for explicit draft generation and the server maps it to FastAPI's existing GET. The [contract validators](../frontend/src/lib/contracts.ts) check the response shapes and the [actions](../frontend/src/features/actions.ts) bind them to the requested case and run.

The [case routes](../src/meridian/api/cases.py) obtain the bank engine from the verified employee. PostgreSQL stores investigation state, evidence and audit in each bank database. The central directory stores memberships, credential verifiers, OIDC subject bindings and session hashes. The [bank context](../src/meridian/identity/banks.py) resolves a central session, maps its verified membership to a configured bank database, and selects its scoped runtime pool. The application checks the bank-local employee record; data operations carry that engine explicitly. Pool size is five with five overflow connections per configured URL, pre-ping and recycling, and shutdown disposes the pools. Identity and routing are independent of URL and payload bank hints. Local policy retrieval uses full-text search and pgvector. The [report](../src/meridian/agents/report/report_assembly.py) is assembled from persisted records on demand.

The [copilot route](../src/meridian/api/copilot.py) takes a read-only snapshot and returns a separate advisory draft. Only the hosted option makes an outbound HTTPS inference request. Its [local SQLite file](../src/meridian/copilot/quota.py) contains attempt identifiers, timestamps and token counts. It holds no investigation data. No draft changes a decision or report. See [audit scope](OBSERVABILITY_AND_AUDIT.md).

### Authentication and routing

```mermaid
flowchart LR
  B[Browser] --> G[Next.js gateway]
  G --> A[FastAPI authentication]
  A --> D[(Central directory)]
  A --> P[Verified bank context]
  P --> BA[(Alder database)]
  P --> BB[(Birch database)]
```

The shared API uses one Investigator application role. Creation, investigation
admission and optional human review record the employee ID in the bank audit
trail. The directory runtime role has no bank database connection grant.
Bank-specific credentials have no grant to the other bank or directory.
The legacy single-bank Compose deployment uses its explicit local development
authentication mode. See [two-bank commands](TWO_BANK_DEMO.md).

### Shared bank intake (T05/T06)

The [intake service](../src/meridian/intake/service.py) resolves external IDs
within the verified BankContext's database. Canonical Pydantic schemas cover
customers, accounts, transactions and alerts. Counterparties use the same
customer/account model and the transaction's external counterparty reference.
The file interface uses this same transactional write path.

```text
Browser → Next.js session gateway → authenticated FastAPI import routes
    → bounded CSV/XLSX parser → local preview → mapping suggestions
    → employee mapping review → transactional validation (rolled back)
    → employee confirmation with validation receipt → revalidation + commit
    → bank-local source records, provenance, versioned mapping, alert/case
    → investigation submission, progress and report routes
```

The app holds a transaction advisory lock scoped to the bank database. It
compares canonical values for an existing (record type, external ID) and
rejects conflicts. All rows, the mapping version, audit receipt and case
creation commit together. The fixed PostgreSQL source-insert function retains
the source tables' direct read-only runtime grants and derives graph nodes
and relationships from imported account ownership and transfers. The
canonical service is available for trusted internal callers through
`ingest_records`. T07 will supply integration identity verification and
transport using that contract.

The mapping assistant implements the existing structured-output Provider
protocol. Exact normalized field matches and the mock work offline. The
configured Groq adapter shares the existing restricted transport and quota,
sending only identifier-like column names, record type and canonical field
metadata. It validates suggestions against enumerated source/destination
fields and falls back to deterministic/manual mapping. All values come from
the explicit employee-confirmed source columns. No AI provider writes
records or templates. Coverage reconciliation and retrieval are T08.

## 3. Module Boundaries (Modular Monolith)

| Module | Responsibility | Owns Data |
|---|---|---|
| `intake` | Canonical validation, ID mapping, provenance, file parsing and reviewed field mapping | `intake_records`, `intake_batches`, `intake_occurrences`, `intake_templates` |
| `case_management` | Alert intake, shared case history, case lifecycle; historical assignment field retained | `cases`, `alerts` |
| `orchestration` | Investigation workflow control, agent/tool dispatch, evidence-sufficiency gating | `investigation_runs`, `agent_runs`, `screening_results` |
| `agents.transaction` | Transaction anomaly/behavioral analysis (read-only SQL) | — (reads `transactions`, `accounts`) |
| `agents.graph` | Entity/transaction graph construction & analysis (read-only) | — (reads `transactions`, `entities`, `graph_relationships`) |
| `agents.policy` | Policy/regulatory retrieval via RAG (read-only) | — (reads `documents`, `document_chunks`) |
| `agents.sanctions` | Deterministic customer/watchlist candidate screening against a pinned synthetic watchlist (ADR-0008, Tasks 23–24). Wired into orchestrator dispatch, two-stage persistence, audit trail, and report rendering. Must not autonomously determine sanctions/AML guilt. | — (reads `watchlist_entries`, `customers`) |
| `agents.report` | Evidence-backed report synthesis; enforces no-unsupported-conclusions rule | `findings`, `recommendations` |
| `risk_engine` | Deterministic prototype signals under ADR-0005 | `risk_signals` |
| `evidence` | Canonical evidence records linking findings to source data | `evidence` |
| `review` | Optional human review decision capture | human decision fields on `cases`/`investigation_runs` |
| `audit` | Append-only logging of agent/tool/human actions (`audit_events`, F8); read-only reconstruction of a case's full investigation history for display/audit (`get_case_audit_trail`, F9) | `audit_events` |
| `identity` | Email + password and OIDC (TOTP/authenticator MFA removed after V1.1), directory membership and scoped pools, employee and bank identity via `GET /me` | Directory identity tables; bank-local `users`, legacy `api_tokens` (see `docs/DATABASE_SCHEMA.md`) |
| `agents.policy.retrieval` | Hybrid retrieval (PostgreSQL FTS + pgvector cosine + RRF) inside `src/meridian/agents/policy/retrieval.py` | — |
| `entity_resolution` | Deterministic exact-match logic for customer identities (ADR-0006 D1). Read-only. Produces candidate links for human review. Unwired: not consumed by GraphAgent, orchestrator, evidence, report, risk, or UI paths; persistence deferred (ADR-0006 D5). | — (reads `customers`) |

Each module exposes a narrow internal interface; other modules must not reach into another module's tables directly except through its interface. This is enforced by code review discipline (documented here) rather than physical service separation, given the modular-monolith choice — **ASSUMPTION**: this discipline is sufficient at current project scale; revisit if the codebase grows past what one team can review effectively.

---

## 4. Agent Architecture

Per `CLAUDE.md` §6, every agent is documented here with responsibility, inputs/outputs, tools, permissions, and failure behavior.

### 4.1 Orchestrator (not itself an "agent" with an LLM persona — a deterministic controller)

- **Responsibility:** Determine investigation state; decide which agents/tools are necessary for a given alert; enforce evidence-sufficiency and permission rules; handle agent failures; prevent report generation on incomplete/unsupported investigations; maintain traceability.
- **Inputs:** Alert record, case state.
- **Outputs:** `investigation_run` record, dispatch instructions to agents, persisted `risk_signals` (via `record_risk_signal_with_connection`), authored evidence and findings (via `author_investigation_records`), and final gating decision on whether a report may be generated.
- **Tools:** Read access to `cases`/`alerts`; write access to `investigation_runs`/`agent_runs`.
- **Failure behavior:** On repeated agent failure, terminate the workflow and flag the case for human triage rather than producing a partial/unsupported report.
- **Design intent:** deterministic rule-based dispatch in the MVP (LLM-assisted dynamic planning is a deferred future candidate, requiring an ADR).

### 4.2 TransactionAgent
- **Responsibility:** Analyze the alerted customer's transaction history for anomalies (amount deviation, velocity, new counterparties).
- **Inputs:** customer ID, account ID(s), alert transaction ID.
- **Outputs:** Derived signals (amount deviation, transaction velocity, beneficiary age) returned as outcome objects to the orchestrator. Signals explicitly handle UNKNOWN states (e.g. missing target accounts or insufficient history) rather than fabricating values.
- **Tools:** Read-only SQL query tool scoped to `transactions`, `accounts`, `customers`, `beneficiaries` (parameterized queries only — no free-form SQL execution from LLM output; see `docs/SECURITY.md`).
- **Permissions:** Read-only.
- **Failure behavior:** If a required aggregate cannot be computed (e.g., insufficient history), return `UNKNOWN` for that signal, not an estimate.

### 4.3 GraphAgent
- **Responsibility:** Build and analyze the transaction/entity graph around the alerted customer (community detection and centrality remain PLANNED). Deterministic graph primitives (`structure_signals.py`) for cycle detection and chain depth are wired into the orchestrator.
- **Inputs:** customer/account ID, hop-depth limit.
- **Outputs:** Subgraph structure, flagged patterns (cycle detection, outbound chain depth). Graph structure signals execute deterministic traversals and return factual structural properties, truncated to depth 0 or boolean anomalies without inherent AML risk labels. These outcomes are returned to the orchestrator.
- **Tools:** Read-only graph-construction queries over PostgreSQL (`graph_relationships`, `transactions`); in-process NetworkX analysis.
- **Permissions:** Read-only.
- **Failure behavior:** Bounded hop-depth and node-count limits to prevent runaway queries; on limit-exceeded, return a partial graph explicitly marked as partial (truncated). Note: Graph structure signals (cycle detection, chain depth) execute with their own deterministic traversal limits (`MAX_CYCLE_HOPS`, `MAX_CHAIN_HOPS`), which are independent of the GraphAgent subgraph depth limit. An incomplete/truncated subgraph retrieval resulting from either limit MUST NOT be presented as a definitive graph finding (it must be suppressed or flagged as partial).

### 4.4 PolicyAgent
- **Responsibility:** Retrieve relevant internal AML policy / regulatory guidance passages for the case's alert pattern.
- **Inputs:** Alert type/pattern description, jurisdiction (where applicable).
- **Outputs:** Retrieved chunks with source document ID, version, and relevance/confidence score.
- **Tools:** Hybrid retrieval (PostgreSQL FTS + pgvector cosine distance, fused via Reciprocal Rank Fusion) read-only. Ordering across lexical, vector, and fused RRF results is totally ordered by primary score, document title, version, chunk index, and chunk ID for fixed-database determinism. Logical ordering is stable across corpus reloads provided (title, version, chunk_index) is unique and scoring inputs remain equivalent. Embedding model: BAAI/bge-small-en-v1.5 (per ADR-0004).
- **Permissions:** Read-only.
- **Failure behavior:** If retrieval confidence is below the relevance threshold (ADR-0009 prototype cosine gate 0.620313 and RRF minimum 0.01), returns no policy citation rather than a low-confidence guess (`docs/EVALUATION.md` defines the threshold methodology).

### 4.5 ReportAgent
- **Responsibility:** Synthesize findings from other agents into the structured Fact→Signal→Interpretation→Recommendation report; enforce the no-unsupported-conclusions rule.
- **Inputs:** All evidence/findings/risk_signals produced in the investigation run.
- **Outputs:** `findings`, `recommendations`, draft report.
- **Tools:** Read access to evidence/findings store; write access limited to draft report fields (not case disposition).
- **Permissions:** No write access to case status, account status, or any downstream system.
- **Failure behavior:** If evidence coverage for a candidate finding is insufficient, omit or explicitly flag that finding as unsupported rather than including it.
- **Supplementary copilot draft:** An authenticated read-only copilot draft endpoint (`/cases/{case_id}/investigations/{run_id}/copilot-draft`) provides non-authoritative extractive claim and policy provenance assistance with the offline mock. The optional [hosted adapter](../src/meridian/copilot/hosted.py) sends only selected synthetic fact and signal templates. Policy passages and provenance remain local in hosted mode.

### 4.6 CaseAgent (case-note support, Phase 2)
- **Responsibility:** Assist analysts with controlled case-note operations (e.g., drafting a note for analyst review before it's saved).
- **Tools:** Controlled write access to `case_notes` — writes always attributed to and confirmed by the human analyst; the agent never writes autonomously without a human-confirmed action.
- **Permissions:** Write, but only via a human-confirmed action, never silently.

### 4.7 SanctionsAgent (F11)

- **Responsibility:** Screen the alerted customer's name against a pinned, versioned synthetic watchlist to generate candidate matches for human review. It must not autonomously determine sanctions status, criminality, or AML guilt.
- **Inputs:** Customer ID (`customer_id` from alert record, resolved to customer `full_name` and `date_of_birth` via parameterized SQL query on `customers`).
- **Outputs:** `SanctionsMatchResult` returning candidate matches with a DOB comparison attribute (`EQUAL`, `DIFFERENT`, `NOT_COMPARABLE`; not an identity gate), or explicit domain outcomes (`CANDIDATE_MATCHES_FOUND`, `NO_CANDIDATE_MATCH`, controlled `NOT_PERFORMED` with reason code). A candidate is an indicator for human review, not an identity confirmation or sanctions determination.
- **Tools:** Read-only exact normalized-name candidate matching (`exact_norm_name_v1`), reusing `normalize_full_name()` and normalization version `v1` from `entity_resolution.matching`. Static tool-calls summary (`_SANCTIONS_AGENT_TOOL_CALLS`). No fuzzy, phonetic, transliteration, token-reorder, nickname, typo, embedding, ML, or LLM matching.
- **Permissions:** Read-only (`app_role` has `SELECT` only on `watchlist_entries` and `customers`).
- **Failure behavior:** Differentiates between controlled abstention (the matcher emits `NOT_PERFORMED` with reason codes `WATCHLIST_VERSION_NOT_LOADED`, `CUSTOMER_NAME_MISSING`, and `CUSTOMER_NAME_EMPTY_AFTER_NORMALIZATION`; an unavailable watchlist version takes precedence over customer-name abstentions) and technical failure (exceptions classified to approved reason codes: `WATCHLIST_INTEGRITY_VIOLATION`, `NORMALIZATION_VERSION_MISMATCH`, `DATABASE_ERROR`, `UNEXPECTED_ERROR`). Technical failures record `agent_runs.status = 'FAILED'` with sanitized error code in `agent_runs.error` and write no `screening_results` row. Controlled abstentions record `agent_runs.status = 'SUCCESS'` and write `screening_results` with `outcome = 'NOT_PERFORMED'`. Both technical failure and controlled abstention are non-fatal to the overall investigation workflow (ADR-0008 D9, `docs/AI_SAFETY_AND_GUARDRAILS.md` §6.1).
- **Reader/matcher contract:** Implemented per Task 23b maintainer-approved replacement contract:
  - `LoadedWatchlistVersion(watchlist_name, watchlist_version, entries)`: frozen dataclass. Name and version are non-blank strings; `entries` is a non-empty `tuple` of `WatchlistEntry`. Whole-version validation is performed by the reader. Exception text never contains entry data.
  - `WatchlistVersionNotLoaded(watchlist_name, watchlist_version)`: frozen data variant returned (not raised) when the pinned version has zero rows.
  - `read_watchlist_version(...)` returns `LoadedWatchlistVersion | WatchlistVersionNotLoaded`.
  - `match_customer_against_watchlist(customer_name, customer_dob, watchlist)` is the single place where controlled abstention is produced. A `WatchlistVersionNotLoaded` input yields `NOT_PERFORMED(WATCHLIST_VERSION_NOT_LOADED)`.
- **Status (Wired, Tasks 23–24, ADR-0008):**
  - Data layer: `watchlist_entries` schema and migration `4573f3e20e1c`, atomic loader (`ingest_watchlist_version`), read-only reader (`read_watchlist_version`), pure candidate matcher (`match_customer_against_watchlist`), and synthetic corpus (`get_synthetic_watchlist_corpus`).
  - Orchestrator wiring: `run_sanctions_agent()` in `src/meridian/orchestration/sanctions_agent_dispatch.py` executes screening wrapped in `record_agent_run()`. Pinned watchlist constants: `PINNED_WATCHLIST_NAME = "meridian_synthetic_watchlist"`, `PINNED_WATCHLIST_VERSION = "v1"`.
  - Two-stage persistence (ADR-0008 D9): Stage 1 records the agent run independently. Stage 2 in authoring writes `screening_results` via `record_screening_result()` only on successful agent runs, candidate evidence (`screened_customer`, `watchlist_entry`), investigative findings, and fixed-template human-review recommendations.
  - Audit trail: `get_case_audit_trail()` exposes persisted `screening_results`.
  - Report rendering: `assemble_report()` renders a mandatory watchlist screening section using pure 7-state deterministic classifier `classify_screening_state()` (`screening_classification.py`).
  - Scope restriction: Screens only the customer identified by `alerts.customer_id`. Beneficiary names, counterparty names, account names, device names, and entity-resolution clusters are not supported screening inputs.

### 4.8 Adverse Media

Deferred to Phase 2. Will follow the same documentation pattern above once designed; not implemented in MVP. Do not build ahead of `docs/ROADMAP.md`.

---

## 5. Orchestrator Decision Logic (MVP)

**Implemented run admission (portfolio remediation):** `create_investigation_run`
locks the case row, checks that it is OPEN and that no non-FAILED run exists,
and inserts the new IN_PROGRESS run in the same transaction. The lock is not
released between validation and insertion. This serializes all supported starts
and human decisions on that case. An explicit retry is permitted only when all
previous runs FAILED and the case remains OPEN; there is no automatic retry.
COMPLETE, INCOMPLETE_INSUFFICIENT_EVIDENCE and IN_PROGRESS prevent another start.

No uniqueness constraint is introduced: historical records remain intact. The
historical demo snapshot contained two runs across two cases and no duplicate non-failed
case histories; existing schema has only the run primary key. Direct maintenance
SQL can still bypass service admission. Report retrieval rejects multiple
non-failed historical runs as ambiguous rather than silently selecting the latest.
With only FAILED runs it selects deterministically by timestamp and UUID, then
applies the existing report sufficiency gate. A new policy for re-investigating
incomplete/completed cases is outside this fix.


**Implemented MVP flow:**

```
1. Receive alert → create investigation_run
2. If alert has a transaction_id → run TransactionAgent. Amount deviation, transaction velocity, and beneficiary age are evaluated and persisted as `risk_signals` using `record_risk_signal_with_connection`.
3. Run GraphAgent using the transaction's source_account_id via `record_agent_run`. Graph cycle length and outbound chain depth are evaluated and persisted as `risk_signals`.
4. Always run: PolicyAgent (every investigation needs applicable-policy context).
5. Run SanctionsAgent (screen customer full_name and date_of_birth against pinned synthetic watchlist via `run_sanctions_agent`). Persist Stage 1 agent run. Screening failure or abstention is non-fatal to the workflow.
6. Evidence, Findings, and Screening Results authoring: `author_investigation_records` writes `screening_results` (Stage 2), candidate evidence, findings, and recommendations.
7. Evaluate evidence sufficiency:
   - If critical evidence missing (e.g. TransactionAgent returned UNKNOWN or was skipped) → status INCOMPLETE_INSUFFICIENT_EVIDENCE
   - Else → status COMPLETE
8. ReportAgent synthesizes findings and renders the mandatory watchlist screening section; if no findings meet evidence bar → report states "insufficient evidence," not a fabricated conclusion.
9. Human reviewers request the report in the Next.js workspace. Only the decision route records a disposition.
```

This is intentionally simple for MVP (rule-based dispatch) rather than a free-form LLM planner, per `CLAUDE.md` §10 ("do not over-engineer the MVP"). LLM-assisted dynamic planning is a Phase 2+ candidate, to be justified via ADR before implementation.

---

## 6. Technology Selection

Each choice below is evaluated against the brief's suggested stack, not accepted by default.

| Technology | Decision | Why | MVP? | Alternatives considered |
|---|---|---|---|---|
| Python + FastAPI | **Adopted** | Mature async web framework, strong typing support, wide ecosystem for ML/AI integration | Yes | Django (heavier than needed), Flask (weaker async/typing story) |
| PostgreSQL | **Adopted** | Single relational store for structured data, graph edges (via adjacency tables), and vectors (via pgvector) — avoids introducing a second database for the MVP | Yes | Separate graph DB (Neo4j) — deferred, see ADR-0002 |
| pgvector | **Adopted** | Keeps vector search inside the existing PostgreSQL instance instead of adding a dedicated vector DB | Yes | Dedicated vector DB (Pinecone/Weaviate) — unjustified at this scale |
| Redis | **Not adopted** | PostgreSQL row-level locks (`FOR UPDATE`) and transactional state satisfy run-state and locking needs without introducing Redis | No | External cache / lock service (unneeded at this scale) |
| Kafka | **Rejected for MVP/Phase 2** | No demonstrated throughput/streaming requirement; alerts arrive at analyst-workbench scale, not real-time firehose scale, for this project | No | Direct DB-triggered/queue-based processing (simple background job) suffices |
| LangGraph (or equivalent orchestration framework) | **Deferred — MVP uses a hand-written orchestrator** | A framework adds a layer of abstraction that isn't justified while the dispatch logic is a simple rule table (§5); revisit once dynamic multi-agent planning is actually needed (Phase 2) | No | Hand-rolled orchestrator (adopted for MVP) |
| NetworkX | **Adopted** | Sufficient for in-process graph construction/analysis at this data scale; no need for a distributed graph engine | Yes | Neo4j (deferred, ADR-0002), igraph (comparable, NetworkX chosen for Python-native ergonomics) |
| Neo4j | **Deferred** | Only justified if graph complexity/scale outgrows PostgreSQL-adjacency + NetworkX — not true for MVP synthetic dataset sizes | No (Phase 2/3 candidate) | — |
| scikit-learn / XGBoost | **Not used** (`scikit-learn` is a transitive dependency only in `uv.lock`; `XGBoost` is not installed or used) | No ML classifier is wired into runtime; composite scoring is gated on ADR-0005 G1 | No | — |
| PyTorch | **Transitive dependency (CPU inference); GNN/deep-learning research deferred to Phase 4** | Pulled in transitively by `sentence-transformers` for local EXTERNAL `BAAI/bge-small-en-v1.5` embeddings; no GNN or deep-learning model is trained or used | Yes (transitive) | — |
| React, TypeScript and Next.js | **Adopted** | Accessible case-specific routes and a fixed server-side gateway | Yes | See [ADR-0013](decisions/0013-investigation-workspace.md) |
| Docker | **Adopted** | Standard local-dev/deployment reproducibility | Yes | — |
| OpenTelemetry | **Deferred** | Structured JSON logging and PostgreSQL append-only audit trail provide sufficient traceability for prototype scope; full OTel tracing is deferred | No (MVP/Phase 3 uses structured logging + DB audit trail) | — |
| LLM Provider | **Opt-in** | ADR-0003 allows the Groq chat adapter for synthetic drafts | Offline mock by default | No automatic routing |

**Do not introduce Kafka, Kubernetes, Neo4j, multiple databases, or additional microservices without a new ADR justifying a demonstrated requirement.**

---

## 7. Data Flow Summary

1. Alert ingestion → `case_management` creates `cases`/`alerts` row.
2. Orchestrator creates `investigation_runs`, dispatches agents per §5.
3. Agents read via their scoped tools only; each agent invocation is recorded as an `agent_runs` row and relevant `audit_events`.
4. Findings/evidence are written to `findings`/`evidence`, always with a source reference.
5. ReportAgent assembles the report from `findings`/`evidence`/`recommendations`; gated by evidence-sufficiency check.
6. Report enters human review (`review` module); human decision is recorded and is the only thing capable of changing case disposition.
7. All of the above is written to the append-only `audit_events` table (`docs/OBSERVABILITY_AND_AUDIT.md`).

---

## 8. Non-Functional Priorities

Per `CLAUDE.md` §10, in priority order for this project: **correctness/evidence-integrity > auditability > security > testability > maintainability > raw performance**. Do not trade the first three for speed or scale the project doesn't need.

---

## 9. Related Documents

`docs/DATABASE_SCHEMA.md` (data model detail), `docs/SECURITY.md` (trust boundaries), `docs/AI_SAFETY_AND_GUARDRAILS.md` (agent behavioral constraints), `docs/DECISIONS.md` (ADR index), `docs/ROADMAP.md` (phased build-out).

## T07/T08 — bank integration and hybrid retrieval

```mermaid
flowchart LR
    F[Employee CSV/XLSX] --> M[Approved mapping or canonical JSON]
    A[Bank API v1] --> I[Credential hash and scopes in directory]
    I --> M
    M --> V[Canonical validation and transactional intake]
    V --> D[(Scoped bank PostgreSQL)]
    D --> R[Hybrid retrieval before deterministic checks]
    R --> C[Configured REST connector]
    C --> M
    R --> O[Existing investigation orchestrator and agents]
    O --> E[Persisted evidence, coverage and report]
    E --> W[Employee workspace or authorized API lookup]
```

The [integration routes](../src/meridian/api/integrations.py) authenticate opaque machine bearer credentials by hash in the directory and resolve the same immutable BankContext used by employees. The intake service remains shared with file confirmation. Source writes, external-ID deduplication, reconciliation and transaction admission are bank-local. Machine actions are attributed to the integration and its authorizing employee. Connector configuration is owned by the bank, and each outbound request revalidates the approved per-bank origin and resolves and pins a safe address. The REST connector has a bounded transport and accepts only explicitly mapped records. It uses the [retrieval service](../src/meridian/retrieval/service.py) to identify missing supporting records, validate identifiers and customer history ownership, ingest through the shared service and record coverage. It continues local evidence processing on ordinary retrieval failure.

The orchestrator persists run-scoped coverage with findings and risk signals. A successor run on an incomplete open case has an explicit lineage reference and retains the prior outcome and coverage. Reports can be fetched by historical run ID. A missing customer relationship is represented explicitly for API records. While the relationship is unresolved, customer-dependent checks cannot run. A bank's connector status or partial response does not authorize a decision. See [the API contract](BANK_INTEGRATION_API.md). Bank-mode execution is now admitted and processed through the T10 queue described below.


## T09 and T10 — bank configuration and durable processing

```mermaid
flowchart TD
    A[Verified employee or integration] --> I[Atomic alert and enqueue]
    I --> Q[(Bank PostgreSQL job queue)]
    C[(Bank configuration and policy versions)] --> I
    Q --> W[Standalone Python worker]
    W --> D[Hybrid retrieval and reconciliation]
    D --> T[Shared deterministic checks]
    T --> R[(Versioned evidence and report)]
    R --> N[(Terminal job and notification)]
    Q --> P[Authenticated progress polling]
    N --> P
```

The [settings service](../src/meridian/configuration/__init__.py) validates the check catalog and parameter ranges. The employee settings API serializes configuration activation and policy changes with a bank-local advisory transaction lock. Jobs pin the active configuration ID and the selected immutable document IDs under the shared form of that lock. The orchestrator reads those versions and dispatches the existing agents using the specified windows, depth, minimum amount-history sample, policy categories and retrieval count, and screening source. Disabled checks have an explicit coverage outcome. Policy retrieval uses the existing FTS/pgvector fusion and verifies managed policy chunk hashes against their ingestion metadata. Historical runs retain their policy selection, findings and coverage.

[Job admission](../src/meridian/jobs/__init__.py) runs in the same bank transaction as manual, confirmed file or accepted API intake. It serializes on the case row and the partial unique index prevents two queued/running jobs for one case. A duplicate returns its existing logical job. An explicit follow-up can supersede a completed or partial open-case run; failed runs and reports remain recorded. The single-bank development token path continues to exercise synchronous orchestration.

The [worker](../src/meridian/jobs/worker.py) enumerates directory banks using the server configuration and supervises one daemon thread per bank (`run_loop` / `run_bank_loop`) so a slow connector in one bank does not starve another. Each bank thread upserts a per-bank row in `worker_heartbeats` (read by `GET /ready`, `/dashboard`, and the Compose worker healthcheck). Connections use a bounded per-bank pool (`DB_POOL_SIZE=3`, `DB_MAX_OVERFLOW=2` by default; `10*N + 10` total across `app` and `worker`). Each bank queue is claimed through `FOR UPDATE SKIP LOCKED` and a session advisory lock held on a dedicated checked-out connection. No central queue or external broker is needed. A completed report committed before a worker crash is detected and the corresponding job finalized on recovery. Otherwise an abandoned in-progress run transitions to FAILED and the worker starts a new attempt. Run admission and final evidence commit verify the current attempt under the job lock. Three attempts are allowed, with delays for retryable database interruptions. Ordinary connector failures retain available evidence. Unexpected or validation errors produce a sanitized failure code and terminal notification. Worker SIGTERM stops new dispatch and allows the current operation to finish; abrupt exit releases the PostgreSQL session lock.

Bank-local job states are QUEUED, RUNNING, COMPLETED, COMPLETED_WITH_MISSING_DATA and FAILED. The corresponding persisted report states are COMPLETE, INCOMPLETE_INSUFFICIENT_EVIDENCE and FAILED. Stage names reflect executed retrieval, reconciliation, transaction, relationship, policy, watchlist and report phases. Notifications are shared by bank and read receipts are individual. The Next.js gateway forwards a fixed allowlist of authenticated status, settings and notification routes. Hosted model draft generation remains explicit and optional.


## T11–T13 report and packaged workspace

See the [final architecture diagram](RESULT.MD#final-demonstration-architecture). The worker's completion path captures the alert, referenced transaction and graph rows, job actor and agent timestamps in a bank-local immutable report context (snapshot v5 with `graph_scope`, bounded SQL walk via `traverse_bounded_subgraph`). It then calls the `meridian-hosted-extractive-v2` extractive package validator and configured provider using the final run's scoped connection. Advisory narrative attempts are append-only and report-linked. The worker commits the context, attempt and completion notification together after the deterministic run commits. A recovery path finalizes an already committed deterministic run without recreating the investigation. A bank-employee retry is serialized per report and runs only after an unavailable attempt. Supported drafts and abstentions remain immutable. Only the narrow `meridian-hosted-extractive-v2` synthetic projection (no policy text, beneficiary age, or watchlist text) can reach a hosted provider. Failures are shown with a bounded reason and the deterministic report remains accessible.

The dashboard endpoint uses the bank's latest jobs per case and individual notification read state. Report views automatically load in bank workspaces, show version history, data coverage, snapshot rows, relationships, screening, policy citations, advisory claims and audit information. The browser exports JSON and an escaped, self-contained printable HTML document. No new datastore or external service is needed. The local Compose overlay runs the worker and two independent mock REST processes in the application's network namespace so the existing strict loopback origin allowlist continues to apply. Each API uses its own credential, mapped fields and bank-specific port. The directory supplies local email + password authentication (TOTP/authenticator MFA was removed after V1.1), with OIDC integration optional.


## V1.1 remediation in progress

The orchestrator resolves the triggering transfer against the alert customer, preserving explicit subject and direction in coverage. Outgoing checks are safe for sender and internally owned transfers; recipient-only and unrelated/unresolved transactions receive explicit financial/graph abstention and useful policy/screening context. Mandatory checks follow `required_checks_for_alert()` (base: amount deviation, velocity, policy retrieval; `new_beneficiary` adds beneficiary age; `rapid_movement`/`AML_RAPID_MOVEMENT` adds non-truncated graph analysis; unknown/`None` alert types use base). Watchlist screening stays non-blocking, and unperformed or truncated optional checks emit `supplementary_warnings` before findings in UI and export. Non-bank local-only outgoing runs preserve `COMPLETE` status while marking `coverage.history.status = "local_only_unattested"` with a warning. All four agent dispatches share one `REPEATABLE READ READ ONLY` connection (via `sanctions_read_connection()` ContextVar for SanctionsAgent to preserve its public signature), and graph traversal is bounded by `as_of = transaction.occurred_at or alert.raised_at` (retaining `first_observed_at IS NULL` edges such as intake `OWNS`). Bank runs capture immutable snapshot v3 (even when `job_id` is `None`), including engine version, embedding model/revision, coverage, relationship timestamps, and SHA-256 digests of policy chunks, beneficiaries, and watchlist entries; v3 report assembly reads policy citations from the snapshot rather than live documents. The completed-with-missing-data job status remains distinct from evidence completeness labels in UI and additive API fields. Historical integrity flags preserve original findings while blocking disposition; `review/decisions.py` explicitly blocks `APPROVE`/`REJECT` when either integrity issue column is set or when stored `coverage.subject.direction` is present and not `outgoing`/`internal`, and a database trigger (`b709c1202218`) prevents modifying or clearing non-null integrity issue columns.

Institutionally approved entitlements in the central directory govern settings, connector and credential administration. Fixed-window PostgreSQL request budgets and bank-local concurrent job caps reuse the existing databases. Hosted advisory calls require explicit synthetic data classification and provider authorization. The demo has distinct bank connector key rings and retains earlier keys for transition. Remaining source isolation, operational and release work is tracked in [V1.1 remediation](V1_1_REMEDIATION.md).
