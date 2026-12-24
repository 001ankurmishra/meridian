# Database / Data Model — Project Meridian

## Two-bank demo direction

Provision separate bank databases with a common migration history and a central membership directory. Store bank-scoped external IDs, mapping versions, evidence coverage, configuration versions and job state. See the [project result and agreed scope](RESULT.MD) and [prioritized tasks](IMPLEMENTATION_TASKS.md). This section governs future demo work where earlier design notes differ.

**Read every coding session?** Yes, for any change touching data.

**Status of this document:** Describes the implemented PostgreSQL schema through Alembic migration `b709c1202222`. Keep this file in sync with migrations — divergence is a documentation defect (`CLAUDE.md` §9).

---

## Central directory schema (T03/T04)

The directory lives in `meridian_demo_directory`, separately from each
bank's Alembic-managed schema. The maintenance provisioner creates its tables
repeatably. They contain no customer, transaction, investigation or policy rows.

| Table | Primary key and important fields |
|---|---|
| banks | bank_id; display_name; unique database_name |
| bank_memberships | identity_id UUID; bank_id FK; unique email/identity label; kind employee/integration; is_verified; is_active |
| identity_sessions | session_id UUID; identity_id FK; unique token_hash; expires_at; revoked_at |
| employee_credentials | identity_id FK/PK; salted password hash; deprecated unused `mfa_secret`/`mfa_counter` columns (kept after post-V1.1 MFA removal; runtime `UPDATE` revoked); invite hash/expiry; enrolled; failures; locked_until |
| oidc_subjects | issuer + subject PK; identity_id FK |
| oidc_attempts | state_hash PK; bank_id FK; nonce; PKCE verifier; expires_at |
| identity_audit_events | event_id UUID; identity_id; action; actor_id; occurred_at; append-only runtime grant |

Credentials and opaque session hashes are separate from bank-local users.
The directory runtime can read these tables and make limited authentication
updates. Maintenance alone can add bank memberships and provider subject
bindings or deactivate employees. Bank scoped runtime roles cannot connect to
the directory or the other bank. Each bank uses the same migration history
and maintains its own investigation/evidence/audit rows.

## 1. Design Principles

- **PostgreSQL only** for the MVP/Phase 2 — structured data, graph edges (adjacency-list tables), and vector embeddings (pgvector) live within each bank-specific database in the local PostgreSQL cluster. See ADR-0002.
- **Source vs. derived vs. AI-generated vs. human-generated data is explicit** — see §3. AI-generated data never overwrites authoritative source records.
- **Every table has provenance** — `created_at`, `created_by` (system/agent/human identifier), and where relevant `source` (e.g., "AMLSim import", "synthetic generator v1", "TransactionAgent run #123").
- **Soft deletion** is used for anything with compliance/audit relevance (cases, evidence, findings, documents); hard deletes are reserved for genuinely transient data (e.g., cache-like tables, if any).
- Not every entity brainstormed in the original brief is included — entities without a clear MVP or near-term Phase-2 use are deferred (see §6).

---

## 2. Entity Overview

```
customers ──< accounts ──< transactions >── counterparties (self-referential via accounts/entities)
customers ──< beneficiaries
accounts, customers, beneficiaries, devices ──< entities (unified entity view) ──< graph_relationships
alerts ──< cases ──< investigation_runs ──< agent_runs
investigation_runs ──< evidence ──< findings ──< recommendations
documents ──< document_chunks (RAG corpus)
investigation_runs, agent_runs, cases, review decisions ──< audit_events (append-only)
risk_signals references transactions/customers/investigation_runs
users identify employees for bank-local audit and Investigator access
```

---

## 3. Data Provenance Categories

| Category | Examples | Mutability Rule |
|---|---|---|
| **Source data** | `customers`, `accounts`, `transactions`, `beneficiaries` (loaded from AMLSim/PaySim/synthetic generator) | Immutable after import except through a documented, audited correction process. Never overwritten by AI output. |
| **Derived data** | `risk_signals`, computed aggregates used in findings | Recomputable from source data; versioned by `investigation_run`/model version. |
| **AI-generated data** | `findings`, `recommendations`, draft report text, agent-produced `evidence` links | Always attributed to an `agent_run`; never promoted to source-data status; always subject to human review before being treated as case-affecting. |
| **Human-generated data** | `case_notes`, review decisions, manual evidence annotations | Authoritative for case disposition; only humans can change case status. |

---

## 4. Core Tables (MVP + Phase 2 scope)

