# Data & Dataset Strategy — Project Meridian

## Two-bank demo direction

Use two synthetic bank datasets, CSV/XLSX uploads, JSON submissions and simulated retrieval APIs. Retain provenance and coverage through normalization. See the [project result and agreed scope](RESULT.MD) and [prioritized tasks](IMPLEMENTATION_TASKS.md). This section governs future demo work where earlier design notes differ.

**Read every coding session?** Conditionally — yes for any change touching data ingestion, synthetic generation, or fixtures.

---

## 1. Core Rule

Meridian uses **only public and synthetic financial data**. Real bank customer data is never used, referenced, or implied. Every record in `customers`, `accounts`, `transactions`, `beneficiaries` carries `is_synthetic = true` (`docs/DATABASE_SCHEMA.md` §4.1) and this must be visibly labeled anywhere the data is presented — UI, reports, demo materials, README.

---

## 2. Candidate Public Datasets

| Dataset | Use | Status |
|---|---|---|
| **IBM AMLSim** | Synthetic transaction network generator with built-in laundering-pattern labels; primary source for graph/pattern fixtures | **Blocked**: During Task 1.1, the original IBM AMLSim Java/Python build process failed. Its EXTERNAL `install.sh` required Java 8 and a globally accessible `mvn` (Maven), which were not present in the environment. Additionally, its Python environment required a very outdated `networkx==2.1` which conflicted with modern pip resolvers, and building its Mason dependency threw raw `make` and `.jar` resolution errors. As a result, the Meridian-native generator is the current bulk-data source. AMLSim can be revisited if these build/runtime blockers are resolved (e.g., via a Dockerized build process). |
| **PaySim** | Synthetic mobile-money transaction dataset; useful for transaction-volume/behavioral baseline data | PLANNED candidate, feasibility UNKNOWN — same license-verification note applies |
| **Elliptic dataset** | Labeled Bitcoin transaction graph (licit/illicit); useful as an additional graph-pattern reference, though domain (crypto) differs from the bank-transfer narrative | PLANNED candidate, feasibility UNKNOWN for graph-technique validation; **not** used as the primary narrative dataset since Meridian's worked example is bank-transfer-based, not crypto |
| **IEEE-CIS Fraud Detection dataset** | Card-fraud-oriented; potentially useful for ML-technique validation but domain mismatch (card fraud vs. AML) | Optional/secondary — **REQUIRES VERIFICATION** if used |

Before incorporating any dataset: verify current availability, license terms, and permitted use (research/portfolio use is generally fine for these public research datasets, but the exact license text must be checked at import time, not assumed from memory — per `CLAUDE.md` §2, "EXTERNAL" claims require verification against the source).

---

## 3. Synthetic Data Generation (Custom)

Where public datasets don't cover a needed scenario (e.g., realistic Indian-Rupee-denominated retail banking behavior matching the worked example), a custom synthetic generator produces:

- Customers, accounts, transactions, beneficiaries, merchants, devices, locations (as needed per `docs/DATABASE_SCHEMA.md` §6 deferred-entity triggers)
- **Normal behavior** baseline (typical transaction amounts/frequency per customer segment)
- **Suspicious behavior patterns**, deliberately planted with known ground truth for evaluation (`docs/EVALUATION.md` §3, §8):
  - Structuring (multiple sub-threshold transactions)
  - Rapid fund movement
  - Circular transfers
  - Mule-account chains
  - Multiple-counterparty funneling
  - Sudden behavioral change (e.g., dormant account suddenly active)

