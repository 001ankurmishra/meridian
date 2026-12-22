# Meridian status

## Two-bank demo direction

The two-bank design is approved as a planning target. Features below retain their documented implementation status. See the [project result and agreed scope](RESULT.MD) and [prioritized tasks](IMPLEMENTATION_TASKS.md). This section governs future demo work where earlier design notes differ.

## IMPLEMENTED

- [Case search](../frontend/src/components/case-search.tsx) groups results by customer ID and supports compact case IDs. The [API](../src/meridian/api/cases.py) filters assignments before pagination. See [duplicate name and permission tests](../tests/test_api_endpoints.py) and the [browser flow](../frontend/e2e/search.spec.ts).

- The [Next.js workspace](../frontend/src/app) replaces Streamlit after approval of the browser review. The migration started from main at 3f50e4f, including Guided demo 26f73a4. Local commits 21154b0, 8435afb, 0a679f0 and 53b30b3 cover the foundation, screens, tests and removal.
- The [session gateway](../frontend/src/lib/gateway.ts) forwards only allowed requests. FastAPI remains authoritative for roles, visibility and decisions. [ADR-0013](decisions/0013-investigation-workspace.md) covers the encrypted cookie, expiry and sign-out limits.
- FastAPI assembles the [deterministic report](../src/meridian/agents/report/report_assembly.py). Only **Generate draft** requests a [supplementary draft](../src/meridian/api/copilot.py) in the workspace. The report remains available if generation fails.
- The [draft validator](../src/meridian/copilot/drafts.py) enforces exact passages, citations, numbers, categories and hash. The [policy verifier](../src/meridian/copilot/policy_verification.py) checks synthetic provenance. [Experimental explanations](../src/meridian/copilot/explanations.py) cannot certify semantic support.
- The separate [OpenAI pilot](../src/meridian/copilot/openai_pilot.py) has no approved ID and requires [pinned fixtures](../src/meridian/copilot/synthetic.py) and [its own ledger](../src/meridian/copilot/budget.py). Only the app receives draft settings from [Compose](../docker-compose.yml).
- External studies remain offline. Consult the [reported IBM results](evaluation/external/IBM-RESULTS.md), [measurement limits](EVALUATION.md#measured-results-and-limits) and [open issues](evaluation/external/OPEN-ISSUES.md). These studies do not establish real-world detection accuracy.
- The [API](../src/meridian/api/copilot.py) defaults to the mock. The optional [Groq adapter](../src/meridian/copilot/hosted.py) accepts a reduced synthetic package and validates output via the same draft path. It charges a [rolling quota](../src/meridian/copilot/quota.py). See [offline tests](../tests/test_hosted.py) and [ADR-0003](decisions/0003-llm-provider-abstraction.md).

### Local migration checks on 2026-12-22

The disposable database suite passed 1,183 tests with five warnings after removal. The older suite included UI tests now covered in the [replacement map](../frontend/VERIFICATION.md). Vitest passed 43 checks and Chromium passed 27 cases, including all four roles and real report and audit responses. No live model calls or hosted CI runs were used to verify this migration.

The Python audit reported CVE-2026-145808 for Transformers 5.17.0 and listed 5.25.0 as a fix. The model stack remains unchanged pending a separately validated upgrade. The frontend audit reported zero vulnerabilities.

### Evaluation and verification on 2026-12-21

- The [protocol](evaluation/hosted/PROTOCOL.md) and ten packages were frozen in 4442f25. The [mock](evaluation/hosted/mock.json) covered 10/20 required items in 10 valid drafts. The [20B run](evaluation/hosted/primary.json) passed with 18/20 items, 9 valid drafts, zero unsupported accepted claims and median 1.183 seconds. Request 4 was unavailable. No second attempt was warranted under that protocol.
- The disposable database suite passed 1,228 tests with five deprecation warnings. Reproduce using [the test commands](TESTING.md) and the three role URLs from [CI](../.github/workflows/ci.yml). Local Ruff, mypy, pip-audit, Gitleaks and [documentation checks](../scripts/check_docs.py) passed. No hosted CI result is asserted.
- [Documentation inventory and removed handoffs](DOC_AUDIT.md) replace the former status pack.

## PLANNED

- Independent policy review awaits [reviewer submissions](evaluation/v7/reviewer-pack/README.md). Assignment administration remains deferred under [ADR-0007](decisions/0007-authentication-model.md).

## UNKNOWN

- The [primary result](evaluation/hosted/primary.json) records a response for request 4 without the raw contents. The exact rejection cause is unknown. The 120B model was unmeasured under the [pass rule](evaluation/hosted/PROTOCOL.md).
- Independent policy grades and generalization beyond the evaluated data remain unknown. See [reviewer disclosure](evaluation/v7/reviewer-pack/disclosure.md) and [evaluation limits](EVALUATION.md).

## Guided local demo

Sign in at [Overview](http://127.0.0.1:3000/overview) with a senior analyst token. **Create case and investigate** uses the seeded customer and transaction. The demo pauses after fetching the report. Open it directly or choose **Generate draft**. Review the evidence before making a separate, confirmed human decision. See [Docker setup and token issuance](../README.md#local-docker-demonstration).
