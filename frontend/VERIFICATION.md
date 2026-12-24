# Meridian browser review

The baseline is 3f50e4f. The maintainer approved the browser review. Phase 4 removed Streamlit in 53b30b3. That browser migration did not change backend paths or schemas. T03/T04 subsequently added the bank identity and Investigator workflow.

## Browser check

Follow the [two-bank demo guide](../docs/TWO_BANK_DEMO.md) for employee and SSO verification. The legacy single-bank smoke flow uses an Investigator development token at http://127.0.0.1:3000/overview. Use the Token value, never the Token ID. Keep credentials out of screenshots and logs. The local workspace connects through Next.js to the demo API. Use mock mode for testing. Creating cases or confirming decisions writes to that database. The automated suite uses a separate disposable database.

1. Start the Guided demo. Check each step and verify that the flow pauses before spending a draft request. Open the report directly or click Generate draft. Check that the latter opens the report with an offline mock label.
2. Check the case/run IDs, KYC source label, confidence, findings, evidence, prototype table, screening text and limitations. Navigate to Audit Trail, fetch history and expand technical details.
3. Check the read-only decision summary and empty action selector. Cancel a confirmation to leave the case unchanged. Submit only if you want a recorded synthetic decision.
4. Create another case with a blank transaction ID. Verify the incomplete warning and result. Reopen the first UUID and check session isolation. Sign out.
5. Compare the sidebar, rail and mobile drawer, labels, table scrolling and keyboard focus at 375, 768 and 1440 px.

## Reproduction

