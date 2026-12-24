# Meridian AML investigation copilot


## Packaged two-bank demo

Launch the independent Alder Harbor and Birch Valley workspaces with Docker Desktop and `uv` installed. From this checkout run:

```bash
bash scripts/demo-up.sh
```

Open [Meridian](http://127.0.0.1:3000/overview). The helper builds, migrates, verifies and starts the database, backend, Next.js gateway, worker and both loopback synthetic bank APIs, provisions the fictional employees and configures the bank-specific connectors. It preserves existing investigations. The default narrative provider is mock. See the [two-bank demo instructions](docs/TWO_BANK_DEMO.md#t13--packaged-two-bank-demo) for sign-in, samples, API intake, reset, failure verification and limitations.

## Two-bank demo direction

Start each new task from the consolidated two-bank demo plan and verify the current baseline in STATE.md. See the [project result and agreed scope](docs/RESULT.MD) and [prioritized tasks](docs/IMPLEMENTATION_TASKS.md). This section governs future demo work where earlier design notes differ.

Read [current status](docs/STATE.md) first.

Meridian is a **synthetic-data prototype** for human AML investigators. It gathers
traceable evidence, computes deterministic transaction and graph signals,
retrieves policy references, screens a synthetic watchlist, and assembles reports
for authenticated human review. It does not make money-laundering determinations,
file regulatory reports, or freeze accounts.

The modular monolith uses FastAPI, SQLAlchemy Core, PostgreSQL/pgvector, Alembic,
Next.js, React, TypeScript and a pinned local BGE embedding model. Structured financial analysis
uses deterministic SQL/Python. RAG is limited to policy documents. There is no
LLM-generated final decision or composite risk score.

## System Architecture & Investigation Workflow

Meridian strictly separates deterministic structured-data analysis from policy RAG retrieval, with evidence-gated optional human review decisions:

```mermaid
flowchart TD
    subgraph UI ["Human Investigator Interface"]
        Investigator(["Verified bank Investigator"])
        Workspace["Next.js Investigation Workspace<br>(Non-Authoritative Drafts & Evidence Panels)"]
    end

    subgraph API ["FastAPI Modular Monolith"]
        AuthBoundary["Verified Membership & Session<br>(Password/MFA or bank OIDC)"]

        subgraph Orchestrator ["Investigation Pipeline"]
            TxAgent["TransactionAgent<br>(Deterministic SQL/Python Metrics)"]
            GraphAgent["GraphAgent<br>(In-Memory NetworkX Graph Traversal)"]
            SanctionsAgent["SanctionsAgent<br>(Exact Normalized-Name Synthetic Watchlist Match)"]
            PolicyAgent["PolicyAgent<br>(Hybrid FTS + pgvector RAG & Cosine Gate)"]
            ReportAgent["ReportAgent<br>(Fact→Signal→Interpretation Synthesis)"]
            MockCopilot["Supplementary Copilot<br>(Offline mock or optional Groq)"]
        end

        DecisionEngine["Human Decision Gate<br>(State Transition Enforcement)"]
        AuditService["Audit Trail Service<br>(Append-Only Event Assembly)"]
    end

    subgraph Storage ["Selected bank PostgreSQL 16 + pgvector database"]
        DB_Relational[("Structured Tables<br>Customers, Accounts, Transactions")]
        DB_Graph[("Graph Adjacency<br>Relationship Edges")]
        DB_Vector[("Policy Vectors<br>BGE Embeddings & Chunks")]
        DB_Audit[("Audit & Investigation Records<br>Cases, Evidence, Audit Events")]
    end

    Investigator -->|"Authenticate & Review"| Workspace
    Workspace -->|"Same-origin routes"| Gateway["Next.js session gateway"]
    Gateway -->|"Bearer token"| AuthBoundary
    AuthBoundary --> Directory[("Central membership directory")]
    AuthBoundary -->|"Scoped bank connection"| Orchestrator

    TxAgent -->|"Query Transactions"| DB_Relational
    GraphAgent -->|"Traverse Relationships"| DB_Graph
    SanctionsAgent -->|"Screen Entities"| DB_Relational
    PolicyAgent -->|"Vector Distance & FTS"| DB_Vector

    TxAgent --> ReportAgent
    GraphAgent --> ReportAgent
    SanctionsAgent --> ReportAgent
    PolicyAgent --> ReportAgent
    AuthBoundary -.->|"Generate draft only"| MockCopilot

    ReportAgent -->|"Persist Evidence & Report"| DB_Audit

    AuthBoundary -->|"Authorized human request"| DecisionEngine
    DecisionEngine -->|"Enforce Investigator/State Gate & Log Event"| DB_Audit
    AuditService -->|"Reconstruct Lineage"| DB_Audit
    AuditService -->|"Return Audit Trail"| Gateway
```

## Portfolio & Evidence Navigation

| Documentation / Evidence Asset | Description |
| :--- | :--- |
| **[Evidence Summary](docs/portfolio/evidence-summary.md)** | One-page summary of verified test baselines, CI runs, and evaluation results. |
| **[Defensible Claims Sheet](docs/portfolio/claims-sheet.md)** | Verified resume/interview claims, required qualifications, and explicit non-claims. |
| **[Screenshot Capture Guide](docs/portfolio/screenshot-guide.md)** | Visual verification checklist and manual capture instructions for the running UI (screenshots pending capture). |
| **[System Architecture](docs/ARCHITECTURE.md)** | Detailed agent contracts, tool permissions, and modular monolith design. |
| **[Bank authentication and isolation](docs/SECURITY.md#3-authorization-model)** | Verified employee membership, scoped connections, password/MFA, OIDC and session lifecycle. |
| **[Evaluation Protocol](docs/EVALUATION.md)** | Synthetic evaluation benchmarks, held-out test splits, and the uncalibrated cosine gate. |
| **[Technical Closure & Verification](docs/ROADMAP.md)** | Phase 0–3 closure record, exact CI run metrics, and deferred items inventory. |

## Optional synthetic Copilot drafts

The default `LLM_PROVIDER=mock` runs offline. On a confirmed free Groq organization without paid billing, set `LLM_PROVIDER=groq` and configure `LLM_API_KEY` privately in the ignored local environment file. Keep the [example](.env.example) free of secrets. Read [outbound data and limits](docs/SECURITY.md#hosted-draft-boundary) first.

To opt in, remove the mock overrides from your shell and recreate the app with your approved private provider configuration. **Fetch Report** retrieves the deterministic report. Only **Generate draft** can spend quota, including in the Guided demo. Hosted output is labelled AI-generated and non-authoritative. Check it against the report. Missing credentials, unsupported packages, quota exhaustion and invalid output can leave the draft unavailable. Restore mock mode and recreate the app to disable hosted requests.

The only approved base URL is `https://api.groq.com/openai/v1`. The default model is openai/gpt-oss-20b. The second candidate uses only an explicit `LLM_MODEL=openai/gpt-oss-120b` change after primary failure. See [ADR-0003](docs/decisions/0003-llm-provider-abstraction.md) and the [evaluation protocol](docs/evaluation/hosted/PROTOCOL.md).

## Local Docker demonstration

For the bank-routed workspace, employee enrollment, password/MFA and SSO, follow the [two-bank demonstration](docs/TWO_BANK_DEMO.md). The commands below reproduce the original single-bank synthetic example using development tokens.

T05/T06 add **Data imports** to the verified bank workspace. Use the fictional CSV/XLSX samples, review field mappings, validate records, confirm imports and open the resulting investigation cases. The [two-bank intake walkthrough](docs/TWO_BANK_DEMO.md#t06--file-import-and-mapping) contains repeatable launch and verification commands.

Use Docker Compose with BuildKit, network access for the initial image/model download,
and sufficient disk space for the locked Linux PyTorch dependencies. The app image
runs Python 3.11 as a non-root user, includes the pinned model/tokenizer, and uses
offline embeddings at runtime. API, frontend and database ports bind to loopback only. Docker reuses a build cache for locked Python wheels. The application image excludes the cache.

```bash
test -f .env || cp .env.example .env
# Set distinct local database passwords before first database startup.
# Generate a fresh session key for this terminal. Keep it private.
export MERIDIAN_SESSION_KEY="$(openssl rand -hex 32)"
export LLM_PROVIDER=mock LLM_API_KEY=''
docker compose build app frontend
docker compose up -d --wait db
docker compose run --rm maintenance
docker compose run --rm maintenance python -m meridian.loader.main
docker compose up -d --wait app frontend
curl http://127.0.0.1:8000/health
```

API documentation: http://127.0.0.1:8000/docs

[Open Meridian](http://127.0.0.1:3000/overview) using the configured origin. Keep the same frontend key when restarting to retain valid sessions. You can set MERIDIAN_SESSION_KEY privately in the ignored .env file instead of exporting it. A missing or malformed key returns HTTP 503 on workspace API requests. Never use a public environment variable for this key.

For an existing seeded installation, skip the loader. Rebuild the app and frontend, run `docker compose run --rm maintenance` to apply the current migrations, then start the services with the session key set. If an older installation still has the retired UI container, stop that container separately. Preserve database and quota volumes.

`maintenance` runs migrations by default. Only that service receives privileged
maintenance credentials; the API receives only the application-role URL, and the
UI receives no database credentials. The seed command loads synthetic customers,
transactions, graph data, four policy documents, ten chunks, a synthetic watchlist,
and two development users. It refuses to clear source data after alerts exist;
do not bypass that check to reseed a used database.

Issue a short-lived token in your own terminal, then enter the `Token:` value on the sign-in screen. The `Token ID` is for revocation only:

```bash
docker compose run --rm maintenance python -m meridian.identity.cli issue dev.senior.analyst.1@meridian.local --ttl 1 --label local-demo
```

The token is displayed once. Keep it private. Revoke it afterward using the
returned token ID:

```bash
docker compose run --rm maintenance python -m meridian.identity.cli revoke TOKEN_ID
```

Use the header to open a full case UUID or search by compact ID (first four characters, an ellipsis or three dots, then the last four). Enter all or part of a customer name and press Enter for case-insensitive matches. Customers with the same name appear separately by customer ID. Choose **Show more cases** after 25 matches. Only customers with accessible cases appear.

After entering the token, use **Guided demo → Create case and investigate**. Choose **Open report** or **Generate draft**. Review the findings and evidence, then optionally open **Review decision**. The confirmation dialog shows the case, action and reason. Sign out when finished. The [session design](docs/decisions/0013-investigation-workspace.md) explains the difference between sign-out and token revocation. The detailed screens remain available. The seeded values are:

- Customer ID: `04544721-686b-5e18-b4ad-1599f66d6cb3` (synthetic Rahul Sharma).
- Alert type: `large_transaction`.
- Transaction ID: `beafcbac-3048-5134-ae01-fd7585a5ef49` (INR 980,000 transfer).

Create Case → Investigate → Fetch Report → review evidence and screening → Submit
Decision → Fetch Audit Trail. Both APPROVE and REJECT require a COMPLETE
investigation and a valid evidence-backed report with recommendations. Triage
(ESCALATE or authorized REQUEST_MORE_INFO) remains available when evidence is
missing or a run failed; all decisions wait for active investigations to finish.
A Transaction ID is required for transaction-based
evidence; clearing it intentionally yields an incomplete investigation. The UI
recognizes `INCOMPLETE_INSUFFICIENT_EVIDENCE` and does not claim completion.
The Investigator can perform eligible review actions without assignment.
Use `large_transaction` for the seeded worked example; `new_beneficiary` and
`rapid_movement` are also documented policy query types. Legacy `AML_*` fixture
query strings are provisional and may abstain.

For repeatable HTTP verification, install the host environment below, securely
set `MERIDIAN_DEMO_TOKEN` to the issued development token, and run:

```bash
PYTHONPATH=src uv run --frozen --no-sync python -m meridian.evaluation.demo --output /tmp/meridian-demo.json
unset MERIDIAN_DEMO_TOKEN
```

This creates a synthetic case, investigates it, verifies report/evidence links,
checks screening, records a synthetic APPROVE action, and reconstructs its audit
trail. It also checks unauthenticated and client-supplied actor rejection. It is
restricted to localhost. It does not remove the case afterward.

Stop the demonstration with `docker compose stop`. The named database volume
retains cases and audit records. Do not remove it unless deliberately discarding
all local demo data.

## Host development and verification

```bash
uv sync --frozen --python 3.11
uv run --frozen --no-sync ruff check .
uv run --frozen --no-sync mypy src/
```

Use Python 3.11 and the committed lock. The separate disposable test database is
`meridian_test` on loopback port 55432 with an explicit safety marker. Follow
[TESTING.md](docs/TESTING.md) to start it and export its three role URLs; then:

```bash
uv run --frozen --no-sync alembic upgrade head
HF_HUB_OFFLINE=1 LLM_PROVIDER=mock uv run --frozen --no-sync python -m pytest -q tests/
python3 scripts/check_docs.py
uv run --frozen --no-sync pip-audit
```

Offline tests require the pinned model to be cached on the host. The container
model cache is separate. Never point test URLs at the demo database.

Use Node 24.24.0 for the workspace. See the [verification guide](frontend/VERIFICATION.md) for the disposable database setup, mock-only browser tests and the migration test map.

```bash
(cd frontend && npm ci && npm run lint && npm run typecheck && npm test && npm run build && npm audit)
(cd frontend && npx playwright install chromium)
PYTHONPATH=src LLM_PROVIDER=mock LLM_API_KEY='' uv run --frozen --no-sync python frontend/e2e/run.py
```

## Evaluation status

**PROTOTYPE · synthetic · REPORTED until independently verified.**
These results establish no real-world AML detection performance.

IBM AMLworld HI-Small and LI-Small used USD payments only, excluding
about 63% of transactions in each world. The amount deviation proxy passed
the frozen ranking rule at 5% and 10% review budgets in both worlds.
Its average precision and ROC-AUC were lower than the amount-only baseline
in both worlds. The velocity proxy showed no demonstrated ranking value
on either IBM world or SynthAML. Beneficiary age was untested because
the datasets lack registration dates. Independent retrieval review is pending.

[IBM results](docs/evaluation/external/IBM-RESULTS.md) ·
[SynthAML results](docs/evaluation/external/transaction-signals-v1.json) ·
[Verification guide](docs/evaluation/external/VERIFY-EXT-EVAL-2.md)

## Evaluations and limits

With the guarded test URLs exported and no concurrent tests:

```bash
PYTHONPATH=src HF_HUB_OFFLINE=1 uv run --frozen --no-sync python -m meridian.evaluation.run --output /tmp/meridian-evaluation.json
```

This replaces disposable source fixtures and runs existing synthetic amount,
transaction, graph, ER and sanctions baselines. It reuses the recorded policy
HELDOUT result; **do not rerun or retune that frozen split**. See
[EVALUATION.md](docs/EVALUATION.md), [ADR-0009](docs/decisions/0009-policy-absolute-relevance-gate.md)
and the versioned JSON artifacts for exact measurements and limitations.

The cosine gate is a maintainer-approved prototype, not calibrated. Retrieved
chunks do not establish policy applicability or citation correctness. ER remains
an exact-name/exact-DOB candidate primitive, not a persisted identity merge.
Watchlist matches require human review; no match is not sanctions clearance.
Human-comparison evaluation is **NOT PERFORMED**. Synthetic metrics do not measure
real-world AML performance.

Security controls include verified bank membership, expiring/revocable hashed tokens, atomic human
decision audits, scoped evidence references, least-privilege roles, bounded error
codes, secret exclusions from images, and fail-closed database test guards.
This remains a local prototype: production IAM, assignment administration,
retention/deletion policy, comprehensive free-text PII redaction, TLS deployment,
load testing and operational monitoring are not established. Never load real
customer data or expose these development services publicly.
