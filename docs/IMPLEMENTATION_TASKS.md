# Implementation tasks in priority order

Work in the active `mcode` checkout. Start a fresh chat for each task ID. Read [RESULT.MD](RESULT.MD), [current status](STATE.md) and the previous task’s handoff before changing code. The sequence below is the recommended dependency order. Each task should end with changed paths, verification results, known gaps and an update to STATE.md. A task is complete only after its acceptance check passes.

## T01 · Baseline and fixtures

Record the current test commands and create two fictional bank profiles with overlapping external IDs and different policy inputs.

**Acceptance check.** Reproduce the existing single-bank flow and document the expected two-bank outcomes.

## T02 · Database provisioning

Provision a directory and separate PostgreSQL/pgvector databases from one migration history.

**Acceptance check.** Provision, migrate and reset either fictional bank independently.

## T03 · Bank identity and routing

Bind employee and integration identities to a verified bank and resolve scoped database connections for HTTP and worker paths.

**Acceptance check.** A request cannot switch banks by changing an ID or header.

## T04 · Employee sign-in and access

Add bank-approved enrollment, verified email/password with MFA and optional OIDC. Migrate the four-role workflow to one investigator role with individual audit identities.

**Acceptance check.** Two colleagues share cases. A different bank cannot read them. Deactivation revokes access through either sign-in path.

## T05 · Common intake contract

Define customer, account, transaction and alert records, source references and bank-scoped external IDs.

**Acceptance check.** Submitting the same alert twice creates one case. Identical IDs across banks stay independent.

## T06 · Import mapping and preview

Support CSV/XLSX preview, AI field suggestions, employee corrections, validation and versioned bank mappings.

**Acceptance check.** A confirmed template works on the next upload. A changed schema prompts review.

## T07 · Integration API

Expose authenticated JSON intake and report lookup through the same validation and deduplication path. Allow authorized bank employees to enable or revoke integration access.

**Acceptance check.** Replaying a file alert through the API returns its existing case. Revoked credentials fail.

## T08 · Hybrid retrieval

Combine preloaded records with two simulated bank APIs. Track coverage, source, dates, conflicts and missing fields.

**Acceptance check.** Partial history and an unavailable connector still produce usable evidence with explicit gaps.

## T09 · Configurable checks

Move supported check parameters into validated bank settings and bind each run to its policy and configuration versions.

**Acceptance check.** A shared check uses each bank’s chosen settings and cites the applicable policy.

## T10 · Durable investigation jobs

Queue investigations automatically on accepted alerts. Carry bank identity and persist stages, attempts and terminal state.

**Acceptance check.** Refresh and worker restart preserve progress. A retry produces one logical outcome.

## T11 · Evidence report and AI narrative

Assemble deterministic findings, citations, missing data and skipped checks. Add configurable external AI and mock providers for explanatory drafts.

**Acceptance check.** Each finding traces to evidence. Provider failure leaves a readable report.

## T12 · Investigator workspace

Connect sign-in, dashboard, intake preview, live progress, notifications, shared history, report download and integration settings.

**Acceptance check.** An employee can submit an alert, leave the page and return to the completed or partial report.

## T13 · Two-bank demonstration and verification

Package launch, seed and reset commands, run isolation and failure scenarios, and document the demonstration.

**Acceptance check.** A clean run exercises file and API intake, both banks, mapping reuse, partial evidence, model failure, notifications and audit attribution. Record actual test results.
