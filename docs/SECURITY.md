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

Case search uses a read-only POST to keep the name in the request body. The gateway requires the configured Origin and encrypted session. FastAPI filters analyst assignments before pagination. Hidden and absent cases both produce empty matches. The response is private and uncached.

The [route permissions](../src/meridian/identity/access.py) and [decision checks](../src/meridian/review/decisions.py) control access.

| Role | Report, draft and audit | Intake and investigation | Decisions subject to state and evidence checks |
|---|---|---|---|
| analyst | Assigned cases | Investigate assigned cases | Approve, reject or escalate eligible assigned cases. Request more information in OPEN or IN_REVIEW |
| senior_analyst | All | Create and investigate | Approve, reject or escalate eligible cases |
| compliance_manager | All | Neither | Approve or reject escalated cases only |
| admin | All | Neither | None |

Enforced server-side on every case-mutating endpoint; the UI hiding a control is not a substitute for server-side enforcement.

**Implementation status:** Task 20 (ADR-0007) implemented a DEMO grade authentication model using opaque bearer tokens (server-side SHA-256 hash storage in `api_tokens`). The acting user is derived from the validated token on all protected case routes (`POST /cases`, `POST /cases/search`, `POST /cases/{id}/investigate`, `GET /cases/{id}/report`, `POST /cases/{id}/decision`, `GET /cases/{id}/audit-trail`, and `GET /cases/{case_id}/investigations/{run_id}/copilot-draft`). Case visibility rules (e.g., 404 Not Found for unassigned analysts) are enforced server-side.

**Explicit Limitations:** This is not production IAM. There is no login rate limiting, no account lockout, no refresh token rotation, and no TLS applied locally. The `/health` endpoint remains unauthenticated and uses only the application database role.


Phase B identity controls:
- Runtime uses only `APP_DATABASE_URL`; it has SELECT-only access to `users` and
  `api_tokens`. `DATABASE_URL` is migration-only; API startup does not require it.
- Provision/revoke/deactivate with `PYTHONPATH=src uv run --frozen --no-sync python
  -m meridian.identity.cli` using an explicitly exported `MAINTENANCE_DATABASE_URL`.
  Subcommands: `issue EMAIL --ttl HOURS`, `revoke TOKEN_ID`, `revoke-all EMAIL`,
  `deactivate EMAIL`. Supply privileged credentials through the local environment,
  never chat, source code or a runtime container. Issuance displays the bearer
  secret once; use a private terminal. Maximum TTL is 168 hours.
- Issuance, revocation and deactivation record atomic audit events without token
  secrets, hashes, labels or email addresses. The authenticated maintenance actor
  is the database session principal; this does not identify an individual human
  sharing that database credential.
- `users.is_active` defaults true for existing identities. Deactivation atomically
  revokes tokens, rejects subsequent issuance and denies verification. Issuance
  serializes against deactivation on the user row. No self-service reactivation
  or new assignment workflow is introduced; ADR-0007's assignment deferral stays.
- Case and decision bodies reject extra fields, including supplied actor identity.
  Human decisions retain their existing RBAC and atomic case-update/audit behavior.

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

[ADR-0013](decisions/0013-investigation-workspace.md) extends the browser rules in ADR-0007. Enter the token only on the local sign-in page. The client clears the field and submits it once in an Authorization header. Never store the bearer in browser storage, URLs, logs, public environment variables, fixtures or bundles. Exclude login from screenshots, traces and network recordings.

- **Secrets.** Generate a separate 32-byte key using `openssl rand -hex 32`. Only the frontend server receives MERIDIAN_SESSION_KEY. Only the app receives LLM_API_KEY. Keep private configuration out of Git and both image contexts. Do not share resolved Compose configuration.
- **Cookie.** The [gateway](../frontend/src/lib/gateway.ts) uses an encrypted, host-only HttpOnly session cookie scoped to /api, SameSite Strict, Secure outside local HTTP loopback. The encrypted content expires in 30 minutes. Use the exact MERIDIAN_WEB_ORIGIN, including the port. The default is http://127.0.0.1:3000. Do not expose this local stack publicly.
- **Request checks.** Writes require the configured Origin. The server limits methods and destinations, validates IDs, rejects redirects and disables caching. Backend checks still run on each request. A hidden button supplies no authorization.
- **Sign-out.** Clearing the cookie drops local access. The backend token remains valid until expiry, revocation or deactivation. For suspected compromise, revoke the token using its ID and rotate any exposed session key. A stolen cookie remains replayable until invalidated. Same-origin script execution and privileged host access are outside this protection.
- **Sensitive output.** Treat technical details as sensitive synthetic records. Display safe status guidance and X-Request-ID. Never attach cookies, Authorization headers, secrets or raw request dumps to issue reports.
