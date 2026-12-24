# Meridian V1.1 Final Review (Self-Assessment)

> **Important disclosure:** This document is a **self-assessment written by the implementing agent** on branch `v1.1-remediation` (2026-12-24, Alembic head `b709c1202222`). It is **not an independent security, compliance, model-risk, or usability review**. All verification used fictional synthetic data and `LLM_PROVIDER=mock`. **No production readiness, regulatory compliance, WCAG conformance, or AML detection-effectiveness claim is made.**

## 1. Executive summary

Meridian V1.1 remediated the critical recipient-misattribution defect (`C01`), hardened evidence semantics, reproducibility, control-plane entitlements, credentials, abuse controls, provider governance, isolation/startup checks, audit/retention, financial contracts, connector reliability, scalability, operational visibility, hosted projection validation, release packaging, workspace UX, and documentation drift across branch `v1.1-remediation`.

Final finding counts across the 18 findings from [FINAL_REVIEW.MD](FINAL_REVIEW.MD):

- **`VERIFIED` (13):** `C01`, `H01`, `H03`, `H04`, `H05`, `H06`, `M01`, `M02`, `M03`, `M04`, `M05`, `M07`, `L01`.
- **`IN_PROGRESS` (5):** `H02` (source namespaces / authority precedence and unsupported correction types unbuilt), `H07` / `H08` / `H09` (code scope verified; institutional/external controls pending), `M06` (CI run `51561323980` passed 5/5 at `0e6c2cb`; no tag, Trivy report-only and `app` image only, two-bank browser specs not in CI, no image signing).

## 2. Architecture (current at `b709c1202222`)

- **Web gateway:** Next.js (`frontend/`) holding encrypted opaque sessions, allowlisted API proxy (`frontend/src/lib/gateway.ts`), streaming body caps, and progressive-disclosure investigator UI.
- **API & worker:** FastAPI modular monolith (`src/meridian/main.py`) + standalone PostgreSQL-backed worker (`src/meridian/jobs/worker.py`). Worker runs **one daemon thread per bank** (`run_loop` / `run_bank_loop`), writes per-bank heartbeats (`worker_heartbeats`), claims jobs with `FOR UPDATE SKIP LOCKED` + session advisory locks, and fails closed on startup (`validate_bank_mode_startup()`) in bank mode.
- **Database topology:** Central identity/governance directory (`meridian_demo_directory`) plus separate per-bank PostgreSQL/pgvector databases (`meridian_demo_bank_a`, `meridian_demo_bank_b`) at Alembic `b709c1202222`. Default SQLAlchemy pool: `DB_POOL_SIZE=3`, `DB_MAX_OVERFLOW=2` (`10*N + 10` total across `app` + `worker`, fitting up to 8 banks in 97 usable PG connections).
- **Graph & snapshots:** Bounded layer-by-layer SQL BFS walk (`traverse_bounded_subgraph()`, `MAX_SUBGRAPH_NODES=500`, `MAX_SUBGRAPH_EDGES=2000`), single traversal per job reused across subgraph, cycle, chain, and `capture_graph_scope()`. Snapshot v5 records `graph_scope`, relationship timestamps, source manifest hashes, embedding model/revision, and unmapped edges. Truncated or missing `graph_scope` uses conservative stale-source gating.
- **AI layer:** Deterministic reports are authoritative. Advisory drafts/narratives use `meridian-hosted-extractive-v2` (`src/meridian/copilot/hosted.py`) in hosted mode, sending only bounded typed templates (no policy text, beneficiary age, or watchlist entries) and logging omitted passage counts. Local verification uses `LLM_PROVIDER=mock`.
- **Health & readiness:** `GET /health` reports database connectivity; `GET /ready` additionally verifies per-bank `worker_heartbeats` freshness (`<= 30s`).

## 3. All 18 findings: status and evidence

See [V1_1_REMEDIATION.md](V1_1_REMEDIATION.md) for commit-by-commit details and limitations.