### 4.1 `customers`
| Column | Type | Notes |
|---|---|---|
| `customer_id` | UUID PK | |
| `full_name` | text | synthetic |
| `date_of_birth` | date | synthetic |
| `kyc_risk_rating` | text | enum: LOW/MEDIUM/HIGH; source data |
| `onboarded_at` | timestamptz | |
| `source` | text | e.g. "amlsim_import_v1" |
| `created_at` | timestamptz | |
| `is_synthetic` | boolean NOT NULL DEFAULT true | **must always be true in this project** — see `docs/DATA_AND_DATASET_STRATEGY.md` |

### 4.2 `accounts`
| Column | Type | Notes |
|---|---|---|
| `account_id` | UUID PK | |
| `customer_id` | UUID FK → customers | |
| `account_type` | text | savings/current/etc. |
| `opened_at` | timestamptz | |
| `status` | text | active/closed/frozen — **frozen only settable via human-approved workflow, never directly by an agent** |
| `created_at` | timestamptz | |

Index: `(customer_id)`.

### 4.3 `transactions`
| Column | Type | Notes |
|---|---|---|
| `transaction_id` | UUID PK | |
| `source_account_id` | UUID FK → accounts, nullable | |
| `destination_account_id` | UUID FK → accounts, nullable | |
| `amount` | numeric(18,2) | |
| `currency` | text, nullable | No DB default (worked-example and test data use `INR`). F3 requires a non-blank value on every row it compares; otherwise the amount-deviation result is Unknown. |
| `transaction_type` | text | transfer/payment/etc. |
| `occurred_at` | timestamptz | |
| `counterparty_external_ref` | text, nullable | for transactions leaving the synthetic universe |
| `source` | text | dataset origin (AMLSim/PaySim/synthetic-generator) |
| `created_at` | timestamptz | |

Indexes: `(source_account_id, occurred_at)`, `(destination_account_id, occurred_at)`.

### 4.4 `beneficiaries`
| Column | Type | Notes |
|---|---|---|
| `beneficiary_id` | UUID PK | |
| `customer_id` | UUID FK → customers | |
| `account_id` | UUID FK → accounts, nullable | beneficiary's own account if internal |
| `added_at` | timestamptz | used for "newly created beneficiary" signal |
| `created_at` | timestamptz | |

### 4.5 `entities`
Unified view/table over customers, accounts, beneficiaries, devices, merchants — used as graph nodes.
| Column | Type | Notes |
|---|---|---|
| `entity_id` | UUID PK | |
| `entity_type` | text | customer/account/beneficiary/device/merchant |
| `reference_id` | UUID | FK to the underlying specific table (polymorphic; enforced in application layer, not DB FK, per Postgres polymorphic-association limitations — **ASSUMPTION**: acceptable tradeoff at this scale; revisit if integrity issues arise) |
| `created_at` | timestamptz | |

### 4.6 `graph_relationships`
| Column | Type | Notes |
|---|---|---|
| `relationship_id` | UUID PK | |
| `source_entity_id` | UUID FK → entities | |
| `target_entity_id` | UUID FK → entities | |
| `relationship_type` | text | transfer/shared_device/shared_address/ownership/etc. |
| `weight` | numeric, nullable | e.g. transaction amount or count for transfer edges |
| `first_observed_at` | timestamptz | |
| `last_observed_at` | timestamptz | |
| `created_at` | timestamptz | |

Indexes: `(source_entity_id)`, `(target_entity_id)`, `(relationship_type)`.

### 4.7 `devices` (Phase 2)
Deferred until entity-resolution / shared-device signals are implemented (`docs/ROADMAP.md` Phase 2). **PROPOSAL**, not in MVP.

### 4.8 `alerts`
| Column | Type | Notes |
|---|---|---|
| `alert_id` | UUID PK | |
| `customer_id` | UUID FK → customers | |
| `transaction_id` | UUID FK → transactions, nullable | primary triggering transaction, if any |
| `alert_type` | text | e.g. large_transaction, new_beneficiary, rapid_movement |
| `alert_reasons` | jsonb | list of reason codes, source-system generated |
| `raised_at` | timestamptz | |
| `source_system` | text | "synthetic-monitoring-generator" for this project |
| `created_at` | timestamptz | |

