# Meridian status

## IMPLEMENTED

- Ankur approved moving the base from 1c08c8c to c19b9a5 on 2026-12-21. The new branch feature/hosted-llm retains the probe note and UI path fixes. Verify with `git log --oneline 1c08c8c..c19b9a5` and `git merge-base feature/hosted-llm c19b9a5`.
- The FastAPI backend assembles deterministic reports and checks visibility and role for final-run drafts. Streamlit fetches drafts with reports. See [report assembly](../src/meridian/agents/report/report_assembly.py), [route](../src/meridian/api/copilot.py) and [UI](../ui/streamlit_app.py).
- At c19b9a5 the route always selects the offline mock. The [draft validator](../src/meridian/copilot/drafts.py) enforces exact passages, citations, numbers, categories and hash. The [policy verifier](../src/meridian/copilot/policy_verification.py) checks synthetic provenance. [Experimental explanations](../src/meridian/copilot/explanations.py) cannot certify semantic support.
- The separate [OpenAI pilot](../src/meridian/copilot/openai_pilot.py) has no approved ID and requires [pinned fixtures](../src/meridian/copilot/synthetic.py) and [its own ledger](../src/meridian/copilot/budget.py). At c19b9a5 [Compose](../docker-compose.yml) supplies no draft credentials.
- External studies remain offline. Consult the [reported IBM results](evaluation/external/IBM-RESULTS.md), [measurement limits](EVALUATION.md#measured-results-and-limits) and [open issues](evaluation/external/OPEN-ISSUES.md). These studies do not establish real-world detection accuracy.

- The [API](../src/meridian/api/copilot.py) defaults to the mock. The optional [Groq adapter](../src/meridian/copilot/hosted.py) accepts a reduced synthetic package and validates output via the same draft path. It charges a [rolling quota](../src/meridian/copilot/quota.py). See [offline tests](../tests/test_hosted.py) and [ADR-0003](decisions/0003-llm-provider-abstraction.md).

## PLANNED

- Independent policy review awaits [reviewer submissions](evaluation/v7/reviewer-pack/README.md). Assignment administration remains deferred under [ADR-0007](decisions/0007-authentication-model.md).

## UNKNOWN

- Independent policy grades and generalization beyond the evaluated data remain unknown. See [reviewer disclosure](evaluation/v7/reviewer-pack/disclosure.md) and [evaluation limits](EVALUATION.md).
