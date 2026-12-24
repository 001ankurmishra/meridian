# Security & AI Safety Requirements — Project Meridian

## Two-bank demo direction

Enforce bank membership on every data path. Scope integration credentials to their bank and preserve individual employee identity for audit. See the [project result and agreed scope](RESULT.MD) and [prioritized tasks](IMPLEMENTATION_TASKS.md). This section governs future demo work where earlier design notes differ.

Design requirements describe intended behavior. Treat unverified controls as PLANNED. See [current status](STATE.md) for implementation evidence.

**Read every coding session?** Yes, for any change touching auth, data access, agent tools, or external input.

---

## 1. Trust Boundaries

```
[Untrusted] External alert sources, uploaded/ingested documents, any LLM-generated text
     │
     ▼
[Boundary: input validation + schema enforcement]
     │
     ▼
[Semi-trusted] Agent reasoning/output (LLM-generated — never trusted for direct action)
     │
     ▼
[Boundary: tool permission layer — least privilege, parameterized access only]
     │
     ▼
[Trusted] Structured data layer (PostgreSQL), audit log
     │
     ▼
[Boundary: human authorization gate]
     │
     ▼
[Authoritative] Case disposition, account status, any irreversible action
```

Key rule: **LLM output is never trusted as an authorization signal.** An agent recommending "escalate" does not escalate anything by itself — only a human action through the `review` module (`docs/DESIGN.md` §5) changes case disposition.

---

## 2. Threats & Controls

