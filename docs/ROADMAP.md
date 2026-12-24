# Implementation Roadmap — Project Meridian

## Two-bank demo direction

Use T01 through T13 as the active synthetic demonstration roadmap; the final local verification is recorded in STATE.md. Dated phases below provide historical context. See the [project result and agreed scope](RESULT.MD) and [prioritized tasks](IMPLEMENTATION_TASKS.md). This section governs future demo work where earlier design notes differ.

The [workspace migration](decisions/0013-investigation-workspace.md) supersedes earlier React deferrals and the former automatic draft flow. Dated milestones describe past snapshots. The 2026-11-07 LLM deferral was superseded by [ADR-0003](decisions/0003-llm-provider-abstraction.md) on 2026-12-21. Future phases are PLANNED. See [current status](STATE.md) for implementation evidence.

**Read every coding session?** Reference document — check the current phase before proposing new scope.

---

## Phase B verification checkpoint — 2026-10-26

The synthetic MVP workflow has now been demonstrated on a fresh local Docker
deployment: intake, investigation, resolvable evidence, policy references,
synthetic watchlist screening, authorized human decision and audit reconstruction.
The final local suite passed 752 tests. This verifies the scoped prototype workflow,
not every planned feature or production readiness. See
[the Phase B verification report](verification/phase-b-report.md) for evidence.

Implemented additions include evidence/failure safety, restricted token lifecycle
and user deactivation, Streamlit screening states, the approved prototype policy
gate, unified evaluation and separated maintenance/runtime deployment. Graph and
ER primitives retain their existing scope. Adverse media, richer graph analytics,
ER persistence, composite calibration, assignment administration and production
operations remain deferred. Human comparison remains NOT PERFORMED.

---

## Phase 0 — Foundation

**Goal:** A working, documented, tested skeleton — nothing user-facing yet.

- Repository scaffold, this documentation system committed
- Coding standards / linter / formatter / type-checker configured
- Local development environment (Docker Compose: FastAPI app + PostgreSQL w/ pgvector)
- CI pipeline: lint, type-check, unit tests on every PR
- Security baseline: secrets management approach, dependency scanning
- Initial migrations for core tables (§ per `docs/DATABASE_SCHEMA.md` §4.1–4.9, 4.17–4.18)

**Exit criteria:** CI green on an empty-but-structured repo; a health-check endpoint deployed locally via Docker; schema migrations apply cleanly to a fresh DB.

**Dependencies:** none.

---

## Phase 1 — MVP

**Goal:** End-to-end single-investigation flow on synthetic data, human-reviewable, fully auditable.