| ID | Severity | Status | Evidence / test suite | Key remaining limitation |
|---|---|---|---|---|
| C01 | Critical | VERIFIED | `tests/test_c01_subject_integrity.py`; migrations `b709c1202216`–`b709c1202218`; S6 & final probes | Incoming-transaction analysis unbuilt; intake/SQL still derive ownership separately |
| H01 | High | VERIFIED | `tests/test_h01_evidence_semantics.py` | Non-bank mode stays `local_only_unattested` |
| H02 | High | IN_PROGRESS | `tests/test_h02_record_corrections.py`, `tests/test_h02_correction_workflow.py`, `tests/test_h02_connector_proposals.py`, `tests/test_h02_b3_hardening.py`; migrations `b709c1202220`–`b709c1202221` | No four-eyes; self-approval allowed; source namespaces & unsupported correction types unbuilt |
| H03 | High | VERIFIED | `tests/test_h03_reproducibility.py`, `tests/test_h03_b3_graph_scope.py` (including truncated `graph_scope`) | Unmapped `TRANSACTED_WITH` edges remain unmodifiable; late-arriving new tx do not stale old runs |
| H04 | High | VERIFIED | `tests/test_h04_control_plane.py` | No four-eyes approval |
| H05 | High | VERIFIED | `tests/test_h05_credentials.py` | Manual rotation cadence still operator responsibility |
| H06 | High | VERIFIED | `tests/test_h06_abuse_controls.py` | Single-host SQLite hosted-AI quota; targeted account lockout possible |
| H07 | High | IN_PROGRESS | `tests/test_h07_provider_governance.py` | Independent data classification & provider agreements are `EXTERNAL` |
| H08 | High | IN_PROGRESS | `tests/test_h08_isolation_secrets.py` | Separate workloads/clusters, KMS/vault, automated rotation, DB/ingress TLS are `EXTERNAL` |
| H09 | High | IN_PROGRESS | `tests/test_h09_audit_retention.py`; migration `b709c1202219` | WORM sink, scheduled purge/legal hold, per-tenant restore drill are `EXTERNAL`; free-text decision reason not auto-redacted |
| M01 | Medium | VERIFIED | `tests/test_m01_financial_contract.py` | Booking time, status fields, FX, and 3-decimal currencies unsupported |
| M02 | Medium | VERIFIED | `tests/test_m02_scalability.py`; `scripts/benchmark_m02.py` | Async policy embedding, idle engine eviction, and edge-endpoint index unbuilt |
| M03 | Medium | VERIFIED | `tests/test_m03_worker_ops.py`; migration `b709c1202222`; `scripts/demo-rebuild.sh` | External alerting/paging/metrics unbuilt; PID-1 `SIGKILL` from inside container ignored by Linux |
| M04 | Medium | VERIFIED | `tests/test_m04_hosted_projection.py` | Amount-deviation internal-transfer caveat lives in `interpretation` (omitted by `project()`) |
| M05 | Medium | VERIFIED | `tests/test_m05_connector_reliability.py` | No circuit breaker or egress telemetry |
| M06 | Medium | IN_PROGRESS | `pyproject.toml`, `docker-compose.release.yml`, `scripts/verify-all.sh`, `.github/workflows/ci.yml`, GitHub Actions run `51561323980` (`0e6c2cb`, 5/5 passed) | No release `git tag`; Trivy report-only (`exit-code: "0"`) and `app` image only; two-bank browser specs not in CI; no image signing |
| M07 | Medium | VERIFIED | `tests/test_m07_history_and_ops.py`, `frontend/tests/m07.test.tsx`, `frontend/e2e/` (final `scripts/verify-all.sh` passed with 0 skipped two-bank specs) | No WCAG conformance audit or task-based usability study |
| L01 | Low | VERIFIED | Aligned `DATABASE_SCHEMA.md`, `STATE.md`, `SECURITY.md`, `TWO_BANK_DEMO.md`, `ARCHITECTURE.md`, `TESTING.md`, `RESULT.MD`, `FINAL_REVIEW_V1_1.MD` | Historical T01–T13 sections retained verbatim as dated records |

## 4. Original vs corrected C01 (recipient-side alerts)