### 4.9 `cases`
| Column | Type | Notes |
|---|---|---|
| `case_id` | UUID PK | |
| `alert_id` | UUID FK → alerts | |
| `status` | text | OPEN / IN_REVIEW / ESCALATED / CLOSED_APPROVED / CLOSED_REJECTED / CLOSED_MORE_INFO |
| `assigned_analyst_id` | UUID FK → users, nullable | historical assignment reference; current bank visibility and review actions are independent of assignment |
| `opened_at` | timestamptz | |
| `closed_at` | timestamptz, nullable | represents the current review/decision-cycle closure timestamp; cleared if re-opened/escalated |
| `deleted_at` | timestamptz, nullable | soft delete |
| `created_at` | timestamptz | |

### 4.10 `investigation_runs`
| Column | Type | Notes |
|---|---|---|
| `investigation_run_id` | UUID PK | |
| `case_id` | UUID FK → cases | |
| `status` | text | IN_PROGRESS / COMPLETE / INCOMPLETE_INSUFFICIENT_EVIDENCE / FAILED |
| `started_at` | timestamptz | |
| `completed_at` | timestamptz, nullable | |
| `created_at` | timestamptz | |

No orchestrator version column is documented because no migration or code uses one; revisit only with a concrete reproducibility requirement.

### 4.11 `agent_runs`
| Column | Type | Notes |
|---|---|---|
| `agent_run_id` | UUID PK | |
| `investigation_run_id` | UUID FK → investigation_runs | |
| `agent_name` | text | e.g. TransactionAgent |
| `tool_calls` | jsonb | structured record of tool invocations (see `docs/OBSERVABILITY_AND_AUDIT.md`) |
| `status` | text | SUCCESS / FAILED / PARTIAL |
| `model_identifier` | text, nullable | LLM/model used, if any |
| `prompt_version`| text, nullable | |
| `started_at` | timestamptz | |
| `completed_at` | timestamptz, nullable | |
| `error` | text, nullable | |

meridian_app has SELECT, INSERT only on this table; UPDATE/DELETE are not granted (append-only, enforced via DB grants).

### 4.12 `evidence`
| Column | Type | Notes |
|---|---|---|
| `evidence_id` | UUID PK | |
| `investigation_run_id` | UUID FK → investigation_runs | |
| `evidence_type` | text | Implemented values (constants in meridian.evidence.evidence): alerted_transaction, amount_deviation_input_transaction, velocity_input_transaction, beneficiary_age_input_beneficiary, DOCUMENT_REFERENCE (policy chunk), graph_cycle_relationship, graph_chain_relationship, screened_customer (customer-reference pointer), watchlist_entry. |
| `reference_table` | text | which source table this points to |
| `reference_id` | UUID | polymorphic reference (application-enforced) |
| `produced_by_agent_run_id` | UUID FK → agent_runs | |
| `created_at` | timestamptz | |

### 4.13 `findings`
| Column | Type | Notes |
|---|---|---|
| `finding_id` | UUID PK | |
| `investigation_run_id` | UUID FK → investigation_runs | |
| `observed_fact` | text | |
| `derived_signal` | text, nullable | |
| `interpretation` | text, nullable | |
| `evidence_ids` | UUID[] | must be non-empty for the finding to be included in a report — enforced in application logic |
| `confidence` | text | LOW/MEDIUM/HIGH, methodology documented in `docs/EVALUATION.md` |
| `created_at` | timestamptz | |

### 4.14 `recommendations`

In the MVP, recommendations are authored deterministically by the F2 authoring step, one per INVESTIGATIVE finding, from a fixed human-review-directed template, in the same transaction as evidence and findings; REFERENCE (policy) findings produce none; no LLM is used; PROTOTYPE. The example text "Escalate case for enhanced human review" in the table below is illustrative only and is not what the MVP authors.

| Column | Type | Notes |
|---|---|---|
| `recommendation_id` | UUID PK | |
| `investigation_run_id` | UUID FK → investigation_runs | |
| `text` | text | e.g. "Escalate case for enhanced human review" |
| `based_on_finding_ids` | UUID[] | |
| `created_at` | timestamptz | |

### 4.15 `policies` / `documents` / `document_chunks`
| `documents` | Notes |
|---|---|
| `document_id` UUID PK | |
| `title` text | |
| `document_type` text | internal_policy / regulatory_guidance |
| `version` text | |
| `source_url_or_ref` text, nullable | |
| `is_synthetic` boolean | if using synthetic policy text |
| `created_at` timestamptz | |

| `document_chunks` | Notes |
|---|---|
| `chunk_id` UUID PK | |
| `document_id` UUID FK → documents | |
| `chunk_text` text | |
| `chunk_index` int | position within document |
| `embedding` vector(384) | pgvector column, dimension 384 (BAAI/bge-small-en-v1.5) per ADR-0004 |
| `created_at` timestamptz | |

