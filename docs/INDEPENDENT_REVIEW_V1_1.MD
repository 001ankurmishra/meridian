# Meridian V1.1 Independent Verification & Pre-Push Review

- **Date:** 2026-12-24
- **Branch / HEAD reviewed:** `v1.1-remediation` @ `fba02b8` (Alembic head `b709c1202222`)
- **Backup verified:** `~/meridian-v11-final.bundle` (`38M`, `git bundle verify` → `is okay`)
- **Scope:** Read-only code/doc audit, independent full-suite rerun (`MERIDIAN_VERIFY_TAG=independent`), temporary adversarial probes on disposable `meridian_test` (`127.0.0.1:55432`, removed/inline), full-history secret scan, and public-push safety check. No product code, tests, migrations, or `docs/verification/final-review/` files were modified.

---

## 1. Verdict per finding (against `docs/FINAL_REVIEW.MD`)

| ID | Severity | Verdict | Independent evidence (`file:line`, test, or probe) | Label |
|---|---|---|---|---|
| C01 | Critical | **CONFIRMED** | `src/meridian/review/decisions.py:152-168` blocks `APPROVE`/`REJECT` for issue columns and non-`outgoing`/`internal` directions (probe `PROBE1` blocked `COMPLETE` + `direction='incoming'`). `tests/test_c01_subject_integrity.py` + `docs/verification/v1_1/independent/independent-probe.json` (both Alder & Birch incoming probes `INCOMPLETE_INSUFFICIENT_EVIDENCE`, `coverage: null`, `narrative: "ABSTAIN"`). Caveat: `direction IS NULL` still passes the direction check if issue columns are null. | FACT |
| H01 | High | **CONFIRMED** | `tests/test_h01_evidence_semantics.py` passed inside full pytest (`1364 passed`); non-bank mode remains `local_only_unattested` as documented. | FACT |
| H02 | High | **PARTLY** | Live `meridian_demo_bank_a` confirms `meridian_demo_bank_a_runtime` has `SELECT` only (no `INSERT`) on `intake_record_versions` and `intake_record_heads`. `tests/test_h02_*.py` all pass. Remaining gaps accurately left `IN_PROGRESS`: no four-eyes approval, self-approval allowed, missing source namespaces/authority precedence, and unsupported correction types. | FACT |
| H03 | High | **CONFIRMED** | `src/meridian/intake/corrections.py:863-891` enforces conservative stale gating for truncated or missing `graph_scope`. `tests/test_h03_reproducibility.py` and `tests/test_h03_b3_graph_scope.py` passed inside full pytest. Unmapped edges (`unmapped_relationship_ids`) remain a disclosed limitation. | FACT |
| H04 | High | **CONFIRMED** | `src/meridian/api/imports.py:38-45` (`administrative_permission`) enforces server-side entitlements on all admin routes. Independent probe `PROBE5` returned `HTTP 403` on `/settings`, `/settings/policies`, `/integrations/connector`, `/integrations/templates`, `/integrations/{id}/credentials`, and `/corrections/{id}/approve` when entitlements were empty. No four-eyes approval. | FACT |
| H05 | High | **CONFIRMED** | `src/meridian/api/integrations.py:170-230` enforces bounded `overlap_minutes` and `LEAST(expires_at, now()+overlap)` without extending expiry. `tests/test_h05_credentials.py` passed. | FACT |
| H06 | High | **CONFIRMED** | `tests/test_h06_abuse_controls.py` passed; `intake.spec.ts` previously proved the per-user 10-batch cap (`HTTP 429`) live. Single-host SQLite quota and targeted lockout remain limitations. | FACT |
| H07 | High | **PARTLY** | `PROBE3A` confirmed `HostedProvider.wire()` raises `UNAPPROVED` for unapproved/injected packages. `PROBE3B` confirmed `filter_headers()` kept `['external_id', 'full_name']` and withheld `['customer_ssn', 'secret_memo', 'account_balance_raw']`. `tests/test_h07_provider_governance.py` passed. External classification & DPAs remain `EXTERNAL` (`IN_PROGRESS`). | FACT |
| H08 | High | **PARTLY** | Live DB check confirmed `meridian_db` `CONNECT` is revoked from `PUBLIC` (`{=T/meridian_user,meridian_user=CTc,meridian_app=c,meridian_loader=c}`), and both demo banks run at `b709c1202222`. `tests/test_h08_isolation_secrets.py` passed. Shared app/worker boundary, KMS, and TLS remain `EXTERNAL` (`IN_PROGRESS`). | FACT |
| H09 | High | **PARTLY** | `tests/test_h09_audit_retention.py` passed. Live DB check confirmed `abandoned_at` works in demo bank A (10 leftover batches cleared cleanly). WORM sink, legal hold, and per-tenant restore drill remain `EXTERNAL` (`IN_PROGRESS`). | FACT |
| M01 | Medium | **CONFIRMED** | `tests/test_m01_financial_contract.py` passed. Booking time, status fields, FX, and 3-decimal currencies remain unsupported limitations. | FACT |
| M02 | Medium | **CONFIRMED** | `PROBE4` confirmed `traverse_bounded_subgraph(2).for_hops(1, conn=conn)` matches `get_bounded_subgraph(1)` under `edge_truncated=True` (`2000` rels, `truncated=True`). `tests/test_m02_scalability.py` passed. Note: `find_simple_paths` still uses `_build_digraph`. | FACT |
| M03 | Medium | **CONFIRMED** | Live `meridian_demo_bank_a_runtime` grants on `worker_heartbeats` are `SELECT, INSERT, UPDATE` only (no `DELETE`). `tests/test_m03_worker_ops.py` passed. External alerting/metrics unbuilt; PID-1 `SIGKILL` crash auto-restart remains `NOT COVERED`. | FACT |
| M04 | Medium | **CONFIRMED** | `tests/test_m04_hosted_projection.py` and `tests/test_hosted_scores.py` passed inside full pytest. `interpretation` internal-transfer caveat remains omitted by `project()`. | FACT |
| M05 | Medium | **CONFIRMED** | `tests/test_m05_connector_reliability.py` passed. Circuit breaker and egress telemetry remain limitations. | FACT |
| M06 | Medium | **PARTLY** | `scripts/verify-all.sh` passed end-to-end with exit `0`; `docker-compose.release.yml` runs live with zero source bind mounts. GitHub Actions CI remains unproven without a push and no `git tag` exists (`IN_PROGRESS`). | FACT |
| M07 | Medium | **PARTLY** | **Downgraded from self-assessed `VERIFIED`:** independent probe and screenshot review found a real **case-status filter bug** (`overview/page.tsx:287-295` vs `decisions.py:194-213`) plus checkbox layout wrapping in `alder-integrations.png` and truncated search placeholder in `alder-history.png`. Details in §2. | FACT |
| L01 | Low | **PARTLY** | **Downgraded from self-assessed `VERIFIED`:** stale docstring in `src/meridian/agents/graph/subgraph.py:3-8` and outdated credential rotation/schema description in `docs/BANK_INTEGRATION_API.md:7-11`. Details in §2. | FACT |

