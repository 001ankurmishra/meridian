# Meridian status

## Current V1.1 status (2026-12-24)

- **Branch & schema:** `v1.1-remediation`, Alembic head `b709c1202222` (both marked demo banks upgraded). Pre-migration `pg_dump` backups live outside the repo under `~/.meridian-backups/`.
- **Key runtime behavior:** `worker` runs one thread per bank with `worker_heartbeats`, `GET /ready` (separate from `/health`), configurable `3+2` DB pool (`DB_POOL_SIZE`/`DB_MAX_OVERFLOW`), bounded SQL graph walk (`traverse_bounded_subgraph`), snapshot v5 (`graph_scope` with conservative truncated-scope stale gating), `meridian-hosted-extractive-v2` extractive projection (with `LLM_PROVIDER=mock` in local/CI runs), and `docker-compose.release.yml` (zero source bind mounts).
- **Verification & review:** See [FINAL_REVIEW_V1_1.MD](FINAL_REVIEW_V1_1.MD) (self-assessment by the implementing agent, not an independent review) and [V1_1_REMEDIATION.md](V1_1_REMEDIATION.md). Repeatable verification: `scripts/verify-all.sh`. Coupled Compose rebuild helper: `scripts/demo-rebuild.sh`.
- **Post-V1.1 auth change (2026-12-24, branch `remove-totp-mfa`):** TOTP/authenticator MFA was removed by operator decision. Email + password login (`method="password"`), single-step invite + password enrollment, OIDC SSO, password rules, rate limits, lockout, and login audit remain active. Re-enabling MFA (or enforcing IdP MFA) is required before any real-bank pilot.
- **Historical records below** document earlier dated T01–T13 checkpoints and are preserved verbatim.

## Two-bank demo direction

The approved two-bank design includes T11 report context/narrative persistence, T12 workspace integration and T13 Compose packaging. Features below retain their documented implementation status. See the [project result and agreed scope](RESULT.MD) and [prioritized tasks](IMPLEMENTATION_TASKS.md). This section governs future demo work where earlier design notes differ.

### T01 and T02 local verification on 2026-12-22

