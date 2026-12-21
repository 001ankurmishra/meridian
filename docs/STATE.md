# Meridian status

## IMPLEMENTED

- Ankur approved moving the base from 1c08c8c to c19b9a5 on 2026-12-21. The new branch feature/hosted-llm retains the probe note and UI path fixes. Verify with `git log --oneline 1c08c8c..c19b9a5` and `git merge-base feature/hosted-llm c19b9a5`.
- The FastAPI backend assembles deterministic reports and checks visibility and role for final-run drafts. Streamlit fetches drafts with reports. See [report assembly](../src/meridian/agents/report/report_assembly.py), [route](../src/meridian/api/copilot.py) and [UI](../ui/streamlit_app.py).
- The [draft validator](../src/meridian/copilot/drafts.py) enforces exact passages, citations, numbers, categories and hash. The [policy verifier](../src/meridian/copilot/policy_verification.py) checks synthetic provenance. [Experimental explanations](../src/meridian/copilot/explanations.py) cannot certify semantic support.
- The separate [OpenAI pilot](../src/meridian/copilot/openai_pilot.py) has no approved ID and requires [pinned fixtures](../src/meridian/copilot/synthetic.py) and [its own ledger](../src/meridian/copilot/budget.py). Only the app receives draft settings from [Compose](../docker-compose.yml).
- External studies remain offline. Consult the [reported IBM results](evaluation/external/IBM-RESULTS.md), [measurement limits](EVALUATION.md#measured-results-and-limits) and [open issues](evaluation/external/OPEN-ISSUES.md). These studies do not establish real-world detection accuracy.
- The [API](../src/meridian/api/copilot.py) defaults to the mock. The optional [Groq adapter](../src/meridian/copilot/hosted.py) accepts a reduced synthetic package and validates output via the same draft path. It charges a [rolling quota](../src/meridian/copilot/quota.py). See [offline tests](../tests/test_hosted.py) and [ADR-0003](decisions/0003-llm-provider-abstraction.md).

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

The [Streamlit guided view](../ui/streamlit_app.py) accepts an existing bearer token, creates a seeded synthetic case, runs the deterministic investigation, fetches the report and supplementary draft, and opens the report for review. It keeps the Case ID in the session. The human decision screen remains a separate explicit step. The backend still enforces role, evidence and decision checks in [case routes](../src/meridian/api/cases.py). This view requires a senior analyst token and the seeded synthetic customer and transaction. Token issuance remains a [maintenance command](../README.md#local-docker-demonstration).
