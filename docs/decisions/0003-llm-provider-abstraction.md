# ADR-0003: LLM Provider Abstraction

Status: Accepted for supplementary synthetic drafts and T06 field-name mapping
Date: 2026-12-21
Decision owner: Ankur

Ankur approved a free hosted API for synthetic data only, superseding local generative inference plans. Keep the existing [Provider interface](../../src/meridian/copilot/drafts.py) so tests and default use remain offline. Use Groq's OpenAI-compatible chat endpoint for its free tier and [structured output support](https://console.groq.com/docs/structured-outputs). Select openai/gpt-oss-20b first. Only after a failed evaluation may the operator explicitly select openai/gpt-oss-120b. No paid plan, card, automatic switching or additional vendor.

The deterministic investigation, local embeddings, case decisions and evidence validation stay independent. A model can only select whole cited passages. Failure discards the draft. The separate [OpenAI Responses pilot](../../src/meridian/copilot/openai_pilot.py) remains disabled under its original approval and budget controls. This decision grants it no access.

## T06 field mapping extension

The maintainer's T06 scope authorizes synthetic file field-name mapping using
the existing structured-output Provider interface. The mapping adapter uses the
same Groq URL, approved model choices, quota, time and response bounds as
drafting. Its separate input package is limited to permitted identifier-like
header names, canonical destination fields, required markers and record type.
No source values, filenames, identities or records leave the bank application.
Suggestions are checked against the exact supplied source and destination
columns before display. The investigator confirms or corrects the mapping and
separately confirms the validated import. Mock mode and manual mapping remain
available. No additional vendor or paid provider is introduced.

## Implementation and measurement

The [adapter](../../src/meridian/copilot/hosted.py) uses the existing locked HTTP client. The [single-host quota](../../src/meridian/copilot/quota.py) stores local usage in SQLite, separate from PostgreSQL case records. The app uses a dedicated Compose volume. Host evaluation and Compose have independent ledgers. See [operational limits](../SECURITY.md#hosted-draft-boundary). The [20B run](../evaluation/hosted/primary.json) passed the [precommitted rules](../evaluation/hosted/PROTOCOL.md), so the second candidate was not run.

## Historical proposals and previous status

The dated entries below document earlier constraints. See [STATE](../STATE.md) for implementation and evaluation evidence.

## Stage 5A scoped implementation and pending amendment (2026-10-27)

Status remains **Proposed**. The maintainer explicitly authorized the offline
foundation before provider acceptance; this does not accept this ADR or activate
live inference. `meridian.copilot.drafts` now implements a thin structured-output
protocol and deterministic mock, separate from the authoritative ReportAgent.
No live adapter, API route, SDK dependency, migration or runtime dispatch is added.

Proposed amendment for approval: restrict initial use to optional human-reviewed,
whole-passage extractive drafts from authenticated case/run packages. Preserve
facts/signals/interpretations/recommendations, exact evidence IDs and uncertainty.
Do not enable free paraphrase, new financial calculations or policy applicability
claims. Record prompt version, model identifier and package hash. Invalid output,
provider failure or timeout discards the entire draft; the deterministic report
remains usable. Source-text fidelity is not independent factual validation.

Provider proposal: one OpenAI GPT-5.4 mini snapshot adapter; Claude Haiku 5.5 is an
alternative only. See [provider review](../evaluation/v5/provider-review.md) for
current official sources, privacy caveats, proposed limits and cost assumptions.
Before acceptance, obtain explicit provider, privacy/retention, budget and API-use
approval. Then implement the selected adapter and billing/transport controls,
review benchmark labels, and measure synthetic outputs before runtime exposure.
No change to ADR-0005, human decisions, BGE-small or Stage4 signal adoption.

## Stage 5B readiness amendment (2026-10-27) — still Proposed

An isolated disabled Responses REST adapter now exists for the proposed
`gpt-5.4-mini-2026-03-17` snapshot, tested only with httpx.MockTransport. It accepts
only byte-identical hash-pinned synthetic fixtures and fixed prompt/schema pairs.
No live provider is selected/accepted by this implementation. Activation requires
an explicit maintainer decision and reviewed approval record; an API key or
environment flag alone cannot enable the current code.

Prepared controls: one-host persistent locked budget ledger, at most100 attempts,
estimated$5 ceiling,8k input estimate/2k output cap, full preflight reservation,
usage reconciliation including reasoning, conservative unknown-usage accounting,
timeout/cancellation, no retries/tools/redirects and store=false. Exact spending
cannot be guaranteed. Experimental paraphrases remain unavailable pending
independent semantic review; citation validity does not certify claim support.

Recovery boundary: a separate mode-0600 initialization record binds the ledger
configuration to the pilot ID. Ledger operations and the live adapter require that
record and matching ID; losing the ledger and lock while the record remains stops
the pilot instead of silently resetting accounting. The record is local and is not
a cryptographic or independent anchor. Loss or alteration of all local accounting
state cannot be distinguished from first initialization; preserve a durable
independent copy and reconcile provider billing before recovery. Therefore the
estimated $5 budget is not an unconditional hard spending guarantee.

The exact proposed provider/privacy/budget/mode decision, limitations and activation
steps are in [Stage5B approval](../evaluation/v5b/APPROVAL.md). Accepting this ADR,
activating calls or changing report/runtime behavior requires separate approval.

## Stage 6 authenticated offline draft route amendment (2026-10-31) — still Proposed

Status remains **Proposed**. An authenticated read-only FastAPI route
(`GET /cases/{case_id}/investigations/{run_id}/copilot-draft`) exposes the offline
deterministic `MockProvider` draft functionality. This supersedes the earlier
no-route statement only for this specific offline endpoint.

No live provider is accepted or activated by this route. Live inference remains
unapproved and requires separate maintainer approval of this ADR, per-call audit
logging, provider credentials, and budget ledger initialization.

## Closure status note (2026-11-07) — still Proposed (deferred)

Status remains **Proposed (deferred)**. Live LLM integration is out of scope and deferred. No live provider is accepted, enabled, or wired to any runtime endpoint; a disabled, synthetic-only OpenAI Responses REST adapter (`src/meridian/copilot/openai_pilot.py`, `APPROVED_PILOT_ID=None`) exists unwired, while runtime endpoints use only the offline `MockProvider` path for supplementary extractive drafts.