- Every synthetic-generation run is versioned (e.g. `generator_version` and `fixture_version`) so fixtures and evaluation results stay reproducible.
To ensure exact byte-for-byte reproducibility across runs and environments, the generator uses:
- A fixed `ANCHOR_TIMESTAMP` (e.g., `2026-01-01T12:00:00Z`). All transaction times and event dates are derived as fixed relative `timedelta` offsets from this anchor.
- **Seeded Variance:** v0.2 introduces variance to distributions (e.g., transaction amounts). To maintain determinism, amounts and timestamps are scaled using a reproducible PRNG mechanism driven by SHA-256 hashes of the `seed` + `fixture_id` + `record_key`. This guarantees intra-class variation without breaking strict determinism.
- Deterministic UUIDs generated via `uuid5` using the generator seed, fixture ID, and record keys, meaning the same seed always produces the exact same primary and foreign keys.
- No dependence on system entropy, `PYTHONHASHSEED`, or environmental timezone variations.
- **Hard Negatives:** v0.2 includes `large_legitimate` clean controls to evaluate the system's ability to distinguish high-volume but structurally normal activity from actual suspicious patterns.
- **Quota-based Independence (v0.3):** Introduces quota-based beneficiary distribution (20/40/40) and label-neutral alert types, ensuring these attributes are completely decoupled from scenario classes.
- **Graph Structural Facts (v0.4):** Extends v0.3 by adding deterministic transaction-derived `TRANSACTED_WITH` relationships and calculating graph structural ground truth (directed cycle length, maximum outbound chain depth). Crucially, v0.4 is completely additive: it preserves all hand-authored relationships without modifying v0.1-v0.3 behavior, and introduces no new typologies or decoys.
- **ER Evaluation Corpus (v0.5):** Extends v0.4 by appending exactly 37 new structural-fidelity plant customers (15 true match pairs across 13 true groups, and 5 negative categories). This corpus tests data structures and ER evaluation code. Entity resolution is not yet populating a cross-reference identity table or modifying existing data, it remains computation-only (ADR-0006 D5 deferred). It does NOT contain ER logic or define a real-world predictive evaluation standard. It perfectly preserves byte-for-byte all prior rows and topology.

**Important:** This synthetic fixture corpus (v0.1, v0.2, and v0.3) is explicitly built for functional testing and orchestration pathways. It does NOT claim to represent real-world AML typologies and its detection performance on these fixtures does not constitute a real-world AML detection capability claim.

---

### T05/T06 source contract and fictional sample files

Use [Alder CSV files](../samples/intake/alder/customers.csv) and
[Birch XLSX files](../samples/intake/birch/customers.xlsx).
Generate the complete sets with
[the sample generator](../scripts/generate-intake-samples.py).
Both banks use CUSTOMER-1001 and ALERT-1001 independently, plus new 2000-series
customer, account, transaction and alert references. Alder columns include
customerNumber, paymentValue and alertNumber. Birch columns include client_ref,
gross_amt and case_ref. Amounts/currencies and names differ by bank.

Import in customer, account, transaction, alert order. Counterparties can be
represented as customers and accounts, and transactions can retain an
external counterparty reference. Import timestamps are distinct from source
dates. The canonical contract trims IDs, stores UTC timestamps with explicit
source timezone, validates ISO 4217 currency codes against the installed
pycountry catalog, and validates precise positive amounts up to 18 digits
with at most two decimal places. Use text cells for identifiers with leading
zeros, financial decimals requiring exact representation, and timestamp
strings including their timezone. The provided workbooks use text cells.

Files allow UTF-8 CSV (optional BOM) and one-sheet XLSX with a header,
1–5,000 data rows, at most 80 columns, 128-character column names,
2,000-character cells and a 5 MiB upload limit. XLSX also has a 32 MiB
expanded-size limit and 200 ZIP entries. Formula/error cells, macros,
external links, encrypted archives, invalid headers, malformed files and
unsupported formats are rejected.

Missing optional customer/account/transaction fields and unresolved
supporting account or alert transaction references are recorded with the
source occurrence and displayed in validation, history and the investigation
workspace. Missing mandatory identity, amount, currency, time or account
status produces a row/field error. Unresolved required customer or invalid
alert ownership blocks the batch. For an alert with unavailable transaction
or unavailable source account, the case is created without a transaction
link and the existing investigation reports incomplete evidence as applicable.

Imports reject conflicting values rather than overwriting retained source
records. Replays keep stable UUIDs and cases. Later resolution of missing
supporting data, beneficiary-enrollment imports and historical coverage
reconciliation are deferred to T08. Files and provenance remain synthetic.
## 4. Synthetic Policy Corpus