| Bank | Original V1 probe (`docs/verification/final-review/independent-probe.json`) | Corrected V1.1 S6 probe ([independent-probe.json](verification/v1_1/S6/independent-probe.json)) |
|---|---|---|
| Alder Harbor (`Alder Synthetic Supplier`, `TX-1001`) | Case `d89811c2-e871-4713-838c-e7d26a4b2381` — **`COMPLETE`**, `coverage.complete: true` (sender's outgoing history attributed to recipient) | Case `a4fa3dcd-a9b4-41e3-a678-449d5a9a5040` — **`INCOMPLETE_INSUFFICIENT_EVIDENCE`**, `coverage: null`, policy reference finding only, `narrative: "ABSTAIN"`, `unresolvedFindingReferences: []` |
| Birch Valley (`Birch Synthetic Contractor`, `TX-1001`) | Case `55fe1cfe-36aa-4716-8b11-9d0c8ec4aab7` — **`COMPLETE`**, `coverage.complete: true` (sender's outgoing history attributed to recipient) | Case `d765a405-6303-4d70-a5e1-1c01211ca8e1` — **`INCOMPLETE_INSUFFICIENT_EVIDENCE`**, `coverage: null`, policy reference finding only, `narrative: "ABSTAIN"`, `unresolvedFindingReferences: []` |

Historic quarantined runs refuse `APPROVE`/`REJECT` (enforced by `src/meridian/review/decisions.py` and immutable trigger `b709c1202218`).

## 5. Security, integrity, AI, and UX assessments

- **Security:** Per-bank DB roles, revoked `PUBLIC CONNECT` on `meridian_db`, fail-fast bank-mode startup validation, SSRF/DNS guards on connectors and OIDC, `--no-proxy-headers` default, streaming gateway body caps, per-email login throttling before scrypt, credential expiry/revocation/last-used tracking, atomic audits on intake/job/export/auth events, and `0` known vulnerabilities from `pip-audit` (`pypdf 7.4.2`) and `npm audit`. External controls (KMS/vault, TLS, separate clusters, WORM audit sink, four-eyes approval) remain unbuilt/external.
- **Data integrity:** Append-only `intake_record_versions` and `intake_record_heads` (runtime `INSERT` revoked), `SECURITY DEFINER` `apply_record_correction(uuid)` and `register_initial_record_version(text,text,text,text)`, `BEFORE INSERT` guard requiring `PENDING` proposals, immutable `subject_integrity_issue`/`evidence_integrity_issue` trigger, effective-time monotonicity (`recorded, not applied`), snapshot v5 `graph_scope`, and conservative stale gating for missing/truncated scopes.
- **AI safety:** `LLM_PROVIDER=mock` throughout verification. `meridian-hosted-extractive-v2` restricts outbound sentences to strict typed regexes with bounded windows (`1..365` days, `1..168` hours), valid ISO 4217 non-3-decimal currencies, exact suffixes, and omitted-passage counts. Policy text, beneficiary age, and watchlist text never leave the database.
- **UX (M07):** Case history and dashboard display customer, external alert reference, alert type/time, rerun badges (`Rerun #N` / `N runs`), evidence completeness, and coverage labels, with search, status/evidence filters, and sorting. Report view places stats, warnings, and Executive summary first, with raw UUID/config/technical tables collapsed in `<details>` while keeping exports complete. Integrations uses a guided connector form with mapping filter and explicit admin confirmations (`Save connector`, `Approve mapping`, `Revoke`). **No WCAG conformance or usability-test claim is made.**

## 6. M02 apples-to-apples graph benchmark (`scripts/benchmark_m02.py`)

Run against disposable `meridian_test` (`entities=2,000`, `max_hops=3`, `as_of=2026-06-15T12:00Z`, `MAX_SUBGRAPH_NODES=500`, `MAX_SUBGRAPH_EDGES=2000`, median of 3, `tracemalloc` peak):

| Edges | Old `ms` | Old `MiB` | Old nodes / rels / trunc | New `ms` | New `MiB` | New nodes / rels / trunc | Exact match |
|---:|---:|---:|---|---:|---:|---|---:|
| `500` | `31.06` | `1.41` | `2 / 1 / False` | `3.01` | `0.02` | `2 / 1 / False` | `True` |
| `2,000` | `108.50` | `4.44` | `15 / 14 / False` | `3.77` | `0.04` | `15 / 14 / False` | `True` |
| `5,000` | `282.90` | `9.16` | `122 / 136 / False` | `12.14` | `0.17` | `122 / 136 / False` | `True` |
| `20,000` | `1136.43` | `31.84` | `500 / 1645 / True` | `59.80` | `3.62` | `500 / 1667 / True` | `False`* |

*At `20,000` edges, both hit the `500`-node cap (`truncated=True`), so the selected 500-node frontier differs: old BFS iterates arbitrary Python `set`/NetworkX insertion order while the new SQL walk orders deterministically by `relationship_id`. `tests/test_m02_scalability.py` additionally verifies deterministic repeated node-cap truncation (`505`-node star) and exact edge-cap truncation (`2,005` parallel edges → sorted first `2,000`).

## 7. Test & verification results (pre-push run after independent-review fixes)

Full `MERIDIAN_VERIFY_TAG=pre-push bash scripts/verify-all.sh` (2026-12-24, `5m17s`, exit `0`):

| Check | Result |
|---|---|
| `ruff check .` | `All checks passed!` |
| `mypy src/` | `Success: no issues found in 166 source files` |
| Frontend `eslint` + `tsc --noEmit` + `next build --webpack` | Passed |
| Vitest | **`44 passed`** (3 test files: `gateway`, `m07`, `parity`) |
| Full `pytest -q` (disposable `meridian_test`) | **`1365 passed, 5 warnings in 108.05s`** |
| Legacy Chromium `frontend/e2e/run.py` | **`26 passed, 5 skipped (14.4s)`** (the 5 skipped are the separate two-bank specs run immediately below) |
| `final-workspace.spec.ts` | **`1 passed (9.1s)`** |
| `integrations.spec.ts` | **`1 passed (3.6s)`** |
| `config-jobs.spec.ts` | **`1 passed (8.5s)`** |
| `intake.spec.ts` | **`1 passed (3.2s)`** |
| `banks.spec.ts` | **`1 passed (3.6s)`** |
| C01 recipient probe ([pre-push receipt](verification/v1_1/pre-push/independent-probe.json)) | Alder `dc984280-7986-469a-b8a7-805f3a1c7f8f` & Birch `193ab65d-09ac-4004-9c98-06675633fcda` both **`INCOMPLETE_INSUFFICIENT_EVIDENCE`**, `coverage: null`, `narrative: "ABSTAIN"`, `unresolvedFindingReferences: []`, `signedOutReport: 401`, `foreignOrigin: 403`, `badCsv: 422` |
| `scripts/check_docs.py` | `Checked 79 Markdown files` |
| `gitleaks` (incremental & full history) | No leaks found |
| `git diff --check` | Clean |

Earlier Slice 6 audits (no dependency changes in Slice 7): `.venv/bin/pip-audit` `No known vulnerabilities found` (`pypdf 7.4.2`); `cd frontend && npm audit` `found 0 vulnerabilities`.

GitHub Actions CI run `51561323980` (2026-12-24, PR #53, commit `0e6c2cb`): **all 5/5 jobs passed** (`test` `5m39s`, `frontend` `1m00s`, `secret-scan` `13s`, `verify-docker-init` `20s`, `two-bank` `6m46s`) with 4 artifacts uploaded (`python-sbom` `68442` bytes, `frontend-sbom` `4615` bytes, `gitleaks-results.sarif` `7107` bytes, `release-manifest` `326` bytes). `M06` remains `IN_PROGRESS`: no release `git tag`, Trivy is report-only (`exit-code: "0"`) and scans `app` only, two-bank browser specs do not run in CI, and there is no image signing. Artifact download returned `HTTP 401` unauthenticated, so `release-manifest` contents were not inspected locally.

## 8. 26 final scenarios matrix

| # | Scenario | Automated test / receipt |
|---:|---|---|
| 1 | Two-bank auth (password/MFA & OIDC) | `frontend/e2e/banks.spec.ts` |
| 2 | Same-bank collaboration (colleague read/review) | `frontend/e2e/final-workspace.spec.ts`, `frontend/e2e/banks.spec.ts` |
| 3 | Cross-bank rejection | `frontend/e2e/banks.spec.ts`, `frontend/e2e/integrations.spec.ts`, `tests/test_h04_control_plane.py::test_h04_every_admin_route_entitlement_and_cross_bank_matrix` |
| 4 | Manual, file, API, and connector intake channels | `tests/test_c01_subject_integrity.py::test_intake_direction_matrix`, `frontend/e2e/intake.spec.ts`, `frontend/e2e/integrations.spec.ts` |
| 5 | Scoped credential lifecycle (issue, TTL, rotate, overlap, revoke, deactivate) | `tests/test_h05_credentials.py` (5 tests) |
| 6 | Intake deduplication & conflict detection | `tests/test_h02_record_corrections.py`, `tests/test_h02_correction_workflow.py::test_h02_file_preview_then_approval_and_api_entitlement_enforcement`, `frontend/e2e/intake.spec.ts` |
| 7 | Sender direction arithmetic & `COMPLETE` | `tests/test_c01_subject_integrity.py::test_sender_regression_arithmetic_and_complete` |
| 8 | Recipient direction abstention & refusal | `tests/test_c01_subject_integrity.py::test_recipient_abstains_completely`, `docs/verification/v1_1/final/independent-probe.json` |
| 9 | Unrelated / external non-sender direction | `tests/test_c01_subject_integrity.py::test_external_destination_non_sender_abstains`, `tests/test_c01_subject_integrity.py::test_intake_direction_matrix` |
| 10 | Partial history & missing mandatory evidence | `tests/test_h01_evidence_semantics.py::test_connector_disabled_broken_partial_and_disabled_primary_check`, `frontend/e2e/integrations.spec.ts` |
| 11 | Connector outage / trickle / DNS / 429 / pagination | `tests/test_m05_connector_reliability.py` (6 tests) |
| 12 | Late-arriving data & REPEATABLE READ consistency | `tests/test_h03_reproducibility.py::test_checks_share_one_repeatable_read_snapshot_across_graph_policy_and_watchlist` |
| 13 | Record corrections (proposal, approval, monotonicity, frozen report, stale gate) | `tests/test_h02_correction_workflow.py`, `tests/test_h02_b3_hardening.py`, `tests/test_h03_b3_graph_scope.py` |
| 14 | Versioned investigation settings & policy lineage | `frontend/e2e/config-jobs.spec.ts`, `tests/test_h01_evidence_semantics.py::test_external_report_endpoint_respects_supersedes_and_tiebreak` |
| 15 | Enriched history, search/filter/sort & distinct reruns | `tests/test_m07_history_and_ops.py::test_m07_history_metadata_search_filter_sort_and_rerun_numbering`, `frontend/tests/m07.test.tsx` |
| 16 | Admin entitlements & audit details scoping | `tests/test_h04_control_plane.py` (2 tests) |
| 17 | Worker recovery (stuck job, per-bank threads, no duplicate claims; DB restart verified manually) | `tests/test_m03_worker_ops.py::test_m03_stuck_running_job_recovers_after_lock_release`, `tests/test_m02_scalability.py::test_m02_worker_no_duplicate_claims_same_bank`, `tests/test_m02_scalability.py::test_m02_worker_runs_one_thread_per_bank_and_shuts_down_cleanly` (DB restart recovery is **not** covered by automated unit tests; verified manually via `docker restart mcode-db-1`) |
| 18 | Unhandled worker PID-1 crash auto-restart via Compose | `NOT COVERED` (`os.kill(1, SIGKILL)` ignored by Linux PID-1 protection; `docker kill` treated as manual stop) |
| 19 | AI provider failure / timeout / refusal / cap fallback | `tests/test_hosted.py::test_transport`, `tests/test_hosted.py::test_preflight`, `tests/test_hosted.py::test_concurrent_daily_cap` |
| 20 | Extractive grounding & configured-window validation | `tests/test_m04_hosted_projection.py` (8 tests), `tests/test_hosted_scores.py::test_protocol` |
| 21 | Unauthorized external transmission / header withholding | `tests/test_h07_provider_governance.py` (5 tests) |
| 22 | Report export (audited, printable HTML & JSON) | `tests/test_h09_audit_retention.py::test_h09_job_enqueue_and_report_export_are_audited`, `frontend/e2e/final-workspace.spec.ts` |
| 23 | Atomic audit events & immutability | `tests/test_h09_audit_retention.py::test_h09_integration_submit_and_validation_failed_roll_back_atomically_on_audit_failure`, `tests/test_h09_audit_retention.py::test_h09_decision_reason_length_limit_and_audit_rollback_and_immutability` |
| 24 | Staged upload retention, expiry & abandon | `tests/test_h09_audit_retention.py::test_h09_abandon_clears_rows_frees_cap_and_rejects_validate_confirm`, `tests/test_h09_audit_retention.py::test_h09_expired_batches_over_24h_clear_rows_except_with_occurrences_and_free_bank_cap` |
| 25 | External WORM audit sink, legal hold & per-tenant restore drill | `NOT COVERED` (`EXTERNAL`) |
| 26 | Real-bank load, chaos, pen-test, live hosted AI & GitHub Actions CI run | `NOT COVERED` (`EXTERNAL` / requires push) |

## 9. Migrations & deployment

- **Linear Alembic head:** `b709c1202222` (`b709c1202216`–`b709c1202218` C01 integrity/immutability, `b709c1202219` `abandoned_at`, `b709c1202220`–`b709c1202221` H02 versioning/hardening, `b709c1202222` M03 `worker_heartbeats`).
- **Backups:** `~/.meridian-backups/slice4-pre-b709c1202219/`, `slice5-pre-b709c1202220/`, `slice5-pre-b709c1202221/`, `slice6-pre-b709c1202222/`.
- **Deployment:** `docker-compose.yml` + `docker-compose.banks.yml` (dev bind mounts) + `docker-compose.release.yml` (no source bind mounts; rebuilt for Slice 7 M07 and running healthy with `GET /ready` `200`). Coupled rebuild helper: `scripts/demo-rebuild.sh`.

## 10. Pilot requirements & roadmap

- **Required before any real-bank pilot:** independent security & pen-test review, four-eyes approval for corrections/settings/connectors, separate auth/app/worker workloads & clusters, managed KMS/vault with automated rotation, PostgreSQL & ingress TLS, WORM audit sink with scheduled purge/legal hold, per-tenant backup/restore drill, institutional data-classification & provider DPA agreements, external alerting/metrics, calibrated model-risk review on bank-authorized data, and live CI verification after push.
- **Engineering roadmap:** incoming-transaction analysis, H02 source namespaces/authority precedence & additional correctable types, async policy embedding queue, idle engine eviction, edge-endpoint index, circuit breaker & egress telemetry, distributed AI quota store, and task-based accessibility/usability evaluation.

## 11. Readiness scores by category (self-assessment, prototype/demo scale)

| Category | Score (/5) | Reason |
|---|---:|---|
| Evidence & subject integrity (`C01`, `H01`, `H03`, `M01`) | `4 / 5` | Strong deterministic gates, snapshot v5, and conservative truncation; incoming analysis & unmapped edges remain open |
| Record lifecycle & provenance (`H02`) | `3 / 5` | Versioning, monotonicity, frozen reports, and SECURITY DEFINER guards work; no four-eyes, source namespaces, or full type coverage |
| Auth, isolation & secrets (`H04`, `H05`, `H06`, `H08`) | `3.5 / 5` | Bank-scoped DB roles, startup validation, SSRF guards, and throttles verified locally; shared app/worker boundary, KMS, and TLS are external |
| Audit, retention & governance (`H07`, `H09`) | `3 / 5` | Atomic audits, export tracking, and abandon/expiry work; WORM sink, legal hold, DLP, and DPAs are external |
| AI safety & grounding (`M04`) | `4 / 5` | `meridian-hosted-extractive-v2` strictly bounds templates and excludes policy/watchlist/beneficiary text; `interpretation` caveat omitted |
| Reliability, scale & ops (`M02`, `M03`, `M05`) | `3.5 / 5` | Bounded SQL walk (`10x–29x` faster), per-bank threads, heartbeats, `/ready`, and `5s/8s` deadlines; no alerting, circuit breaker, or endpoint index |
| Release engineering (`M06`) | `3 / 5` | Clean audits, `docker-compose.release.yml`, `scripts/verify-all.sh`, CI workflow updated; CI not yet run via push & no tag |
| Investigator UX & docs (`M07`, `L01`) | `3.5 / 5` | Search/filter/sort, rerun distinction, summary-first reports, guided connector form, aligned docs; no formal WCAG/usability study |
