# Database / Data Model — Project Meridian

## Two-bank demo direction

Provision separate bank databases with a common migration history and a central membership directory. Store bank-scoped external IDs, mapping versions, evidence coverage, configuration versions and job state. See the [project result and agreed scope](RESULT.MD) and [prioritized tasks](IMPLEMENTATION_TASKS.md). This section governs future demo work where earlier design notes differ.

**Read every coding session?** Yes, for any change touching data.

**Status of this document:** Describes the implemented PostgreSQL schema through Alembic migration `c832e05a1201` (13 linear revisions). Keep this file in sync with migrations — divergence is a documentation defect (`CLAUDE.md` §9).

---

## 1. Design Principles

- **PostgreSQL only** for the MVP/Phase 2 — structured data, graph edges (adjacency-list tables), and vector embeddings (pgvector) all live in one instance. See ADR-0002.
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
users/roles support RBAC across cases and agent-run authorization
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
| `assigned_analyst_id` | UUID FK → users, nullable | no assignment write mechanism exists, but it is read and enforced for analyst case visibility and human decisions |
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

### 4.18 `users` / `roles` (RBAC)
| `users` | Notes |
|---|---|
| `user_id` UUID PK | |
| `email` text | |
| `role` text | analyst / senior_analyst / compliance_manager / admin |
| `is_active` boolean NOT NULL DEFAULT true | Deactivation denies token issuance and verification |
| `created_at` timestamptz | |

The runtime application role has SELECT-only access to `users` and `api_tokens`;
identity mutations require the privileged maintenance connection. Lifecycle audit
events have null `case_id` and identify the authenticated database principal.

Fine-grained permission mapping (which role can approve/escalate/close) documented in `docs/SECURITY.md` §"Authorization Model."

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