Scope (maps to Features F1–F10 in `docs/FEATURES.md`):
- Customer/account/transaction data loaded from AMLSim/PaySim synthetic sources (`docs/DATA_AND_DATASET_STRATEGY.md`)
- Alert generation (synthetic monitoring generator) or alert import
- Transaction anomaly detection (TransactionAgent, rule/statistics-based)
- Basic transaction graph (GraphAgent, bounded-depth, NetworkX)
- Single rule-based investigation orchestrator
- Policy RAG (PolicyAgent) over a small curated/synthetic policy corpus
- Evidence collection and linking
- Investigation report generation with evidence-sufficiency gating
- [Human review and confirmation](DESIGN.md#5-human-decision-controls)
- Full audit trail (append-only)
- Prototype-tier risk scoring, clearly labeled as such

**Exit criteria:** The worked example from `docs/PRODUCT_BRIEF.md` §5 runs end-to-end — alert in, evidence-backed report out, human decision recorded, full audit trail reconstructable. At least the safety-critical tests in `docs/TESTING.md` (no-unsupported-conclusion path, evidence-sufficiency gate) pass.

**Dependencies:** Phase 0 complete.

---

## Phase 2 — Investigation Intelligence

**Goal:** Deepen investigative capability; still not production-hardened.

Scope (Features F11–F14):
- Specialized agents: Sanctions/Watchlist Agent, Adverse Media Agent
- Entity resolution
- Stronger graph analytics (community detection, centrality)
- Improved hybrid retrieval (reranking)
- Risk scoring: documented methodology plus measured per-signal evaluation (PROTOTYPE); composite calibration gated on ADR-0005 G1.
- The React investigation workspace shipped after the original deferral. See [ADR-0013](decisions/0013-investigation-workspace.md).

**Exit criteria:** Each new agent documented per `docs/ARCHITECTURE.md` §4 pattern before merge; risk scoring methodology and evaluation numbers published in `docs/EVALUATION.md` (not just claimed); ADRs recorded for entity-resolution approach and any retrieval architecture change.

**Dependencies:** Phase 1 complete; risk-scoring calibration depends on having a labeled synthetic fixture set (`docs/DATA_AND_DATASET_STRATEGY.md`).

### Phase 2 kickoff notes (recorded 2026-10-01)

**Phase 1 baseline.** Phase 2 was scoped against commit `9165deb` ("feat(phase1): surface computed risk signals and verify e2e flow"), contained in `main` via merge commit `d6b22ed` (PR #24). This document does not itself declare the Phase 1 exit criteria met; that assessment is not recorded here.

**Execution model.** The Phase 2 scope list above is unordered. The relationships below are a partial order, not a linear sequence. "Hard" means a dependency stated in this roadmap or its referenced documents. "Soft" and all tie-breaks are ASSUMPTION/PROPOSAL, not repository requirements.

| Capability | Hard prerequisite (documented) | Soft dependency (ASSUMPTION) |
|---|---|---|
| Labeled evaluation fixture foundation (enabling task added at kickoff; not a scope bullet above) | Phase 1 baseline | none |
| Calibrated risk scoring | Labeled synthetic fixture set (Dependencies line above; `docs/EVALUATION.md` §2) | Additional deterministic risk signals (see open decision A/B) |
| Entity resolution | ADR for the approach (exit criteria above) | Planted near-duplicate fixtures |
| Stronger graph analytics | none documented | Planted-subgraph fixtures (`docs/EVALUATION.md` §3); entity resolution |
| Sanctions/watchlist agent (F11) | Agent documented per `docs/ARCHITECTURE.md` §4 before merge; design and tables TBD (`docs/FEATURES.md`) | Verified dataset license (EXTERNAL); entity resolution |
| Adverse media agent (F12) | Agent documented per `docs/ARCHITECTURE.md` §4 before merge; design TBD (`docs/FEATURES.md`) | Retrieval reranking |
| Retrieval reranking | ADR if retrieval architecture changes (exit criteria above); labeled query set (`docs/EVALUATION.md` §4) | none |
| React investigation workspace | none documented | Outputs of new Phase 2 agents |

**Recorded order.** (1) Task 0: this documentation kickoff. (2) Task 1: labeled evaluation fixture foundation v0.1, before any calibration work. (3) Everything else is unordered by the repository; the tie-break PROPOSAL is: calibration, then entity resolution, then graph analytics and sanctions, then reranking and adverse media, then the React workspace. Design and ADR work on independent items may proceed in parallel.

**Open decisions (unresolved as of this note).**
- A/B resolved in favor of B (bounded): add deterministic signals already documented for the TransactionAgent (`docs/ARCHITECTURE.md` §4.2, `docs/FEATURES.md` F3) one slice at a time, then calibrate the expanded signal set; any calibration claim must name the signal-set version.
- `orchestrator_version`: removed from `docs/DATABASE_SCHEMA.md` §4.10; no migration or code uses one. Revisit only with a concrete reproducibility requirement.
- Risk-scoring approach: ADR-0005 Accepted; D4 decided option (a) (re-scoped to documented methodology plus measured per-signal evaluation, PROTOTYPE); composite calibration remains gated on ADR-0005 G1.
- Entity-resolution approach: ADR-0006 (Accepted). D5 (persistent storage) is deferred. The immediate constraint remains that ER evaluation requires planted variants/ground truth.

### Phase 2 status and re-scoping (recorded 2026-10-05)

- **What exists:** deterministic transaction signals (amount deviation, transaction velocity, and beneficiary age wired), graph structure signals (graph cycle length and outbound chain depth wired), ER first slice (ADR-0006 D1, computation-only, unwired, D5 deferred), per-signal baselines, ADR-0005/0006/0007.
- **Branch status:** Tasks 17–20 merged to `main` (verified tip: `0289b95`).
- **Maintainer decision (Post-Task 21 order):** F11 sanctions/watchlist design/ADR first, then F11 implementation, then RAG evaluation.
- **Re-scoped/deferred:**
  - Community detection and centrality DEFERRED (optional; no exit criterion depends on it; would need a new planted-community corpus).
  - Retrieval reranking REPLACED by RAG evaluation (labeled query set plus calibration of the PolicyAgent threshold per docs/EVALUATION.md §4; reranking only if measurement shows a gap; any retrieval architecture change requires an ADR).
  - Adverse-media agent (F12) DEFERRED (design TBD, corpus too small to evaluate).
  - Sanctions/watchlist agent (F11) REMAINS IN SCOPE, synthetic watchlist only, design/ADR before code.
  - React workspace DEFERRED: Streamlit remains the UI through Phase 3; React stays a documented option, not a scheduled item.
  - Authentication hardening (F15): pulled forward and implemented at DEMO grade (opaque bearer tokens), not production IAM.
- **Phase 3 applicability notes:** model monitoring N/A until a calibrated model exists; LLM retry/backoff N/A while no LLM exists; OpenTelemetry optional.

### Phase 2 status update (recorded 2026-10-10)

- **ADR-0008 and Task 23 foundation:** ADR-0008 accepted. The deterministic synthetic-watchlist foundation (Task 23) is implemented: schema migration `4573f3e20e1c` (`watchlist_entries`), atomic privileged loader, read-only version reader, exact normalized-name candidate matcher (`exact_norm_name_v1`), in-memory synthetic corpus, and candidate-generation fidelity baseline (PROTOTYPE).
- **Status is UNWIRED:** The foundation remains unwired into runtime pipelines. Not done: `screening_results` table, `SanctionsAgent` dispatch, orchestrator wiring, report/authoring, audit-trail extension, and UI integration.
- **Task sequencing:** ADR-0008 implementation sequencing references Task 24 as a non-binding guide, not an authorization to begin. The post-Task 21 maintainer order is preserved: F11 implementation, then RAG evaluation.
- **Contract status:** The originally approved Task 23 typed-result contract is not recoverable from the repository. On 2026-10-11 the maintainer decided to fix the contract rather than waive it and approved a replacement contract (an approved replacement, not a recovery of the original). It is implemented in Task 23b and recorded in `docs/ARCHITECTURE.md` §4.7: `read_watchlist_version` returns `LoadedWatchlistVersion | WatchlistVersionNotLoaded`, and the matcher owns controlled abstention. F11 remains unwired.
- **Regression evidence:** No full-suite pass count is recorded in this document. Test results are established by running the CI commands (`ruff`, `mypy src/`, `alembic upgrade head`, `pytest`) in a database-enabled environment at a stated commit; a count quoted here without that command, commit, and date would not be verifiable.

### Phase 2 status update (recorded 2026-10-20)

- **Sanctions/Watchlist Screening (Task 24):** Task 24 is complete. Implemented: `screening_results` schema migration (`e82f1b4a9c3d`), `SanctionsAgent` dispatch with static tool calls, pinned watchlist constants (`meridian_synthetic_watchlist` `v1`), orchestrator integration with two-stage persistence, authoring of evidence and candidate findings, audit-trail integration (`get_case_audit_trail`), and deterministic 7-state report rendering (`WatchlistScreeningSection`).
- **Next Priority (RAG Evaluation):** The documented next priority is RAG evaluation (evaluating policy retrieval accuracy via a labeled query set against the policy corpus, calibrating `confidence_threshold` per `docs/EVALUATION.md` §4). The evaluation protocol has since been frozen and a HELDOUT measurement recorded (see the 2026-10-29 status update below); independent final validation remains outstanding.
- **2026-10-24 (RAG Evaluation Protocol Freeze Preparation):** Protocol and labeled fixture added as PROPOSED / NOT FROZEN (`docs/EVALUATION.md` §4, `src/meridian/fixtures/policy_retrieval_eval_set.py`); measurement, threshold calibration, and retrieval changes have not begun; threshold behavior (inability to trigger `PolicyEvidenceInsufficient` on a non-empty corpus under current RRF minimum) is documented as derived from code, not measured.

### RAG evaluation status update (recorded 2026-10-29)

**Protocol and measurement.**
`policy_retrieval_eval_v1` was [frozen on 2026-10-25](evaluation/policy_retrieval_eval_v1.freeze.json) with maintainer approval. The single permitted HELDOUT measurement was completed under the locked protocol. The gate configuration reports abstention on 5/5 assessed SHOULD_ABSTAIN negatives and retention of 8/8 assessed SHOULD_RETRIEVE positives ([result](evaluation/policy_retrieval_eval_v1.heldout.json), [receipt](evaluation/policy_retrieval_eval_v1.heldout-receipt.json)). These results do not constitute independent final validation. Labels are maintainer-approved with AI assistance; they are not independently authored. Human comparison remains NOT PERFORMED.

**Threshold decision.**
[ADR-0009](decisions/0009-policy-absolute-relevance-gate.md) was accepted on 2026-10-26. It specifies a prototype query-level maximum-cosine gate of 0.620313, selected from the labeled DEV split only. The original RRF threshold (0.01) and ranking are unchanged. The Stage 3 report separately identifies a development-set research candidate threshold; that candidate is not the same as the accepted ADR-0009 gate and is not independently validated, generally calibrated, or production-approved. Neither threshold is independently validated, calibrated, or production-approved.

**Independent validation.**
Stage 3 remains [PARTIAL](evaluation/v3/REPORT.md): the experimental comparison is complete but independent final validation is blocked. The [independent-review package](evaluation/v4/independent-rag-review.md) exists, but reviewer-authored queries, labels, and approvals have not been provided. AI-authored labels and maintainer approval do not constitute independent subject-matter validation.

**Stage 5B.**
Offline pilot readiness is documented ([Stage 5A](evaluation/v5/REPORT.md), [Stage 5B](evaluation/v5b/APPROVAL.md)). `APPROVED_PILOT_ID=None`. ADR-0003 remains Proposed. No real-provider calls or independent semantic reviews have been recorded. The live pilot is NOT APPROVED.

**Mandatory caveats.**
Development-set results are optimistic and are not independent validation. Evaluation labels have the provenance recorded in their artifacts (maintainer-approved, AI-assisted); they are not independently authored. Synthetic evaluation results do not establish real-world AML effectiveness. Human comparison remains NOT PERFORMED.

---

## Phase 3 — Production Readiness

**Goal:** Make the system defensible as "engineered like it could be real," within the honest limits of a portfolio project.

Scope (Features F15–F17):
- Observability: OpenTelemetry tracing across agent chains, structured dashboards
- Security hardening: full threat-model pass against `docs/SECURITY.md`, dependency/secret scanning in CI, prompt-injection test suite
- Evaluation framework: automated, reproducible ML/RAG/agent/system/human-comparison metrics (`docs/EVALUATION.md`)
- Model monitoring: drift/quality checks on risk scoring
- Reliability: retry/backoff, graceful degradation for LLM/tool failures
- Full RBAC across roles
- Data governance: retention/redaction enforcement, documented data lineage
- Deployment automation (containerized, reproducible deploy)

**Exit criteria:** Security review checklist (`docs/SECURITY.md`) passes; evaluation harness produces real numbers across all five categories in `docs/EVALUATION.md`; RBAC enforced and tested for all four human-decision actions.

**Dependencies:** Phase 2 complete.

### Phase 3 technical closure — prototype-grade (recorded 2026-11-07)

Phases 0–3 are closed as PROTOTYPE-GRADE with honest documented limitations. Phase 4 is NOT STARTED and NOT REQUIRED.

**What is implemented:**
- Secret scanning in CI: automated Gitleaks scanning workflow added (commit `2533946`).
- Dependency scanning in CI: `pip-audit` automated dependency vulnerability checks.
- RBAC and token authentication at demo grade: ADR-0007 accepted at demo-grade scope (opaque bearer tokens, server-side SHA-256 storage, dynamic role resolution from `users.role`, case visibility enforcement, client-supplied actor rejection, and privileged maintenance CLI token provisioning).
- Deployment automation: containerized local Docker deployment (`meridian-prototype:local`) running non-root (`uid=10001`), with least-privilege role separation (API runtime receives only `APP_DATABASE_URL`; maintenance and loader credentials restricted to maintenance container), and offline inference runtime.
- Evaluation harness: synthetic benchmark runner (`meridian.evaluation.run`) covering financial, transaction, graph, entity resolution, and sanctions baselines, plus locked policy retrieval measurement under the frozen `policy_retrieval_eval_v1` protocol.
- Supplementary copilot draft: authenticated read-only endpoint (`GET /cases/{case_id}/investigations/{run_id}/copilot-draft`) providing evidence-scoped extractive claims and policy registry provenance via an offline deterministic `MockProvider` (`APPROVED_PILOT_ID=None`), displayed in Streamlit with explicit non-authoritative labeling.

**What is explicitly N/A or deferred:**
- OpenTelemetry tracing across agent chains and monitoring dashboards: DEFERRED (prototype relies on structured JSON logging and append-only PostgreSQL `audit_events`).
- Model monitoring: N/A (no live or calibrated production ML model exists).
- At that checkpoint no live draft calls were wired, so there was no LLM retry behavior.
- At that checkpoint ADR-0003 was proposed and only the offline mock was wired.
- React investigation workspace: DEFERRED (Streamlit remains the demonstration interface).
- Adverse media analysis (F12): DEFERRED (design TBD; curated corpus unavailable).
- Composite risk score calibration: DEFERRED (gated on ADR-0005 G1 external labeled dataset; prototype scoring only).
- Production hardening items: production IAM/IdP, assignment administration UI, auth throttling, advanced threat-model matrix, logging-redaction boundary, OS/base-image scanning, and image slimming are OUT OF SCOPE and DEFERRED.
- Human-comparison evaluation is explicitly NOT PERFORMED. Synthetic evaluation does not measure real-world AML effectiveness.

**Observed verification evidence (2026-11-07 at commit 7c667fb):**
- CI at HEAD (origin/main `7c667fb8dfb8720f1ee02d0023660bd0d0305bc4`, run 41581272542):
  - `secret-scan`: success
  - `test`: success
  - `verify-docker-init`: success
- Local suite (single full run against guarded disposable test database `meridian_test` on `127.0.0.1:55432` with canonical marker `meridian.disposable_test_db = 'on'`):
  - `ruff check .`: All checks passed.
  - `mypy src/`: Success: no issues found in 124 source files.
  - `alembic upgrade head`: Migrations applied cleanly.
  - `DATABASE_URL="postgresql+psycopg://meridian_user:meridian_pass@127.0.0.1:55432/meridian_test" APP_DATABASE_URL="postgresql+psycopg://meridian_app:meridian_app_pass@127.0.0.1:55432/meridian_test" LOADER_DATABASE_URL="postgresql+psycopg://meridian_loader:meridian_loader_pass@127.0.0.1:55432/meridian_test" HF_HUB_OFFLINE=1 uv run --frozen --no-sync pytest -q tests/`: 1159 passed, 5 warnings in 76.35s (2026-11-07, commit `7c667fb`).
  - `pip-audit`: No known vulnerabilities found.
- Fresh-clone Docker demonstration (isolated Compose project `meridian-final-verify` at origin/main HEAD `7c667fb`):
  - Build, migration, seed loading (`meridian.loader.main`: 4 documents, 10 chunks, synthetic watchlist v1), and container startup (`app`, `ui`, `db`) healthy.
  - Verified `/health` returned HTTP 200 `{"status":"ok","database":"connected"}`.
  - Verified demo runner (`python -m meridian.evaluation.demo`): worked example created, investigated (`COMPLETE`), evidence/report links validated (5 findings, 13 evidence items, 4 recommendations, 5 policy citations, screening state `NO_CANDIDATE_MATCH`), `APPROVE` decision recorded (`CLOSED_APPROVED`), audit trail reconstructed, unauthenticated call rejected (401), actor spoofing rejected (422).
  - Verified copilot draft endpoint: unauthenticated request rejected (401), authenticated request returned extractive draft (`MockProvider`, `deterministic-mock-v1`, `meridian-extractive-draft-v1`) with evidence-scoped passages and policy provenance. The verified request path uses the offline deterministic `MockProvider`; no live LLM provider is configured or invoked by this endpoint.
  - Streamlit UI verification: source-code inspection confirms the non-authoritative warning labels exist; automated UI helper/state tests passed; the Streamlit container started and passed its reported health check; no interactive browser automation or manual browser session was performed; the copilot API endpoint was exercised through the live demo runner.
  - Verified non-root execution (`uid=10001(meridian)`), runtime container credentials isolation (`app` container has only `APP_DATABASE_URL`, no maintenance/loader credentials), token revocation verified (active tokens count: 0), and isolated project cleanly torn down (`docker compose down -v`).
- External sanctions evaluation `opensanctions_pairs_v1` (2026-12-21, `PROTOTYPE`, branch `feature/ext-eval-opensanctions`, protocol `d08a728` / citation `0c2cc3e`, CC BY-NC 4.0, no data committed): 50,000-pair sample from 755,540 rows (`31,848` scored, `18,152` abstained — mostly nameless FollowTheMoney edge schemas); `TP=17,003`, `FP=581`, `FN=3,306`, `TN=10,958`, `precision=0.966959`, `recall=0.837215` (`f1_non_headline_companion_only=0.897422`). See `docs/EVALUATION.md` and `docs/evaluation/external/opensanctions-pairs-v1.json`.

- **2026-12-20 update:** Post-closure GitHub Actions CI run `42467973522` on `main` (`974683c`, PR #45) completed with `success` (`test`, `verify-docker-init`, `secret-scan`); final polish branch `fix/final-polish` bumps `filelock` (`>=4.3.0`), lands the Streamlit redesign, adds `GET /me` and UX fixes, and resolves doc drift.

---

## Phase 4 — Advanced Research (optional, exploratory)

**Goal:** Research-tier extensions, pursued only if time/interest allows and only with real evaluation attached — not required for the core portfolio narrative.

Scope (Feature F18):
- Temporal graph models
- Graph Neural Networks, where justified by a concrete detection gap not addressable by Phase 2 graph analytics
- Advanced anomaly detection (e.g., autoencoder-based)
- Investigation planning (LLM-assisted dynamic orchestration, replacing the Phase 1 rule-based dispatcher — would need its own ADR)
- Counterfactual explanations for risk scores
- Automated red-teaming / adversarial prompt-injection testing
- Advanced agent trajectory evaluation

**Exit criteria:** Each item requires its own scoped evaluation before being claimed as a project result — no "we explored GNNs" without actual precision/recall numbers on the synthetic fixture set.

**Dependencies:** Phase 3 complete. This phase is explicitly optional and should not be started while Phase 1–3 exit criteria remain unmet.

---

## Cross-Phase Rule

No phase's "advanced" features should be pulled forward merely because they'd look impressive in a demo. `CLAUDE.md` §9 (Change Management) governs any request to jump phases — the conflict must be raised and a decision made explicitly, not silently absorbed.

2026-12-21 — ADR-0011 PROTOTYPE: SynthAML velocity showed no demonstrated ranking value at the frozen budgets. IBM Small remains unmeasured pending Kaggle access.


## Post-demo adoption

The remaining work after the synthetic demonstration concerns real bank onboarding: approved schema and integration contracts, live identity and enrollment infrastructure, data governance, provider approval, security and disaster recovery, real-data evaluation, model-risk governance and institution-specific regulatory review. These are proposed future activities and require separate acceptance criteria. See [RESULT.MD](RESULT.MD#remaining-adoption-requirements).