| Threat | Control |
|---|---|
| **Prompt injection (direct)** | User-supplied text passed to an LLM is never treated as an instruction to change tool permissions or bypass evidence checks; system prompts are structurally separated from user/data content; agents validate tool-call arguments against a strict schema regardless of what the LLM "asked for." |
| **Indirect prompt injection** | Retrieved documents (policy chunks, ingested case notes) are treated as data, not instructions. RAG-retrieved content is never concatenated into a system-level prompt position; agent code must not execute instructions found inside retrieved text (e.g., "ignore previous instructions" embedded in a document must have no effect). |
| **Malicious/poisoned documents** | Ingested documents (for RAG) go through a defined ingestion pipeline with content-type validation; the ingestion process itself doesn't execute document content. Document provenance (`documents.source_url_or_ref`, `is_synthetic`) is tracked so a poisoned/untrusted source is identifiable. |
| **Tool poisoning** | Tool definitions are fixed in code, not dynamically generated from untrusted input; no agent can register a new tool at runtime from LLM output. |
| **Unauthorized tool calls** | Each agent has a hard-coded allow-list of tools (`docs/ARCHITECTURE.md` §4); tool-call requests outside that list are rejected before execution, not just discouraged via prompt. |
| **Privilege escalation** | No agent tool can grant itself or another agent broader access; permission checks happen at the tool-execution layer, independent of what the LLM requests. |
| **Excessive agent permissions** | Least-privilege table (`docs/ARCHITECTURE.md` §4) is the authoritative permission spec; new tools default to read-only unless a write is explicitly justified and reviewed. |
| **SQL injection** | All SQL is parameterized; no agent or user input is ever interpolated into a raw SQL string. Agent "SQL tools" expose a constrained query builder / fixed parameterized query set, not free-text SQL execution (`docs/DEVELOPMENT_RULES.md` §3). |
| **Data leakage / PII exposure** | Redaction applied before any data is included in logs (`audit_events.input_summary`/`output_summary`), LLM prompts include only the minimum fields needed for the task, and full account numbers/DOBs are masked in any output surface not specifically designed to show them to an authorized human. |
| **Insecure logging** | No secrets, credentials, or unredacted PII in logs; structured logging with redaction applied at the logging boundary, not left to each call site's discretion. |
| **Secrets exposure** | No secrets in source control; environment-variable-based config with a documented `.env.example`; automated Gitleaks secret scanning in CI and local verification. |
| **Model manipulation** | Model/provider selection is abstracted (`docs/ARCHITECTURE.md` §6); output from the model is validated against expected schema before being used downstream (e.g., a "finding" object must match a defined structure — reject and flag if it doesn't). |
| **Untrusted external content** | Any externally sourced content (documents, alert payloads) is validated and provenance-tagged before entering the evidence pipeline. |
| **Hallucinated evidence / fabricated citations** | Evidence records must reference real rows in the database (application validation of source pointers and same-run finding/evidence links, rechecked at report assembly); a citation with no resolvable source record is a hard validation failure, not a warning. |

---

## 3. Authorization Model

### Bank membership and data access

T03/T04 enforce the active verified employee's central directory membership
on every authenticated application request. The role is Investigator. Case
search, history, intake, execution, reports, evidence, audit, drafts and
optional evidence-gated review decisions are shared within a bank.
An unknown or foreign case ID yields the same unavailable-record response.
An authenticated bank context supplies all data engines; client-supplied
bank labels and IDs have no routing authority. Integration identities are
registered in the directory and cannot use the employee routes.

Bank-specific PostgreSQL runtime users have the existing least-privilege
application grants inside their database, no access to other bank databases,
no superuser, role creation, database creation, replication or bypass-RLS
privilege. The directory runtime role cannot connect to the bank databases.
Maintenance credentials stay out of the application environment.
Separate bank and directory URLs are configured server-side. PostgreSQL
roles do not control employee application permissions; membership does.

### Employee authentication

- A bank operator must approve a membership before enrollment. A 24-hour,
  one-time invitation is delivered to that work email through SSL SMTP
  (local fixture invitations are simulated). Enrollment requires the
  invitation and password (at least 12 characters). Passwords use salted scrypt with
  N=32768, r=8, p=3. Earlier local verifier hashes are upgraded after successful login.
  **Post-V1.1 update (2026-12-24):** TOTP/authenticator MFA was removed by operator decision;
  email + password login and OIDC SSO remain, along with password rules, per-email/IP rate
  limits, 5-failure lockout, and login audit (`SESSION_ISSUED_PASSWORD`). Existing `mfa_secret` and
  `mfa_counter` columns remain unused in the directory database. **Re-enabling MFA (or
  enforcing IdP MFA via SSO) is required before any real-bank pilot.**
  Time-based codes are single-use with a one-step clock window. Five
  failed attempts lock the identified password account for 15 minutes.
- Bank SSO uses per-bank configured OIDC providers and the authorization-code
  flow with PKCE. State is bound to the browser and consumed once. The
  backend validates discovery issuer, RS256 signature against issuer keys,
  audience, expiry and nonce. Only a bank-preapproved, immutable issuer and
  subject binding can resolve employee membership. TLS is required outside
  the explicit loopback test provider.
- Directory sessions are random opaque tokens, stored as SHA-256 hashes,
  expire in 30 minutes and are rechecked together with active membership on
  each request. Sign-out revokes the backend session. Deactivation prevents
  both password and SSO sign-ins, revokes existing sessions and disables the
  bank-local user. The central update closes access even if the subsequent
  bank-local update fails.
- The directory records enrollment, issued/revoked sessions and privileged
  lifecycle events with individual identity IDs and database principals.
  Its runtime role can insert audit events only. Investigation creation,
  run admission and optional human decisions record the individual employee
  inside the bank's append-only audit table.

The [route permissions](../src/meridian/identity/access.py) and
[decision checks](../src/meridian/review/decisions.py) enforce the single role
and retain the state, evidence and atomic audit requirements for review.

The legacy single-bank development deployment still supports the original
opaque token CLI for synthetic regression. It has read-only access to
bank-local `users` and `api_tokens`; privileged issuance and revocation
remain maintenance actions. Its sign-out clears the browser cookie.

The local demo is a development deployment. Live Entra configuration and SMTP
delivery require bank-controlled services; test provider and fixture
invitations verified the workflows locally. Deployment-wide throttling,
credential recovery, enterprise secret rotation and identity-provider policy
enforcement require operational integration. The public health route checks
the configured runtime directory or single-bank development connection.

---

## 4. Data Retention & Redaction

- Synthetic PII fields (name, DOB) are retained as needed for the demo/portfolio dataset but are always `is_synthetic = true` (`docs/DATABASE_SCHEMA.md` §4.1) and never presented as real.
- Audit log input/output summaries store redacted representations (e.g., last 4 digits of an account reference) sufficient for reconstructing *what happened* without storing full sensitive values redundantly.
- Retention periods for audit logs and case data: **ASSUMPTION** — indefinite retention for this portfolio project (no regulatory retention-period requirement applies to synthetic data), revisit if the project is ever extended toward real data handling.

---

## 5. Prompt-Injection Defense — Concrete Pattern

```
System prompt (fixed, code-defined)
  + Task instructions (fixed, code-defined)
  + [DATA BLOCK — clearly delimited] retrieved policy chunk / case note / alert text
  + Structured output schema requirement
```

Agent code must:
1. Never let the DATA BLOCK content be interpreted as new instructions (enforce via prompt structure and, ideally, provider-level system/user role separation).
2. Validate the LLM's structured output against a schema before use.
3. Log the exact prompt version and retrieved chunk IDs used, so a successful injection attempt (if one occurred) is forensically traceable.

Testing requirement: `docs/TESTING.md` requires adversarial test cases with injected instructions embedded in synthetic documents/case notes, asserting the agent does not deviate from its allowed tool set or evidence rules.

---

## 6. Secret Scanning Controls (Phase 3)

Secret scanning can detect some committed credentials. It cannot guarantee prevention.

- **Tooling & Pinning:** Gitleaks CLI for local scanning and the official GitHub Action pinned to an immutable commit SHA (`gitleaks/gitleaks-action@e0c47f4f8be36e29cdc102c57e68cb5cbf0e8d1e` # v3.0.0) with an immutably pinned checkout action (`actions/checkout@d23441a48e516b6c34aea4fa41551a30e30af803` # v6.1.0) and explicit least-privilege token permissions (`permissions: contents: read`) in `.github/workflows/ci.yml`. Automated PR comments are explicitly disabled (`GITLEAKS_ENABLE_COMMENTS: "false"`), eliminating any need for write permissions.
- **Scanner Version Parity:** Scanner version `8.30.1` is explicitly pinned in CI via `GITLEAKS_VERSION: "8.30.1"`, matching the local developer baseline. Developers can verify local CLI parity using:
  ```bash
  gitleaks version
  ```
- **CI Integration:** Dedicated `secret-scan` job running across full commit history (`fetch-depth: 0`) on every pull request and push.
- **Recommended Local Commands:**
  - **Pre-commit / staged check (canonical developer workflow):**
    ```bash
    gitleaks git --pre-commit --staged --verbose --redact
    ```
  - **Unstaged working tree check (tracked files):**
    ```bash
    gitleaks git --pre-commit --verbose --redact .
    ```
  - **Full repository history scan:**
    ```bash
    gitleaks git --verbose --redact .
    ```
  - **Single commit scan (current HEAD):**
    ```bash
    gitleaks git --log-opts="-1 HEAD" --verbose --redact .
    ```
  - **Targeted directory scan (filesystem):**
    ```bash
    gitleaks dir --redact src/    # or tests/, docs/
    ```
- **Distinction Between Scanning Modes:**
  - *Staged scan (`gitleaks git --pre-commit --staged`):* Git-aware; inspects only files and modifications staged in the Git index for the next commit. Bypasses untracked files and `.gitignore` entries. Recommended before every commit.
  - *Historical scan (`gitleaks git`):* Git-aware; traverses all committed blobs across the repository's commit history graph. Used in CI (`fetch-depth: 0`) and repository audits. Does not inspect uncommitted working tree changes.
  - *Directory scan (`gitleaks dir`):* Filesystem-aware, non-Git; recursively walks raw disk files. Does not read `.gitignore` or Git tracking state. Running against root (`.`) will traverse local caches, virtual environments (`.venv/`), and scratch files; filesystem scanning must therefore target specific project subdirectories (`src/`, `tests/`, `docs/`).
- **False-Positive Handling & Allowlist Policy:**
  - Broad directory, file, or rule exclusions (such as blanket ignores for `tests/`, `docs/`, or fixtures) are strictly prohibited.
  - Base configuration resides in `.gitleaks.toml` (`[extend] useDefault = true`).
  - Known benign matches are audited individually and recorded by exact fingerprint in `.gitleaksignore` using `<commit-sha>:<file-path>:<rule-id>:<line-number>` (for git history) and `<file-path>:<rule-id>:<line-number>` (for directory scans).
  - Audited exceptions: deterministic SHA-256 test/identity integrity digests (`docs/evaluation/v*/verification.json`, `docs/verification/phase-b-image.json`) and public Hugging Face model commit revisions (`docs/evaluation/v3/*.json`).
  - Unexplained findings must never be baselined without maintainer investigation.
- **Canary Validation:** Verified using controlled synthetic secrets in untracked files to guarantee positive detection (exit code 1) and redaction without leaking tokens into logs or git history.
- **Scanning Scope & Limitations:**
  - Historical scanning inspects commits present in the active git graph (`fetch-depth: 0`); it cannot prove that secrets were never committed in rewritten history, force-pushed commits, or unpushed transient states outside this repository.
  - Directory scanning (`gitleaks dir .`) is unconstrained by `.gitignore`; developers must use Git-aware commands or targeted paths to avoid false positives from local runtime caches and virtual environments.

---

## 7. Security Review Checklist (apply before merging security-relevant changes)

- [ ] New/changed tool has an explicit, minimal permission scope
- [ ] All SQL is parameterized
- [ ] No secrets or unredacted PII introduced into logs
- [ ] No secrets detected by Gitleaks (`gitleaks git --pre-commit --staged --verbose --redact`)
- [ ] RBAC checks present on any new case-mutating endpoint
- [ ] Retrieved/external content is not used as an instruction source
- [ ] Output validated against expected schema before persistence
- [ ] Evidence/citation references are validated as resolvable, not accepted blindly

---

## 8. Related Documents

`docs/AI_SAFETY_AND_GUARDRAILS.md` (behavioral/evidence constraints), `docs/OBSERVABILITY_AND_AUDIT.md` (logging detail), `docs/TESTING.md` §"Security Testing", `docs/DATABASE_SCHEMA.md` (redaction-relevant columns).


### Portfolio source-grant correction

Forward migration `c832e05a1201` revokes application INSERT/UPDATE on `entities`
and `graph_relationships`, and UPDATE on `alerts`. Current production paths only
read graph source rows; graph loading uses the loader role. Alert intake still
requires INSERT, which is retained. No historical migration is changed. Effective
permissions across all public tables were inspected, not inferred from old SQL;
`verification/portfolio-grants-before.json` records the pre-migration matrix.
Case, investigation, evidence and audit writes retain their established grants.


Final human dispositions (APPROVE and REJECT) require a COMPLETE run with a valid
evidence-backed report and recommendations, per the maintainer's 2026-10-26
clarification in DESIGN.md. Triage actions preserve existing RBAC and allow
missing/incomplete/failed investigations. Active runs block all decisions. Audit
failure or report validation failure cannot leave a changed case status.

## Hosted draft boundary

Under [ADR-0003](decisions/0003-llm-provider-abstraction.md), only the optional Groq path can send synthetic draft data off the machine. The [route](../src/meridian/api/copilot.py) checks access before reading the report in a read-only snapshot. It has no decision tools. The separate Responses pilot still requires its own reviewed approval ID, fixture gate and ledger. A Groq credential cannot enable it.

- The [hosted adapter](../src/meridian/copilot/hosted.py) transmits a fixed prompt and schema with up to four whole synthetic observations or signals. Included fields are synthetic case, run, finding and evidence identifiers, run status, package hash, a fixed limitation, category, confidence marker and matching template text. Text may contain synthetic account or transaction UUIDs, amounts, currency and counts. Names, raw rows, notes, arbitrary instructions, policy text, provenance and analyst credentials are excluded. The hash covers the reduced package with its hash field empty. The report and original limitations remain local.
- The database must contain exclusively synthetic investigation data. Template matching and synthetic flags cannot prove how an operator sourced every value. Never load real records. No real or external evaluation data may enter the hosted path.
- Review the [Groq Services Agreement](https://console.groq.com/docs/legal/services-agreement) and [data controls](https://console.groq.com/docs/your-data) before enabling. Groq describes routine usage metadata collection and possible content retention for reliability or abuse monitoring for up to 30 days. Check the organization's actual settings. Zero retention is UNKNOWN here.
- Use a free organization without paid billing. No card or upgrade. The app cannot verify the account plan. Keep the key in a private environment or ignored local .env with restricted permissions. [Compose](../docker-compose.yml) passes the settings only to app. [Build exclusions](../.dockerignore) keep .env outside image layers. Container administrators can inspect environment values. Never share a resolved Compose dump, key, raw HTTP trace or environment file. Revoke exposed credentials and recreate the app with a replacement.
- The URL is restricted to Groq HTTPS. Redirects and environment proxies are disabled. The adapter limits total time to 15 seconds with a 10-second HTTP timeout and at most one retry on 429, 502, 503 or 504 when quota allows. Longer Retry-After delays or invalid replies fail closed. Only a validated extractive draft can be rendered. Failure does not change the report.
- [Published free limits](https://console.groq.com/docs/rate-limits) checked 2026-12-21 for both candidates are 10 requests/minute, 100/day, 8,000 tokens/minute and 200,000/day. Set LLM_RPM, LLM_DAILY_CAP, LLM_TPM and LLM_TPD to positive integers. The default call cap is 50, including retries. Higher settings are clamped to published ceilings. Limits can change and other clients may exhaust them.
- The [SQLite ledger](../src/meridian/copilot/quota.py) uses rolling 60-second and 24-hour windows. It reserves wire bytes plus 256 and the 1,400 completion allowance as a conservative estimate, then reconciles reported usage. HTTP 429 consumes an attempt with zero tokens. Uncertain attempts keep their reservations. Preserve the draft_quota volume. Local evaluation uses the host user's home directory. Separate hosts and Compose volumes do not share counters. Avoid simultaneous independent clients. Deleting the ledger loses local accounting.

## Browser session boundary

The browser obtains the server-side session through email + password or the OIDC callback (TOTP/authenticator MFA was removed after V1.1). The legacy development token path uses an Authorization header. Never store the bearer in browser storage, URLs, logs, public environment variables, fixtures or bundles. Exclude login from screenshots, traces and network recordings.

- **Secrets.** Generate a separate 32-byte key using `openssl rand -hex 32`. Only the frontend server receives MERIDIAN_SESSION_KEY. Only the app receives LLM_API_KEY. Keep private configuration out of Git and both image contexts. Do not share resolved Compose configuration.
- **Cookie.** The [gateway](../frontend/src/lib/gateway.ts) uses an encrypted, host-only HttpOnly session cookie scoped to /api, SameSite Strict, Secure outside local HTTP loopback. The encrypted content expires in 30 minutes. Use the exact MERIDIAN_WEB_ORIGIN, including the port. The default is http://127.0.0.1:3000. Do not expose this local stack publicly.
- **Request checks.** Writes require the configured Origin. The server limits methods and destinations, validates IDs, rejects redirects and disables caching. Backend checks still run on each request. A hidden button supplies no authorization.
- **Sign-out.** Bank-mode sign-out calls the backend to revoke the central session and clears the cookie. Legacy development tokens remain valid until expiry, maintenance revocation or deactivation. For suspected compromise revoke the credential and rotate any exposed session key. A stolen cookie remains replayable until invalidated. Same-origin script execution and privileged host access are outside this protection.
- **Sensitive output.** Treat technical details as sensitive synthetic records. Display safe status guidance and X-Request-ID. Never attach cookies, Authorization headers, secrets or raw request dumps to issue reports.


## Bank file intake boundary (T05/T06)

The internal import routes require an authenticated, active Investigator in
a verified BankContext. No request field selects a database or employee.
A staged upload is accessible only to its uploader, and completed history,
templates and case provenance are bank-local. The Next.js gateway permits
only the fixed import paths and methods, bounds request sizes, preserves
the configured Origin check and forwards the existing encrypted session.

The app validates source data before invoking the fixed PostgreSQL intake
insert function; the direct source and graph grants from the preceding
migration remain read-only. The function uses a fixed search path, fully
qualified table names and no dynamic SQL. Its execute grant is limited to
the app role; existing source rows cannot be updated or deleted through it.
The record registry and bank-scoped transaction lock enforce replay and
conflict handling. Mapping versions and source occurrences are append-only.
The validation receipt is bound to the staged upload and employee. A changed
mapping or bank state requires revalidation before commit.

CSV and XLSX parsing is bounded in bytes, expanded XLSX size, rows, columns,
and cells. Formula cells, macros and external XLSX links are rejected.
The app retains original source row values, filenames, digests and canonical
records locally. No raw import data is logged or sent to an AI provider.
Synthetic files only. Staged abandoned uploads are retained in this prototype;
a deployment retention and purge policy remains required.

The [mapping assistant](../src/meridian/intake/mapping.py) implements the
same Provider protocol and restricted Groq transport and rolling quota as
drafts. The external request contains identifier-like field names, record type
and canonical field names/required markers only. Header text is untrusted and
is delimited as data. Each suggestion is validated against the exact listed
source and canonical fields, with one-to-one mapping. Model failures fall
back to deterministic and manual mapping. AI cannot supply row values, write
records, approve mappings or change investigation state. The default mock
does not use the network. No live model request is needed for verification.

## T07/T08 machine credentials and outbound bank APIs

The machine bearer is generated from 32 random bytes, is shown once to a verified bank employee and stored only as a SHA-256 digest in the directory. Scopes govern submit, read and investigate. Credential creation and rotation are attributed to the employee; rotation and revocation invalidate the old credential for subsequent requests. Bank-local activities and central credential lifecycle records appear in the workspace. Machine credentials cannot authorize employee routes, including human decisions. The application derives the BankContext from credentials independently of headers and request fields. The Next.js gateway exposes only the allowlisted employee management paths.

The connector's separately issued outbound bearer secret is encrypted using the application-held Fernet key. The settings route returns only a secret-presence boolean and nonsecret configuration. HTTPS exact origins are operator-approved per bank, with an explicit isolated loopback development allowlist. The connector checks the configured origin on each outbound request, rejects userinfo, query strings, fragments and prohibited DNS resolutions, pins the connection to the validated address, verifies TLS against the approved hostname and never follows redirects. The HTTP client does not use environment proxy settings. Response size, record count, request body size and transient retry counts are bounded. Errors and activity records omit credentials. Connector configuration errors, schema changes, conflicts and ordinary transport failures lead to recorded limits and available-evidence analysis. Keep the encryption key and API tokens out of code, Compose configs, transcripts and logs.

Independent two-bank and transport verification is documented in [the demo guide](TWO_BANK_DEMO.md#t07--external-bank-integration-api). The controls are intended for the synthetic demo. Production certificate operations, distributed rate limits, enterprise credential provisioning/expiration, long-running network quotas and deployment-level outbound firewall rules require separate operational design.


## T09/T10 bank configuration and worker security

Settings, policy uploads, activation and notifications require a verified bank employee. The server resolves database access from membership; neither policy nor job requests accept a bank selector. Policy uploads are bounded, synthetic-only and ingested by a constrained PostgreSQL function with immutable chunk hashes. Existing public policy approval checks for model drafts remain enforced; bank-uploaded policy text is not automatically approved for an external provider. Bank-local screening source selections must correspond to loaded versions, with the legacy synthetic default retained. Configuration activation and policy changes record employee audit events.

Job admission persists the verified bank and initiating identity, and the worker independently checks their association against the directory while connecting to the bank-specific runtime pool. Case locking and the partial unique queue index prevent duplicate admitted jobs. Session advisory locks and attempt fencing prevent stale claims from committing a new result after recovery. Status queries, report history and notification read receipts are bank-scoped. Machine status queries require read scope and explicit follow-ups require investigate scope. Failure text is limited to safe codes. Worker processing runs the deterministic modules and, when a hosted provider is configured and bank-authorized, sends only the narrow `meridian-hosted-extractive-v2` projection (never policy text, beneficiary age, or watchlist entries) using provider settings passed to `worker` in `docker-compose.banks.yml`. In mock mode (`LLM_PROVIDER=mock`), no external model call is made.


## V1.1 controls and remaining pilot gates

Administrative writes require separate bank-approved grants in the directory (`manage_credentials`, `manage_connectors`, `manage_rules`, `manage_policies`). The Investigator role continues to access ordinary cases. Verified synthetic administrators for the marked demo receive an explicit one-time bootstrap; maintenance can revoke their entitlement immediately. No four-eyes/dual-control approval exists yet (pilot requirement). Template approvals and connector tests are audited alongside configuration/policy changes (before/after values or SHA-256 hashes, no secrets); directory activity `details` are returned only to entitled admins.

Machine credentials expire (30 days default, 1–90 days enforced server-side in `issue()`), remain hashed, record optional `label` (max 120 chars) and throttled `last_used_at` (updated at most once per 60s), and support bounded `overlap_minutes` (default `0`, max `60`, never extending the old expiry; `revoke()` immediately invalidates overlapping tokens). Deactivating a creator employee leaves active integration credentials working and prints a rotate/revoke warning in `scripts/bank-identity.py`; deactivating an integration identity rejects its token immediately (`401`). The worker fails queued jobs terminally (`AUTHORIZING_IDENTITY_INACTIVE` plus notification) if the submitting or `authorized_by` identity is inactive or unverified, while credential rotation or expiry alone does not abort accepted jobs.

PostgreSQL fixed-window rate counters (fail-closed `503 DATABASE_ERROR` on storage failure; client-supplied IP headers untrusted) enforce: per-email-hash `login-email` (10/min, consumed before `scrypt`, identical `429` for known/unknown emails, reset on successful login, failures/lockouts audited via `email_sha256` without secrets), shared NAT IP ceilings (`auth`: 600/min excluding `/auth/logout`; `http`: 3000/min), employee (240/min), integration (120/min by `identity_id`), upload (12/min, max 25 unconfirmed staged batches per bank), `import-validate` (12/min), `import-confirm` (12/min), `policy-upload` (6/min), `connector-test` (12/min), and `hosted-ai` (50/day per bank). Every API `POST` route and Next.js gateway `POST` route enforces streaming body caps (7 MiB `/imports/upload`, 5 MiB `/v1/`, 512 KiB `/settings/policies`, 64 KiB all others). Uvicorn runs with `--no-proxy-headers` by default (`Dockerfile`, `scripts/verify-integration-browser.sh`); deployments behind a trusted reverse proxy must explicitly configure `--proxy-headers --forwarded-allow-ips=<CIDR>`. Known H06 limitations: targeted 5-failure account lockout can still temporarily lock out a known account, fixed windows permit up to 2× burst across boundaries, and the single-host SQLite `Quota` (`src/meridian/copilot/quota.py`) is not distributed across hosts.

The tenant must be explicitly classified synthetic and hosted provider authorization must be granted before bank-mode model transmission. Both API and worker enforce the hosted gate. The deterministic report remains available upon advisory denial or failure.

`MERIDIAN_CONNECTOR_KEYS` defines distinct bank key rings (active first). `docker-compose.banks.yml` now explicitly clears `MERIDIAN_CONNECTOR_KEY` (both live demo banks' stored ciphertexts decrypt solely with `MERIDIAN_CONNECTOR_KEYS`). Bank mode validates `DIRECTORY_DATABASE_URL`, `BANK_DATABASE_URLS`, and `MERIDIAN_CONNECTOR_KEYS` at API and worker startup without printing secret values (`MERIDIAN_MFA_KEY` is no longer required after post-V1.1 MFA removal). OIDC endpoints apply the same DNS/IP SSRF guard as bank connectors (rejecting private, link-local, metadata, and loopback targets outside `MERIDIAN_OIDC_LOCAL_TEST=1`). `harden_legacy_db_connect()` revokes `PUBLIC CONNECT` on `meridian_db` while preserving `meridian_app` and `meridian_loader`.

**Documented H08 demo boundaries and production requirements:**
- **Database TLS:** Local Compose Postgres runs with `ssl=off` and `listen_addresses=*` on a loopback-published port (`127.0.0.1:5432`). Production requires TLS-enabled Postgres (`ssl=on`, valid CA/server cert, `sslmode=verify-full` in all DSNs) and private network segmentation.
- **Secret rotation:** `MERIDIAN_CONNECTOR_KEYS` supports zero-downtime `MultiFernet` ring rotation (prepend new key, re-save unchanged connectors to rewrap, remove old key). `MERIDIAN_SESSION_KEY` is a single 32-byte hex key (rotating invalidates active browser cookies immediately); DB role passwords require coordinated `ALTER ROLE` and service restart. (`MERIDIAN_MFA_KEY` is unused after post-V1.1 MFA removal.) Managed KMS/vault and automated rotation remain external pilot requirements.
- **Shared app/worker compromise boundary:** Both `app` and `worker` share `.env.banks` (all bank DSNs, `MERIDIAN_MFA_KEY`, and `MERIDIAN_CONNECTOR_KEYS`), and `worker`/`bank-api-a`/`bank-api-b` share `app`'s network namespace. Compromise of `app` or `worker` exposes all configured banks. Separate service principals, workloads, and clusters are external pilot requirements.
- **Default development passwords:** `docker-compose.yml` falls back to hardcoded local defaults (`meridian_pass`, `meridian_app_pass`, `meridian_loader_pass`) when env vars are unset. Never deploy without overriding every password from a secret manager (and keep `MERIDIAN_DB_PASSWORD` out of runtime workloads).

The marked demo's shared app/worker environment is still a single trust boundary and does not establish production service isolation. See [remediation verification and limitations](V1_1_REMEDIATION.md) for remaining vault, network, data lifecycle, restore and independent security requirements. `scripts/demo-retention.py` defaults to dry-run and limits cleanup to transient expired/abandoned artifacts. Historical evidence and audit records are excluded.
