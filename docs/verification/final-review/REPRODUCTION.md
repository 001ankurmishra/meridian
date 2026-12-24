# Independent final-review evidence

Recorded on the local workstation on 23 December 2026 against the active `mcode` working tree (HEAD `236e3e3`) and running packaged two-bank application. All records and employee identities in these checks are fictional. No external model call or real bank endpoint was used.

## Observed execution

| Command/check | Result |
|---|---|
| `GET http://127.0.0.1:3000/overview` | 200 |
| `GET http://127.0.0.1:8000/health` | 200 |
| Compose service state | App/frontend/database/bank-api-a/bank-api-b healthy, worker running and `LLM_PROVIDER=mock` |
| Database migration | `meridian_demo_bank_a` and `meridian_demo_bank_b` both `b709c1202215` |
| Packaged Chromium | One full two-bank scenario passed (9.2 seconds overall, 8.9 seconds scenario) |
| Focused Python | 25 passed, 1 deselected, 5.94 seconds |
| Focused AI contracts | 46 passed, 1.30 seconds, network-free hosted transport |
| Independent Chromium/API probes | Both banks passed navigation, login/logout, authenticated report access, known connector connection test, invalid duplicate-header input, foreign Origin rejection and confirmed synthetic recipient alerts. The latter returned incorrect subject activity with Complete status. |
| Read-only SQL | Reconciled actual sender and recipient source histories for both recipient alert cases. Confirmed runtime role boundaries and lack of cross-DB CONNECT grants. |
| Hosted projection | Offline `allowed()` check rejected supported 12/48-hour and 180-day report strings because of hard-coded allowlist patterns. |

Browser sign-in needed the local ignored demo employee credential file. The automated screenshot artifacts contain no entered passwords, authenticator codes, opaque session tokens or API keys. The sign-in screenshot was taken before credentials were entered. The reviewer initially invoked Playwright from the repository root, which failed to locate the expected parent-relative credential file. Running exactly the same spec from `frontend/` passed. The additional probe initially used an inaccessible select-label locator on the integrations screen; correcting the test locator allowed both banks to pass. Neither setup issue required changing application code. An initial read-only runtime SQL attempt received expected permission denied on `alembic_version`, which was independently checked via the migration owner afterwards.

## Reproduce the ordinary browser path

Run with the existing marked synthetic packaged demo running in mock mode. The automated scenario creates new synthetic investigations and import receipts, reads notifications, and signs out. It takes ten screenshots, one set per fictional bank.

```sh
cd frontend
MERIDIAN_FINAL_E2E=1 ./node_modules/.bin/playwright test final-workspace.spec.ts \
  --output=../docs/verification/final-review/browser-results
```

The recording is at [browser-results](browser-results). The [specification](../../../frontend/e2e/final-workspace.spec.ts) contains the actual assertions. Use a separate output directory for any later reproduction if the original captured screenshots are to be retained.

## Reproduce the recipient-alert and browser supplemental probe

[Browser probe](browser-probe.cjs) uses the existing Playwright installation and local employee credential file and generates fresh TOTP codes without logging them. From `frontend/`:

```sh
node ../docs/verification/final-review/browser-probe.cjs
```

This adds one new synthetic recipient alert per bank (external `CUSTOMER-1002`, transaction `TX-1001`), using CSV preview, mapping suggestion, validation and confirmation. It records a mapping named `Independent incoming review` and waits for the automatic background investigation. Both banks are using configured mock connectors and AI. The probe tests settings/history/policies, connector test and two negative API responses, then checks finding reference integrity. It writes screenshots and `independent-probe.json` to the evidence directory. Use a separate destination if rerunning for new output; the original SQL reproduction refers to the original recorded case IDs, which remain preserved. The observed results are in [independent-probe.json](independent-probe.json).

The two case IDs for the financial cross-check are:

- Alder Harbor `d89811c2-e871-4713-838c-e7d26a4b2381`
- Birch Valley `55fe1cfe-36aa-4716-8b11-9d0c8ec4aab7`

Use [ownership-check.py](ownership-check.py), which operates with the bank-scoped runtime URLs inside the app container and starts each transaction in read-only mode. From repository root:

```sh
docker compose --env-file .env --env-file .env.banks \
  -f docker-compose.yml -f docker-compose.banks.yml exec -T app python - \
  < docs/verification/final-review/ownership-check.py
```

The [recorded output](ownership-and-arithmetic.json) establishes that the alert subject is the recipient while the reported numbers reproduce only the sender's outgoing activity. The exact numbers reflect the existing synthetic demo database, which contains historical verification inputs in addition to the seeds. If the database is reset intentionally, run fresh probes and update the case IDs in the local read-only comparison. The reviewer did not reset either bank or execute a decision.

## Focused regression

The dedicated test PostgreSQL uses the documented disposable database, marker and three role URLs at loopback port 55432. No production/demo database is used by the test runner. Set the documented disposable URLs as in [TESTING.md](../../TESTING.md#41-disposable-test-database-safety-boundary-task-t0) and run from root:

```sh
HF_HUB_OFFLINE=1 LLM_PROVIDER=mock LLM_API_KEY='' .venv/bin/python -m pytest -q \
  tests/test_employee_auth.py tests/test_bank_connectors.py tests/test_intake.py \
  -k 'not canonical_atomic_replay'
```

The additional AI contract and hosted transport tests ran with the same offline environment:

```sh
HF_HUB_OFFLINE=1 LLM_PROVIDER=mock LLM_API_KEY='' .venv/bin/python -m pytest -q \
  tests/test_copilot.py tests/test_hosted.py
```

See [targeted-tests.txt](targeted-tests.txt) and [targeted-ai-tests.txt](targeted-ai-tests.txt) for stdout. The deselected database-heavy canonical replay test is part of the previously documented final full regression. No tests were added or altered.

## Database and hosted projection receipts

The [database privilege receipt](database-boundary.json) was obtained using SQLAlchemy connections under each configured runtime role. It queries `pg_roles`, `has_database_privilege(current_user, target_database, 'CONNECT')` and the current user's privilege to read `alembic_version`, without returning passwords or connection URLs. The separate migration check was `SELECT current_database(),version_num FROM alembic_version` executed as the local maintenance database owner on each marked fictional bank.

The [hosted allowlist receipt](hosted-projection-check.json) instantiates the `Passage` dataclass with the first two findings' text and valid-format synthetic finding IDs and actual recorded evidence IDs, then calls the pure function `meridian.copilot.hosted.allowed()`. It does not generate a hosted package or contact the provider. Reproduction uses the actual probe findings with one valid synthetic finding UUID and `passage_id` of `<uuid>:<kind>` for each instance. This isolates whether the current template allowlist admits the recorded 12-hour, 48-hour and 180-day passages. The report includes the limitations of this targeted check.

## Evidence preservation

No application source, tests, config, existing documentation or fixture files were edited as part of the review. The newly created files are the independent report and supporting verification artifacts under this directory. The demo database acquired the new synthetic cases, import occurrences, mapping and notification state described above. No destructive reset, live credential issuance or real data transfer was needed. The previous full-regression and failure-scenario receipts remain in the original project documentation.
