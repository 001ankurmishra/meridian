# Project Meridian V1 — Independent final review

**Review date:** 23 December 2026 (local workstation date)  
**Scope:** `mcode`, branch `feature/next-ui`, HEAD `236e3e3`, including the pre-existing modified and untracked implementation of T01–T13.  
**Deployment:** running loopback two-bank Compose demo, mock AI provider, PostgreSQL/pgvector.  
**Disposition:** synthetic demonstration accepted with qualification. Real-bank pilot and production deployment are blocked pending corrective work and independent re-verification.

## 1. Executive summary

Meridian has delivered a coherent, functional AML investigation copilot demonstration. The two banks can authenticate employees, share investigations internally, accept alerts through manually entered cases and mapped files, retrieve supporting data, execute background checks, preserve report versions, and display evidence-linked advisory reports. The backend combines deterministic financial and graph checks with bounded policy retrieval and a supplementary extractive AI provider. The physical database separation and server-derived employee bank context are sound design choices.

During this review, the complete packaged two-bank Chromium scenario passed again, including four employee sign-ins, CSV/XLSX imports, refresh during processing, notifications, downloadable reports, colleague access and foreign report denial. Both banks are at migration `b709c1202215`. Database privilege queries confirmed three separate non-superuser runtime roles with no CONNECT grant to either of the other two databases. A separate browser/API probe also validated settings, policy visibility, connectors, malformed-file rejection, foreign-origin rejection and logout. Seventy-one selected Python checks passed, including 46 AI contract and transport checks.

**One critical investigation-integrity defect was independently reproduced in both banks.** When a file alert names the beneficiary of an outgoing transfer, Meridian returns a COMPLETE report about that beneficiary while calculating activity from the sender's financial history. Both reports assert 100% outgoing-history coverage. The arithmetic for the sender is correct, and all finding evidence references resolve. The attribution is wrong. A human could rely on a valid-looking report about the wrong person, and the final-decision gate accepts COMPLETE when other evidence requirements are met. See C01 and the reproduced results in §5.

Other pilot barriers include single-role control of sensitive settings and machine credentials, credentials with no automatic expiry, no broad authentication or workload throttling, a synthetic-data boundary that depends on operator discipline, incomplete provenance for reproducibility, unavailable checks compatible with a Complete badge, and no demonstrated production-scale resilience or representative bank-data effectiveness. No cross-bank disclosure was observed in the scoped tests. The review does not establish the absence of security vulnerabilities or validate banking regulatory compliance.

**Overall judgment:** demo readiness **8/10**, production readiness **2/10**. Preserve the modular monolith and PostgreSQL-first approach. Prioritize correct subject attribution, evidence semantics and adoptable security controls before expanding AI or infrastructure.

### Review methodology and evidence classification

- **Independent (I)** — reproduced in this review using the running deployment, read-only database queries or focused tests.
- **Previously verified (P)** — specific prior local results recorded in the project, supported by relevant executable verifier or test coverage. The earlier result was reviewed, but was not rerun in full here.
- **Code-confirmed (C)** — implementation and affected paths inspected. Where the impact is conditional, it is explicitly stated.
- **Unverified (U)** — no adequate execution, operational evidence or independent measurement for this claim.
- **Defect (D)** — reproducible or direct code-level failure of the intended behavior. Severity is the potential consequence in the intended bank workflow, including future real-data use.

All verification inputs were synthetic and locally scoped. I did not reset demo databases, change connector configuration or policy activation, use a hosted model, run a stress test, submit a financial decision, or modify application/test code. The browser rerun and recipient-alert probes added synthetic cases, import occurrences and notification/read state to the existing demo. The recipient probe also saved an independent review mapping template per bank. All such changes are retained as review evidence. Results describe the inspected working tree and running demo, which have not been frozen as a release commit. No hosted CI result is claimed.

## 2. Current architecture and capabilities

```mermaid
flowchart LR
    U[Bank investigator] --> G[Next.js browser session gateway]
    G --> A[FastAPI modular monolith]
    M[Bank case system] --> A
    A --> D[(Identity directory)]
    A --> B1[(Alder PostgreSQL + pgvector)]
    A --> B2[(Birch PostgreSQL + pgvector)]
    B1 --> W[PostgreSQL queue worker]
    B2 --> W
    W --> D
    W --> R[Approved bank REST connector]
    R --> S1[Alder simulator]
    R --> S2[Birch simulator]
    W --> C[Deterministic checks and report assembly]
    C --> N[Optional extractive narrative]
    N --> P[Mock or hosted provider]
    C --> B1
    C --> B2
    N --> B1
    N --> B2
```

The database arrows represent alternative bank-scoped paths for a given request or job. Directory membership and server configuration choose the engine. The packaged demo places the worker and both fictional REST servers in the application network namespace to permit explicitly configured loopback origins.