---

## 2. New problems found during independent review

### Medium
1. **M07 Case-status filter sends invalid values (`frontend/src/app/overview/page.tsx:287-295` vs `src/meridian/review/decisions.py:194-213`) — `FACT`**
   - **Cause:** Dropdown values are `APPROVED`, `REJECTED`, `PENDING_MORE_INFO`, while `record_human_decision()` writes `CLOSED_APPROVED`, `CLOSED_REJECTED`, `CLOSED_MORE_INFO`.
   - **Reproduction:** Create a `CLOSED_APPROVED` case and call `POST /cases/history` with `{"offset": 0, "status": "APPROVED"}` vs `{"offset": 0, "status": "CLOSED_APPROVED"}`.
   - **Observed output:** `PROBE2 UI_FILTER='APPROVED' hits=0 | REAL_FILTER='CLOSED_APPROVED' hits=1`.

### Low
2. **M07 Integrations checkbox wrapping (`docs/verification/v1_1/final/alder-integrations.png`) — `FACT`**
   - **Cause:** `<label>` layout stacks checkboxes centered above wrapped text (`Enable counterparty endpoint`, `Confirm saving connector configuration for this bank`) rather than inline.
3. **M07 Search placeholder truncation (`docs/verification/v1_1/final/alder-history.png`) — `FACT`**
   - **Cause:** `Search cases` input displays truncated placeholder `Customer, alert ref, or c`.
4. **L01 Stale module docstring (`src/meridian/agents/graph/subgraph.py:3-8`) — `FACT`**
   - Still states the module uses an in-memory `networkx.MultiDiGraph` built from the stored edge list, whereas `get_bounded_subgraph()` now uses a bounded SQL BFS walk (only `find_simple_paths()` still calls `_build_digraph()`).
5. **L01 Stale credential lifecycle text (`docs/BANK_INTEGRATION_API.md:7-11`) — `FACT`**
   - Still says rotation "atomically revokes the old credential" without noting `overlap_minutes`, and omits `expires_at`, `last_used_at`, and `label`.