*Policy provenance, canonical SHA-256 framing, and read-only database verifier contract: see [SOURCE_APPROVAL_REGISTRY.md](SOURCE_APPROVAL_REGISTRY.md).*

### 4.16 `risk_signals`
**Status:** Implemented (F10). Currently writes `amount_deviation`, `transaction_velocity`, `beneficiary_age`, `graph_cycle_length`, and `graph_outbound_chain_depth`. Provenance is limited to `investigation_run_id` + `customer_id` + `transaction_id` + `created_at` — there is no `created_by` or `agent_runs` linkage for this MVP.

| Column | Type | Notes |
|---|---|---|
| `risk_signal_id` | UUID PK | |
| `investigation_run_id` | UUID FK → investigation_runs, nullable | nullable to allow standalone batch scoring |
| `customer_id` | UUID FK → customers | |
| `transaction_id` | UUID FK → transactions, nullable | |
| `signal_type` | text | amount_deviation / transaction_velocity / beneficiary_age / graph_cycle_length / graph_outbound_chain_depth |
| `value` | numeric, nullable | raw computed value |
| `model_version` | text, nullable | for ML-derived signals |
| `methodology` | text | PROTOTYPE / EXPERIMENTALLY_CALIBRATED / PRODUCTION_APPROVED (see `docs/EVALUATION.md`) |
| `created_at` | timestamptz | |

### 4.17 `audit_events` (append-only)
| Column | Type | Notes |
|---|---|---|
| `audit_event_id` | UUID PK | |
| `case_id` | UUID FK → cases, nullable | |
| `investigation_run_id` | UUID FK → investigation_runs, nullable | |
| `actor_type` | text | agent/human/system |
| `actor_id` | text | agent name or user ID |
| `action` | text | |
| `input_summary` | jsonb | redacted per `docs/SECURITY.md` |
| `output_summary` | jsonb | redacted per `docs/SECURITY.md` |
| `occurred_at` | timestamptz | |

No `UPDATE`/`DELETE` permitted on this table at the application-role level; enforced via DB grants in migration `6a92f1f7c7e8`.

### 4.18 `users` (bank-local employees)
| `users` | Notes |
|---|---|
| `user_id` UUID PK | |
| `email` text | |
| `role` text | investigator (CHECK constraint) |
| `legacy_role` text, nullable | Previous app role retained by migration for provenance |
| `is_active` boolean NOT NULL DEFAULT true | Deactivation denies token issuance and verification |
| `created_at` timestamptz | |

The runtime application role has SELECT-only access to `users` and `api_tokens`;
identity mutations require the privileged maintenance connection. Lifecycle audit
events have null `case_id` and identify the authenticated database principal.

All active verified investigators within the bank share cases. The historical assignment FK remains for data compatibility; permission checks no longer use it. Migration preserves existing case, evidence and audit IDs.

### 4.19 `api_tokens`
| Column | Type | Notes |
|---|---|---|
| `token_id` | UUID PK | |
| `user_id` | UUID FK → users | `NO ACTION` on delete |
| `token_hash` | bytea | 32-byte SHA-256 hash |
| `created_at` | timestamptz | |
| `expires_at` | timestamptz | must be > created_at |
| `revoked_at` | timestamptz, nullable | |
| `label` | text, nullable | |

Constraints: `token_hash` must be exactly 32 bytes (enforced via CHECK). `token_hash` is UNIQUE. `app_role` has `SELECT` only; `INSERT`/`UPDATE`/`DELETE` are revoked.

### 4.20 `watchlist_entries`
**Status:** Implemented (migration `4573f3e20e1c`, ADR-0008 D5). Synthetic-only listed names for F11 deterministic candidate generation.

| Column | Type | Notes |
|---|---|---|
| `entry_id` | UUID PK | Deterministic `uuid5` derived from natural key |
| `watchlist_name` | text | Pinned watchlist identifier (NOT NULL) |
| `watchlist_version` | text | Pinned watchlist version string (NOT NULL) |
| `subject_key` | text | Grouping key for subject entity (NOT NULL) |
| `name_type` | text | CHECK in (`primary`, `alias`) |
| `listed_name` | text | CHECK non-blank: `length(trim(listed_name)) > 0` |
| `date_of_birth` | date, nullable | Attribute for candidate comparison |
| `is_synthetic` | boolean | CHECK `is_synthetic = true` |
| `source` | text | Origin dataset string (NOT NULL) |
| `created_at` | timestamptz | NOT NULL DEFAULT `now()` |

