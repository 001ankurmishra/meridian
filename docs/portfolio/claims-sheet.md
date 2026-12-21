# Meridian — Resume & LinkedIn Defensible Claims Sheet

Historical portfolio snapshot before ADR-0003 acceptance. Check [current status](../STATE.md) before reuse.

**Document:** Professional Portfolio & Interview Claims Guide  
**Portfolio Evidence Pack v1 Milestone Status:** PARTIALLY COMPLETE (Documentation preparation: COMPLETE; Genuine application screenshots: PENDING)  

This guide outlines defensible professional claims for resumes, LinkedIn profiles, portfolio presentations, and technical interviews. Every claim is strictly grounded in the verified repository implementation.

---

## 1. Claims Strongly Supported by Implementation Evidence

These claims can be made with high confidence because they are directly verifiable in source code:

* **Modular Monolith & AI Architecture:**
  > *"Architected and implemented an evidence-backed AML investigation copilot prototype using FastAPI, SQLAlchemy Core, PostgreSQL 16 (pgvector), Alembic, and Streamlit."*
* **Deterministic Financial Traceability:**
  > *"Engineered deterministic financial analysis pipelines for transaction velocity, amount deviation, and in-memory graph traversal (NetworkX), enforcing that every investigation finding maps strictly to underlying structured evidence."*
* **Controlled Hybrid RAG Retrieval:**
  > *"Implemented a hybrid policy retrieval system combining PostgreSQL full-text search with pgvector cosine distance via Reciprocal Rank Fusion (RRF), establishing a dual similarity gate (ADR-0009) to enforce controlled abstention against out-of-domain queries without fabricating citations."*
* **Security & Role-Based Access Control (RBAC):**
  > *"Designed and built an opaque bearer token authentication and RBAC system with server-side SHA-256 storage, immediate role resolution, client actor-spoofing rejection, and isolated container maintenance credentials."*
* **Human-in-the-Loop Governance:**
  > *"Enforced strict architectural separation between automated evidence synthesis and high-impact actions, requiring authenticated human analyst approval for all case closures and maintaining an append-only audit trail in PostgreSQL."*

---

## 2. Claims Supported by Reported Test & Demo Results

These claims are supported by documented and verified execution evidence (reference commit `7c667fb`):

* **Automated Test Baseline:**
  > *"Maintained 100% test pass rate across 1,159 automated unit and integration tests (under offline PyTorch execution with HuggingFace offline guards), covering security boundaries, state transitions, and financial calculations."*
* **Static Analysis & Security Auditing:**
  > *"Enforced zero-warning static type safety across 124 source files using mypy, automated code linting with ruff, automated secret scanning in CI with Gitleaks, and zero-vulnerability dependency audits with pip-audit."*
* **Policy Retrieval Gate on Frozen Synthetic Split:**
  > *"On the frozen `policy_retrieval_eval_v1` held-out synthetic split, the uncalibrated ADR-0009 prototype cosine gate retained 8/8 assessed `SHOULD_RETRIEVE` positives and abstained on 5/5 assessed `SHOULD_ABSTAIN` negatives (C4 strict `precision@5 = 0.525`; labels maintainer-approved with AI assistance, not independently validated)."*
* **End-to-End Container Demonstration:**
  > *"Built reproducible local Docker Compose deployments running non-root (`uid=10001`), demonstrating end-to-end case intake, multi-agent dispatch, structured reporting, and audit reconstruction."*

---

## 3. Claims Requiring Explicit Qualification

If discussing these areas, they must be explicitly qualified:

* **Copilot Assistant Functionality:**
  - *Permissible:* *"Implemented an extractive copilot draft endpoint providing non-authoritative claim and policy provenance summaries."*
  - *Mandatory Qualification:* Live LLM provider integration is deferred under ADR-0003; the implemented endpoint utilizes a deterministic, offline `MockProvider`.
* **Evaluation Metrics:**
  - *Permissible:* *"Evaluated detection primitives against synthetic banking datasets."*
  - *Mandatory Qualification:* All evaluations use synthetic data only; metrics do not represent live production AML detection accuracy.

---

## 4. Claims That MUST NOT Be Made

The following claims are completely unsupported by the evidence and must **never** be made in any portfolio, resume, or interview context:

| Prohibited Claim | Why It Is Prohibited |
| :--- | :--- |
| ❌ *"Built a production-ready AML platform deployed in a bank."* | Meridian is a **prototype-grade** demonstration system; it has never been deployed in a production banking environment. |
| ❌ *"Achieved 95% AML detection accuracy / reduced false positives by X%."* | Synthetic evaluations measure software behavior and retrieval gates, not real-world financial crime detection effectiveness. |
| ❌ *"Reduced analyst investigation time by 80%."* | **Human-comparison evaluation was explicitly NOT PERFORMED.** No time-motion or analyst efficiency study exists. |
| ❌ *"Built an autonomous AI agent that investigates and files SARs."* | Meridian strictly forbids autonomous case dispositions. The system cannot freeze accounts, file SARs, or close cases without human approval. |
| ❌ *"Integrated OpenAI GPT-4 / Claude / Gemini into the production pipeline."* | Live LLM integration is deferred ([ADR-0003](../decisions/0003-llm-provider-abstraction.md)). Runtime endpoints use only an offline deterministic `MockProvider`; a disabled, synthetic-only `OpenAIPilot` adapter (`APPROVED_PILOT_ID=None`) exists unwired in `src/meridian/copilot/openai_pilot.py`. |
| ❌ *"Designed a microservices architecture using Kafka and Neo4j."* | Meridian is deliberately a **modular monolith** on PostgreSQL; Kafka, Redis, and Neo4j were explicitly evaluated and rejected/deferred. |