| Area | Implementation reviewed and assessment |
|---|---|
| Application boundary | FastAPI routes and dependencies, domain services, SQLAlchemy and Pydantic. Domain separation is meaningful, and the monolith avoids distributed transaction complexity. Legacy and bank-mode workflows coexist, making auth, job admission and report behavior harder to reason about. See [main](../src/meridian/main.py), [cases](../src/meridian/api/cases.py), [architecture](ARCHITECTURE.md). |
| Database isolation | Separate bank databases, runtime roles and connection pools plus a directory. Good local employee/machine isolation. Same application and cluster remain a shared failure and privileged-compromise domain. Pool count grows with banks and processes. See [banks.py](../src/meridian/identity/banks.py#L24), [directory.py](../src/meridian/demo/directory.py#L54). |
| Authentication | Approved directory memberships, email/password and TOTP, opaque 30-minute sessions, OIDC code flow with state/nonce/PKCE and approved issuer-subject membership. Next gateway encrypts the session token and checks origin. Local OIDC previously demonstrated. See [passwords.py](../src/meridian/identity/passwords.py), [oidc.py](../src/meridian/identity/oidc.py), [gateway.ts](../frontend/src/lib/gateway.ts). |
| Ingestion | Canonical customer, account, transaction and alert schema. File and machine intake persist source occurrences, external IDs, mapping versions and a one-record/one-case relation. Files use preview, suggestion, validation receipt and confirmation. Good replay safety and constrained parsers. Recipient handling and correction lifecycle need work. See [schemas.py](../src/meridian/intake/schemas.py), [service.py](../src/meridian/intake/service.py), [imports.py](../src/meridian/api/imports.py). |
| Integration | Scoped inbound API credentials and per-bank outbound configuration. REST connector checks origin, approved DNS and TLS, rejects redirects, bounds response size and records retrieval events. Fixed envelope and mappings work for the two mock APIs. Real pagination, schema negotiation and source correction remain open. See [integration API](BANK_INTEGRATION_API.md), [connector.py](../src/meridian/retrieval/connector.py), [retrieval service](../src/meridian/retrieval/service.py). |
| Investigation | Configured transaction deviation, velocity, beneficiary age, graph, policy search and watchlist checks. The orchestrator records check execution, finding/evidence linkage, policy versions and coverage. Deterministic calculations are a strength. The alignment between alert subject, transaction perspective and coverage is unsafe in C01. See [orchestrator](../src/meridian/orchestration/investigation_orchestrator.py), [report authoring](../src/meridian/agents/report/authoring.py). |
| Background jobs | PostgreSQL queue, bank/identity/configuration lineage, row locking, advisory session lock, attempt fencing and terminal notification. Previous actual interruption test is credible. The sequential polling worker and lack of health/alerting controls are important operational constraints. See [job admission](../src/meridian/jobs/__init__.py), [worker](../src/meridian/jobs/worker.py). |
| AI | Optional mapping and narrative through a provider interface. Mock runs offline. Hosted narrative receives a reduced allowlisted package, with strict schema/exact-passage validation. AI has no final decision tools. Human-confirmed mappings and deterministic report fallback work conceptually and in previous tests. See [mapping](../src/meridian/intake/mapping.py), [drafts](../src/meridian/copilot/drafts.py), [narrative](../src/meridian/copilot/narrative.py). |
| Frontend | Next.js/React, typed API contracts, session gateway, shared shell and feature components. Real employee workflows function and the design is consistent. JSON configuration, UUID-heavy history and reports, and incomplete-state display require product work. See [app routes](../frontend/src/app), [contracts](../frontend/src/lib/contracts.ts), [frontend verification](../frontend/VERIFICATION.md). |
| Database schema/migrations | Common linear Alembic bank schema; constrained SECURITY DEFINER ingestion and reconciliation, append-only evidence/findings, configuration and policy versions, queue attempts and report snapshots. Central directory uses imperative CREATE IF NOT EXISTS and grants separate from Alembic. Polymorphic references and JSONB contracts are flexible but harder to enforce and evolve. See [schema](DATABASE_SCHEMA.md), [migrations](../alembic/versions). |
| Deployment | Compose packages app, frontend, PostgreSQL, maintenance, worker and mock APIs; pinned embedding model and synthetic seeds. Existing launch can preserve bank data. Real deployment requires backups, rotation, monitoring, release provenance and network boundaries. See [Compose bank overlay](../docker-compose.banks.yml), [demo-up](../scripts/demo-up.sh). |

### Architectural direction

Use the existing architecture for the next phase. Database-per-bank provides a useful isolation primitive and PostgreSQL queue coordination is appropriate at demonstrated scale. Refactoring should concentrate on a unified alert-context contract, transaction-consistent investigation inputs, explicit data provenance and narrower module interfaces. Removing obsolete legacy entry points from the production deployment would reduce the access and regression matrix. A separate graph database or message broker has no demonstrated throughput justification today. Measure bank-size graph loading, policy search, pool usage, intake contention and queue latency before changing infrastructure.

## 3. Milestone verification

All 13 milestones have specific recorded acceptance evidence. This is evidence of completion of the documented synthetic paths, with qualifications below. The previous reports are detailed enough to be useful and the cited executable scripts exist. Several original criteria have only historical execution receipts in Markdown rather than independently archived raw logs. Review confidence varies by criterion and is shown explicitly.

| Milestone | Acceptance evidence reviewed | Review verdict |
|---|---|---|
| T01 — Baseline/fixtures | [T01 guide](TWO_BANK_DEMO.md#t01--single-bank-baseline), five findings and all refs resolved for the single-bank worked example, two distinct synthetic fixtures in `demo/fixtures.py`; both fixture banks exercised in current browser. | **P/I** baseline previously observed, both fictional banks independently visible. Legacy baseline not rerun. |
| T02 — Provisioning | [T02 guide](TWO_BANK_DEMO.md#t02--provision-migrate-and-seed), `demo/provision.py` repeat provisioning and isolated reset checks. Current database role check and migration query for each bank. | **P/I** local migration head and separation verified. Destructive reset intentionally not repeated. |
| T03 — Identity/routing | [T03 guide](TWO_BANK_DEMO.md#t03--verified-identity-and-bank-database-routing), `verify-bank-routing.py`; concurrent routing and tampering previously observed. Current cross-bank report denial and database grants. | **I/P** employee read boundary passed; full API/header/worker matrix previously verified. Shared-process security remains open. |
| T04 — Employee access | [T04 guide](TWO_BANK_DEMO.md#t04--sign-in-as-an-investigator), `verify-employee-auth.py`; current four employee MFA sign-ins and sharing. | **I/P** password/MFA and sharing independently passed; OIDC with signed local test provider/deactivation previously verified. Live bank IdP and SMTP **U**. |
| T05 — Canonical intake | [T05 guide](TWO_BANK_DEMO.md#t05--common-canonical-intake), `verify-intake.py`, conflict/duplicate/reference rollback evidence. Current both-bank import receipt and recipient probe. | **I/P/D** ingestion path passes, dedup previously demonstrated. Subject relationship defect C01 qualifies milestone correctness. |
| T06 — Import mapping | [T06 guide](TWO_BANK_DEMO.md#t06--file-import-and-mapping), `test_intake.py`, `intake.spec.ts`. Current browser imported Alder CSV and Birch XLSX, validated and confirmed; malformed CSV rejected. | **I/P** current end-to-end passed. Reuse/changed schema, prior 5,000 limit and offline hosted transport previously demonstrated, selected tests passed. |
| T07 — Integration API | [T07 guide](TWO_BANK_DEMO.md#t07--external-bank-integration-api), `verify-integrations.py` file/API convergence, concurrency, rotation, revocation and scopes. | **P** detailed previous evidence with executable verifier. Current integration settings and outbound connection test passed, inbound machine credential lifecycle not rerun. |
| T08 — Hybrid retrieval | [T08 guide](TWO_BANK_DEMO.md#t08--hybrid-retrieval), `verify-integrations.py`. Previous complete/partial/unavailable/late/invalid data. Current live connector test and completed coverage in both workspaces. | **I/P/D** ordinary complete path passed. C01 demonstrates wrong subject coverage. Partial/outage scenarios previously verified. |
| T09 — Configurable checks | [T09 guide](TWO_BANK_DEMO.md#t09--configurable-checks-and-policies), `verify-config-jobs.py`; current settings/policies, 90/180-day run binding, 12/48-hour reports. | **I/P** distinct settings inspected and report parameters used. Policy activation/history preservation previously executed. Hosted projection defect M04. |
| T10 — Durable jobs | [T10 guide](TWO_BANK_DEMO.md#t10--durable-background-worker), `verify-config-jobs.py`; actual SIGKILL/restart and retry cases previously executed. Browser refresh, job polling and notifications succeeded in both banks. | **I/P** normal admission/terminal path verified. Process interruption and competing worker tests accepted as prior evidence. |
| T11 — Report/AI | [Final checkpoint](STATE.md#final-t11t13-checkpoint), `verify-config-jobs.py`, `test_investigation_configuration_jobs.py`. Current DRAFT reports and evidence references; historical provider outage/retry and one hosted synthetic success. | **I/P/D** extractive mock path and reference integrity passed. C01 proves evidence linkage alone is insufficient. Hosted and fault injection accepted as previous results. |
| T12 — Workspace | [Final browser spec](../frontend/e2e/final-workspace.spec.ts) rerun against packaged app. Independent read-only settings, history and connector navigation. | **I** passed. UX qualifications in §8. |
| T13 — Packaging | [T13 guide](TWO_BANK_DEMO.md#t13--packaged-two-bank-demo), Compose health, reviewer reran full packaged browser test. Previous `verify-packaged-api.py`, migration/provisioning, 1,207 Python and 26 legacy Chromium regression results. | **I/P** deployment operational and happy-path acceptance passed. Clean rebuild, reset and all failure scenarios accepted as previous evidence. |

### Independent verification receipts

| Check | Observed result |
|---|---|
| Overview / health | HTTP 200 at `127.0.0.1:3000/overview` and `127.0.0.1:8000/health`. App, frontend, db, two mock APIs healthy; worker running. |
| Migration heads | `meridian_demo_bank_a` and `meridian_demo_bank_b` both `b709c1202215`. |
| Packaged browser | `MERIDIAN_FINAL_E2E=1 ./node_modules/.bin/playwright test final-workspace.spec.ts --output=../docs/verification/final-review/browser-results` (cwd `frontend`), **1 passed in 9.2s**, scenario 8.9s. Four MFA identities, both file formats, queued jobs, same- and cross-bank access, automatic DRAFT, HTML export and responsive width. [Run artifacts](verification/final-review/browser-results). |
| Focused Python | With the guarded local test URLs and mock/offline mode, `pytest -q tests/test_employee_auth.py tests/test_bank_connectors.py tests/test_intake.py -k 'not canonical_atomic_replay'` — **25 passed, 1 deselected** in 5.94s. [Output](verification/final-review/targeted-tests.txt). The excluded database-heavy intake replay case has extensive prior verification. |
| Focused AI | `pytest -q tests/test_copilot.py tests/test_hosted.py` with mock/offline environment and network-free test transport — **46 passed** in 1.30s. This covers unsupported output, malformed schema, injection, exact passage, refusal, timeout, quota and provider failure behavior. [Output](verification/final-review/targeted-ai-tests.txt). |
| Privileges | [Database role receipt](verification/final-review/database-boundary.json). Own-bank roles and directory role have no administrative flags or other-bank CONNECT grant. Bank runtime roles cannot read migration metadata. |
| Independent UI/API probe | Both banks: settings and policy list visible, successful customer connection test, duplicate CSV header **422**, foreign Origin **403**, protected report after sign-out **401**. Both recipient-alert reports COMPLETE with DRAFT narrative, 100% history and zero missing finding reference IDs. [Probe JSON](verification/final-review/independent-probe.json). |
| Financial cross-check | Direct read-only SQL cross-checks of sender versus recipient prove the wrong-subject finding. [SQL output](verification/final-review/ownership-and-arithmetic.json). |
| Hosted projection | Offline allowlist check, no external call. 12/48-hour velocity and 180-day deviation passages rejected. [Output](verification/final-review/hosted-projection-check.json). |

The previously recorded final checks are 1,207 Python tests, 41 Vitest, 26 legacy Chromium with four separately gated bank scenarios, 47 focused T11 tests, Ruff, mypy, build, lint, type checks and redacted secret scanning. [STATE.md](STATE.md#final-t11t13-checkpoint) records these results. T11 hosted success records a single synthetic run, and the hosted evaluation earlier reported 18/20 supported coverage with one unavailable response. I did not repeat the expensive suite, reset a database, rerun the frozen policy evaluation, make a provider call, or execute failure injection on the running service. Prior assertions about passing source-only security and test runs are not an independent current dependency audit.

## 4. Strengths

- **Evidence-first architecture.** Deterministic SQL and Python compute signal values. Findings, recommendations, evidence IDs and agent-run IDs have explicit persistence and validation. The report records data quality, source and screening limitations in addition to findings.
- **Real tenant isolation in the local model.** Separate physical databases, verified central identity, restricted runtime users, bank-local identifiers, and employee/machine route separation are preferable to relying on a client-supplied tenant filter. Current privilege and browser checks support the intended boundary.
- **Practical intake and engineering workflow.** CSV/XLSX/JSON converge on a canonical structure with validation, idempotency and source receipts. Saved mappings reduce repeated effort. File parser and REST transport have meaningful size and input constraints.
- **Asynchronous work with durable recovery.** Database-backed jobs decouple the user from investigation duration. Explicit attempt records and fencing provide a good basis for retry and recovery. Notification persistence and browser refresh work in both workspaces.
- **Useful AI restraint.** Mandatory confirmation of mapping, deterministic calculations, validated extractive narrative, independent draft retry and mock provider supply a sound starting point for governed AI use. The advisory provider has no authority over case disposition.
- **Product completeness.** The packaged synthetic app offers a coherent sequence from alert through import, execution, report review, export and history. Prior evidence covers many corner cases, including a real worker interruption, cross-bank tampering and invalid provider output.

## 5. Identified defects and limitations

Severity definitions: **Critical** — demonstrated integrity failure capable of materially misleading a bank decision or severe security compromise. **High** — significant pilot security, reliability or investigation risk requiring correction or formally accepted controls. **Medium** — material usability, fidelity, engineering or scalability limitation. **Low** — maintenance/polish issue with limited direct consequence. A code-confirmed limitation is labeled as such, and prospective impact is described without asserting an untested exploit.

### C01 — Critical | Wrong alert subject's financial activity, reported as complete (I/D)

**Evidence.** A confirmed file containing `CUSTOMER-1002` (recipient) and `TX-1001` (incoming transfer to that recipient) was accepted in each bank. Both investigations completed. The report headings identify the fictional supplier/contractor, but the outgoing history and velocity are computed on the sender's accounts. Every finding references existing run evidence; the semantics remain wrong. The two independently queried data sets are:

| | Alder Harbor | Birch Valley |
|---|---|---|
| Case id | `d89811c2-e871-4713-838c-e7d26a4b2381` | `55fe1cfe-36aa-4716-8b11-9d0c8ec4aab7` |
| Alert subject | Alder Synthetic Supplier | Birch Synthetic Contractor |
| Actual sender | Alder Synthetic Customer | Birch Synthetic Customer |
| Transfer | USD 18,000 | EUR 67,000 |
| Sender historical count/mean | 4 / USD 250 | 4 / EUR 900 |
| Recipient historical count/mean | 0 / unavailable | 0 / unavailable |
| Reported deviation | 72×, described as customer's outgoing activity | 74.4444×, described as customer's outgoing activity |
| Reported velocity (sender) | 6 in 12 hours | 6 in 48 hours |
| Recipient actual outgoing velocity | 0 | 0 |
| UI/coverage | COMPLETE, 100% | COMPLETE, 100% |

Source locations: canonical [ownership resolution](../src/meridian/intake/service.py#L112) permits either source or destination owner; [reconciliation migration](../alembic/versions/b709c1202208_bank_integrations.py#L68) does likewise. [Manual creation](../src/meridian/case_management/alert_intake.py#L163) requires source ownership. [Retrieval](../src/meridian/retrieval/service.py#L270) independently derives the source-account customer, requests its outgoing history and separately captures the alert customer. [Deviation](../src/meridian/agents/transaction/amount_deviation.py#L143), [velocity](../src/meridian/agents/transaction/transaction_velocity.py#L101), [graph dispatch](../src/meridian/orchestration/investigation_orchestrator.py#L238) use the sender's data. [Report authoring](../src/meridian/agents/report/authoring.py#L191) describes those records as customer activity; [final gate](../src/meridian/review/decisions.py#L143) relies on COMPLETE and valid referenced evidence.

**Impact.** The recipient can receive a strong pattern statement about another customer. Correct arithmetic and citations create misplaced confidence, and policy or screening may refer to a different subject from the transaction analysis. Machine alert intake shares the resolver, so the same code path is affected, although the independent reproduction used the file channel. No final decision was submitted.

**Recommended action.** Define explicit alert subject, transaction direction, analysis subject and source scope. Enforce relationship and direction consistency during manual/file/API intake and reconciliation. Until incoming analysis is implemented, preserve the transaction as contextual evidence and mark sender-specific checks unavailable for recipient alerts. Pin subject/direction into coverage, findings, narrative package, report and export. Add both-bank tests for source/destination, internal transfer, unrelated and late-linked transaction, and gate human disposition on correct primary subject. Search historical reports and flag suspect recipient runs while retaining originals.

[Independent JSON and report screenshots](verification/final-review/independent-probe.json) · [read-only financial proof](verification/final-review/ownership-and-arithmetic.json) · [Alder screenshot](verification/final-review/alder-incoming-report.png) · [Birch screenshot](verification/final-review/birch-incoming-report.png).

### H01 — High | A Complete report can contain unverified primary coverage (C/D)

**Evidence.** [Retrieval](../src/meridian/retrieval/service.py#L365) records unconfirmed intervals and missing destination limitations, deriving a `complete` coverage flag. The [orchestrator's COMPLETE expression](../src/meridian/orchestration/investigation_orchestrator.py#L367) checks limitations only when `connector_enabled` is true; a missing, disabled or configuration-unavailable connector may therefore allow COMPLETE despite unconfirmed history. Even enabled checks can be listed unavailable if other completion criteria succeed. The existing [API contract](BANK_INTEGRATION_API.md#rest-connector-configuration) documents the no-connector compatibility behavior. The actual incoming report screenshot also shows Complete beside Not performed screening.

**Impact.** A report status primarily denotes finding sufficiency for configured checks, while an investigator can read it as full input completeness. Screening abstention is an intentionally allowed exception, but primary history and missing required checks need clear gating. Final disposition uses the same COMPLETE value. This specific disabled-connector path was inspected, not changed or reproduced against the running bank.

**Recommended action.** Separate job completion, investigation sufficiency, coverage completeness and check-level outcomes as explicit statuses. Define mandatory evidence by alert type, including the provenance needed for local-only history, and require those criteria for final human disposition. Retain partial evidence with a prominent summary of unsupported inputs. Test no connector, disabled connector, configuration failure, partial history and settings with disabled primary checks.

### H02 — High | No supported correction/version lifecycle for changed financial facts (C)

**Evidence.** [Canonical storage](../src/meridian/intake/service.py#L225) rejects any changed record with the same external ID, including legitimate corrections; [relationship functions](../alembic/versions/b709c1202208_bank_integrations.py#L45) can fill pending links but not supersede incorrect amounts or names. File previews and receipt checks prevent accidental overwrites, and API contracts disclose conflicts.

**Impact.** Bank records are corrected, enriched and reissued. The current design can leave stale facts blocking enrichment and defer corrected investigations to manual workarounds. Pure source immutability is valuable but needs correction semantics rather than indefinite rejection.

**Recommended action.** Add source-system namespaces and versioned effective records with an explicit correction approval workflow, original and revised provenance, conflict resolution receipt, and deterministic rerun of affected cases. Test out-of-order data, null-to-known enrichment, reversals, corrected amount/currency and conflicting source authorities.

### H03 — High | Incomplete reproducibility and point-in-time consistency (C)

**Evidence.** [Investigation orchestration](../src/meridian/orchestration/investigation_orchestrator.py#L200) calls checks individually, each reading separate database connections; [amount](../src/meridian/agents/transaction/amount_deviation.py#L118) and [velocity](../src/meridian/agents/transaction/transaction_velocity.py#L83) query live input. [Graph loader](../src/meridian/agents/graph/subgraph.py#L94) queries every edge, with no as-of or time window predicate. [Context capture](../src/meridian/copilot/narrative.py#L22) happens after the report result is committed, and snapshots cited transactions/relationships without all model inputs or timestamps of graph relationships. [Report assembly](../src/meridian/agents/report/report_assembly.py#L108) still reads live customer data for legacy runs and validates current pointers. Bank settings and chosen policy IDs are pinned, but [database schema](DATABASE_SCHEMA.md#410-investigation_runs) has no orchestrator version identifier.

**Impact.** Concurrent late intake can make check input populations inconsistent; a graph finding can incorporate later-observed relationships into an earlier alert without an explicit temporal scope. An exported report is preserved as evidence, but full deterministic replay from a frozen input and algorithm version is not established. Historical pre-T09/T11 reports have less lineage by design.

**Recommended action.** Define effective time and observation time, freeze a consistent bank-scoped input manifest at investigation time, retain source versions/hash, parameters, algorithm and model/embedding versions, and capture the final report snapshot atomically. Explicitly label live post-alert context when intended. Test concurrent late arrival, same-run consistency, as-of filtering, upgrade replay and hash-verified historical export.

### M01 — Medium | Financial canonical contract omits important real-bank cases (C)

**Evidence.** [Money and currency types](../src/meridian/intake/schemas.py#L60) require positive amounts, accept ISO currency codes with a universal two-decimal limit, and use account direction. [Amount deviation](../src/meridian/agents/transaction/amount_deviation.py#L195) abstains when any historical currency differs. [Velocity](../src/meridian/agents/transaction/transaction_velocity.py#L116) includes transactions at the same timestamp. Canonical transaction schema has no booking state, reversals, fees, FX source or transaction subtype semantics beyond free text.

**Impact.** Correct caution on mixed currencies and positive synthetic transactions does not cover normal real-world payments, reversals, currencies with different minor units, internal movements or settlement timing. Misconfigured data mapping could alter baselines. Same-timestamp policy needs an agreed definition.

**Recommended action.** Agree with the pilot bank on monetary precision, currency conventions, transaction statuses and direction, returns/adjustments, timezone and ordering semantics. Preserve original amount and currency, use explicit approved FX conversion only if required, validate each supported case and abstain on unsupported cases. Independently reconcile a reference sample against bank ledger results.

### M02 — Medium | Scaling bottlenecks in graph, ingestion, queues and pools (C)

**Evidence.** [Graph](../src/meridian/agents/graph/subgraph.py#L94) loads all edges into NetworkX before bounded traversal. [Intake lock](../src/meridian/intake/service.py#L48) serializes bank imports, including preview validation. [Worker](../src/meridian/jobs/worker.py#L264) processes each bank sequentially and locks candidates; [bank engine registry](../src/meridian/identity/banks.py#L24) maintains pools by connection URL with 5 normal/5 overflow connections each, with no bank-count eviction. [API alert](../src/meridian/api/integrations.py#L399) processes supporting batches and customer retrieval synchronously before admission. [Policy upload](../src/meridian/api/settings.py#L116) embeds up to 400 chunks synchronously. No throughput benchmark on representative bank workloads is documented.

**Impact.** One slow connector, large graph or high-volume import can delay work and consume shared CPU, memory and connections. The bank mode works at synthetic scale. Limits on result breadth do not bound the initial graph scan.

**Recommended action.** Baseline per-bank queue latency and graph size; implement indexed bounded neighborhood queries with temporal predicates, avoid unnecessary global locks, partition or stage batch processing, and introduce bounded tenant-concurrency and connection budgets. Test multi-tenant saturation, slow connectors and large realistic imports before choosing new infrastructure.

### M03 — Medium | Worker health and failure operations are incomplete (C/P)

**Evidence.** The [worker main loop](../src/meridian/jobs/worker.py#L259) catches failures and logs bounded codes, with recovery based on session locks. Prior verifier actually killed/restarted the process. The [Compose worker](../docker-compose.banks.yml#L23) has dependency conditions but no worker healthcheck or service-level restart policy. API [health endpoint](../src/meridian/main.py) and frontend probe establish reachability, while progress depends on worker availability.

**Impact.** A stopped or stuck worker can leave jobs queued indefinitely although app/UI is healthy. No demonstrated queue-age alarm, duty response, sustained load/backoff policy or failover recovery SLO exists.

**Recommended action.** Add per-bank worker heartbeat, queue backlog/age, stuck-run and retry exhaustion metrics, restart strategy, deployment readiness distinct from liveness, recovery playbook and alerting. Test network partition, database outage, long provider timeout, worker failure, restoration and backup recovery with measured recovery targets.

### M04 — Medium | Hosted narrative drops valid bank-configured signals (I/D)

**Evidence.** The [hosted allowlist](../src/meridian/copilot/hosted.py#L34) matches literal 24-hour velocity and 90-day deviation templates. Actual configured report passages use 12 and 48 hours and 180 days. I ran `allowed()` offline with real synthetic passage text and valid same-format reference UUIDs. Both 12/48-hour velocity and Birch 180-day deviation were rejected, while Alder's 90-day deviation and both transaction amount facts were accepted. [Output](verification/final-review/hosted-projection-check.json).

**Impact.** A valid hosted DRAFT may omit the most relevant configured numerical explanations, especially for Birch. The deterministic report retains these facts and provider limitations indicate omission, so this is an AI coverage defect rather than an arithmetic failure. The review made no external call.

**Recommended action.** Validate bounded typed numerical fields and a versioned registered template format that supports approved check-window parameters. Keep policy/private prose excluded. Add hosted projection tests for each allowed configuration boundary and require a coverage summary for omitted supported passages.

## 6. Security findings

### Security controls observed

| Boundary | Review assessment |
|---|---|
| Cross-bank data | **I/P** Browser foreign report 404; colleague report opens; live DB roles deny cross-bank CONNECT. Central bank resolver checks verified active membership and matches database URL name. Prior tampering and worker tests give additional coverage. No observed cross-bank read. |
| Session | **C/I** Opaque random 30-minute token hash, server-side membership lookup, encrypted HttpOnly SameSite Strict session cookie, Secure outside loopback, write Origin check and no-store responses. Foreign origin 403 and post-logout 401 independently observed. |
| MFA/SSO | **P/C** Scrypt and encrypted replay-safe TOTP, account lock and OIDC PKCE/state/nonce/issuer/audience/signature verification. Local signed identity provider previously tested. Bank IdP assurance, recovery, lifecycle integration and SMTP deployment unverified. |
| Machine API | **P/C** Bank-scoped random hashed tokens, scope checks, rotation and revocation, separate employee auth dependency, credential management attribution. Token expiry and sensitive control-plane authorization gaps below. |
| DB permissions | **I/C** Live restricted roles, no cross-DB grants or admin flags. Fixed SECURITY DEFINER functions with narrowly assigned EXECUTE. Append-only runtime audit and narrative records. Central authenticating role remains powerful; review privilege separation for deployment. |
| File security | **I/P/C** Upload stream limit, header/row/column/cell constraints, XLSX expansion limits, formula rejection and safe parsing, owner-scoped stage, synthetic rows retained locally. Malformed duplicate headers 422 independently reproduced. Large and malformed XLSX tests previously run. No malware/DLP/content review or multi-tenant abuse test. |
| Connector security | **I/P/C** Per-bank origin, TLS and DNS checks, pinned destination address, no redirect, bounded response and retry, encrypted outgoing bearer with write-only API. Customer connection tests passed. External bank mTLS, integration certificates, outbound proxy, token rotation and production egress policy unverified. |
| Sensitive data & audit | **C/P** Actor IDs, job/finding lineage, nonsecret config views, encrypted credentials and append-only normal audit. Raw imports and downloads require governance. Audit atomicity gaps below. |
| AI exposure | **C/P** Hosted exact-passage projection and local-only raw rows. Mapping header metadata may still be sensitive, and synthetic flag depends on data provenance. Per-institution approval of provider handling is required. |

### H04 — High | No separation of sensitive control-plane privileges (C)

**Evidence.** Verified Investigator membership authorizes [integration credential issue/rotation/revocation](../src/meridian/api/integrations.py#L178), [connector configuration](../src/meridian/api/integrations.py#L595), [bank-wide investigation parameter activation](../src/meridian/api/settings.py#L36) and [policy upload/activation](../src/meridian/api/settings.py#L111). UI exposes all actions to the same role. This is the agreed one-role demo design; it is an explicit privilege limitation, not a bypass of intended V1 route permissions. Prior credential creation and revocation tests confirm behavior.

**Impact.** A regular or compromised investigator can change what checks operate, activate policy content, issue a bank-wide machine read token or change the permitted connector paths. Attribution alone does not limit the authority. Cross-bank origin checks remain in place.

**Recommended action.** Retain shared case investigation access while introducing bank-approved configuration, policy and integration-administrator entitlements. Require additional authorization for token issuance, changes to checks/policies and connector updates, and record change approval and before/after versions. Enforce on API routes independent of UI, follow institution's role mapping and test ordinary employee denial. See [OWASP API function-level authorization guidance](https://api-security.owasp.org/editions/2023/en/0xa5-broken-function-level-authorization/).

### H05 — High | Machine credentials do not expire (C)

**Evidence.** [Directory DDL](../src/meridian/demo/directory.py#L155) includes created and revoked timestamps only; [authentication](../src/meridian/api/integrations.py#L304) checks hash, revocation and active membership and returns max expiry. Scopes are real, but no expiry test can exist for this implementation. Employee sessions expire independently.

**Impact.** A leaked machine token stays valid until manual revocation or membership deactivation. Persistent broad read/submit scopes expose bank reports and create queue workload. No token value was disclosed or used outside the local workflow.

**Recommended action.** Introduce expiring bank-approved credentials with rotation overlap, last-used metadata, labeled purpose, independent per-integration entitlements, optional network/certificate binding and alerts. Use workload identity, mTLS/OAuth where the bank supports them. Test expired, revoked and rotated credentials including in-flight accepted job policy.

### H06 — High | Authentication and workload abuse protections incomplete (C)

**Evidence.** [Password login](../src/meridian/identity/passwords.py#L172) executes scrypt for both known/unknown email, holds a credential row lock for known emails, and only checks `locked_until` after the KDF. Unknown accounts have no persistent failure counter. [Auth routes](../src/meridian/api/auth.py#L53) have no IP/tenant-wide limiter. [Body limit middleware](../src/meridian/api/request_limits.py#L11) covers selected integration/settings POST routes; direct auth/case requests are outside it, and the gateway parses auth/case JSON before equivalent streaming caps. Source uploads, policy embeds, jobs and report export are bounded individually in some paths but not with tenant-level rate limits or storage/queue budgets.

**Impact.** Available code permits repeated expensive password derivations, targeted account lockout, growing staged uploads and excessive jobs from authorized or compromised credentials. A resource-exhaustion exploit was not exercised; the resource-control gaps are direct code observations and documented deployment limits.

**Recommended action.** Enforce request size and concurrency limits at ingress, account/IP/tenant distributed throttles, bounded queue and storage budgets, and abuse alerts; avoid account lockout becoming a denial mechanism. Add measured rate-limit tests and calibrated load tests on an isolated environment. Adopt bank IdP security assurance including phishing-resistant authentication and supported recovery. [NIST digital identity authentication guidance](https://pages.nist.gov/800-63-4/sp800-63b.html), [OWASP API security risks](https://api-security.owasp.org/editions/2023/en/0x11-t10/).

### H07 — High | Synthetic-only data and provider consent are not enforced at ingress (C)

**Evidence.** [Canonical models](../src/meridian/intake/schemas.py#L73) accept ordinary name/date-of-birth/payment values and have no trusted provenance attestation. [Customer insert function](../alembic/versions/a528ad130205_common_intake.py#L112) leaves `is_synthetic` to database default true, as described in [schema](DATABASE_SCHEMA.md#41-customers). [Narrative](../src/meridian/copilot/narrative.py#L150) checks report synthetic flag, and [hosted projection](../src/meridian/copilot/hosted.py#L65) includes bounded UUIDs, amount, currency, counts and matched facts. Uploaded row contents stay local; [mapping provider](../src/meridian/intake/mapping.py#L162) sends identifier-like headers, which could include meaningful identifiers or sensitive business names even when they match the regex. Provider approval and real-data controls are deliberately deferred in current documentation.

**Impact.** A mistaken upload of real records could be stored under a synthetic label and a hosted deployment could send permitted-derived facts or metadata externally. The review used only synthetic inputs and mock mode. No real-data exposure was observed.

**Recommended action.** Keep synthetic demo separated and hosted processing disabled by default for any unapproved tenant/data class. Establish independently trusted source classification, explicit bank/provider authorization, approved payload contract, DLP tests, audit of outbound data categories, retention/deletion terms and allowed regions. Avoid sending unrestricted header values; provide deterministic/local mode or approved aliases for sensitive mappings.

### H08 — High | Shared service compromise boundary and operational secret lifecycle (C/U)

**Evidence.** [Bank context](../src/meridian/identity/banks.py#L58) resolves URLs from shared server environment. The [bank Compose overlay](../docker-compose.banks.yml#L3) provides both app and worker with bank directory/routes and a common connector key; [directory grants](../src/meridian/demo/directory.py#L167) allow the service to read all employee credential records, issue sessions and set verification fields as part of intended identity responsibilities. Data and directory share one PostgreSQL instance in the demo. The local gateway uses one configured encryption key; all transport is loopback development except permitted providers.

**Impact.** Normal requests have tested bank separation, while a compromised app/worker or infrastructure administrator could access multiple tenants. One process or cluster outage affects both banks. Runtime grants alone cannot contain a compromise with all authorized credentials; no actual compromise or cross-bank breach was demonstrated.

**Recommended action.** Define tenant threat model and pilot isolation requirements. Use a managed secret service with rotation and per-tenant credentials, least-privilege separate workloads for authentication, runtime and worker, network segmentation and migration credentials outside serving process. Test restore and per-tenant credential revocation; ensure TLS on browser/API/database and private connector network controls. Consider stronger compute/cluster separation where the bank requires it.

### H09 — High | Audit completeness, tamper-resistance and sensitive-data retention are incomplete (C)

**Evidence.** [API connector configuration](../src/meridian/api/integrations.py#L595) commits configuration in `save_connector()` before a separate audit transaction; [integration submit](../src/meridian/api/integrations.py#L335) similarly logs broad activity after intake commit, although per-case events/receipts persist independently. [Human decisions](../src/meridian/review/decisions.py#L209) correctly commit case status and audit together but store supplied free-text reason in `input_summary`. [Imports](../src/meridian/api/imports.py#L150) retain staged rows even when abandoned. [Security documentation](SECURITY.md#4-data-retention--redaction) assumes indefinite demo retention and defers comprehensive free-text PII redaction. Browser export contains account and transaction identifiers and is user-downloaded. Append-only runtime grants protect against routine updates/deletes, with no external immutable audit sink or demonstrated retention/restore controls.

**Impact.** A fault after configuration commit can omit its intended audit event. Real data may persist indefinitely in staging, source occurrences, exports and narrative records or appear in free-text reasons. Full privileged-tamper detection and evidence export governance are unverified.

**Recommended action.** Commit sensitive state changes and audit together, record credential lifecycle and configuration before/after hashes, institute approved tamper-evident audit export with per-bank access, trace and retention/deletion policies, DLP and redaction of free text, and secure download classification. Exercise audit failure injection, export attribution and restore for an individual tenant.

### M05 — Medium | Connector health test and time budget are weaker than investigation validation (C)

**Evidence.** [Connection-test route](../src/meridian/api/integrations.py#L621) calls connector `fetch` and reports record count, but does not normalize through the template or verify requested identifier/financial records as [retrieval](../src/meridian/retrieval/service.py#L78) does. [REST fetch](../src/meridian/retrieval/connector.py#L149) bounds retries, response bytes and socket operations with 3s timeout. It does not establish an end-to-end wall-clock deadline for DNS plus all read operations.

**Impact.** Connection success does not guarantee mapped data is usable. A slowly trickling response or DNS delay can consume a worker slot longer than intended. Both synthetic connection tests passed; malformed and slow production servers were not exercised in this review.

**Recommended action.** Separate transport and contract-validation checks, include sample normalized schema status, fixed request deadline, cancellation, circuit breaker, pagination/continuation and telemetry; include per-bank egress monitoring and independently test slow/truncated/malformed responses.

### M06 — Medium | Dependency and release verification provenance incomplete (C/U)

**Evidence.** `HEAD 236e3e3` updated Transformers to address the recorded CVE-2026-145808; current T01–T13 implementation includes extensive uncommitted changes and new migrations/scripts. [STATE.md](STATE.md) records prior dependency findings and quality checks, and [CI](../.github/workflows/ci.yml) contains secret scanning and legacy browser paths. Final two-bank scenario is gated and the actual deployment mounts local source directories. No signed or immutable final release artifact is identified, and the latest documentation lists no fresh independently auditable SBOM/provenance or full dependency inspection in this review.

**Impact.** Bank review cannot tie observed behavior to an immutable releasable artifact or assert a current vulnerability posture solely from earlier test count. A gated scenario can be skipped by routine CI.

**Recommended action.** Create a versioned release commit/tag, build locked reproducible images without source mounts, record image digests, SBOM and timestamped dependency/container vulnerability scans, record exceptions and fix dates, and make a synthetic two-bank integration lane mandatory on relevant changes. Run secrets scan on complete clean release tree and history. Document any current advisories using actual scan results.

## 7. AI reliability and investigation quality assessment

The investigation engine is primarily deterministic. Amount deviation uses Decimal, fixed time windows, currency consistency and explicit Unknown states. Velocity is a counted set of outgoing transactions. Graph checks are bounded by traversal depth, watchlist matches require human review, and policy retrieval ranks approved local documents. Findings distinguish facts, derived signals and interpretation, with explicit reference IDs. The two subject-mismatch run probes reproduced the calculations independently to demonstrate both numerical accuracy for the actual sender and semantic failure of the subject attribution. See C01, M01 and H03.

Policy source traceability is strong for the synthetic task. [Report assembly](../src/meridian/agents/report/report_assembly.py#L405) loads configuration, policy-version IDs, document titles, versions, source references and chunk indices. [Policy retrieval](../src/meridian/agents/policy/retrieval.py) combines lexical and embedding search and checks hashed managed chunks. Distinguish retrieved passages from verified policy applicability. The project itself acknowledges the independent policy-review pack is pending, and the frozen evaluations cannot certify bank-specific policy interpretation.

The provider adapter checks structured draft output against the evidence package hash, exact recorded passages, referenced finding/evidence IDs, output size and allowed categories. [Draft validator](../src/meridian/copilot/drafts.py#L442) and [hosted projection](../src/meridian/copilot/hosted.py#L65) reduce hallucinated numerical facts. The automatic [narrative attempt](../src/meridian/copilot/narrative.py#L109) persists only supplemental results, with unavailable default and independent retry; the queue worker recovers finished deterministic runs. Mock narratives appeared in both browser runs. Previous T11 provider failure/retry evidence is credible. The independent 46-test AI run covered offline timeout, refusal, unsupported claims and report fallback. A genuine provider outage was not repeated to avoid changing the live demo configuration.

**Reliability limits.** Exact passage copying cannot validate underlying subject attribution, source truth, conflicting data, temporal relevance or policy applicability. Where a deterministic finding is wrong, a valid mock or hosted narrative may repeat it. The provider has deliberately limited prose and may omit useful context, especially with non-default check parameters (M04). Coverage warnings and policy citations remain local. The rolling provider quota in [quota.py](../src/meridian/copilot/quota.py) is local/global to its ledger; app and worker share the Compose volume, but distributed and per-tenant accounting is absent.

**Report quality.** The generated reports are usable as synthetic evidence packs. They show executive summary, transaction amount/window analysis, cited records, graph context, screening availability, policy lineage, investigation audit, confidence and human review recommendations. Multiple sections repeat IDs and explanations, and UUIDs require context to interpret. Complete labels should denote supported conclusions under a clear required-evidence policy. The misleading report in C01 prevents a stronger quality score. Preserve original reports but disclose corrected/superseding conclusions if reruns are needed.

**Human authority.** [Decision application](../src/meridian/review/decisions.py#L134) explicitly blocks active jobs and requires a COMPLETE evidence-backed report with recommendations for APPROVE/REJECT. Machine credentials cannot call employee decisions; providers return supplemental text only. The original synthetic governance constraint remains sound. Verify that the institution's external case system remains authoritative and set allowable Meridian actions accordingly. C01 is especially serious because human confirmation is only as safe as the evidence presented to that human.

**Effectiveness limits.** [README evaluation status](../README.md#evaluation-status) and [evaluation results](EVALUATION.md) document synthetic and external proxy results. Reported IBM amount-deviation ranking results passed two narrow budget thresholds while amount-only baseline performed better on AP/AUC; velocity demonstrated no ranking gain in tested proxies. Beneficiary-age external validation could not run. Watchlist candidate matching and policy retrieval have controlled fixtures, but human-comparison evaluation and real-world investigation effectiveness are unverified. Require a frozen bank-approved evaluation covering false positives, source truth, policy relevance, alert classes, investigator time and quality, and model/provider failure rates before claiming operational benefit.

## 8. User experience assessment

Reviewed the running Chromium workspace at 1440×960 and 390×844. The existing final-workspace spec was rerun with both fictionally enrolled primary employees and colleagues, then the additional probe inspected both banks' settings, policies, integrations and history. No credentials are included in the screenshots; the sign-in view was captured before input. Screens show genuine synthetic identifiers and reports.

| Workflow | Observations |
|---|---|
| Sign-in | Separate work email, password and authenticator fields; clear brand and synthetic notice; both banks and colleagues authenticate and sign out. Current demo shows enrollment, while SSO appears only when configured. Recovery UX requires bank operational integration. |
| Dashboard | Readable colored state pills, seven status totals, recent rows and notifications; visible bank label provides confidence about workspace. Totals sum consistently in the test. Recent rows use short investigation IDs and can show repeated IDs for follow-up jobs without a distinguishing run label. |
| Manual alert | Functional one-click seeded example and automatic queued execution. Internal UUID form helps technical testing but requires real customer lookup and stable external alert references for everyday investigator use. |
| Imports and mapping | Both CSV and Excel preview/validate/confirm worked. Mapping and template state are explicit. Validation error from malformed duplicate headers returned a clear 422 contract. Manual corrections and changed-schema prompts have prior functional evidence. Bulk failures need sensible sorting/filtering and downloadable error lists for bank volumes. |
| Investigation progress | Status screen persists across refresh, job completes and notification links to report. Job status is accessible via polite live region. Stage list and terminal failure code are useful, though recovery guidance and ETA/queue age need work. |
| Notifications | Correct per-user read state, completion marker and direct return to investigation. User-facing actor/customer and alert reference would help distinguish duplicate or follow-up jobs. |
| Report and versions | Clear sections, human-review notice, policy and evidence detail, HTML download plus data export and historical run retrieval. The mobile test found no document-wide horizontal overflow. On mobile, session tracker, Fetch Report and history controls push evidence below the fold. A report may appear complete with unavailable supplementary checks and mistaken subject (C01/H01). |
| History | Shared bank listing with pagination/search and links to case/report. It presents case status and UUID, without enough business context for prioritizing high-volume alerts. Existing page lacks a first-class filtered case queue with alert timestamp, latest job/coverage, external reference and owner/purpose. |
| Integrations | Both banks' configured connectors returned connection success; credentials and templates are exposed in workspace. Direct JSON editing of mapping/configuration and long UUID-heavy lists are aimed at technical operators. A guided control-plane workflow with typed fields, confirmation and contract validation is preferable for adoption. |
| Settings/policies | Current 90/180 history, 12/48 velocity and distinct policy lists visible. Versioned configuration, policy upload and activation support administrator workflows. Single role and bank-wide effects need governance. |
| Accessibility | Visible labels, keyboard-operable native inputs, descriptive headings, text status alongside color and responsive drawer support basic accessibility. No independent screen-reader, contrast audit, keyboard focus trap test, zoom/text reflow or WCAG conformance assessment was completed. |

### M07 — Medium | Workspace navigation and evidence presentation increase review effort (I/C)

**Evidence.** [Dashboard screenshot](verification/final-review/browser-results/final-workspace-Both-packa-d78b7-n-review-and-export-reports/alder-dashboard.png) shows repeated compact investigation IDs in recent results. [History](../frontend/src/app/overview/page.tsx#L253) lists customer, UUID and case status. [Integrations](../frontend/src/app/integrations/page.tsx#L61) requires raw JSON and scrolls through unfiltered template IDs. [Report details](../frontend/src/features/report-details.tsx#L15) renders raw account/transaction UUID columns. [Mobile report](verification/final-review/browser-results/final-workspace-Both-packa-d78b7-n-review-and-export-reports/birch-mobile-report.png) shows fetch/history and tracker above the first evidence section.

**Impact.** Investigators must translate technical identifiers and scan multiple repeated sections. Distinct reruns for the same case appear ambiguous, and consequential settings are easy to misconfigure. Existing workflows function, but review time at realistic case volume is unmeasured.

**Recommended action.** Add investigator-friendly external case and source-reference labels, alert time/type, current run and coverage state, filters/sorting and evidence anchors. Put summary and missing-data warnings first, with technical tables and report version details progressively disclosed. Use structured integration configuration forms and explicit confirmations for administrative operations. Conduct task-based usability, keyboard and assistive-technology testing on representative workflows.

### L01 — Low | Historical documentation and operational instructions drift (C)

**Evidence.** [DATABASE_SCHEMA.md](DATABASE_SCHEMA.md) opens by identifying head `b709c1202210` while the appendix and actual bank database head are `b709c1202215`. [STATE.md](STATE.md) has older body text describing only a click-triggered draft and earlier dependency state before the final checkpoint. [SECURITY.md](SECURITY.md#t09t10-bank-configuration-and-worker-security) says worker sends no case data to external model, and an older hosted section says only app receives provider settings; current [worker Compose](../docker-compose.banks.yml#L23) supports hosted narrative and receives credentials. [TWO_BANK_DEMO.md](TWO_BANK_DEMO.md) title still says T01–T06 though it contains T13. Several earlier proposed/legacy sections correctly state their history, but active behavior requires following later checkpoints.

**Impact.** Reviewers may use outdated security assumptions, wrong migration head and obsolete verification instructions. This complicates repeatable onboarding and release review.

**Recommended action.** Publish one versioned current capability/architecture/security matrix, update document headers and active launch paths, move clearly historical snapshots to dated verification sections, and ensure reference links and named test evidence agree with the released commit. Keep distinction between local evidence, prior results and unverified controls explicit.

### Illustrative screenshots

All images are from the current running app (or current rerun of the packaged browser test), and can be inspected locally at their native resolution.

| Screen | Alder Harbor | Birch Valley |
|---|---|---|
| Sign-in (common) | [Empty sign-in](verification/final-review/sign-in.png) | [Empty sign-in](verification/final-review/sign-in.png) |
| Dashboard | [Alder](verification/final-review/browser-results/final-workspace-Both-packa-d78b7-n-review-and-export-reports/alder-dashboard.png) | [Birch](verification/final-review/browser-results/final-workspace-Both-packa-d78b7-n-review-and-export-reports/birch-dashboard.png) |
| Progress | [Alder](verification/final-review/browser-results/final-workspace-Both-packa-d78b7-n-review-and-export-reports/alder-progress.png) | [Birch](verification/final-review/browser-results/final-workspace-Both-packa-d78b7-n-review-and-export-reports/birch-progress.png) |
| Notifications | [Alder](verification/final-review/browser-results/final-workspace-Both-packa-d78b7-n-review-and-export-reports/alder-notifications.png) | [Birch](verification/final-review/browser-results/final-workspace-Both-packa-d78b7-n-review-and-export-reports/birch-notifications.png) |
| Report | [Alder](verification/final-review/browser-results/final-workspace-Both-packa-d78b7-n-review-and-export-reports/alder-report.png) | [Birch](verification/final-review/browser-results/final-workspace-Both-packa-d78b7-n-review-and-export-reports/birch-report.png) |
| History | [Alder](verification/final-review/alder-history.png) | [Birch](verification/final-review/birch-history.png) |
| Integrations | [Alder](verification/final-review/alder-integrations.png) | [Birch](verification/final-review/birch-integrations.png) |
| Settings/policies | [Alder](verification/final-review/alder-settings.png) | [Birch](verification/final-review/birch-settings.png) |
| C01 recipient report | [Alder](verification/final-review/alder-incoming-report.png) | [Birch](verification/final-review/birch-incoming-report.png) |

## 9. Readiness scorecard

Scores are reviewer judgments on a 0–10 scale for the implemented capability in the intended bank context. A 10 would require demonstrated fitness, repeatable evidence and acceptable operational controls. Scores are not statistical results, and the aggregate cannot override a blocking integrity or security finding.

| Category | Score / 10 | Explanation |
|---|---:|---|
| Architecture | 7 | Appropriate modular monolith and bank isolation, durable processing and clear data paths. Shared compute/cluster and live source reads limit fault containment and replay. |
| Code quality | 7 | Typed models, explicit validation, service boundaries and regression coverage. Parallel legacy paths, large orchestration/routes and coupled schema/prose contracts add technical debt. |
| Security | 5 | Strong local bank isolation, MFA/session protections, scoped tokens and constrained connector. Administrative authorization, token expiry, resource abuse and real-data governance gaps. |
| Bank integration | 6 | Functional file/API convergence and mapped REST retrieval; coverage and ownership defect, correction lifecycle, bounded transport and actual bank protocols remain. |
| Investigation quality | 4 | Deterministic evidence structure and verified arithmetic, but wrong-subject evidence and incomplete completeness semantics are serious. Real-world effectiveness unverified. |
| AI reliability | 6 | Narrow extractive validation and fallback reduce fabricated claims; true fact provenance, incomplete configured signal projection and representative evaluation remain weak. |
| User experience | 7 | Polished, functional two-bank flows and mobile layout. Technical JSON/UUID-oriented controls, report density and accessibility verification need improvement. |
| Reliability | 6 | Durable queue, prior worker restart and retries, persisted notifications. No demonstrated operational health, SLA/load, disaster recovery or financial-source snapshot consistency. |
| Testing | 8 | Substantial prior regression, purpose-built cross-bank verifiers and independently passing browser/focused checks. Critical recipient path missed; final gated tests need release CI and negative coverage. |
| Documentation | 7 | Thorough acceptance evidence, architecture/security guides and repeatable demo. Version drift and historical claims need release-specific clarification. |
| Demo readiness | 8 | Runnable, compelling synthetic happy path in both banks, clean UI and report export. Use full evidence disclosures and resolve C01 before representing broader alert coverage. |
| Production readiness | 2 | Pilot blockers in decision integrity, secure administration, data governance, reliability and validation. No production control or bank acceptance evidence. |

## 10. Prioritized improvements

The following sequence is based on dependencies and demonstrated consequence. Each item needs a named owner, acceptance test and release-specific evidence. It intentionally avoids broad feature expansion before integrity and security controls.

| Priority | Finding(s) | Deliverable and measurable exit criterion |
|---|---|---|
| P0 — immediate | C01 | Subject/direction contract and correct incoming semantics or explicit abstention. Reproduce both recorded recipient cases with correct subject-specific result, coverage and human-decision gating. Pass source/destination/unrelated/late-link channel matrix. Preserve and label prior affected runs. |
| P0 — before pilot | H01, H03 | Define evidence sufficiency, mandatory checks, observation/transaction time and source manifest. Cases with unconfirmed required history or unavailable primary evidence cannot show definitive complete evidence or receive final review approval. Replay pinned reports after data/config changes. |
| P0 — before pilot | H04, H05, H06 | Controlled admin authorization, expiring machine tokens, bank-approved identity and recovery, distributed resource limits. Pass negative privilege tests and credential lifecycle/rate/queue limits under simulated abuse. |
| P0 — before pilot | H07, H08, H09 | Segregated synthetic/approved tenant environments, provider/data classification, immutable sensitive change audits, tenant secrets/network boundaries, retention and restore. Verify bank-approved threat model and test attempted unauthorized transmission and audit failure recovery. |
| P1 — pilot validation | H02, M01, M05 | Bank data contract, source correction/versioning, supported currencies and transaction events, robust connector deadlines/pagination/contract diagnostics. Demonstrate repeatable reconciliation from bank-approved synthetic examples and pre-agreed error/partial cases. |
| P1 — pilot validation | M02, M03, M06 | Measured load, concurrency, monitoring, recovery and immutable release package. CI gate both bank workflows including all negative and failure scenarios; benchmark and confirm SLOs. |
| P1 — pilot validation | M04, §7 | Versioned safe projection that includes approved configured signals and reports omitted coverage. Freeze representative evaluation before any tuning, validate false positives and analyst usefulness with bank reviewers. |
| P2 — product refinement | M07, L01 | Investigator-friendly history, compact evidence-first report, guided setup, accessibility and coherent current documentation. Measure task completion/error rates and validate assistive technology. |

## 11. Real-bank pilot requirements

A pilot should begin only after P0 issues are addressed and independently retested. A realistic path is first a bank-approved synthetic/sanitized integration environment, then a tightly scoped shadow-mode evaluation on approved data, with bank investigators making final decisions in the existing case management system. Acceptance thresholds and data handling must be agreed with the participating bank and appropriate risk/compliance owners. The following are engineering and governance requirements proposed for that engagement, not a jurisdiction-specific determination of legal compliance.

| Requirement | Evidence required for approval |
|---|---|
| Bank data and integration | Data dictionary covering alert subject, direction, external IDs, currency, booking/time semantics, correction/reversal, historical coverage, retention and available APIs. Approved source-system owners; representative test cases, source receipts, reconciliation, completeness and outage tests. Confirm pilot does not change authoritative case system. |
| Authentication and authorization | Institutional IdP, assurance/MFA, lifecycle and recovery, role-based bank-specific admin entitlements, service identity expiry/rotation, access review and offboarding. Negative tests through browser/API/worker, export and all configuration paths. |
| Tenant isolation and infrastructure | Approved deployment architecture, network separation, TLS, database/service account boundary, key vault, secret rotation, encrypted disk/backups, per-tenant restores, availability monitoring, capacity planning and externally reviewed threat model. Independent penetration test across tenant routing, SSRF, auth and import/output boundaries. |
| Information governance | Explicit data classification, residency, data minimization, encryption, approved access to PII, retention/purge/legal hold rules, audit export, data-subject and incident procedures as applicable. Establish contractual rights, provider security review and approval before real data enters any hosted model. |
| Evidence integrity | Run-level frozen subject and direction, source/version manifests, valid policy citations, known/unconfirmed coverage and immutable historical report. Correct arithmetic with bank reconciliation, replay and failure testing. Decision gate blocks missing or incorrect required evidence. |
| AI and model risk | Document model and provider version, approved transmitted fields, prompt/hash, schema, outputs and failure path. Freeze independent evaluation of groundedness, policy relevance, false assertions, omission/abstention and human review quality. No unsupported AI-controlled action. Measure ongoing failure, drift and quota consumption. |
| Operational resilience | Agreed data availability, queue-age and latency objectives, capacity/regression benchmarks, worker/DB/connector/model fallback, incident response, backups and tested restoration, rollback, continuous monitoring and service owner. Include joint runbook and escalation contacts for bank and provider. |
| Bank investigation effectiveness | Use approved representative alert classes and participant reviewers, independently adjudicated ground truth where feasible, compare investigation time, completeness, errors and false positives with existing workflow. Report uncertainty, coverage and limitations with no performance or compliance claims beyond measured evidence. |
| Release and approval | Immutable tagged source and image digests, test and scan artifacts, configuration baseline/SBOM, reviewed known risk exceptions, audit of evidence sources, sign-offs for security, privacy, model risk, AML compliance and integration. Pilot-specific success/exit and rollback criteria. |

Reference frameworks for tailoring the security and supplier assessment are [NIST SP 800-63B-4](https://pages.nist.gov/800-63-4/sp800-63b.html), [OWASP API Security Top 10](https://api-security.owasp.org/editions/2023/en/0x11-t10/) and [Basel Committee operational resilience guidelines](https://www.bis.org/committees/bcbs/basel-consolidated-guidelines/module/orr/20). Confirm applicable local supervisory obligations, contractual requirements and current provider processing terms with the institution.

## 12. Final recommendation

**Keep Meridian V1 as a synthetic demonstration and engineering baseline.** The documented implementation milestones have credible acceptance evidence, and the independent rerun confirms the two-bank workflow operates end to end. The architecture is sufficiently mature to justify continued investment in the existing modular design.

**Block actual bank pilot data, final-decision reliance and production exposure until C01 and the P0 backlog are corrected and independently closed.** The reproduced wrong-subject reports demonstrate that reference integrity, successful execution and correct arithmetic alone cannot establish a reliable AML conclusion. Complete only the checks for which the alert subject and evidence scope are valid. Govern privileged settings and provider access, and substantiate operational resilience and data handling with bank-approved verification. After those gates, run a controlled shadow pilot with human investigators and compare results to the source system and current investigation process.

### Supporting evidence and documentation reviewed

- [CLAUDE.md](../CLAUDE.md), [README.md](../README.md), [RESULT.MD](RESULT.MD), [STATE.md](STATE.md), [IMPLEMENTATION_TASKS.md](IMPLEMENTATION_TASKS.md), [ARCHITECTURE.md](ARCHITECTURE.md), [DATABASE_SCHEMA.md](DATABASE_SCHEMA.md), [SECURITY.md](SECURITY.md), [AI_SAFETY_AND_GUARDRAILS.md](AI_SAFETY_AND_GUARDRAILS.md), [TWO_BANK_DEMO.md](TWO_BANK_DEMO.md).
- [Bank API contract](BANK_INTEGRATION_API.md), [Testing](TESTING.md), [Evaluation](EVALUATION.md), [Frontend verification](../frontend/VERIFICATION.md), [final workspace browser specification](../frontend/e2e/final-workspace.spec.ts).
- [Independent synthetic review evidence](verification/final-review/REPRODUCTION.md). Recorded probe results and screenshots contain fictional demo information only. Credentials, sessions, signing/MFA keys, connector secrets, environment files and provider keys are excluded.
