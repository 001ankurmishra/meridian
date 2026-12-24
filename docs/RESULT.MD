# Meridian project result and target architecture

## Where we are today

> **V1.1 update (2026-12-24):** Branch `v1.1-remediation` is at Alembic head `b709c1202222` with `C01`, `H01`, `H03`–`H06`, `M01`–`M05`, `M07`, and `L01` `VERIFIED` locally (pre-push `scripts/verify-all.sh` passed); `H02`, `H07`–`H09`, and `M06` remain `IN_PROGRESS`. GitHub Actions CI run `51561323980` (PR #53, commit `0e6c2cb`) passed **5/5 jobs** (`test`, `frontend`, `secret-scan`, `verify-docker-init`, `two-bank`); `M06` stays `IN_PROGRESS` (no release tag, Trivy report-only and `app` image only, two-bank browser specs not in CI, no image signing). See [FINAL_REVIEW_V1_1.MD](FINAL_REVIEW_V1_1.MD) (self-assessment by the implementing agent, not an independent review), [INDEPENDENT_REVIEW_V1_1.MD](INDEPENDENT_REVIEW_V1_1.MD), and [V1_1_REMEDIATION.md](V1_1_REMEDIATION.md). Historical T01–T13 sections below are preserved as dated records.

The active implementation is `mcode`. The dated sibling folders are snapshots. The current synthetic prototype runs a Next.js session gateway, a FastAPI modular monolith and PostgreSQL with pgvector. It supports deterministic transaction and graph analysis, synthetic watchlist checks, policy retrieval, evidence-linked reports and human review. The background worker automatically generates and persists a validated supplementary narrative for new bank-mode reports. Verified bank case intake creates durable investigation jobs automatically. The standalone worker runs the same orchestrator against the verified bank database. T05/T06 add canonical external-ID intake and employee-confirmed CSV/XLSX mapping and import, with local provenance and case deduplication. T03/T04 implement verified bank membership, separate scoped database connections, shared investigations with the Investigator role, password/MFA and bank-configured OIDC. The original single-bank development mode remains available. See [STATE.md](STATE.md) for verified capabilities and historical test results.

## What we want to achieve

A bank employee signs in, creates or imports an alert, and receives a traceable report while continuing other work. Two fictional banks demonstrate one hosted application, separate databases, reusable integrations and independent policy settings. Their existing case systems retain final decisions. The bank identity and database boundaries are implemented and locally verified. The common intake and file mapping workflows are implemented. Integration transport, hybrid retrieval, versioned investigation configuration and durable background processing are implemented. The report narrative and investigator workspace have been integrated with the two-bank queue.

## What we are going to do

Meridian will help anti-money laundering investigators review alerts alongside the bank’s existing case system. The bank keeps its case workflow and final decisions.

## In scope

- Trace how Meridian turns a bank alert into evidence for human review.

- Support both file uploads and API submissions for alerts from the first release.

- Support preloaded customer, account and transaction data and on-demand retrieval through bank APIs from the first release.

- Investigate using available data even when supporting records are missing. Show the evidence found, a clear warning about limited coverage, a list of missing records and checks that could not be performed. Label the resulting investigation as having partial evidence where applicable.

- Provide a dedicated investigator workspace and an optional integration API. Bank employees authorize access to bank data through approved integration credentials.

- Offer Meridian-hosted deployment only. Employees access the hosted workspace and banks connect approved APIs over authenticated network connections. Each bank has an isolated workspace and data boundary.

- Use a separate PostgreSQL database for each bank, including its investigation, evidence, integrations, policy and audit data. Share one application deployment. A small central directory maps authenticated bank membership to the corresponding database. Resolve the database from verified membership or integration identity, use bank-specific credentials, and carry that identity into background work. The bank-aware engine registry now resolves verified requests through scoped connection pools. Test database isolation through UI, API, background jobs and exports.

- Support verified work email and password plus SSO if available without additional SSO subscription costs. Use bank-approved membership, individual identity, MFA and a bank-configured identity provider for SSO through OpenID Connect. Microsoft Entra ID Free lists unlimited SSO and MFA; paid provider features and Meridian hosting costs may still apply. See [Entra pricing](https://www.microsoft.com/en-us/security/microsoft-entra-pricing) and [OpenID Connect](https://openid.net/developers/discover-openid-and-openid-connect/).

- For the internal demo, use an external AI API for evidence-grounded explanations and report drafts. Keep the existing provider abstraction so a bank can choose an approved hosted provider or a self-hosted model in the future. Keep mock mode available for testing and deterministic reports available on provider failure. Use synthetic data for the demo; any external transmission of bank data needs the bank’s approved provider and data handling configuration.

## Proposed simplified workflow

Use one investigator application role. An authenticated bank employee creates an alert, Meridian automatically runs the analysis, and the report is available in the workspace. All verified bank employees in the same workspace can access that bank’s investigations. Employees can return reports to the bank’s existing case system. Preserve individual user identity, separation between banks, audit records and scoped integration credentials. Keep deterministic calculations and optional AI narrative grounded in the evidence.

The current [identity access checks](../src/meridian/identity/access.py), [case routes](../src/meridian/api/cases.py) and [optional review decisions](../src/meridian/review/decisions.py) use the Investigator role and bank-specific database connection. T03/T04 verify colleague report access and cross-bank denial.

## Current architecture

The Next.js workspace sends requests through a session gateway to one FastAPI application. Its modules use the authenticated bank’s PostgreSQL database with pgvector to assemble evidence from transactions, account links, watchlist matches and policy documents. AI drafts are optional.

The case API expects internal IDs. Without a linked transaction, the investigation skips transaction and network analysis. The prototype enforces synthetic data restrictions. See `mcode/docs/STATE.md`, `src/meridian/api/cases.py` and `src/meridian/orchestration/investigation_orchestrator.py` under `mcode`.

Amount comparison and hybrid history retrieval share the configured transaction window (90 days by default). The run records requested and attested coverage, including missing history.

## Proposed pilot

Use one shared intake process for both channels. Map the bank’s identifiers, validate the data and check for duplicates before creating a case. For example, if the bank uploads alert A-104 and later sends the same alert through the API, return the existing case.

Build a complete end-to-end demo with two fictional banks using distinct synthetic datasets, file schemas, employees, APIs and policies. Request missing records from simulated bank APIs, run checks using the data actually received and record the source and coverage of each result. Compare review time and evidence completeness during later bank evaluation.

## Investigation configuration and execution

Bank-local PostgreSQL jobs carry the verified identity, case, configuration and policy selection. Intake returns job identifiers. A standalone worker records processing stages, retries transient database errors, recovers abandoned claims and creates persisted bank-scoped notifications.

The shared deterministic checks use validated, versioned bank settings and immutable policy document versions. Defaults include 90-day amount history, 24-hour velocity and three graph hops. Each bank run records the selected settings and policy versions. Evaluate versioned evidence snapshots, per-bank AI usage budgets and audit exports in implementation planning.

Use AI-assisted, bank-specific mapping templates for CSV/Excel and API records. Meridian suggests field mappings, the employee confirms or corrects them, and Meridian versions and reuses approved mappings. Show source and target fields, validate identifiers, dates, amounts, currencies and references, and prompt again if the input schema changes. Preserve unmapped fields and errors; do not invent values. Limit AI mapping inputs to field names and permitted metadata for the demo.

## Implementation plan

1. Establish bank membership and database routing. Build a central identity and bank directory, provision two bank databases using Alembic, replace role and assignment checks with membership checks, and support email login plus OIDC. Verify employees share their bank’s records and cannot access the other bank’s records via UI, API or guessed IDs.

2. Add shared ingestion and mapping. Define a common import contract for alerts, customers, accounts and transactions; support CSV, XLSX and JSON API payloads. Build mapping suggestions, confirmation, versioning, data validation and bank-scoped external ID deduplication. Reimport an alert through both channels and confirm one case.

3. Implement hybrid data retrieval. Provide a configurable bank connector interface, a mock bank API for each fictional bank and coverage tracking per required input. Validate currency, dates and provenance. Demonstrate a complete history, partial history, and unavailable bank API. Each case reports which data is missing and which checks ran.

4. Add background execution. Use durable PostgreSQL job records and a standalone worker built from the existing investigation code. Carry verified bank identity, implement idempotent job submission, progress, bounded retry and per-bank job visibility. Verify refresh or interruption does not lose jobs or create duplicate reports.

5. Configure investigation checks and AI. Refactor fixed parameters into validated bank settings, version the policies and settings used by each run, preserve deterministic findings and evidence, and generate a grounded AI narrative with the existing provider abstraction. Verify reports still work when AI is unavailable and report missing inputs clearly.

6. Simplify the workspace. Provide bank sign-in, investigation dashboard, upload and mapping preview, alert creation, live progress and notifications, evidence report, history and settings. Remove internal approval and assignment steps from the copilot flow. Provide report download and an authenticated integration API.

7. Package and verify the two-bank demo. Extend Docker Compose to include worker, bank provisioning and fictional bank APIs. Use synthetic fixtures and a repeatable demo script. Exercise both channels, both banks, coverage gaps, AI failure, same-bank sharing, cross-bank isolation and audit attribution. Run relevant existing backend and frontend tests and add regression coverage for these new boundaries.

## Demo acceptance criteria

- Two fictional banks use separate databases, distinct employees, data formats and policy settings.

- Each verified employee can create alerts, upload supporting data, confirm suggested mappings, monitor progress and see investigation reports. Same-bank employees can collaborate.

- File and API submissions converge on the same intake path; repeated submissions do not create duplicate cases.

- Available data is analyzed even when the simulated bank API is missing records. Each report gives evidence, provenance, coverage gaps and skipped checks.

- The investigation runs in the background, shows progress and notifies the user of the outcome. A model failure still leaves a usable deterministic report.

- A cross-bank request cannot retrieve another bank’s case, API configuration, job or report. Individual activity remains attributable.

- The demo uses synthetic data and can be launched and reset without requiring actual bank access. A live external model call is optional when credentials are absent; mock mode demonstrates the same report workflow. Real-data deployment remains a later, separately validated milestone.

## Decisions for implementation

Use the active `mcode` checkout. Keep the existing FastAPI modular monolith, Next.js workspace, SQL/Python analytics and PostgreSQL/pgvector. Add database routing and a worker process while sharing domain code. Proposed defaults are a PostgreSQL-backed job queue, CSV/XLSX/JSON intake, in-app progress notifications, and a mock API for each fictional bank. The implementation can choose specific libraries and tools that fit the repository.

## Deferred

- Live bank integrations and actual bank records. The first demo uses synthetic data and simulated endpoints.

- Production deployment and actual bank acceptance. The demo establishes the end-to-end workflow and isolation tests; real banks will need their own data, infrastructure, access and provider verification.

- A self-hosted AI model. Preserve the provider contract while using an external API or mock for the demo.

## Implementation handoff

Use the [prioritized implementation tasks](IMPLEMENTATION_TASKS.md) for individual coding chats. Record completion in [STATE.md](STATE.md) after verification. This report records the synthetic demonstration and does not certify a live bank deployment.


## Final demonstration architecture

```mermaid
flowchart LR
    Browser[Investigator workspace] --> Gateway[Next.js session gateway]
    Gateway --> API[FastAPI modular monolith]
    Machine[Bank case system] --> API
    API --> Directory[(Identity directory)]
    API --> A[(Alder Harbor Pgvector)]
    API --> B[(Birch Valley Pgvector)]
    A --> Worker[Durable background worker]
    B --> Worker
    Worker --> Directory
    Worker --> Retrieve[Bank-scoped structured retrieval]
    Retrieve --> MockA[Alder synthetic REST API]
    Retrieve --> MockB[Birch synthetic REST API]
    Worker --> Checks[Deterministic transaction graph policy and screening checks]
    Checks --> Evidence[Run-specific evidence report and source snapshots]
    Evidence --> Narrative[Validated extractive narrative]
    Narrative --> Provider[Mock or approved hosted provider]
    Evidence --> A
    Evidence --> B
    Narrative --> A
    Narrative --> B
    A --> Notify[Bank-local notifications]
    B --> Notify
    Notify --> API
```

The diagram depicts logical data paths. Verified bank identity determines which one of the two dedicated stores each request or job can access. The worker reads only its resolved bank's sources and reuses the deterministic agents. The Next.js gateway holds an encrypted opaque session. Bank case APIs use scoped machine credentials. Each completed run pins configuration and policy versions, snapshots relevant source records and agent audit information, and records a validated narrative attempt before the job completion notification. Failed narrative attempts can be retried independently with individual employee attribution.

### Demonstration verification

- Migration `b709c1202215` applied and fixture verification succeeded in both dedicated databases.
- 47 focused Python tests passed, then the final fresh disposable suite passed **1,207 tests** with five existing Starlette deprecation warnings. A contaminated repeat after the legacy browser seed required recreating the dedicated disposable test container. Both demo databases were preserved.
- **41 Vitest tests** passed; the single-bank Chromium regression passed **26 tests**, with bank-specific scenarios gated for independent execution.
- Independent T11 verification passed for both banks. Mock claims cite recorded evidence, a simulated unavailable provider preserved a partial report, retry retained the original deterministic run, and cross-bank report/retry requests returned HTTP 404. One controlled synthetic Groq investigation returned DRAFT with the existing extractive validation, model `openai:gpt-oss-20b`, run `7f8cc554-cb00-4856-9f02-8b277dd12302`.
- Ruff and strict mypy passed. TypeScript, ESLint, the Next.js production build, both container builds, Markdown inventory and the redacted history/changed-source secret scans passed.
- The packaged two-bank Chromium scenario passed both employee workflows: manual alert, CSV/XLSX mapping confirmation, background progress across refresh, read notification, automatically loaded report, printable HTML download, colleague access, mobile view and cross-bank denial.
- The running packaged Birch integration API independently passed complete, partial and unavailable-data cases, replay deduplication, notification and report retrieval, source/configuration lineage and cross-bank denial.
- Independent T07–T10 reruns passed on the final report workflow. They covered file and machine intake convergence, concurrent duplicate and first submissions, rotation and revocation of scoped integration credentials, complete, partial, unavailable, invalid and late retrieval in both banks, missing-row reconciliation, configuration and policy version preservation, concurrent queue claims and actual worker SIGKILL and restart with exactly one completed result.
- See [STATE.md](STATE.md) for the final local verification and [TWO_BANK_DEMO.md](TWO_BANK_DEMO.md) for launch and demonstration instructions.

### Remaining adoption requirements

Meridian is verified on synthetic accounts, policies, alerts and bank APIs. The advisory provider selects whole approved recorded passages. Unsupported claims are rejected and local missing-data warnings remain visible. The external provider receives only the existing narrow synthetic projection; bank-authored policy content is not approved for external inference merely by uploading it. Historical pre-T11 runs retain their original reports and can lack the new snapshots and narrative.

Production bank adoption still requires validated bank schemas and contractual integrations, IdP and secure enrollment delivery, institution-approved model/data residency and retention controls, key/secret management, monitoring, incident and disaster recovery procedures, regulatory and model-risk review, calibrated detection evaluation on representative data, and measured load and security testing. The local tools do not make final financial or regulatory decisions. Existing dependency advisory and synthetic-data evaluation limitations in STATE.md remain applicable. The demo worker uses PostgreSQL coordination and a polling loop, with no external distributed scheduler. A crash during a hosted request may consume provider quota before the durable narrative attempt commits; recovery retains a single completed investigation outcome.


### Investigator experience screens

Captured from the running Compose deployment using verified fictional employees.

| Screen | Alder Harbor | Birch Valley |
|---|---|---|
| Dashboard | [Alder](demo-screenshots/alder-dashboard.png) | [Birch](demo-screenshots/birch-dashboard.png) |
| Investigation status | [Alder](demo-screenshots/alder-progress.png) | [Birch](demo-screenshots/birch-progress.png) |
| Notifications | [Alder](demo-screenshots/alder-notifications.png) | [Birch](demo-screenshots/birch-notifications.png) |
| Complete report | [Alder](demo-screenshots/alder-report.png) | [Birch](demo-screenshots/birch-report.png) |
| Mobile report | [Alder](demo-screenshots/alder-mobile-report.png) | [Birch](demo-screenshots/birch-mobile-report.png) |

### T11–T13 changed-file summary

| Area | Files changed or added |
|---|---|
| Persistence and report context | `alembic/versions/b709c1202215_report_narratives.py`, `src/meridian/agents/report/report_assembly.py`, `src/meridian/copilot/narrative.py`, `src/meridian/copilot/drafts.py`, `src/meridian/jobs/worker.py` |
| Employee API and dashboard | `src/meridian/api/copilot.py`, `src/meridian/api/jobs.py`, `frontend/src/lib/contracts.ts`, `frontend/src/lib/gateway.ts`, `frontend/src/features/actions.ts` |
| Workspace and export | `frontend/src/app/overview/page.tsx`, `frontend/src/app/cases/new/page.tsx`, `frontend/src/app/cases/[caseId]/report/page.tsx`, `frontend/src/app/settings/page.tsx`, `frontend/src/components/shell.tsx`, `frontend/src/components/ui.tsx`, `frontend/src/app/globals.css`, `frontend/src/features/dashboard.tsx`, `frontend/src/features/draft.tsx`, `frontend/src/features/report-details.tsx`, `frontend/src/features/report-export.ts` |
| Packaging and demo tooling | `Dockerfile`, `docker-compose.banks.yml`, `src/meridian/demo/bank_api.py`, `scripts/demo-bank-config.sh`, `scripts/demo-up.sh`, `scripts/demo-configure-connectors.py`, `scripts/verify-config-jobs.py`, `scripts/verify-packaged-api.py` |
| Verification | `tests/test_investigation_configuration_jobs.py`, `frontend/e2e/final-workspace.spec.ts` and ten synthetic browser screenshots |
| Documentation | README, RESULT, STATE, IMPLEMENTATION_TASKS, ARCHITECTURE, ROADMAP, TWO_BANK_DEMO, DESIGN, DATABASE_SCHEMA and AI_SAFETY_AND_GUARDRAILS |

Earlier T01–T10 changes were already present in the working tree. The summary above identifies the final milestone implementation and additions.