Constraints:
- Primary Key: `watchlist_entries_pkey` on `(entry_id)`.
- Unique Natural Key: `uq_watchlist_entries_natural_key` on `(watchlist_name, watchlist_version, subject_key, name_type, listed_name)`.
- Check constraints: `ck_watchlist_entries_is_synthetic`, `ck_watchlist_entries_listed_name_non_blank`, `ck_watchlist_entries_name_type`.
- Indexes: `ix_watchlist_entries_name_version` on `(watchlist_name, watchlist_version)`.
- Triggers: none.

Role Privileges:
- `app_role`: `SELECT` only; `INSERT`, `UPDATE`, `DELETE`, and `TRUNCATE` revoked.
- `loader_role`: `SELECT` and `INSERT` only; `UPDATE`, `DELETE`, and `TRUNCATE` revoked.

Deterministic ID Definition:
`entry_id` is a deterministic RFC 4122 namespace UUID (uuid5 using `NAMESPACE_OID`) generated from:
`f"{watchlist_name}:{watchlist_version}:{subject_key}:{name_type}:{listed_name}"`.

Version Immutability:
Enforced via privileged loader validation and database role permissions, not database triggers or a versions table. The privileged loader validates entire version structures prior to insert. An identical reload is an idempotent no-op returning `already_existed=True`; conflicting data under an existing version raises `WatchlistVersionConflict`.

Integration Note:
The companion table `screening_results` (ADR-0008 D7) is implemented and wired (migration code `e82f1b4a9c3d` committed; Task 24); see §4.21.

### 4.21 `screening_results`
**Status:** Implemented and wired (migration code `e82f1b4a9c3d` committed; ADR-0008 D7). Stores authoritative deterministic F11 sanctions and watchlist candidate screening outcomes per investigation run.

| Column | Type | Notes |
|---|---|---|
| `screening_result_id` | UUID PK | Result row identifier |
| `investigation_run_id` | UUID FK → investigation_runs | NOT NULL, UNIQUE (1 result per investigation run) |
| `agent_run_id` | UUID FK → agent_runs | NOT NULL, UNIQUE (1 result per agent run) |
| `customer_id` | UUID FK → customers | NOT NULL, screened customer |
| `outcome` | text | NOT NULL, CHECK in (`CANDIDATE_MATCHES_FOUND`, `NO_CANDIDATE_MATCH`, `NOT_PERFORMED`) |
| `reason_code` | text, nullable | CHECK: non-NULL iff outcome is `NOT_PERFORMED` |
| `candidate_count` | integer | NOT NULL, CHECK: >= 0 and (> 0 iff `CANDIDATE_MATCHES_FOUND`) |
| `watchlist_name` | text | Pinned watchlist identifier (NOT NULL) |
| `watchlist_version` | text | Pinned watchlist version string (NOT NULL) |
| `matching_rule_id` | text | Matching rule identifier (NOT NULL) |
| `normalization_version` | text | Normalization version string (NOT NULL) |
| `created_at` | timestamptz | NOT NULL DEFAULT `now()` |

Constraints:
- Primary Key: `screening_results_pkey` on `(screening_result_id)`.
- Foreign Keys:
  - `fk_screening_results_investigation_run_id` → `investigation_runs.investigation_run_id`
  - `fk_screening_results_agent_run_id` → `agent_runs.agent_run_id`
  - `fk_screening_results_customer_id` → `customers.customer_id`
- Unique Constraints:
  - `uq_screening_results_investigation_run_id` on `(investigation_run_id)`
  - `uq_screening_results_agent_run_id` on `(agent_run_id)`
- Check Constraints:
  - `chk_screening_results_outcome`: `outcome IN ('CANDIDATE_MATCHES_FOUND', 'NO_CANDIDATE_MATCH', 'NOT_PERFORMED')`
  - `chk_screening_results_reason_code`: `reason_code` is NOT NULL if and only if `outcome = 'NOT_PERFORMED'`, and must be in (`CUSTOMER_NAME_MISSING`, `CUSTOMER_NAME_EMPTY_AFTER_NORMALIZATION`, `WATCHLIST_VERSION_NOT_LOADED`). If `outcome != 'NOT_PERFORMED'`, `reason_code` must be NULL.
  - `chk_screening_results_candidate_count`: `candidate_count >= 0`, and `candidate_count > 0` if and only if `outcome = 'CANDIDATE_MATCHES_FOUND'`.