Since real internal bank AML policy documents aren't available, the policy corpus used for RAG is either:
(a) publicly available regulatory guidance (e.g., published RBI circulars/FREE-AI framework material, EU AI Act text) used and cited as genuinely external regulatory sources, clearly distinguished from —
(b) authored synthetic "internal policy" documents, clearly labeled `is_synthetic = true` and never presented as an actual bank's real policy.

This distinction must be visible in the UI/report wherever a policy citation appears (`docs/DESIGN.md` §6) — a citation to (a) is a real regulatory reference; a citation to (b) is illustrative.

A four-document synthetic internal-policy corpus v1 now exists. Documents are loaded by `meridian.loader.main` and are marked `is_synthetic = true`. No `regulatory_guidance` documents are included yet; regulatory guidance remains deferred pending EXTERNAL source verification.

---

## 5. Synthetic Watchlist Corpus

A 10-entry synthetic watchlist corpus (`SYNTHETIC_WATCHLIST_CORPUS`) exists under `src/meridian/loader/watchlist_corpus.py`. It uses watchlist name `"meridian_synthetic_watchlist"`, version `"v1"`, and source `"MERIDIAN_SYNTHETIC_WATCHLIST_v1"`, spanning 5 synthetic subjects (`SUBJ-SYNTH-001` through `SUBJ-SYNTH-005`) with primary and alias names. The corpus is synthetic-only (`is_synthetic = True`), containing no real persons, entities, or external government/public lists. It is ingested into `watchlist_entries` exclusively by the privileged loader (`meridian.loader.watchlist_ingest.ingest_watchlist_version`) under single-transaction whole-version validation. The watchlist loader is invoked by `src/meridian/loader/main.py` during synthetic seeding.

---

## 6. Data Governance

- No real PII is ever ingested into this system, under any circumstance, including "just for testing."
- Dataset provenance (source, version, license note) is tracked per import (`docs/DATABASE_SCHEMA.md` `source` columns).
- Retention: since all data is synthetic/public, no regulatory retention constraint applies; retention is governed by project/portfolio needs only (`docs/SECURITY.md` §4).

---

## 7. Development Identities

A minimal deterministic seed provides two users for local development and demonstration:
- `dev.analyst.1@meridian.local` (role: `analyst`, UUID `e26bbc72-e869-50f5-b62b-f1e51703ddc5`)
- `dev.senior.analyst.1@meridian.local` (role: `senior_analyst`, UUID `e54f2839-b7bb-5e8f-bc41-67b7f97451a0`)

These UUIDs are deterministically generated using `uuid.uuid5(uuid.NAMESPACE_OID, "<name>")`.
When the database is seeded (`meridian.loader.dev_users`), existing user rows with these IDs are verified. The seed validates existing identity data rather than blindly skipping conflicts. Any mismatch in email or role fails loudly (throws an exception).
**IMPORTANT**: These identities are for local/demo use only and do NOT constitute an authentication system.

---

## 8. Related Documents

`docs/DATABASE_SCHEMA.md` §3 and §4.1 (provenance/synthetic flag), `docs/EVALUATION.md` §8 (fixture set), `docs/TESTING.md` §3 (fixtures reused for tests), `docs/PRODUCT_BRIEF.md` §5 (the canonical worked example this data must support).

## T07/T08 bank API data and coverage

Both file and external JSON payloads use the canonical external-ID registry. Employee-confirmed mappings identify the exact source schema and versions. Mapped API and connector submissions retain the original successful source record, digest, version and receipt. A conflicting canonical value is rejected without overwriting existing evidence; invalid records do not silently populate the bank. Existing local records can satisfy exact references. Later customer, account and transaction records reconcile registry-backed relationships, preserving the original gaps and warnings. The API accepts pending customer relationships; the employee file validation flow continues to require the supporting customer first.

The [synthetic bank REST simulators](../src/meridian/demo/bank_api.py) use distinct bank field names, credentials, values, endpoints and approved configurations. A history response may contain a coverage declaration identifying the confirmed interval. The requested window is the customer's actual 90-day outgoing history interval preceding the triggering transaction. Existing rows and dates are reported as observed coverage evidence but cannot establish completeness on their own. Retrieval can deduplicate overlapping historical records and expose an unknown or partial interval rather than assuming a complete history. Each run preserves its coverage and customer snapshot. All example data remains synthetic.
