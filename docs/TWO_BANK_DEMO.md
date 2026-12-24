# Two-bank local demo (T01–T13 & V1.1)

All data here is fictional. Run commands from the active `mcode` checkout.

## T01 — single-bank baseline

Follow the [local Docker demonstration](../README.md#local-docker-demonstration)
on a fresh development volume. It starts pgvector, migrates the original
`meridian_db`, loads the worked example and starts the API and workspace.
Skip the existing single-bank loader if the database is already seeded.
Use the mock provider for this exercise.

The following helper requires Bash, curl and jq. It creates one new case, prints
its ID to stderr, runs the investigation, checks that every finding references
evidence present in the report (including applicable policy references), and
prints the report JSON. It issues and revokes its temporary Investigator development token.

```bash
bash scripts/demo-baseline.sh > /tmp/meridian-baseline-report.json
jq '{case_id, investigation_run_id, evidence_completeness_status,
     findings: (.findings | length), evidence: (.evidence | length),
     policies: (.applicable_policies | length)}' /tmp/meridian-baseline-report.json
```

The normal API sequence is POST `/cases` with the seeded customer
`04544721-686b-5e18-b4ad-1599f66d6cb3`, transaction
`beafcbac-3048-5134-ae01-fd7585a5ef49`, alert type
`large_transaction`, and reason "High value transfer to new beneficiary".
Use the returned case ID in POST `/cases/{case_id}/investigate`, followed by
GET `/cases/{case_id}/report`. The equivalent workspace entry point is
**Create case and investigate** under Overview.

### Reproduced on 2026-12-22

The API returned `COMPLETE` and the deterministic report showed Rahul Sharma,
five findings, eight non-policy evidence records and five policy references.
All finding evidence IDs resolved in those two report collections.
The transaction amount was 980,000 INR and its comparison used three historical
transactions averaging 60,000 INR. The final verification case was
`9c55945d-929e-40b2-8f51-7725df9a45df` (investigation run
`0353982d-d1b5-4dd8-b5be-e12bff2638df`). The temporary token was revoked.
These observations were reproduced against the existing local development
installation. The earlier test and browser results in [STATE.md](STATE.md)
are historical.

## Fictional fixtures and expected reports

The repeatable fixture definitions are in
[fixtures.py](../src/meridian/demo/fixtures.py) and their normalized
database rows are in [provision.py](../src/meridian/demo/provision.py).
Each contains two customers, two accounts, two transactions, one linked alert,
four graph entities, three graph edges, one synthetic internal policy document and its embedded chunk.

| Fixture | Bank A | Bank B |
|---|---|---|
| Bank name | Alder Harbor Bank | Birch Valley Bank |
| Approved fictional employees | rhea@alder.example, samir@alder.example | mila@birch.example, omar@birch.example |
| Expected source input columns (alert reference, amount, currency, customer) | alertNumber, paymentValue, paymentCurrency, payerName | case_ref, gross_amt, ccy_code, remitter |
| External alert reference | ALERT-1001 | ALERT-1001 |
| Customer | Alder Synthetic Customer | Birch Synthetic Customer |
| Counterparty | Alder Synthetic Supplier | Birch Synthetic Contractor |
| Alerted transfer, June 15, 2026 at 12:00 UTC | 18,000 USD | 67,000 EUR |
| Prior transfer, June 1, 2026 at 12:00 UTC | 250 USD | 900 EUR |
| Applicable policy, version 1 | Alder Harbor large transfer review | Birch Valley large transfer review |
| Policy instruction | Obtain invoice for unusual supplier payments | Obtain contractor agreement and payment authorization |

Employee identities are registered in the directory. The seed uses the existing
internal UUIDs derived from the bank key and record name. T05 registers the fixture's external references, and T06 supplies distinct [Alder CSV](../samples/intake/alder/customers.csv) and [Birch XLSX](../samples/intake/birch/customers.xlsx) inputs. Both canonical alert mappings use the existing ALERT-1001 reference. Provisioning creates the bank-local employee identity records. Cases are created through the API or workspace.

Expected results for the transaction-linked alerts in each bank workspace:

- **Bank A:** transaction evidence should cite the Alder alerted and prior
  transaction, with 18,000 USD compared to 250 USD (72 times the prior average).
  The 24-hour transaction window contains the alerted transfer only.
  Policy evidence should cite Alder's embedded policy and invoice instruction.
  Birch customer, contractor, transactions, internal alert UUID and policy
  must be absent.
- **Bank B:** transaction evidence should cite the Birch alerted and prior
  transaction, with 67,000 EUR compared to 900 EUR (approximately 74.44 times
  the prior average). The 24-hour window contains the alerted transfer only.
  Policy evidence should cite Birch's embedded policy and contractor agreement
  and payment authorization instruction. Alder customer, supplier, transactions,
  internal alert UUID and policy must be absent.

Both fixtures omit beneficiary enrollment records and watchlist versions.
The graph now contains each customer’s account and a transfer edge between accounts,
added for T03 because the existing graph agent requires a source entity. A report
should communicate unavailable beneficiary-age and watchlist checks. The amount comparison describes relative size and requires
human interpretation. The policy passages are synthetic guidance. T02 queried the databases directly; T03/T04 exercised the linked investigations,
reports and workspace with authenticated bank identities.

## T02 — provision, migrate and seed

Use the existing local PostgreSQL/pgvector service and maintenance image.
Create the private runtime configuration once. The bank override uses separate
credentials for the directory and each bank and read-only mounts of the active
source and migration directories for local development. The regular Compose file still
supports the single-bank development path.

```bash
test -f .env || cp .env.example .env
bash scripts/demo-bank-config.sh
docker compose build app frontend
docker compose -f docker-compose.yml -f docker-compose.banks.yml up -d --wait db

demo() {
  docker compose -f docker-compose.yml -f docker-compose.banks.yml \
    run --rm -T maintenance python -m meridian.demo.provision "$@"
}
demo provision
demo verify
```

Each provision creates the named database if needed, runs the existing Alembic
upgrade to head, inserts the fixture in a transaction, embeds policy using
the existing offline model, and registers the bank in the directory.
`demo provision` or `demo verify` without a bank processes both.
Stable fixture IDs and conflict-safe inserts allow reruns with existing data.
If an existing fixture has changed, verification reports an error and the
provisioning command preserves that data. The single-bank loader is separate.

### Recreating the packaged stack

`worker`, `bank-api-a`, and `bank-api-b` share `network_mode: service:app` so
the connector's loopback policy continues to apply. Always recreate them
together after rebuilding or restarting `app`:

```bash
bash scripts/demo-rebuild.sh          # recreate app, worker, bank-api-a, bank-api-b
bash scripts/demo-rebuild.sh --build  # rebuild images first, then recreate together
```

The `worker` container reports health from per-bank rows in `worker_heartbeats`,
and `GET /ready` checks both database connectivity and heartbeat freshness
separately from `GET /health`.

For release-style execution without host source bind mounts, layer
`docker-compose.release.yml` on top:

```bash
docker compose --env-file .env.banks \
  -f docker-compose.yml -f docker-compose.banks.yml -f docker-compose.release.yml \
  up -d --build
```

Run the full V1.1 verification suite (Ruff, mypy, frontend checks, full pytest,
legacy Chromium, all 5 two-bank Playwright specs, C01 probe, docs check,
gitleaks, and `git diff --check`) via `bash scripts/verify-all.sh`.

The three new databases share the local PostgreSQL cluster.

| Database | Contents |
|---|---|
| meridian_demo_directory | banks, bank_memberships, identity_sessions, employee_credentials, oidc_subjects, oidc_attempts, identity_audit_events |
| meridian_demo_bank_a | Alembic application schema and Alder fixture |
| meridian_demo_bank_b | Alembic application schema and Birch fixture |

Migration uses the maintenance role, the common Alembic chain and the
bank's own runtime role. Upgrading a T02 database transfers the existing
application table grants and revokes its shared application access.
Each bank runtime credential can connect only to its corresponding demo bank
among the two banks. The directory has its own limited runtime role.
The maintenance command inserts source fixtures and linked alerts. Directory
records contain identities, password hashes, encrypted MFA secrets, SSO subject
bindings and hashed sessions. Investigation data remains in the bank databases.

### Repeatability and scoped reset

Only the named disposable demo databases created and marked by this workflow
can be reset. Reset drops and recreates the selected bank database, migrates
and reseeds it. Existing investigations in that bank would be erased.
Active connections can prevent the drop. The directory and other bank are
preserved. Run only against the disposable local fixtures.

```bash
demo provision                   # repeat safely
demo reset bank-a                # explicitly destructive for Bank A
demo verify

demo check bank-a                # twice-provision + reset regression, destructive for A
```

The regression validates both fixture sets, the directory and current Alembic
head. It captures the database OID and complete public-table row values of
both banks, checks them after repeat provisioning, resets the selected bank,
checks both migrations and fixture sets again, and compares the surviving
bank's OID and full rows and the directory contents to their original values.
The workflow serializes its own commands with a PostgreSQL advisory lock.
It refuses existing databases without its disposable marker.

Direct SQL inspection is also available.

```bash
docker compose exec -T db psql -U meridian_user meridian_demo_directory -c 'TABLE banks'
for bank in a b; do
  docker compose exec -T db psql -U meridian_user "meridian_demo_bank_$bank" \
    -c 'TABLE alembic_version' \
    -c "SELECT a.alert_id, a.alert_reasons, t.transaction_id, t.amount, t.currency
        FROM alerts a JOIN transactions t USING (transaction_id)" \
    -c 'SELECT document_id, title, version FROM documents'
done
```

### Historical T02 verification on 2026-12-22

Both banks migrated to `c832e05a1201`. Each contained its distinct transaction
and policy chunk with an embedding, and the other bank's fixture IDs were absent.
The directory held two rows. Repeated provisioning preserved both database OIDs
and all public-table rows. Resetting and reseeding Bank A changed its database
OID while Bank B's OID and all public-table rows stayed equal, including its
alert `347d7e64-87bc-5824-8fa3-48f28fe12b5c`, transaction
`f85f85f9-af00-5c1a-ab2d-f4353fb3d789` (67,000 EUR) and policy
`5e6b04cd-ebb3-5867-803a-338172933ecf`. Both migration revisions were
rechecked and the directory remained equal. These are database-level results.

The normal single-bank service, migrations, loader and test Compose
configuration remain available. Use [TESTING.md](TESTING.md) for the Python
suite, which runs against the separate disposable test database rather than
the two demos. The new focused tests exercise fixture distinctions and reset
guards; the `demo check bank-a` command exercises real PostgreSQL isolation.
T02’s disposable Python suite passed 1,189 tests with four deprecation
warnings. Targeted Ruff and mypy checks and the Markdown inventory check passed.

## T03 — verified identity and bank database routing

The backend resolves an opaque bearer session against the central directory,
requires an active verified employee, and verifies the bank-local employee
record. A frozen BankContext supplies the corresponding bank engine; the
directory and bank connection strings come from server-only configuration.
Requests cannot select a database through a header, case ID, URL or payload.
The runtime PostgreSQL roles deny connections to the other demo bank.
Integration identities are represented in the directory; only employees can
use the investigator workspace. Integration requests and workers can reuse
the context resolver when their tasks are implemented.

## T04 — sign in as an Investigator

Start the bank-routed Compose deployment after provisioning. This updates the
local app and frontend services while preserving database volumes.

```bash
export MERIDIAN_SESSION_KEY="$(openssl rand -hex 32)"
export LLM_PROVIDER=mock LLM_API_KEY=''
docker compose -f docker-compose.yml -f docker-compose.banks.yml \
  up -d --wait app frontend worker
```

Open http://127.0.0.1:3000/overview. For a bank-authorized employee,
the normal password flow is:

1. An authorized maintenance operator approves the employee for their bank.
2. The operator sends an expiring invitation to that employee's work email.
3. Choose **Enroll using bank invitation**. Enter the invitation and a password
   of at least 12 characters. Add the displayed setup key to a TOTP
   authenticator, then confirm its code.
4. Sign in using work email, password and a fresh authenticator code.
5. Use **Shared investigation history**, **Case Intake**, the guided demo,
   investigation and report screens. Download the JSON report from the report
   screen. Review decisions remain optional and evidence-gated.

For the four fictional addresses, the following local helper simulates
delivery of bank-authorized invitations and enrolls them via the real API.
It generates distinct passwords and MFA secrets and keeps them in
`.env.demo-employees.json` with owner-only permissions. It preserves
existing enrolled accounts and refuses to replace missing credentials.

```bash
uv sync --frozen
set -a
source .env
set +a
export DATABASE_URL="postgresql+psycopg://meridian_user:${MERIDIAN_DB_PASSWORD:-meridian_pass}@127.0.0.1:${MERIDIAN_DB_PORT:-5432}/meridian_db"
export PYTHONPATH=src
.venv/bin/python scripts/demo-employees.py --api http://127.0.0.1:8000
# Display only in your own private terminal:
.venv/bin/python scripts/demo-employees.py --show rhea@alder.example
.venv/bin/python scripts/demo-employees.py --show mila@birch.example
```

Use `samir@alder.example` and `omar@birch.example` to test collaboration
with the other employee. Each TOTP code is single-use; wait for the next
30-second window before reusing an account. Sign-out revokes the directory
session and clears the encrypted workspace cookie.

For individual enrollment, the maintenance-only command is
`python scripts/bank-identity.py approve BANK EMAIL`, followed by
`python scripts/bank-identity.py invite BANK EMAIL`. Set
`MERIDIAN_SMTP_HOST`, `MERIDIAN_SMTP_FROM` and optionally
`MERIDIAN_SMTP_PORT` (default 465), `MERIDIAN_SMTP_USER` and
`MERIDIAN_SMTP_PASSWORD` in the maintenance environment for SSL SMTP
delivery. For an already-approved fictional employee, `invite BANK EMAIL --demo`
prints a one-time invitation for private local testing. The command
`deactivate BANK EMAIL` disables the membership, revokes sessions and disables
the bank-local employee. The single-bank development token issuer remains
available in the original Compose environment for synthetic regression.

### Bank OIDC configuration

Configure `MERIDIAN_OIDC_PROVIDERS` in the private server environment (for
Compose, add it to `.env.banks`). The JSON object maps each bank ID to its
`issuer`, `client_id`, `redirect_uri`, optional `client_secret`, and
optional `token_auth_method` (`client_secret_post` or `client_secret_basic`
for confidential clients; `none` for providers using public PKCE clients).
The issuer must be HTTPS in deployment. Register a Web application callback
at `https://your-workspace.example/api/auth/oidc/callback` with the IdP.
The maintenance operator binds the approved employee to the provider's
immutable subject:

```bash
.venv/bin/python scripts/bank-identity.py bind-oidc bank-a rhea@alder.example \
  --issuer PROVIDER_ISSUER --subject VERIFIED_PROVIDER_SUBJECT
```

For Microsoft Entra ID use the bank's specific tenant issuer
`https://login.microsoftonline.com/TENANT_ID/v2.0` and the application's
client ID and registered Web callback. Obtain the approved employee's
application-specific `sub` within that issuer through the bank operator.
Email or a matching domain alone cannot enroll someone through SSO.
The backend uses discovery, authorization code + PKCE, state, nonce,
signed ID tokens and issuer/audience/expiry validation. See the
[OIDC specification](https://openid.net/specs/openid-connect-core-1_0.html)
and [Microsoft Entra OIDC documentation](https://learn.microsoft.com/en-us/entra/identity-platform/v2-protocols-oidc).
The bank IdP can enforce its own MFA policies. Live Entra and SMTP require
bank-provided credentials and configuration.

### Reproduce local SSO and browser verification

Use three terminals plus the existing Compose database. In each host Python
terminal use `PYTHONPATH=src` and the private configuration as shown below.
The local test provider only binds loopback and uses synthetic subjects.

```bash
# Terminal 1
PYTHONPATH=src .venv/bin/python scripts/test-oidc-provider.py
```

```bash
# Terminal 2 (host FastAPI, bank URLs use local published PostgreSQL port)
set -a; source .env.banks; set +a
export DIRECTORY_DATABASE_URL="${DIRECTORY_DATABASE_URL/@db:/@127.0.0.1:}"
export BANK_DATABASE_URLS="${BANK_DATABASE_URLS//@db:/@127.0.0.1:}"
export MERIDIAN_OIDC_LOCAL_TEST=1
export MERIDIAN_OIDC_PROVIDERS='{"bank-a":{"issuer":"http://127.0.0.1:8100","client_id":"meridian-alder","redirect_uri":"http://127.0.0.1:3001/api/auth/oidc/callback"},"bank-b":{"issuer":"http://127.0.0.1:8100","client_id":"meridian-birch","redirect_uri":"http://127.0.0.1:3001/api/auth/oidc/callback"}}'
PYTHONPATH=src HF_HUB_OFFLINE=1 LLM_PROVIDER=mock LLM_API_KEY='' \
  .venv/bin/python -m uvicorn meridian.main:app --host 127.0.0.1 --port 8001
```

From a maintenance terminal with the host `DATABASE_URL` exported as above:

```bash
.venv/bin/python scripts/bank-identity.py bind-oidc bank-a rhea@alder.example \
  --issuer http://127.0.0.1:8100 --subject test-alder-subject
.venv/bin/python scripts/bank-identity.py bind-oidc bank-b mila@birch.example \
  --issuer http://127.0.0.1:8100 --subject test-birch-subject
.venv/bin/python scripts/demo-employees.py
```

Register each subject once per directory. TLS is relaxed solely for
the named loopback test provider via the explicit test flag.

```bash
# Terminal 3
cd frontend
npm ci
npm run build
mkdir -p .next/standalone/.next/static
cp -R .next/static/. .next/standalone/.next/static/
MERIDIAN_SESSION_KEY="$(openssl rand -hex 32)" \
MERIDIAN_WEB_ORIGIN=http://127.0.0.1:3001 \
MERIDIAN_API_BASE_URL=http://127.0.0.1:8001 \
PORT=3001 HOSTNAME=127.0.0.1 node .next/standalone/server.js
```

At http://127.0.0.1:3001/overview select either bank under Bank SSO.
The synthetic provider authenticates the registered test subject.
Password sign-in also works on this workspace. In a fourth terminal,
run the following with the host maintenance URL, `PYTHONPATH=src` and
directory/bank URLs from Terminal 2. The verification scripts create only
synthetic demo investigations and a temporary lifecycle-test employee.

```bash
.venv/bin/python scripts/verify-bank-routing.py
.venv/bin/python scripts/verify-employee-auth.py
(cd frontend && MERIDIAN_BANKS_E2E=1 npx playwright test banks.spec.ts)
```

### T03/T04 verification on 2026-12-22

- Both bank databases upgraded to `f31a6cfc2204`. The fresh disposable cluster
  passed migration, repeat provisioning and Bank A reset while Bank B's database
  OID and rows and the directory stayed equal. The bank runtime roles were
  checked via real PostgreSQL and cross-bank database connections were denied.
- Concurrent HTTP investigations produced the correct bank customer and
  transaction evidence for both ALERT-1001 fixtures. Cross-bank request
  tampering, rejected integration identities on employee routes, missing
  membership, revoked sessions and actor audit IDs were checked.
- Four employees enrolled and signed in with password/MFA. Both banks' two
  colleagues shared investigations, report, draft, history and bank-scoped
  integration identity settings. OIDC succeeded independently for Alder and
  Birch; mismatched issuer, audience, nonce, invalid signature, expired ID
  token, unapproved and foreign subjects, and repeated state were rejected.
  Deactivation, session expiration and sign-out blocked further access.
- Chromium verified Alder password/MFA login, report download, a second Alder
  employee reading the same case, Birch SSO and cross-bank report denial.
  The single-bank regression browser suite passed 26 tests; the bank scenario
  ran separately and passed. The Python suite passed 1,170 tests (five
  deprecation warnings), Vitest passed 41 tests, production frontend and Docker
  builds succeeded, and lint/type, documentation and redacted source-secret
  scanning checks passed.

### Implementation paths

| Area | Changed paths |
|---|---|
| Bank provisioning and directory schema | `docker-compose.banks.yml`, `scripts/demo-bank-config.sh`, `src/meridian/demo/` |
| Identity and authentication | `src/meridian/identity/`, `src/meridian/api/auth.py`, `src/meridian/api/me.py`, `scripts/bank-identity.py`, `scripts/demo-employees.py` |
| Bank-bound data paths and attribution | `src/meridian/api/cases.py`, `src/meridian/api/copilot.py`, `src/meridian/copilot/drafts.py`, `src/meridian/db/session.py`, `src/meridian/case_management/alert_intake.py`, `src/meridian/orchestration/`, `src/meridian/review/decisions.py`, app lifecycle |
| Migration and fixture identities | `alembic/versions/f31a6cfc2204_single_investigator.py`, `src/meridian/loader/dev_users.py`, `src/meridian/demo/fixtures.py` |
| Workspace | `frontend/src/lib/gateway.ts`, `frontend/src/components/shell.tsx`, `frontend/src/app/`, `frontend/src/features/actions.ts`, client contracts |
| Verification | `scripts/verify-bank-routing.py`, `scripts/verify-employee-auth.py`, `scripts/test-oidc-provider.py`, `tests/test_demo_provision.py`, `tests/test_employee_auth.py`, updated identity, API, decision and migration tests, `frontend/tests/` and `frontend/e2e/` |
| Documentation | `README.md`, this guide, STATE, IMPLEMENTATION_TASKS, ARCHITECTURE, DATABASE_SCHEMA, SECURITY, DESIGN, TESTING, RESULT, OBSERVABILITY_AND_AUDIT and frontend VERIFICATION |

### Historical T04 handoff

Use `get_current_user` and the verified `BankContext` dependency in
`src/meridian/identity/banks.py` for new intake/query paths. New integration
endpoints must verify an authorized integration identity and scope through
that identity's context. Make external reference uniqueness bank-local. Provision a scoped source-write credential for each bank when implementing intake. The migration loader grants are retained, but the shared loader has no connection grant to the new bank databases.
The fixture field names in the table are mapping inputs for T05/T06.
Run jobs later with a persisted, independently verified bank identity. Keep
the existing synchronous investigation entry point until T10. No upload,
mapping, integration transport, or background runner was added here.


## T05 — common canonical intake

Both named demo databases upgrade to Alembic revision a528ad130205. The
original fixture customer/account/transaction/alert IDs remain intact.
External IDs are scoped by record type within a bank database. The existing
fixture ALERT-1001 is registered to its existing alert ID in each database.
An imported alert without an existing case opens a case on the first
successful intake and replays return that case. The older manual case route
accepts internal UUIDs and free-form alert reasons. Use the common intake
contract for external identity deduplication.

From the checkout root, after T04 provisioning and enrollment:

```bash
uv sync --frozen
set -a
source .env
source .env.banks
set +a
export DATABASE_URL="postgresql+psycopg://meridian_user:${MERIDIAN_DB_PASSWORD:-meridian_pass}@127.0.0.1:${MERIDIAN_DB_PORT:-5432}/meridian_db"
export DIRECTORY_DATABASE_URL="${DIRECTORY_DATABASE_URL/@db:/@127.0.0.1:}"
export BANK_DATABASE_URLS="${BANK_DATABASE_URLS//@db:/@127.0.0.1:}"
export PYTHONPATH=src LLM_PROVIDER=mock LLM_API_KEY=''
.venv/bin/python -m meridian.demo.provision provision
.venv/bin/python -m meridian.demo.provision verify
.venv/bin/python scripts/verify-intake.py --task T05
```

The independent T05 verifier uses the employee-authenticated BankContext and
the canonical service, without file upload or model calls. It verifies
stable IDs, a single case on replay, source rows and timestamps, an explicit
missing-data list, transactional rollback for a conflict, non-resolvable
foreign account/customer references and separate case IDs. The disposable
Python suite additionally executes real canonical inserts, required field and
precision checks, missing account relationships and source grant regressions.

Observed local case IDs for ALERT-1001 after successful canonical intake:

| Bank | Case UUID |
|---|---|
| Alder Harbor | 656d8a72-0c1a-4d43-a5f6-0ff3e2c6e44e |
| Birch Valley | f201d3c2-941d-451c-84d2-03ac2bbb3068 |

## T06 — file import and mapping

The ten included synthetic samples are under
[samples/intake](../samples/intake). Alder files are CSV and Birch files XLSX.
Regenerate the files if needed:

```bash
PYTHONPATH=src .venv/bin/python scripts/generate-intake-samples.py
```

Use the host bank environment exported in T05. In one terminal start the API
with the existing cached embedding model and the mapping mock.

```bash
export HF_HUB_OFFLINE=1
.venv/bin/python -m uvicorn meridian.main:app --host 127.0.0.1 --port 8002
```

In a second terminal build and start the workspace.

```bash
cd frontend
npm ci
npm run build
mkdir -p .next/standalone/.next/static
cp -R .next/static/. .next/standalone/.next/static/
MERIDIAN_SESSION_KEY="$(openssl rand -hex 32)" MERIDIAN_WEB_ORIGIN=http://127.0.0.1:3002 MERIDIAN_API_BASE_URL=http://127.0.0.1:8002 PORT=3002 HOSTNAME=127.0.0.1 node .next/standalone/server.js
```

Open http://127.0.0.1:3002/overview and sign in with either fictional employee's
credentials as documented in T04. Data imports appears in the bank sidebar.
Use the bank-specific customer, account, transaction and alert files in
that order.

1. Choose the file and click Preview file. Check the record type and sample rows.
2. Inspect the suggested fields. In the customer file, map full_name to
   display_label manually. Give the template a name.
3. Click Validate mapped records. Correct errors and review duplicates and
   missing optional fields. Both banks' transaction files include a missing
   destination account. The alert file contains a missing transaction reference.
4. Confirm import and save mapping. Open the case for ALERT-2001 and run
   the existing investigation. Its report shows the imported fictional customer.
   ALERT-2002 can be opened with its unavailable transaction explicitly shown.
5. Upload the same file again. The approved mapping is reused and the case
   link remains stable. Upload alerts-changed to see the added local_memo
   column; review and confirm the template version. The memo is unmapped
   and its original source value is retained.
6. Check Import history and Saved mapping templates. Sign out and sign in
   to the other bank. Neither the first bank's cases, uploads nor templates
   are accessible.

File limits and the canonical required/optional fields are documented in
[the source strategy](DATA_AND_DATASET_STRATEGY.md#t05t06-source-contract-and-fictional-sample-files).
Mock suggestions and manual mapping work without a model credential.
The hosted mode reuses Meridian's approved Groq configuration with only
column names and canonical metadata. Its transport is verified using a
local HTTP mock, with no paid or live inference required.

### Independent T06 verification and browser reproduction

The API verifier works from a provisioned database with no dependency on
running the T05 verifier. Use the host environment from T05:

```bash
.venv/bin/python scripts/verify-intake.py --task T06 --api http://127.0.0.1:8002
# Optional full row-limit exercise (stores one synthetic record plus its replay occurrences).
.venv/bin/python scripts/verify-intake.py --task T06 --large
(cd frontend && MERIDIAN_INTAKE_E2E=1 npx playwright test intake.spec.ts)
```

On the first observed file import, the results were:

| Source dataset | Customers | Accounts | Transactions | Alerts |
|---|---:|---:|---:|---:|
| Alder CSV | 2 new | 2 new | 3 new | 2 new, 1 existing |
| Birch XLSX | 2 new | 2 new | 3 new | 2 new, 1 existing |

Both ALERT-2001 investigations returned COMPLETE using the newly imported
customer and bank-local transaction evidence. Both ALERT-2002 investigations
returned INCOMPLETE_INSUFFICIENT_EVIDENCE and retained the missing transaction
reference in case-source provenance. Repeated submissions
returned 2 customer, 2 account, 3 transaction and 3 alert duplicates in each
bank. The tests exercised simultaneous confirmation, stale review receipt,
invalid amount/date/currency, missing related records, changed schema,
mapping reuse, confirmed template versions and independent source evidence.
Cross-bank upload, history, case-source, report and template access were
denied. Chromium verified two password/MFA sessions, editable mappings,
saved template reuse, import history, source provenance in the investigation
workspace, bank-specific reports and a 375 px viewport. The 5,000-row HTTP import
validated, committed and returned all 5,000 history rows. A 5,001-row input
was rejected. The existing four-employee password/MFA/OIDC verification and
real bank-routing regression passed. Both Docker images built successfully.

### Handoff from T06 (historical)

- T07 should authenticate authorized integration identities and reuse the
  canonical validation, transaction and external-ID registry. The current
  internal service requires employee context for audit and must be extended
  for integration identities and their audit attribution. Replay of
  ALERT-1001 must return the bank-local case. Do not trust a bank selector
  supplied by callers.
- T08 should explicitly reconcile previously unresolved external references
  and compare source coverage, conflicting values and source versions.
  Existing intake records are immutable and retain their gaps as observed
  at initial ingestion. Optional beneficiary enrollment, transaction coverage
  windows and retrieval failure evidence remain to be modeled there.
- The workspace synchronously validates and imports bounded files.
  Interrupted confirmations can be retried with the same receipt or
  the completed batch can be recovered through history. Abandoned stages
  stay local and a retention/purge policy remains to be implemented.
  Automatic investigation/worker execution is T10.

See [current verification status](STATE.md#t05-and-t06-local-verification-on-2026-12-22).

## T07 — external bank integration API

The two bank identities already exist in the directory. Following T04 sign-in, employees use **Integrations** to issue or rotate scoped machine credentials, approve mappings and view integration events. The bearer is returned once. Store it securely, then use it with the versioned endpoints as described in the [API contract](BANK_INTEGRATION_API.md). No real service credentials are required.

From the checkout root, prepare the same marked bank databases used in T05. These host commands reuse existing bank and employee provisioning. The test issues temporary tokens internally and revokes them on exit.

```bash
set -a
source .env
source .env.banks
set +a
export DATABASE_URL="postgresql+psycopg://meridian_user:${MERIDIAN_DB_PASSWORD:-meridian_pass}@127.0.0.1:${MERIDIAN_DB_PORT:-5432}/meridian_db"
export DIRECTORY_DATABASE_URL="${DIRECTORY_DATABASE_URL/@db:/@127.0.0.1:}"
export BANK_DATABASE_URLS="${BANK_DATABASE_URLS//@db:/@127.0.0.1:}"
export PYTHONPATH=src LLM_PROVIDER=mock LLM_API_KEY='' HF_HUB_OFFLINE=1
.venv/bin/python -m meridian.demo.provision provision
.venv/bin/python scripts/verify-integrations.py --task T07
```

Observed independent T07 verification on 2026-12-22:

- Alder and Birch each submitted an identical external alert reference, independently, through the authenticated API. A real CSV upload using the original preview and confirmation flow for that alert returned the same case as four concurrent authenticated API replays in its bank.
- Four concurrent first submissions for a separate new alert created exactly one case. A conflicting alert was rejected with HTTP 409 and a retrievable validation receipt.
- Both banks approved their own mapped JSON field names. Exact mapped replays returned the case, changed schemas returned HTTP 422, read-only tokens could not submit, rotated and revoked tokens returned HTTP 401 and a replacement token authenticated before revocation.
- Integration actions included the machine actor ID and credential ID. Employee-only routes denied machine credentials. Each bank returned HTTP 404 for the other bank's unique alert and retained its independent case for the shared external reference.

## T08 — hybrid retrieval

The independent verifier launches two separate loopback synthetic bank servers with random, separate credentials on available ports, sets explicitly approved development origins, approves each bank's response templates and configures the appropriate endpoints. It uses real bank-scoped PostgreSQL data, FastAPI authentication and HTTP retrieval. It restores the previous connector configuration after testing and revokes test credentials.

After the T07 environment commands:

```bash
.venv/bin/python scripts/verify-integrations.py --task T08
```

For an interactive bank demonstration, launch the two APIs in separate terminals from the repository root, using independently generated bearer values that are kept in the shell or bank secret store. Retain the value separately for entry in Meridian's Integrations screen. Each command listens only on loopback.

```bash
# Alder terminal
export PYTHONPATH=src
export MERIDIAN_DEMO_BANK_API_TOKEN="$(openssl rand -hex 32)"
.venv/bin/python -m meridian.demo.bank_api bank-a --port 8911
```

```bash
# Birch terminal
export PYTHONPATH=src
export MERIDIAN_DEMO_BANK_API_TOKEN="$(openssl rand -hex 32)"
.venv/bin/python -m meridian.demo.bank_api bank-b --port 8912
```

In the Meridian API terminal, repeat the T07 host environment export. Generate the application encryption key once and retain it in a secure store if the saved connectors will be used across restarts. Define the exact development origins before launch. Without this setting, loopback is denied.

```bash
export MERIDIAN_CONNECTOR_KEY="$(.venv/bin/python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())')"
export MERIDIAN_CONNECTOR_DEV_ORIGINS='{"bank-a":["http://127.0.0.1:8911"],"bank-b":["http://127.0.0.1:8912"]}'
.venv/bin/python -m uvicorn meridian.main:app --host 127.0.0.1 --port 8002 --no-access-log
```

Build and start the Next.js workspace as in T06. Use each bank's Integrations page to approve the appropriate source mapping from [the simulator field mapping](../src/meridian/demo/bank_api.py), enter the bank-specific base origin, endpoint paths and reference/envelope names, select the templates, and enter that bank's independent bearer token. Test the connection with the customer endpoint and a synthetic reference. Issue a separate inbound machine credential, then submit an alert through `/v1/alerts`. The [API documentation](BANK_INTEGRATION_API.md) provides JSON and curl requests. The verifier automatically performs these operations for both banks.

| Scenario | Alder Harbor | Birch Valley |
|---|---|---|
| A. Complete retrieval | PASS — supporting transaction/account and 90-day history retrieved, 100% confirmed, COMPLETE report | PASS — distinct mapped data and 100% confirmed |
| B. Partial retrieval | PASS — 60 of 90 days confirmed (66.7%), warning and available evidence | PASS — independent 60-day response and warning |
| C. API unavailable | PASS — local transaction/history investigated, transient failure and gaps recorded | PASS — independent local evidence and failed retrieval |
| D. Late records | PASS — missing triggering transaction linked later, customer/account pending links also resolved, historical report preserved | PASS — same sequence with Birch records |
| E. Duplicate file/API submission | PASS — T07 concurrent CSV/API replay converges to one case | PASS — separate bank-local case |
| F. Cross-bank isolation | PASS — foreign reference inaccessible and foreign connector origin rejected | PASS — symmetrical denial |

The verifier also exercised malformed REST responses. The bounded connector tests covered HTTP 302 without following the redirect, 429 with a single retry, 401 without retry, private DNS resolution denial, unapproved origins and rejection of excessive HTTP request bodies.

### Browser and regression reproduction

From the host bank environment above, after enrolling the demo employees and running both independent verification commands to create approved simulator mappings:

```bash
(cd frontend && npm run lint && npm run typecheck && npm test && npm run build)
./scripts/verify-integration-browser.sh
```

The browser script uses a generated synthetic bearer and connector encryption key, starts the application and workspace on 8002 and 3002, runs the integration Chromium scenario and restores the prior connector settings. The existing disposable Python and Chromium regression commands are in [the browser verification guide](../frontend/VERIFICATION.md). The integration verifier does not make live model or bank network requests.

### Remaining T09/T10 handoff

Investigation rules retain their existing fixed defaults. T09 must attach validated bank check settings and policy versions to each run while preserving coverage and source lineage. T10 must admit durable bank-bound jobs with independently revalidated machine identity and permissions, bounded retries, idempotent job admission, explicit progress and terminal handling. It should use the verified bank context and existing intake receipts rather than routing via request hints. Current API investigation calls and explicit follow-up runs execute synchronously. An admitted call may remain in progress when the caller disconnects. Legacy file validation requires the referenced customer to be imported first. Historical file observations alone do not attest full coverage, and conflicting canonical values require review. Real bank connector enrollment and production operational hardening are outside this synthetic demo.


## T09 — configurable checks and policies

After provisioning, both fictional banks are at Alembic revision `b709c1202214`. Use **Investigation settings** to choose different history windows, velocity windows, amount history minimums, graph depths, policy categories and loaded screening sources. The default settings preserve the earlier deterministic behavior. Upload UTF-8 text or Markdown as an explicitly synthetic policy, provide title, category and source reference, and manage activation in the policy list. New uploads of the same title create a new version and deactivate earlier versions. Earlier reports reference immutable policy documents.

### T10 — durable background worker

Start the full Compose bank deployment after provisioning and building the application and frontend images. The worker uses the same image and only the configured bank runtime and directory credentials.

```bash
bash scripts/demo-bank-config.sh
docker compose build app frontend
docker compose -f docker-compose.yml -f docker-compose.banks.yml up -d --wait db
docker compose -f docker-compose.yml -f docker-compose.banks.yml run --rm -T maintenance python -m meridian.demo.provision provision
docker compose -f docker-compose.yml -f docker-compose.banks.yml up -d --wait app frontend worker
docker compose -f docker-compose.yml -f docker-compose.banks.yml logs -f worker
```

For the host demo, export the same locally scoped bank environment and connector settings as the earlier sections. Start API, frontend and worker in separate terminals. Use a non-conflicting local API port when the Compose API is running.

```bash
export PYTHONPATH=src LLM_PROVIDER=mock LLM_API_KEY='' HF_HUB_OFFLINE=1
.venv/bin/python -m meridian.jobs.worker
```

To stop the worker gracefully, use Ctrl-C or `docker compose -f docker-compose.yml -f docker-compose.banks.yml stop worker`. Restart with `docker compose -f docker-compose.yml -f docker-compose.banks.yml up -d worker`. Stop the bank environment while retaining data with `docker compose -f docker-compose.yml -f docker-compose.banks.yml stop app frontend worker db`.

### Independent T09 and T10 verification

With the host environment exported using the [T05 commands](#t05--common-canonical-intake), and with no other worker running while the job verifier controls recovery, run:

```bash
.venv/bin/python -m meridian.demo.provision provision
.venv/bin/python -m meridian.demo.provision verify
.venv/bin/python scripts/verify-config-jobs.py --task T09
.venv/bin/python scripts/verify-config-jobs.py --task T10
.venv/bin/python scripts/verify-integrations.py --task T07
.venv/bin/python scripts/verify-integrations.py --task T08
```

The independent T09 verifier uses real mapped synthetic REST APIs and verifies 90-day and 180-day requests with 100% attestation, different velocity counts/windows, invalid setting denial, active policy isolation, disabled checks and historical report preservation after configuration and policy changes. It restores default settings by creating a new version. The verifier snapshots and restores connector configurations.

The independent T10 verifier creates manual and API jobs in both banks, checks concurrent claiming and duplicate submissions, status visibility, notification read state, abandoned attempt recovery, and a real standalone worker SIGKILL during a controlled history request followed by process restart. Only one completed result remains for the logical job. It also exercises incomplete results and notifications during connector outages. The integration regression verifies file/API convergence and missing-record reconciliation through the new queue.

After the production frontend build, run the two-bank browser scenario with:

```bash
MERIDIAN_BROWSER_SPEC=config-jobs.spec.ts bash scripts/verify-integration-browser.sh
bash scripts/verify-integration-browser.sh
```

The browser script starts a temporary bank API, FastAPI, the standalone worker and Next.js on separate loopback ports. It shuts down those processes after Playwright exits. The new workflow covers employee MFA, configuration activation, refresh during background investigation, reports and read notifications in both bank workspaces. The browser uses the existing local synthetic employee enrollments.


### Current implementation limits

The bank-mode worker is a standalone polling process. PostgreSQL supports concurrent claims by additional worker processes; the demo has no distributed scheduler service. The legacy single-bank development token path remains synchronous. Canonical file and API alert deduplication uses the bank's stable external alert identifier. The manual internal-ID form creates an independent alert and case per submission. Bank-managed policy uploads accept UTF-8 plain text or Markdown, and hashes are verified during deterministic retrieval. The automatic and explicit model draft paths still require their independently approved source registry. Real bank endpoints, live identity-provider credentials and external AI production approval are separate dependencies.

## T11 — enhanced evidence reports and narrative

After the host environment preparation in T07, run:

```bash
.venv/bin/python scripts/verify-config-jobs.py --task T11
```

This exercises authenticated synthetic API investigations for both banks, full retrieved coverage, frozen record contexts, evidence-linked automatic mock summaries, immutable supported narratives and failed-provider recovery. To perform one controlled hosted synthetic investigation after the mock checks, retain the permitted local Groq configuration, set `LLM_PROVIDER=mock` for the mock verification and run the same command with `--live`. The hosted adapter retains its existing bounded quota, timeout, exact-passage and projection controls. The hosted step is optional.

The bank report page shows an executive summary, alert and customer details, cited historical transaction evidence, relationships and network findings, watchlist screening, policy versions and citations, missing-data coverage, human follow-up, configuration and audit information. The mock/hosted narrative is advisory and uses recorded passages. The downloadable printable HTML report opens locally and can be printed to PDF in a browser. JSON export remains available for integration. Historical runs without context or automatic narrative display their legacy reports.

## T13 — packaged two-bank demo

From the active checkout with Docker Desktop running and `uv` available:

```bash
bash scripts/demo-up.sh
```

This generates private local configuration if needed, builds both application images, provisions and verifies the existing marked demo databases and launches PostgreSQL/pgvector, FastAPI, Next.js, the standalone worker and both dummy REST APIs. The default is offline mock narrative. The launcher reuses a previously verified pinned model cache when available. A new build downloads the pinned embedding/tokenizer at build time. It enrolls fictional employees through the local password/MFA enrollment API and configures each bank's independent connector by authenticated maintenance-backed requests. Alder uses 90-day history and 12-hour velocity; Birch uses 180-day history and 48-hour velocity. The existing policies and cases are preserved.

Open [Meridian](http://127.0.0.1:3000/overview); the API health endpoint is [here](http://127.0.0.1:8000/health). Retrieve fictional credentials only in your private terminal:

```bash
.venv/bin/python scripts/demo-employees.py --show rhea@alder.example
.venv/bin/python scripts/demo-employees.py --show mila@birch.example
```

Sign in with the displayed work email/password/one-time authenticator code. For same-bank sharing use the separately enrolled `samir@alder.example` or `omar@birch.example`. Sign out between banks. Codes are single-use and rotate every 30 seconds.

In the dashboard, choose New investigation and use the seeded example, or choose Data imports and upload a sample file. Review the detected mapping, validate and confirm. Alder uses `samples/intake/alder/alerts.csv` and Birch uses `samples/intake/birch/alerts.xlsx`. Files containing existing alert IDs deduplicate. To demonstrate a new automatic investigation, copy one alert row and provide a fresh external alert ID before uploading. Open the investigation, follow its background stage, open Notifications after completion, and review the report from its linked investigation. Use Download printable report for the human-readable export or Download report for JSON. Report history provides the pinned configuration and policy versions. A different verified colleague within the same bank can open the same case ID. The other bank receives HTTP 404.

For external API intake use the [bank integration API](BANK_INTEGRATION_API.md). Issue a Birch credential from its Integrations page, submit a new canonical alert, then poll `/v1/jobs/{job_id}` and fetch the report. The local bank API supports complete, partial and unavailable synthetic requests. A `PARTIAL` transaction reference returns only 60 days of attested history; `UNAVAILABLE` returns HTTP 503. Each bank's integration settings show its separate connector and credentials.

On the running demo, the following packaged API verifier submits and deduplicates fresh complete, partial and unavailable synthetic Birch alerts and verifies employee notifications and report isolation. Prepare the host database environment from T07 first.

```bash
.venv/bin/python scripts/verify-packaged-api.py
```

For a repeat of the full Python regression after the browser suite has seeded the disposable test database, recreate only the separate `meridian-test` Compose database before migrating and testing (see TESTING.md). Do not reset the demo bank databases for regression testing.

Independent demonstration verification (the packaged worker should be stopped while running validators that directly claim jobs):

```bash
# From the host environment described in T07, while worker is stopped:
.venv/bin/python scripts/verify-integrations.py --task T07
.venv/bin/python scripts/verify-integrations.py --task T08
.venv/bin/python scripts/verify-config-jobs.py --task T09
.venv/bin/python scripts/verify-config-jobs.py --task T10
.venv/bin/python scripts/verify-config-jobs.py --task T11
# On the running packaged demo:
(cd frontend && MERIDIAN_FINAL_E2E=1 npx playwright test final-workspace.spec.ts)
```

To stop the packaged application while retaining data, or restart it:

```bash
docker compose --env-file .env --env-file .env.banks -f docker-compose.yml -f docker-compose.banks.yml stop
bash scripts/demo-up.sh
```

To independently reset a fictional bank, first stop the app, worker and mock API services so they release bank connections. Use the guarded T02 reset command (it erases only the selected bank's demo records) and relaunch the helper. Directory identities and the other bank database persist. Real bank connections, provider approval and operational controls require separate adoption work.


Verified on 2026-12-22–23, both dedicated bank databases reached migration `b709c1202215`. The packaged Compose launch and connector health checks passed. The final Chromium test covered four distinct verified employees, both mapped file formats, manual alerts, progress, notifications, printable reports, same-bank access and cross-bank denial. The independent packaged Birch API verifier passed three scenarios and replay deduplication. T07–T10 independent reruns also passed, including actual worker interruption and recovery. See the [screen captures](RESULT.MD#investigator-experience-screens) and [final results](RESULT.MD#demonstration-verification).