Role Privileges:
- `meridian_app`: `SELECT` and `INSERT` only (append-only); `UPDATE` and `DELETE` revoked.

Authoritative Outcome & Invariants:
- The `outcome` value in `screening_results` is the authoritative F11 domain outcome under ADR-0008 D7. F11 screening state must be read from this table when a result exists, not inferred from `agent_runs`, evidence presence/absence, findings text, or report prose.
- `agent_runs.status` describes agent execution status (`SUCCESS`, `FAILED`, `PARTIAL`). `screening_results.outcome` describes the domain outcome.
- Technical failures (e.g. database errors, watchlist integrity errors, normalization version mismatches) produce no `screening_results` row; technical failures record `status = 'FAILED'` with an approved reason code in `agent_runs.error`.
- Full cross-check consistency is enforced in report classification (Stage 2b, ADR-0008 D10): if `candidate_count` does not equal the count of authored candidate findings, the report overrides to `"Inconsistent screening record. Not determined."`
- `get_case_audit_trail()` includes `screening_results` (Stage 2b, ADR-0008 D8/D10); F11 outcomes are exposed in the case audit trail.

---

### 4.22 Bank-local intake and mapping (T05/T06)

Migration [a528ad130205](../alembic/versions/a528ad130205_common_intake.py)
follows f31a6cfc2204 in the common Alembic history. It adds four bank-local
tables. The central directory schema is unchanged.

| Table | Important fields and constraints |
|---|---|
| intake_records | PK (kind, external_id); unique (kind, internal_id UUID); canonical JSONB, missing JSONB array, first_source, imported_at timestamptz. The kind selects the corresponding existing financial table. |
| intake_batches | batch_id UUID PK; employee_id FK users; source filename/reference, format, SHA-256 digest, headers and staged rows JSONB; selected kind, mapping and name; validation JSONB with review receipt; template_id FK; summary JSONB, created_at, completed_at. |
| intake_occurrences | PK (batch_id, row_number); FK batch_id and composite FK (kind, external_id) to intake_records; raw JSONB containing the original source row including unmapped columns. |
| intake_templates | template_id UUID PK; name, format, kind, version; unique (name, format, kind, version); headers and mapping JSONB (canonical field to source column); confirmed_by FK users; created_at and updated_at. Each changed mapping is a new immutable version. |

Intake records and occurrences are append-only by runtime grants. The app can
insert and update batches, and insert and read immutable mapping versions.
Successful batches clear the staging row array after recording each source
occurrence. Canonical records, captured missing fields and the original
row/filename/digest remain traceable after normalization and on replay.
Unconfirmed batches remain staged and are private to their uploader.
Completed import history and templates are shared within the bank.

The existing tables remain canonical. Financial values use numeric(18,2)
and Python Decimal without silent rounding. Customer/account links and
alert customer links require prior mapped records. Transaction account links
and alert transaction links can be null with explicit recorded gaps.
Conflicting canonical values for an existing external ID are rejected.
The case and new alert are committed in the same transaction as the
external mapping; one imported alert reference resolves to a single case.
Existing T02 demo fixture references are registered using their existing UUIDs.

The scoped runtime role has EXECUTE on the fixed
insert_intake_source(text, uuid, jsonb) security-definer function, with PUBLIC
execute revoked and a fixed search path. It inserts only into customers,
accounts, transactions and their deterministically derived graph rows.
Direct source-table INSERT/UPDATE/DELETE grants remain unchanged. The
existing alert and case tables use their established INSERT grants.

## 5. Denormalization Notes

`entities` intentionally denormalizes a lightweight pointer table over `customers`/`accounts`/`beneficiaries`/`devices` so `graph_relationships` has a single node type to reference rather than a polymorphic mess spread across multiple relationship tables. This trades some referential-integrity strictness (application-enforced FK rather than DB-enforced) for a materially simpler graph query surface. **ASSUMPTION**: acceptable given synthetic-data integrity is fully controlled by our own generators.

---

## 6. Entities Considered and Deferred

The original brief's entity brainstorm included `addresses` and generic `documents` beyond policy documents. Deferred for MVP:
- `addresses` as a first-class table — folded into `entities`/`graph_relationships` metadata for now; promote to a full table only if address-sharing detection becomes a concrete Phase-2 feature.
- `devices` — Phase 2, once device-sharing signals are actually built.

Not deferred arbitrarily — each has a named trigger condition for when it should be added (see above), avoiding both "include everything" and "guess what's needed later" anti-patterns.

