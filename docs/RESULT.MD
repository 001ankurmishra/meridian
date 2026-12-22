# Meridian project result and target architecture

## Where we are today

The active implementation is `mcode`. The dated sibling folders are snapshots. The current synthetic prototype runs a Next.js session gateway, a FastAPI modular monolith and PostgreSQL with pgvector. It supports deterministic transaction and graph analysis, synthetic watchlist checks, policy retrieval, evidence-linked reports and human review. The optional model generates a supplementary draft. Today the API expects existing internal IDs, uses application roles and assignments, and runs investigation orchestration inside a separate request. The configured application database is shared by the prototype. See [STATE.md](STATE.md) for verified capabilities and historical test results.

## What we want to achieve

A bank employee signs in, creates or imports an alert, and receives a traceable report while continuing other work. Two fictional banks demonstrate one hosted application, separate databases, reusable integrations and independent policy settings. Their existing case systems retain final decisions. The two-bank workflow is planned work.

## What we are going to do

Meridian will help anti-money laundering investigators review alerts alongside the bank’s existing case system. The bank keeps its case workflow and final decisions.

## In scope

- Trace how Meridian turns a bank alert into evidence for human review.

- Support both file uploads and API submissions for alerts from the first release.

- Support preloaded customer, account and transaction data and on-demand retrieval through bank APIs from the first release.

- Investigate using available data even when supporting records are missing. Show the evidence found, a clear warning about limited coverage, a list of missing records and checks that could not be performed. Label the resulting investigation as having partial evidence where applicable.

- Provide a dedicated investigator workspace and an optional integration API. Bank employees authorize access to bank data through approved integration credentials.

- Offer Meridian-hosted deployment only. Employees access the hosted workspace and banks connect approved APIs over authenticated network connections. Each bank has an isolated workspace and data boundary.

- Use a separate PostgreSQL database for each bank, including its investigation, evidence, integrations, policy and audit data. Share one application deployment. A small central directory maps authenticated bank membership to the corresponding database. Resolve the database from verified membership or integration identity, use bank-specific credentials, and carry that identity into background work. The existing cached single database engine will need to support this routing. Test database isolation through UI, API, background jobs and exports.

- Support verified work email and password plus SSO if available without additional SSO subscription costs. Use bank-approved membership, individual identity, MFA and a bank-configured identity provider for SSO through OpenID Connect. Microsoft Entra ID Free lists unlimited SSO and MFA; paid provider features and Meridian hosting costs may still apply. See [Entra pricing](https://www.microsoft.com/en-us/security/microsoft-entra-pricing) and [OpenID Connect](https://openid.net/developers/discover-openid-and-openid-connect/).

- For the internal demo, use an external AI API for evidence-grounded explanations and report drafts. Keep the existing provider abstraction so a bank can choose an approved hosted provider or a self-hosted model in the future. Keep mock mode available for testing and deterministic reports available on provider failure. Use synthetic data for the demo; any external transmission of bank data needs the bank’s approved provider and data handling configuration.

## Proposed simplified workflow

Use one investigator application role. An authenticated bank employee creates an alert, Meridian automatically runs the analysis, and the report is available in the workspace. All verified bank employees in the same workspace can access that bank’s investigations. Employees can return reports to the bank’s existing case system. Preserve individual user identity, separation between banks, audit records and scoped integration credentials. Keep deterministic calculations and optional AI narrative grounded in the evidence.

The current role checks and assignment restrictions are in `mcode/src/meridian/identity/access.py`, `mcode/src/meridian/api/cases.py` and `mcode/src/meridian/review/decisions.py`. Replace role and assignment checks with bank membership and investigation visibility checks. Review decision endpoints and workflow tests. Validate that two employees of one bank can view the same report and that employees from a different bank cannot access it.

## Current architecture

The Next.js workspace sends requests through a session gateway to one FastAPI application. Its modules use PostgreSQL and pgvector to assemble evidence from transactions, account links, watchlist matches and policy documents. AI drafts are optional.

The case API expects internal IDs. Without a linked transaction, the investigation skips transaction and network analysis. The prototype enforces synthetic data restrictions. See `mcode/docs/STATE.md`, `src/meridian/api/cases.py` and `src/meridian/orchestration/investigation_orchestrator.py` under `mcode`.

The amount comparison looks back 90 days. One prior outgoing payment can produce a result even if the bank supplied only part of that period. The current run status checks for transaction and policy evidence. A separate check would need to confirm that the bank supplied the requested period.

## Proposed pilot

Use one shared intake process for both channels. Map the bank’s identifiers, validate the data and check for duplicates before creating a case. For example, if the bank uploads alert A-104 and later sends the same alert through the API, return the existing case.

Build a complete end-to-end demo with two fictional banks using distinct synthetic datasets, file schemas, employees, APIs and policies. Request missing records from simulated bank APIs, run checks using the data actually received and record the source and coverage of each result. Compare review time and evidence completeness during later bank evaluation.

## Further architecture proposals

Run investigations in durable background jobs using a worker that shares the existing Python investigation modules. The current case endpoint waits for orchestration to finish. File uploads and API alerts should instead return an investigation ID while the job continues. Show live progress and notify the investigator on completion, partial completion or failure. Store the verified bank identity, status and attempt for the job. Propose PostgreSQL-backed jobs initially, bounded retries for transient errors and report delivery even when optional AI drafting fails.

Use a common catalog of deterministic investigation checks and bank-specific parameters and policy documents. Current defaults include 90-day amount history, 24-hour velocity and three graph hops. Support validated parameter ranges, version the bank configuration and record its version with each report. Evaluate versioned evidence snapshots, per-bank AI usage budgets and audit exports in implementation planning.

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

Use the [prioritized implementation tasks](IMPLEMENTATION_TASKS.md) for individual coding chats. Record completion in [STATE.md](STATE.md) after verification. This report consolidates planning decisions and does not certify a live bank deployment.