6. **Review-matrix accuracy (`docs/FINAL_REVIEW_V1_1.MD` row #17) — `FACT`**
   - Claims "DB restart" is covered by three unit tests (`test_m03_stuck_running_job_recovers_after_lock_release`, `test_m02_worker_no_duplicate_claims_same_bank`, `test_m02_worker_runs_one_thread_per_bank_and_shuts_down_cleanly`), none of which actually restart PostgreSQL. DB restart recovery was only exercised manually via `docker restart mcode-db-1` in Slice 6.

### Informational
7. **26-scenario matrix path check — `FACT`**
   - Automated check verified all 23 covered rows point to existing files and `def test_*` functions; rows `#18`, `#25`, `#26` are accurately marked `NOT COVERED`.
8. **Decision gate with `direction IS NULL` (`src/meridian/review/decisions.py:165`) — `ASSUMPTION`**
   - `if direction is not None and direction not in {"outgoing", "internal"}:` intentionally allows legacy/non-bank `COMPLETE` runs without `coverage.subject.direction` as long as neither issue column is set.

---

## 3. Independent test results (`MERIDIAN_VERIFY_TAG=independent bash scripts/verify-all.sh`)

- **Exit code:** `0` (`5m34s`, 2026-12-24)
- **Ruff (`ruff check .`):** `All checks passed!`
- **Mypy (`mypy src/`):** `Success: no issues found in 166 source files`
- **Frontend:** `eslint src tests e2e`, `tsc --noEmit`, `next build --webpack` passed; Vitest **`43 passed`** (3 test files)
- **Full pytest (`meridian_test`):** **`1364 passed, 5 warnings in 112.94s`**
- **Legacy Chromium (`frontend/e2e/run.py`):** **`26 passed, 5 skipped (14.4s)`** (the 5 skipped are the separate two-bank specs below)
- **Two-bank Playwright specs (5/5 passed, 0 skipped):**
  - `final-workspace.spec.ts`: `1 passed (9.3s)`
  - `integrations.spec.ts`: `1 passed (4.6s)`
  - `config-jobs.spec.ts`: `1 passed (8.6s)`
  - `intake.spec.ts`: `1 passed (3.0s)`
  - `banks.spec.ts`: `1 passed (3.7s)`
- **C01 recipient probe (`docs/verification/v1_1/independent/independent-probe.json`):** Alder `3a6e0c6d-c284-41c2-9f90-9cdc319bc19d` and Birch `0ef6f007-dc10-454a-946d-243149a2153b` both `INCOMPLETE_INSUFFICIENT_EVIDENCE`, `coverage: null`, `narrative: "ABSTAIN"`, `unresolvedFindingReferences: []`, `signedOutReport: 401`, `foreignOrigin: 403`, `badCsv: 422`.
- **Docs / diff / gitleaks range:** `Checked 79 Markdown files`; `git diff --check` clean; `15 commits scanned ... no leaks found`.

---

## 4. Public-push safety check (remote `https://github.com/001ankurmishra/meridian.git`)

| Check | Result | Label |
|---|---|---|
| Full-history `gitleaks detect --no-banner --source . --redact` | **260 commits (~15 MB), `0` leaks found (`exit 0`)** | FACT |
| `.env`, `.env.banks`, `.env.demo-employees.json` | All properly matched by `.gitignore` and never committed in history | FACT |
| Key/token regexes in HEAD (`sk-`, `gsk_`, `ghp_`, `AKIA`, PEM private keys) | `0` hits | FACT |
| Suspicious emails in HEAD | Only `pass@evil.host` in `tests/test_test_guard.py:555` (fake URL test fixture) | FACT |
| Screenshots inspected (`sign-in.png`, `alder-integrations.png`, `alder-history.png`, `alder-incoming-report.png`) | Synthetic data only; no secrets, tokens, or passwords visible | FACT |
| **Local absolute paths (home-dir prefix)** | **4 tracked files, 7 hits (subsequently scrubbed to relative/`~` paths):** `docs/V1_1_REMEDIATION.md:84,93,182,223`, `docs/evaluation/v4/final/integration.log:6`, `docs/evaluation/v5/integration.log:5`, `docs/evaluation/v5b/mock-results.json:502` | FACT |
| **Personal git author email** | `001ankurmishra@gmail.com` appears in earlier git commits | FACT |
| **Historical SQLite file** | `src/meridian/db/meridian.db` was committed in `cce64f3`/`e4edd2e` (absent from HEAD; contents not inspected — `UNKNOWN`) | FACT / UNKNOWN |
| **Tracked binary/data size** | `147` tracked PNG screenshots (multiple ~1.3 MB duplicate report captures) and `docs/evaluation/external/opensanctions-pairs-v1.json` (`5.45 MB`, public OpenSanctions evaluation fixture) | FACT |

---

## 5. Recommendation: safe to push?

**Conditionally safe for secrets, NOT recommended to push as-is without deciding on two quick cleanups:**

- **No secret exposure blocker found (`FACT`):** full-history `gitleaks` returned `0` leaks across all 260 commits, env/credential files are ignored, and all inspected screenshots contain synthetic data only.
- **Recommended before pushing publicly:**
  1. Scrub the 7 home-directory absolute path strings (in `docs/V1_1_REMEDIATION.md` and old eval logs/JSON) if you do not want your local username/backup path published.
  2. Fix the **M07 case-status filter bug** (`APPROVED`/`REJECTED`/`PENDING_MORE_INFO` → `CLOSED_APPROVED`/`CLOSED_REJECTED`/`CLOSED_MORE_INFO`) and the inline checkbox CSS in `integrations/page.tsx` before presenting M07 as `VERIFIED`.
  3. Optionally fix the stale docstring in `subgraph.py` and credential overlap docs in `BANK_INTEGRATION_API.md`, and clarify in `FINAL_REVIEW_V1_1.MD` row #17 that DB-restart recovery was manual rather than unit-tested.
- **Note on `docs/verification/v1_1/independent/`:** generated by Step 2 and left **uncommitted** per review rules (`Commit only that document locally`).