---

## 7. Retention & Redaction

See `docs/SECURITY.md` §"Data Retention & Redaction" for the authoritative policy. Summary: `audit_events.input_summary`/`output_summary` must not contain full raw PII fields (e.g., full account numbers) — redact/truncate at write time.

---

## 8. Related Documents

`docs/ARCHITECTURE.md` (which module owns which table), `docs/SECURITY.md` (authorization + redaction), `docs/DATA_AND_DATASET_STRATEGY.md` (how these tables get populated), `docs/DECISIONS.md` ADR-0002 (why PostgreSQL over a separate graph DB).

## T07/T08 integration and retrieval additions

At T08 the bank migration head was `b709c1202210`. The directory provisioner creates `integration_credentials` separately from Alembic. It stores `credential_id` (UUID), `identity_id` (verified integration membership FK), `created_by` (authorizing employee membership FK), unique SHA-256 `token_hash`, `scopes`, `created_at` and `revoked_at`. Directory audit events record issuance, rotation and revocation with the employee actor.

| Migration | Bank-local changes |
|---|---|
| b709c1202208 | `intake_batches.integration_id`; `bank_connector` (single configuration row, encrypted secret, configuring employee); `investigation_coverage` (run FK and immutable terminal JSON coverage); restricted `reconcile_intake_links()` function |
| b709c1202209 | `investigation_runs.supersedes_run_id` self-FK for intentional follow-up lineage |
| b709c1202210 | Nullable customer relationships on alerts and accounts for pending API/retrieved records; restricted `reconcile_intake_customers()` function |

The bank application role has SELECT/INSERT privileges for coverage and SELECT/INSERT/UPDATE for connector settings. The runtime role uses the existing restricted alert/case insert grants and the narrowly scoped SECURITY DEFINER financial-source insert and relationship reconciliation functions. The latter resolve only registry-backed external references; an alert transaction link requires customer ownership. The bank-local intake advisory transaction lock serializes inserts, deduplication and link resolution. The registry's original canonical data and warnings, occurrence rows and existing reports remain traceable, with current relationship state exposed separately. Reconciliation derives graph links from account ownership and transaction links. Downgrading the nullable relationship migration requires resolving pending customer records first, and should be attempted only on disposable data.

Coverage describes the observed customer snapshot, transaction availability/source, requested history interval, sources and counts available before/after, retrieval events, attested coverage and missing intervals, limitations and check outcomes. Each explicit follow-up has its own coverage and evidence, retaining the predecessor's run ID. No global financial identifiers or cross-bank foreign keys are introduced.


## T09/T10 — versioned bank settings and background jobs

All tables are created independently in each bank database. No central bank financial or policy table is introduced.

| Relation | Material columns and constraints |
|---|---|
| `investigation_configurations` | UUID PK, unique positive version, JSONB parameters, created_at, employee_id, active; partial unique index allows one active version. Version 1 is the inherited default. |
| `policy_management` | document_id PK/FK, category, active, creating employee UUID, created_at, immutable ordered chunk hashes. Seeded policies without an activation row are active by default. |
| `investigation_runs` | configuration_id FK, policy_document_ids UUID array, job_id FK, existing supersedes_run_id. Historical pre-T09 runs may have null lineage. |
| `investigation_jobs` | job_id PK, case_id FK, verified bank_id, identity_id, identity_kind, session_id, authorized_by, configuration_id FK, policy_document_ids, status, stage, attempt_count, created/available/started/completed timestamps, failure_code, run_id FK. Partial unique index by case for queued/running jobs. |
| `investigation_job_attempts` | composite PK (job_id, attempt), started/completed timestamps, outcome. |
| `investigation_notifications` | job_id PK/FK, created_at; one per terminal job. |
| `investigation_notification_reads` | (job_id, employee_id) PK, read_at. |

Migrations are `b709c1202211` (configuration/policy metadata), `b709c1202212` (jobs/attempts/notifications/lineage), `b709c1202213` (controlled policy ingestion), and `b709c1202214` (freeze the original default configuration as explicit persisted values). The scoped runtime role may insert version and job records, update only the activation flag of version metadata, and execute `ingest_synthetic_policy` to insert bounded synthetic documents and embeddings. Direct policy document/chunk INSERT, UPDATE and DELETE remain denied. Existing report, source and audit rows survive upgrade. Legacy runs retain their original records without inferred configuration IDs.


## T11 report snapshots and narrative attempts

