# Implementation tasks in priority order

Work in the active `mcode` checkout. Start a fresh chat for each task ID. Read [RESULT.MD](RESULT.MD), [current status](STATE.md) and the previous task’s handoff before changing code. The sequence below is the recommended dependency order. Each task should end with changed paths, verification results, known gaps and an update to STATE.md. A task is complete only after its acceptance check passes.

## T01 · Baseline and fixtures

Record the current test commands and create two fictional bank profiles with overlapping external IDs and different policy inputs.

**Acceptance check.** Reproduce the existing single-bank flow and document the expected two-bank outcomes.

**Status: COMPLETE (2026-12-22).** Reproduced the API investigation and verified its report evidence references. Two distinct repeatable fixtures and expected report evidence are documented in [the local two-bank demo](TWO_BANK_DEMO.md).

## T02 · Database provisioning

Provision a directory and separate PostgreSQL/pgvector databases from one migration history.

**Acceptance check.** Provision, migrate and reset either fictional bank independently.

**Status: COMPLETE (2026-12-22).** Created the directory and both bank databases at `c832e05a1201`. Repeat provisioning preserved all rows; resetting Bank A preserved Bank B’s database identity and rows. See [commands and verification](TWO_BANK_DEMO.md). Application-level access isolation is T03.

## T03 · Bank identity and routing

Bind employee and integration identities to a verified bank and resolve scoped database connections for HTTP and worker paths.

**Acceptance check.** A request cannot switch banks by changing an ID or header.

**Status: COMPLETE (2026-12-22).** Bank-scoped PostgreSQL credentials, verified bank context and connection pools passed concurrent API routing, invalid membership, revocation and cross-bank request tampering, plus browser report denial. See [T03 routing](TWO_BANK_DEMO.md#t03--verified-identity-and-bank-database-routing). Durable worker execution is T10.

## T04 · Employee sign-in and access

Add bank-approved enrollment, verified email/password with MFA and optional OIDC. Migrate the four-role workflow to one investigator role with individual audit identities.

**Acceptance check.** Two colleagues share cases. A different bank cannot read them. Deactivation revokes access through either sign-in path.

**Status: COMPLETE (2026-12-22).** Both banks use migration `f31a6cfc2204` and a single Investigator role. Four fictional employees enrolled with password/MFA. Collaborating employees, bank-isolated reports, report download and SSO passed in authenticated API and browser checks. Deactivation prevented both password and SSO access. [T04 sign-in and verification](TWO_BANK_DEMO.md#t04--sign-in-as-an-investigator). Live bank IdP and SMTP deployments require external credentials.

## T05 · Common intake contract

Define customer, account, transaction and alert records, source references and bank-scoped external IDs.

**Acceptance check.** Submitting the same alert twice creates one case. Identical IDs across banks stay independent.

**Status: COMPLETE (2026-12-22).** Migration a528ad130205 and the [canonical intake service](../src/meridian/intake/service.py) were verified independently against both bank databases. Bank-local ALERT-1001 mappings resolve to distinct stable cases. Missing data, source traceability, financial validation, conflict rollback and foreign references were checked. See [T05 verification](TWO_BANK_DEMO.md#t05--common-canonical-intake).

## T06 · Import mapping and preview

Support CSV/XLSX preview, AI field suggestions, employee corrections, validation and versioned bank mappings.

**Acceptance check.** A confirmed template works on the next upload. A changed schema prompts review.

**Status: COMPLETE (2026-12-22).** Both fictional file sets passed authenticated import, employee corrections, mock suggestions, approved template reuse, changed-schema review, atomic retries and bank isolation. Existing investigation reports were reproduced from imported records. See [T06 verification](TWO_BANK_DEMO.md#t06--file-import-and-mapping). External transport was tested offline.

## T07 · Integration API

Expose authenticated JSON intake and report lookup through the same validation and deduplication path. Allow authorized bank employees to enable or revoke integration access.

**Acceptance check.** Replaying a file alert through the API returns its existing case. Revoked credentials fail.

**Status: COMPLETE (2026-12-22).** The independent T07 verifier passed both banks: file/API case convergence, concurrent new and duplicate submissions, mapping and changed schema, conflict receipts, scope checks, rotation/revocation, audit attribution and cross-bank isolation. See [API contract](BANK_INTEGRATION_API.md) and [reproduction](TWO_BANK_DEMO.md#t07--external-bank-integration-api).

## T08 · Hybrid retrieval

Combine preloaded records with two simulated bank APIs. Track coverage, source, dates, conflicts and missing fields.

**Acceptance check.** Partial history and an unavailable connector still produce usable evidence with explicit gaps.

**Status: COMPLETE (2026-12-22).** The independent T08 verifier passed complete, partial, unavailable, invalid and late-arriving retrieval, including customer and account reconciliation, preservation of historical reports and bank-specific outbound origin denial. See [reproduction](TWO_BANK_DEMO.md#t08--hybrid-retrieval).

## T09 · Configurable checks

Move supported check parameters into validated bank settings and bind each run to its policy and configuration versions.

**Acceptance check.** A shared check uses each bank’s chosen settings and cites the applicable policy.

**Status: COMPLETE (2026-12-22).** Independent two-bank verification confirmed distinct configured history/velocity windows, actual mapped REST retrieval, validation, bank-scoped policy retrieval and source citations, immutable configuration/policy lineage and historical report preservation. See [T09 verification](TWO_BANK_DEMO.md#t09--configurable-checks-and-policies).

## T10 · Durable investigation jobs

Queue investigations automatically on accepted alerts. Carry bank identity and persist stages, attempts and terminal state.

**Acceptance check.** Refresh and worker restart preserve progress. A retry produces one logical outcome.

**Status: COMPLETE (2026-12-22).** Independent bank job verification passed atomic admission, duplicate and concurrent submission, bank-local claims/status/notifications, real worker interruption and restart, bounded transient retries, permanent failures and partial evidence. The authenticated two-bank browser flow passed. See [T10 worker and verification](TWO_BANK_DEMO.md#t10--durable-background-worker).

## T11 · Evidence report and AI narrative

Assemble deterministic findings, citations, missing data and skipped checks. Add configurable external AI and mock providers for explanatory drafts.

**Acceptance check.** Each finding traces to evidence. Provider failure leaves a readable report.

**Status: COMPLETE (2026-12-22–23).** Automatic stored mock narratives, validated hosted synthetic draft, independent failure and retry, bank isolation, run snapshots and regression coverage verified. Printable export uses the same report payload.

## T12 · Investigator workspace

Connect sign-in, dashboard, intake preview, live progress, notifications, shared history, report download and integration settings.

**Acceptance check.** An employee can submit an alert, leave the page and return to the completed or partial report.

**Status: COMPLETE (2026-12-23).** Both packaged bank workspaces passed the full Chromium flow on authenticated synthetic employees, including mapping, background progress, notifications, report export, sharing and isolation. See [screenshots](RESULT.MD#investigator-experience-screens).

## T13 · Two-bank demonstration and verification

Package launch, seed and reset commands, run isolation and failure scenarios, and document the demonstration.

**Acceptance check.** A clean run exercises file and API intake, both banks, mapping reuse, partial evidence, model failure, notifications and audit attribution. Record actual test results.

**Status: COMPLETE (2026-12-23).** Packaged Compose launch and verification, both-bank browser workflows, packaged Birch API cases, independent T07–T11 checks and full regression/build/security verification passed. See [demo instructions](TWO_BANK_DEMO.md#t13--packaged-two-bank-demo) and [actual verification](STATE.md#final-t11t13-checkpoint).