Follow the [Docker setup](../README.md#local-docker-demonstration) for a new installation. For an existing seeded installation, launch the mock workspace from the repository root. Signing in again is required after rotating the session key.

```sh
export MERIDIAN_SESSION_KEY="$(openssl rand -hex 32)"
export LLM_PROVIDER=mock LLM_API_KEY=''
docker compose up -d --wait --build app frontend
```

For a fresh disposable test database, use Python 3.11 and Node 24.24.0. The three test URLs below match CI. The test guard checks loopback, the database name, roles and disposable marker. Use a subshell to avoid replacing your demo URLs. Run backend tests before the browser suite. The latter seeds if necessary, creates synthetic cases, uses temporary tokens, revokes them at teardown and leaves test data on the disposable volume. It uses ports 18100 and 13100. Browser test setup calls FastAPI from the test runner. The browser itself uses Next.js.

```sh
docker compose -f docker-compose.test.yml up -d --wait db
(
  export DATABASE_URL=postgresql+psycopg://meridian_user:meridian_pass@localhost:55432/meridian_test
  export APP_DATABASE_URL=postgresql+psycopg://meridian_app:meridian_app_pass@localhost:55432/meridian_test
  export LOADER_DATABASE_URL=postgresql+psycopg://meridian_loader:meridian_loader_pass@localhost:55432/meridian_test
  export LLM_PROVIDER=mock LLM_API_KEY='' PYTHONPATH="$PWD/src"
  uv sync --frozen
  uv run --frozen --no-sync pytest tests -q
  (cd frontend && npm ci && npm run lint && npm run typecheck && npm test && npm run build && npx playwright install chromium)
  uv run --frozen --no-sync python frontend/e2e/run.py
)
uv run --frozen --no-sync ruff check .
uv run --frozen --no-sync mypy src/
uv run --frozen --no-sync python scripts/check_docs.py
gitleaks git --redact .
(cd frontend && npm audit)
uv run --frozen --no-sync pip-audit
```

## After browser approval

With Streamlit removed, the guarded Python suite passed 1,183 tests with five warnings. The [standalone seed test](../tests/test_seed_integrity.py) preserves both idempotence and mismatch checks. The HTTP evaluation demo imports requests, so it remains a direct Python dependency.

A fresh install passed ESLint, strict TypeScript, 43 Vitest tests, the production build, npm audit and 27 Chromium tests. The API browser runner used the mock provider. The Python audit still reports Transformers 5.17.0 (CVE-2026-145808). Pillow left the lockfile with the UI dependency group. See [current status](../docs/STATE.md).

The final Compose app, frontend and database passed their health checks. The regular frontend returned HTTP 200 on Overview and Case Intake. A synthetic invalid bearer returned 401 with a request ID, a foreign Origin returned 403 and an unsupported proxy path returned 404. These checks used the mock app. The Python container had requests 2.34.2 and no Streamlit import or UI source. The frontend had no LLM or database credentials. The temporary preview containers were removed. Rebuilding used a BuildKit cache of locally available locked Python packages.

Ruff, mypy (132 source files), the documentation checker (74 Markdown files) and staged Gitleaks passed. Browser automation used Chromium against a disposable database, separate from the Compose smoke checks. Hosted CI, live model calls, Firefox and Safari were outside this local run.

## Phase 3 evidence

Local results with the existing Python virtual environment, mock drafting and disposable PostgreSQL. The local run used cached embedding weights offline. The commands above are a reproduction recipe. No hosted CI execution is claimed.

| Area | Observed result | Limits |
| --- | --- | --- |
| Existing backend and Streamlit | 1,229 passed, 5 warnings | Original UI tests retained |
| Vitest | 43 passed | Components, safe errors, encryption, expiry, origin and route handling. Timeout deadlines asserted with a spy. |
| Playwright | 27 passed in Chromium | Includes every role, all decisions, real complete and incomplete report and audit contracts, denied writes, empty triage, session clearing and the three widths. Some error responses and the timeout were injected. No Firefox or Safari run. |
| TypeScript, ESLint, build | Passed | npm reported ESLint peer range warnings. Next ignored an unrelated lockfile outside the repo. |
| Docker | Built and started preview. Both containers healthy. Overview 200 and synthetic invalid credential 401 with request ID. | Original UI and app remained running. Preview has no hosted key. |
| Ruff, mypy, docs | Passed, including 132 Python source files in mypy and 73 Markdown files including this handoff | The Python browser runner emitted a resource tracker warning at shutdown. |
| Gitleaks 8.30.1 | No leaks in the staged changes or 212 commits before the Phase 3 commit | Secret scanning cannot prove absence of all leaks. |
| npm audit | 0 vulnerabilities | Local npm result only |
| pip-audit | Failed on existing Pillow 13.0.0 (CVE-2026-137940) and Transformers 5.17.0 (CVE-2026-145808) | No Pillow fix listed. Audit listed Transformers 5.25.0. Python dependency changes are outside this phase. |

### Parity evidence by original test

The original function names identify assertions, including their parameter variants. The right column names the passing replacement or the retained backend test. Browser scenarios cover several original tests at once. The draft request now needs a click. The decision form requires confirmation and never selects a default. Identity refreshes from the server on navigation. Step completion records observed successes only. The draft and failure fixtures in component tests are test-only.

#### test_ui_states.py

| Original | Passing coverage |
| --- | --- |
| test_screening_uses_authoritative_rendered_text | parity.test.tsx — test_screening_uses_authoritative_rendered_text |
| test_only_complete_investigation_shows_success | parity.test.tsx — test_only_complete_investigation_shows_success |
| test_timeout_does_not_echo_exception_or_claim_failure_of_operation | parity.test.tsx — test_timeout_does_not_echo_exception_or_claim_failure_of_operation |
| test_seeded_demo_defaults_and_guidance | parity.test.tsx — test_seeded_demo_defaults_and_guidance |
| test_missing_transaction_is_explicitly_incomplete | parity.test.tsx — test_missing_transaction_is_explicitly_incomplete |
| test_backend_incomplete_code_has_specific_guidance | parity.test.tsx — test_backend_incomplete_code_has_specific_guidance |
| test_copilot_draft_renders_successful_draft | parity.test.tsx — test_copilot_draft_renders_successful_draft |
| test_copilot_draft_abstention_renders_honestly | parity.test.tsx — test_copilot_draft_abstention_renders_honestly |
| test_copilot_draft_not_called_for_ineligible_run_status | parity.test.tsx — test_copilot_draft_not_called_for_ineligible_run_status |
| test_copilot_draft_not_called_if_missing_run_id | parity.test.tsx — test_copilot_draft_not_called_if_missing_run_id |
| test_copilot_draft_unavailable_status_rendered_safely | parity.test.tsx — test_copilot_draft_unavailable_status_rendered_safely |
| test_copilot_draft_http_503_error_handled_gracefully | parity.test.tsx — test_copilot_draft_http_503_error_handled_gracefully |
| test_copilot_draft_network_timeout_handled_gracefully | parity.test.tsx — test_copilot_draft_network_timeout_handled_gracefully |
| test_report_persists_across_rerun_and_audit_navigation | smoke.spec.ts — test_guided_demo_creates_investigates_and_opens_report |
| test_no_candidate_match_has_no_success_styling | parity.test.tsx — test_no_candidate_match_has_no_success_styling |
| test_prototype_notice_present_when_risk_signals_render | parity.test.tsx — test_prototype_notice_present_when_risk_signals_render |
| test_no_risk_score_widget_exists | parity.test.tsx — test_no_risk_score_widget_exists |
| test_session_progress_reflects_only_performed_actions | security.spec.ts — test_session_progress_reflects_only_performed_actions |
| test_unknown_status_renders_raw_without_guessing | parity.test.tsx — test_unknown_status_renders_raw_without_guessing |
| test_multi_case_session_isolation | security.spec.ts — case isolation, failed retry, already investigated and generic 422 |
| test_investigate_disables_button_and_isolates_per_case | security.spec.ts — test_investigate_disables_button_and_isolates_per_case |
| test_investigate_422_non_failed_run_disables_button | security.spec.ts — case isolation, failed retry, already investigated and generic 422 |
| test_investigate_failed_allows_retry | security.spec.ts — case isolation, failed retry, already investigated and generic 422 |
| test_case_intake_explains_missing_transaction_id_pre_submit | parity.test.tsx — test_case_intake_explains_missing_transaction_id_pre_submit |
| test_decision_form_role_aware_and_caches_me | parity.test.tsx — role-aware decision actions for %s |
| test_decision_form_admin_cannot_decide | parity.test.tsx — test_decision_form_admin_cannot_decide |
| test_decision_form_403_maps_to_clear_message | security.spec.ts — test_decision_form_403_maps_to_clear_message |
| test_decision_form_me_401_blocks_form | security.spec.ts — test_decision_form_me_401_blocks_form |
| test_status_display_map_covers_all_decision_statuses | parity.test.tsx — test_status_display_map_covers_all_decision_statuses |
| test_guided_demo_creates_investigates_and_opens_report | smoke.spec.ts — test_guided_demo_creates_investigates_and_opens_report |

#### test_streamlit_ui_smoke.py

| Original | Passing coverage |
| --- | --- |
| test_ui_smoke_startup | smoke.spec.ts — test_ui_smoke_startup |
| test_ui_smoke_happy_path | roles.spec.ts — test_ui_smoke_happy_path |
| test_ui_smoke_auth_boundary | smoke.spec.ts — test_ui_smoke_auth_boundary |
| test_seed_integrity | tests/test_seed_integrity.py — test_seed_integrity |

## Final migration file inventory

Compared with main at 3f50e4f. A means added, M means modified and D means deleted. This lists tracked project files, excluding ignored local builds, generated test artifacts and disposable data.

```text
M	.dockerignore
M	.env.example
M	.github/workflows/ci.yml
M	.gitignore
D	.streamlit/config.toml
M	CLAUDE.md
M	Dockerfile
M	README.md
M	docker-compose.yml
M	docs/ARCHITECTURE.md
M	docs/DECISIONS.md
M	docs/DESIGN.md
M	docs/FEATURES.md
M	docs/ROADMAP.md
M	docs/SECURITY.md
M	docs/STATE.md
M	docs/TESTING.md
A	docs/decisions/0013-investigation-workspace.md
M	docs/portfolio/claims-sheet.md
M	docs/portfolio/screenshot-guide.md
A	frontend/.dockerignore
A	frontend/Dockerfile
A	frontend/VERIFICATION.md
A	frontend/e2e/assign.py
A	frontend/e2e/helpers.ts
A	frontend/e2e/responsive.spec.ts
A	frontend/e2e/roles.spec.ts
A	frontend/e2e/run.py
A	frontend/e2e/security.spec.ts
A	frontend/e2e/smoke.spec.ts
A	frontend/eslint.config.mjs
A	frontend/next.config.ts
A	frontend/package-lock.json
A	frontend/package.json
A	frontend/playwright.config.ts
A	frontend/src/app/api/[...parts]/route.ts
A	frontend/src/app/cases/[caseId]/audit/page.tsx
A	frontend/src/app/cases/[caseId]/decision/page.tsx
A	frontend/src/app/cases/[caseId]/investigation/page.tsx
A	frontend/src/app/cases/[caseId]/report/page.tsx
A	frontend/src/app/cases/new/page.tsx
A	frontend/src/app/globals.css
A	frontend/src/app/layout.tsx
A	frontend/src/app/overview/page.tsx
A	frontend/src/app/page.tsx
A	frontend/src/components/shell.tsx
A	frontend/src/components/ui.tsx
A	frontend/src/features/actions.ts
A	frontend/src/features/draft.tsx
A	frontend/src/features/evidence.tsx
A	frontend/src/features/runs.tsx
A	frontend/src/lib/client.ts
A	frontend/src/lib/contracts.ts
A	frontend/src/lib/gateway.ts
A	frontend/tests/gateway.test.ts
A	frontend/tests/parity.test.tsx
A	frontend/tsconfig.json
A	frontend/vitest.config.mts
M	pyproject.toml
A	tests/test_seed_integrity.py
D	tests/test_streamlit_ui_smoke.py
D	tests/test_ui_states.py
D	ui/streamlit_app.py
D	ui/theme.py
M	uv.lock
```

## Claude project update

Compared with the 2026-12-21 Claude project folder, replace the ten documents below. Keep all other existing files.

- CLAUDE.md
- README.md
- docs/ARCHITECTURE.md
- docs/DECISIONS.md
- docs/DESIGN.md
- docs/FEATURES.md
- docs/ROADMAP.md
- docs/SECURITY.md
- docs/STATE.md
- docs/TESTING.md

Add [ADR-0013](../docs/decisions/0013-investigation-workspace.md) and this verification guide. Include the unchanged [ADR-0007](../docs/decisions/0007-authentication-model.md) if you want the original authentication decision available alongside the browser extension. Do not upload environment files, tokens or database contents.


## T05/T06 import verification

See [the independent intake checks and browser commands](../docs/TWO_BANK_DEMO.md#independent-t06-verification-and-browser-reproduction).
The new Chromium scenario passed Alder CSV, Birch XLSX, password/MFA,
manual mapping correction, approved template reuse, completed history,
case-source provenance, cross-bank report denial and the narrow viewport.
The legacy suite passed 26 tests with two separately gated scenarios skipped.
Vitest, ESLint, strict TypeScript and the production build passed.

## T07/T08 integration verification

The [new integration scenario](e2e/integrations.spec.ts) is independently gated. Follow the [two-bank guide](../docs/TWO_BANK_DEMO.md#browser-and-regression-reproduction) and run the wrapper from the repository root after building the frontend and running both independent API verifiers. It verifies credential issuance/revocation, actual configured and mapped bank retrieval, report coverage warnings, activity, bank-specific authentication and a mobile viewport. The original Chromium runner passed 26 checks and skips the three independently gated bank scenarios. The new integration Chromium run passed separately. Vitest passed 41 checks, strict TypeScript, ESLint and the production build passed.