Migration `b709c1202215` introduces two bank-local append-only tables. The bank runtime has SELECT and INSERT privileges only on both.

| Table | Key | Purpose |
|---|---|---|
| investigation_report_context | investigation_run_id (FK) | JSONB alert, cited transactions and graph relationships, job actor and agent timestamps captured at run completion, with creation time |
| investigation_narratives | investigation_run_id + attempt | JSONB validated result or failure status, model and prompt version, package hash, evidence references, limitations, actor ID and creation time |

The first context is preserved on worker recovery. Only unavailable narratives may acquire another attempt, and prior attempts remain recorded. Report retrieval returns the latest narrative alongside the immutable deterministic report context. Older runs retain their original reports and have no automatic retrospective snapshot.


## V1.1 subject and evidence integrity

`b709c1202216` records a `subject_integrity_issue` with original status and warning on legacy affected investigations. `b709c1202217` records `evidence_integrity_issue` for historical bank reports missing mandatory coverage. `b709c1202218` adds `BEFORE UPDATE OF subject_integrity_issue, evidence_integrity_issue` trigger `trg_investigation_runs_immutable_integrity_issues` (`prevent_integrity_issue_mutation()`) so neither column can be modified or cleared once non-null, including by runtime roles that retain `UPDATE` on `investigation_runs`. Affected current run/job status is incomplete. Findings, original evidence, advisory narrative and historical coverage remain retained. Report context snapshots remain stored in JSONB (`investigation_report_context.details`, no schema migration added in Slice 2; Alembic head remains `b709c1202218`): version 2 captured bank/job, alert subject and direction, published configuration/policy selection, source record identifiers, ingestion timestamps and hashes; version 3 (all bank runs including `job_id IS NULL`) adds `engine_version`, `embedding_model` (`name`, `revision`), `coverage`, relationship timestamps (`first_observed_at`, `last_observed_at`, `created_at`), `policy_citations` (with `chunk_sha256`), `beneficiaries_used` (with `record_sha256`), and `watchlist_entries_used` (with `record_sha256`). `investigation_coverage.coverage` JSONB additionally carries `coverage_status`, `supplementary_warnings`, `graph_as_of`, and `graph_null_time_edges_included`. `b709c1202219` adds `intake_batches.abandoned_at` and partial index `ix_intake_batches_active_staged`. `b709c1202220` adds `intake_correction_proposals`, append-only `intake_record_versions`, `intake_record_heads`, append-only `investigation_frozen_snapshots`, and `SECURITY DEFINER public.apply_record_correction(uuid)`. `b709c1202221` hardens `apply_record_correction(uuid)` so NULL or older `source_effective_at` never replaces a dated head, adds `BEFORE INSERT` guard trigger `trg_intake_correction_proposals_insert_guard` requiring `PENDING` with empty review/applied fields and `moved_head = false`, revokes runtime `INSERT` on `intake_record_versions` and `intake_record_heads`, and adds `SECURITY DEFINER public.register_initial_record_version(text, text, text, text)` (fixed `search_path`, no `PUBLIC` execute, format-checks `p_canonical_sha256`). Snapshot v4 adds `history_window` and version/effective-time provenance in `source_manifest`; snapshot v5 adds `graph_scope` (`reachable_account_ids`, in-scope `TRANSACTED_WITH` edges with timestamps, `pinned_transaction_ids` where `transaction_id = relationship_id`, and `unmapped_relationship_ids` for aggregate/seeded edges such as demo `transfer-edge` with `weight = 2` and `first_observed_at IS NULL`, which corrections never alter). `b709c1202222` adds per-bank `public.worker_heartbeats(worker_id text PRIMARY KEY, bank_id text NOT NULL, last_heartbeat_at timestamptz NOT NULL DEFAULT now(), status text NOT NULL, details jsonb NOT NULL DEFAULT '{}'::jsonb)` with index `ix_worker_heartbeats_bank_last` on `(bank_id, last_heartbeat_at DESC)`. Runtime role grants are least-privilege `SELECT, INSERT, UPDATE` only (no `DELETE`; `PUBLIC` revoked). See [remediation tracker](V1_1_REMEDIATION.md).

The directory provisioner adds bank-local employee `bank_entitlements`, a one-time synthetic `entitlement_bootstrap` marker, `bank_data_governance`, atomic `rate_buckets` and finite `integration_credentials.expires_at`. Audit event `bank_id` and `details` store attribution and change history. Runtime can read entitlements and governance and charge rate counters, while maintenance owns approval and retention.
