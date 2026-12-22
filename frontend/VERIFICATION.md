# Meridian browser review

The baseline is 3f50e4f. Streamlit stays available for comparison until the browser review passes. No backend paths, schemas, roles, database migrations or agents changed.

## Browser check

Open http://127.0.0.1:3000/overview with an existing senior analyst token for the local synthetic seed. Use the Token value, never the Token ID. Keep credentials out of screenshots and logs. The preview uses a separate mock API process connected to the local demo database. Creating cases or confirming decisions writes to that database. The automated suite uses a separate disposable database.

1. Start the Guided demo. Check each step and verify that the flow pauses before spending a draft request. Open the report directly or click Generate draft. Check that the latter opens the report with an offline mock label.
2. Check the case/run IDs, KYC source label, confidence, findings, evidence, prototype table, screening text and limitations. Navigate to Audit Trail, fetch history and expand technical details.
3. Check the read-only decision summary and empty action selector. Cancel a confirmation to leave the case unchanged. Submit only if you want a recorded synthetic decision.
4. Create another case with a blank transaction ID. Verify the incomplete warning and result. Reopen the first UUID and check session isolation. Sign out.
5. Compare the sidebar, rail and mobile drawer, labels, table scrolling and keyboard focus at 375, 768 and 1440 px.

The original Streamlit service may still be configured for hosted drafting. Fetching its report can make a live call. Use the mock Next.js preview for this check.

## Reproduction

From the repository root with the existing seeded demo stack running, launch an isolated mock preview. Use these commands only when the two named preview containers do not already exist. Use the same loopback host shown above because the server checks the exact Origin.

```sh
docker compose build frontend
docker compose run --no-deps --detach --name meridian-preview-api -e LLM_PROVIDER=mock -e LLM_API_KEY= app
docker compose run --no-deps --detach --service-ports --name meridian-preview-web -e MERIDIAN_SESSION_KEY="$(openssl rand -hex 32)" -e MERIDIAN_API_BASE_URL=http://meridian-preview-api:8000 frontend
```

For a fresh disposable test database, use Python 3.11 and Node 24.24.0. The three test URLs below match CI. The test guard checks loopback, the database name, roles and disposable marker. Use a subshell to avoid replacing your demo URLs. Run backend tests before the browser suite. The latter seeds if necessary, creates synthetic cases, uses temporary tokens, revokes them at teardown and leaves test data on the disposable volume. It uses ports 18100 and 13100. Browser test setup calls FastAPI from the test runner. The browser itself uses Next.js.

```sh
docker compose -f docker-compose.test.yml up -d --wait db
(
  export DATABASE_URL=postgresql+psycopg://meridian_user:meridian_pass@localhost:55432/meridian_test
  export APP_DATABASE_URL=postgresql+psycopg://meridian_app:meridian_app_pass@localhost:55432/meridian_test
  export LOADER_DATABASE_URL=postgresql+psycopg://meridian_loader:meridian_loader_pass@localhost:55432/meridian_test
  export LLM_PROVIDER=mock LLM_API_KEY='' PYTHONPATH="$PWD/src"
  uv sync --frozen --group ui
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
| test_seed_integrity | test_streamlit_ui_smoke.py — test_seed_integrity (retain and move intact in Phase 4) |

### Changed files through Phase 3

~~~text
.dockerignore
.env.example
.github/workflows/ci.yml
.gitignore
docker-compose.yml
frontend/.dockerignore
frontend/Dockerfile
frontend/e2e/assign.py
frontend/e2e/helpers.ts
frontend/e2e/responsive.spec.ts
frontend/e2e/roles.spec.ts
frontend/e2e/run.py
frontend/e2e/security.spec.ts
frontend/e2e/smoke.spec.ts
frontend/eslint.config.mjs
frontend/next.config.ts
frontend/package-lock.json
frontend/package.json
frontend/playwright.config.ts
frontend/src/app/api/[...parts]/route.ts
frontend/src/app/cases/[caseId]/audit/page.tsx
frontend/src/app/cases/[caseId]/decision/page.tsx
frontend/src/app/cases/[caseId]/investigation/page.tsx
frontend/src/app/cases/[caseId]/report/page.tsx
frontend/src/app/cases/new/page.tsx
frontend/src/app/globals.css
frontend/src/app/layout.tsx
frontend/src/app/overview/page.tsx
frontend/src/app/page.tsx
frontend/src/components/shell.tsx
frontend/src/components/ui.tsx
frontend/src/features/actions.ts
frontend/src/features/draft.tsx
frontend/src/features/evidence.tsx
frontend/src/features/runs.tsx
frontend/src/lib/client.ts
frontend/src/lib/contracts.ts
frontend/src/lib/gateway.ts
frontend/tests/gateway.test.ts
frontend/tests/parity.test.tsx
frontend/tsconfig.json
frontend/vitest.config.mts
frontend/VERIFICATION.md
~~~