- **T01 complete.** A new single-bank API investigation returned COMPLETE with five findings, eight non-policy evidence records and five policy references. All finding references resolved. [Baseline and fixture expectations](TWO_BANK_DEMO.md#t01--single-bank-baseline).
- **T02 complete.** The local demo directory maps both fictional banks to separate PostgreSQL/pgvector databases at Alembic `c832e05a1201`. Both have distinct linked alerts, transactions and embedded synthetic policies. Repeat provisioning preserved both database identities and rows. Bank A reset and reseed preserved Bank B’s identity and all public-table rows and the directory. [Provisioning commands and database-level verification](TWO_BANK_DEMO.md#t02--provision-migrate-and-seed).
- The T02 disposable Python suite passed 1,189 tests (four deprecation warnings), including the new fixture and reset-guard tests. Targeted Ruff and mypy checks and the Markdown inventory check passed.


### T03 and T04 local verification on 2026-12-22

- **T03 complete.** The verified central employee or integration identity resolves an immutable bank context. Scoped PostgreSQL roles and pooled connections serve the appropriate bank; the other bank connection is denied. Concurrent authenticated API investigations, shared external alert reference, case-ID/header/query/body tampering, revoked sessions, missing membership and human audit attribution passed. The bank workspace denied cross-bank report access.
- **T04 complete.** Both bank databases reached `f31a6cfc2204`. The migration converts all existing application roles to Investigator while preserving IDs, evidence, audits and prior role provenance. Two verified employees per bank sign in via work email/password and replay-safe TOTP. OIDC was verified for both banks with the local signed-token provider, including invalid issuer, audience, nonce, expiry, signature, unapproved subject and replay rejection. Password/MFA and SSO deactivation, session expiration and sign-out passed. Verified colleagues can create, run, share, view, review and download bank-local investigations. Bank integration identities are visible only within their bank.
- Fresh disposable two-bank provisioning passed repeated provisioning and independent Bank A reset with unchanged Bank B and directory at the new migration head. Runtime PostgreSQL denied direct connections using the other bank credential. The Docker application and frontend images built; the bank-routed Compose API passed the real routing regression.
- Final disposable Python suite passed 1,170 tests with five deprecation warnings. Vitest passed 41 tests; the original single-bank Chromium runner passed 26 tests and intentionally skipped the separate bank scenario. The separate bank Chromium scenario passed. ESLint, strict TypeScript, production frontend build, Ruff, mypy, Markdown checks and Gitleaks redacted changed-source scan passed. No live model calls or hosted CI claims apply.
- Live Microsoft Entra configuration and delivery to a real SMTP mail service require bank-controlled credentials. The local test provider and simulated invitations exercise the actual identity paths. T05/T06 should reuse verified bank context; integration transport, background workers and mapping remain their assigned later tasks.

[Current reproduction and sign-in commands](TWO_BANK_DEMO.md).

### T05 and T06 local verification on 2026-12-22

- **T05 complete.** Both banks upgraded to a528ad130205. Independent canonical
  service verification passed stable bank-local ALERT-1001 case IDs,
  provenance, duplicate and conflicting values, rollback, explicit missing
  supporting fields and cross-bank reference isolation.
- **T06 complete.** Alder CSV and Birch XLSX each imported two new customers,
  two accounts, three transactions and two new alerts, alongside the existing
  ALERT-1001. Both imported customer investigations generated COMPLETE bank-local
  reports. Both missing-transaction cases generated INCOMPLETE_INSUFFICIENT_EVIDENCE
  reports with traceable import gaps.
  Subsequent imports were recognized as duplicates. Offline mock suggestions,
  manual mapping correction, changed schema, saved mapping reuse, validation
  receipts, simultaneous confirmations, source trace and foreign upload,
  history, template and case access denial were verified. A 5,000-row upload,
  validation, commit and history lookup passed; 5,001 rows were rejected. The external
  structured mapping adapter was exercised with a network-free transport.
- The disposable Python suite passed **1,183 tests** with five existing
  deprecation warnings. Vitest passed 41 tests. The new two-bank Chromium
  scenario passed; the legacy suite passed 26 tests and skipped two separately
  gated bank/intake scenarios. ESLint, strict TypeScript, production Next.js
  build, Docker app and frontend builds, Ruff, mypy (148 source files), Markdown
  checks and redacted source/sample secret scan passed. Existing bank routing,
  provisioning verification and employee password/MFA/OIDC regression passed
  on the updated migration.
- [Reproduction commands and sample files](TWO_BANK_DEMO.md#t05--common-canonical-intake).
  Intake remains synchronous and synthetic. External API transport is T07;
  hybrid retrieval and reconciliation of observed missing records are T08.

### T07 and T08 local verification on 2026-12-22

- **T07 complete.** Both banks independently passed the machine-authenticated
  API verification, with actual employee-approved mapping templates, canonical
  file/API case convergence, concurrent new/duplicate alerts, conflict and
  changed-schema receipts, credential scopes, rotation, revocation, bank-local
  activity attribution and cross-bank lookup denial. The directory provisioner
  persists credential hashes and identity lifecycle audit records.
- **T08 complete.** Both banks independently passed synthetic mapped REST
  retrieval of the triggering transaction, account and customer history,
  100% and 66.7% attested history intervals, HTTP failures and malformed responses,
  late-arriving transactions and pending customer/account reconciliation. Each
  explicit follow-up retained the preceding report and coverage. Foreign
  connector origins were rejected. The bank databases reached migration
  `b709c1202210` via three linear migrations. The reports display missing data,
  confirmed and unconfirmed history, source provenance, retrieval events and
  unavailable checks. A configured connector with incomplete coverage produces
  an incomplete report with available findings.
- The guarded disposable Python regression suite passed **1,192 tests** with
  five deprecation warnings. Vitest passed **41 tests**, strict TypeScript,
  ESLint and the production frontend build passed. The legacy Chromium suite
  passed **26 tests** and skipped the three separately gated bank/intake/integration
  scenarios. The new integration Chromium scenario passed verified employee MFA,
  creation and revocation, mapping-backed connector config and connection test,
  the 66.7% warning, cross-bank report denial and the narrow viewport. Ruff,
  mypy, Markdown checks and the redacted source secret scan passed.
- [T07 API documentation](BANK_INTEGRATION_API.md) and [independent T07/T08
  commands and six demo outcomes](TWO_BANK_DEMO.md#t07--external-bank-integration-api).
  Synchronous execution, fixed investigation parameters, synthetic data and
  the existing deterministic evidence report remain the scope. The file flow
  retains its required-customer validation. Connector history attestation is
  explicit, and unresolved canonical conflicts require employee review. The later T09/T10 verification is recorded below.

### T09 and T10 local verification on 2026-12-22

- **T09 complete.** Independent authenticated HTTP and real synthetic REST checks verified Alder Harbor's 90-day and Birch Valley's 180-day history requests, both with full attested coverage, distinct 12/48-hour velocity windows, bank-local settings and policy source/version citations. Invalid parameters and foreign policy activation were rejected. Configuration activation and disabled checks changed subsequent runs while prior reports retained exact settings, policy selection and coverage. The default version restores earlier check parameters.
- **T10 complete.** Manual, file and external API intake use atomic bank-local queue admission. Both banks passed simultaneous worker claims, authenticated job polling, deduplication, partial connector results and individual notification read receipts. The standalone worker was killed during an actual synthetic history request and restarted. The interrupted attempt was recovered with exactly one completed report. Injected transient database and permanent validation failures exercised retry and terminal notification paths. T07 and T08 compatibility verifiers passed under the new background contract.
- Both active bank databases migrated to `b709c1202214`; a separate disposable PostgreSQL cluster passed repeat provisioning and independent reset/reseed of each bank with the other bank and directory unchanged. This exposed and corrected a legacy provisioning verification query that used the maintenance database rather than the selected bank.
- Disposable Python regression passed **1,206 tests**, including 14 new parameter and PostgreSQL queue tests, with five existing deprecation warnings. Vitest passed **41 tests**. The legacy Chromium suite passed **26 tests** with four separately gated scenarios skipped; the two-bank configuration/job and integration Chromium scenarios each passed. Strict TypeScript, ESLint, production Next.js and Docker app/frontend builds, Ruff, mypy, Markdown checks and redacted Git and changed-source secret scans passed. The Compose worker smoke process connected to both bank databases using their scoped runtime credentials.
- [Independent T09/T10 verification commands](TWO_BANK_DEMO.md#t09--configurable-checks-and-policies), [API background contract](BANK_INTEGRATION_API.md#background-investigation-status-t10) and [worker architecture](ARCHITECTURE.md#t09-and-t10--bank-configuration-and-durable-processing). All demo records and policy inputs are synthetic. The optional externally hosted draft continues to enforce its approved public-policy registry; uploading a synthetic bank policy does not authorize its transmission to an AI provider. T11 and T12 have since added enhanced narrative and final workspace refinement (see the final checkpoint).

## IMPLEMENTED

- [Case search](../frontend/src/components/case-search.tsx) groups results by customer ID and supports compact case IDs. The [API](../src/meridian/api/cases.py) scopes search to the authenticated bank and paginates shared cases. See [duplicate name and permission tests](../tests/test_api_endpoints.py) and the [browser flow](../frontend/e2e/search.spec.ts).

- The [Next.js workspace](../frontend/src/app) replaces Streamlit after approval of the browser review. The migration started from main at 3f50e4f, including Guided demo 26f73a4. Local commits 21154b0, 8435afb, 0a679f0 and 53b30b3 cover the foundation, screens, tests and removal.
- The [session gateway](../frontend/src/lib/gateway.ts) forwards only allowed requests. FastAPI remains authoritative for bank membership, visibility, session revocation and review decisions. [Current security controls](SECURITY.md#browser-session-boundary) cover encrypted cookies, expiry and sign-out.
- FastAPI assembles the [deterministic report](../src/meridian/agents/report/report_assembly.py). Only **Generate draft** requests a [supplementary draft](../src/meridian/api/copilot.py) in the workspace. The report remains available if generation fails.
- The [draft validator](../src/meridian/copilot/drafts.py) enforces exact passages, citations, numbers, categories and hash. The [policy verifier](../src/meridian/copilot/policy_verification.py) checks synthetic provenance. [Experimental explanations](../src/meridian/copilot/explanations.py) cannot certify semantic support.
- The separate [OpenAI pilot](../src/meridian/copilot/openai_pilot.py) has no approved ID and requires [pinned fixtures](../src/meridian/copilot/synthetic.py) and [its own ledger](../src/meridian/copilot/budget.py). Only the app receives draft settings from [Compose](../docker-compose.yml).
- External studies remain offline. Consult the [reported IBM results](evaluation/external/IBM-RESULTS.md), [measurement limits](EVALUATION.md#measured-results-and-limits) and [open issues](evaluation/external/OPEN-ISSUES.md). These studies do not establish real-world detection accuracy.
- The [API](../src/meridian/api/copilot.py) defaults to the mock. The optional [Groq adapter](../src/meridian/copilot/hosted.py) accepts a reduced synthetic package and validates output via the same draft path. It charges a [rolling quota](../src/meridian/copilot/quota.py). See [offline tests](../tests/test_hosted.py) and [ADR-0003](decisions/0003-llm-provider-abstraction.md).

### Local migration checks on 2026-12-22

The disposable database suite passed 1,183 tests with five warnings after removal. The older suite included UI tests now covered in the [replacement map](../frontend/VERIFICATION.md). Vitest passed 43 checks and Chromium passed 27 cases, including all four roles and real report and audit responses. No live model calls or hosted CI runs were used to verify this migration.

The Python audit reported CVE-2026-145808 for Transformers 5.17.0 and listed 5.25.0 as a fix. The model stack remains unchanged pending a separately validated upgrade. The frontend audit reported zero vulnerabilities.

### Evaluation and verification on 2026-12-21

- The [protocol](evaluation/hosted/PROTOCOL.md) and ten packages were frozen in 4442f25. The [mock](evaluation/hosted/mock.json) covered 10/20 required items in 10 valid drafts. The [20B run](evaluation/hosted/primary.json) passed with 18/20 items, 9 valid drafts, zero unsupported accepted claims and median 1.183 seconds. Request 4 was unavailable. No second attempt was warranted under that protocol.
- The disposable database suite passed 1,228 tests with five deprecation warnings. Reproduce using [the test commands](TESTING.md) and the three role URLs from [CI](../.github/workflows/ci.yml). Local Ruff, mypy, pip-audit, Gitleaks and [documentation checks](../scripts/check_docs.py) passed. No hosted CI result is asserted.
- [Documentation inventory and removed handoffs](DOC_AUDIT.md) replace the former status pack.

## PLANNED

- Independent policy review awaits [reviewer submissions](evaluation/v7/reviewer-pack/README.md).

## UNKNOWN

- The [primary result](evaluation/hosted/primary.json) records a response for request 4 without the raw contents. The exact rejection cause is unknown. The 120B model was unmeasured under the [pass rule](evaluation/hosted/PROTOCOL.md).
- Independent policy grades and generalization beyond the evaluated data remain unknown. See [reviewer disclosure](evaluation/v7/reviewer-pack/disclosure.md) and [evaluation limits](EVALUATION.md).

## Guided local demo

Use the [two-bank setup and verified employee accounts](TWO_BANK_DEMO.md#t04--sign-in-as-an-investigator) to sign in at Overview. The single-bank baseline remains available using a development Investigator token. **Create case and investigate** uses the seeded customer and transaction. The demo pauses after fetching the report. Open it directly or choose **Generate draft**. Review the evidence before making a separate, confirmed human decision. See [Docker setup and token issuance](../README.md#local-docker-demonstration).


## Final T11–T13 checkpoint

- T11 independent verification passed both banks, including automatic evidence-cited mock drafts, a preserved partial report with unavailable model, an attributed narrative retry without a second investigation, and cross-bank report/retry denial. The configured hosted Groq provider also returned a validated DRAFT on one controlled synthetic investigation.
- Both bank databases reached migration `b709c1202215`, plus the existing directory. Repeated provisioning and fixture verification passed.
- The full disposable Python suite passed 1,207 tests with five existing warnings, including the final fresh-container rerun. A repeat against the already browser-seeded test database hit pre-existing fixture assumptions (foreign-key cleanup and seed state); recreating the explicitly disposable test container resolved that environmental interference. Neither bank database was reset. The focused T11 suite passed 47 tests. Vitest passed 41 tests, and 26 Chromium legacy regression tests passed with four explicitly gated bank-specific scenarios skipped. Ruff, strict mypy, TypeScript, ESLint and the production Next.js build passed.
- T12 packaged Chromium scenario passed both banks through password/MFA, manual creation, CSV/XLSX preview and mapping confirmation, background progress across refresh, completion notification, automatic report opening, printable report download, mobile layout, sharing with a second employee and cross-bank denial. Ten [investigator workspace screenshots](RESULT.MD#investigator-experience-screens) were captured from the running deployment.
- T13 container builds and packaged launch succeeded, including both loopback mock APIs, separate connectors, identity directory, bank database migrations and health checks. The packaged Birch API verification passed complete, partial and unavailable data plus replay deduplication, completion notification and isolated report access. Independent T07, T08, T09 and T10 regressions passed again, including the live standalone worker kill/restart recovery and configuration/policy history preservation. The local launch helper is repeatable and does not reset investigations.
- Redacted Gitleaks history and changed-source scans and Markdown checks passed. The working application is at [Meridian](http://127.0.0.1:3000/overview). See [RESULT.MD](RESULT.MD) and [the packaged demo](TWO_BANK_DEMO.md#t13--packaged-two-bank-demo) for architecture, launch, signing in, verification and limitations.


## V1.1 remediation checkpoint

C01 recipient attribution, decision gating, and issue-column immutability (`b709c1202218`), H01 alert-type required checks, coverage status semantics, and API/UI parity (`315e816` + `37d768e`), H04 control-plane audits/route tests (`d349bab`), H05 credential lifecycle (`d9d5231`), and H06 abuse controls (`f4ed3d1` + `gateway.ts` login fix) are VERIFIED on both marked synthetic bank databases and the disposable test suite. H03 snapshot v3 provenance, `job_id=None` capture, pinned policy citations, graph `as_of` bound, and shared `REPEATABLE READ READ ONLY` check connection (`37d768e`, plus 4-agent late-insert test) are implemented and tested; H03 stays IN_PROGRESS pending H02. Latest Slice 3 Phase B verification (2026-12-23): disposable pytest **1,290 passed** (5 existing deprecation warnings), Ruff, mypy (164 files), ESLint, `tsc --noEmit`, Vitest (**41 passed**), Next.js build, legacy Chromium (**26 passed, 5 skipped**), all 5 two-bank Chromium specs (`final-workspace`, `banks`, `intake`, `config-jobs`, `integrations`), and both-bank C01 regression probes passed. Remaining P0 controls (H07–H09) and H02 stay in progress awaiting targeted acceptance. The [V1.1 remediation tracker](V1_1_REMEDIATION.md) is the current source for finding-specific status, changed files, migration and verification results. V1 historical checkpoints above remain preserved.
