# Meridian investigation workspace

## Two-bank demo direction

Design the employee journey around sign-in, alert intake, confirmed mapping, background progress, notification and shared report review. See the [project result and agreed scope](RESULT.MD) and [prioritized tasks](IMPLEMENTATION_TASKS.md). This section governs future demo work where earlier design notes differ.

An authorized reviewer follows the evidence from an alert to a recorded decision. The [Next.js workspace](../frontend/src/app) uses synthetic data only. Keep “Synthetic prototype. Findings and recommendations require authorized human review.” visible throughout the workspace.

## 1. Navigation and identity

Enter a bearer token on the sign-in screen. See [ADR-0013](decisions/0013-investigation-workspace.md) for cookie lifetime and sign-out limits. The sidebar shows Meridian, Financial Intelligence Platform, the role from GET /me and sign out. It switches between a 240 px sidebar and 64 px icon rail with titles. At narrower widths, a keyboard-accessible drawer replaces it.

The header shows the current page and a short case UUID that copies the full value. Enter a full UUID to open its investigation. Search by compact case ID or part of a customer name to review accessible matches grouped by customer ID. Each case shows its recorded status and opens its own investigation. The URL alone selects the case. Overview and intake receipts can carry a caseId query parameter. Case screens use /cases/{caseId} followed by /investigation, /report, /audit or /decision. Search requires a nonempty query. Do not show a portfolio total, queue, recent cases or inferred counts.

## 2. Workflow

| Screen | Interaction |
| --- | --- |
| Overview | Show the active case or instructions to open one. The senior analyst demo checks access, creates the seeded case, investigates and fetches the report. The reviewer can open the report immediately or click Generate draft. Failures name the step. |
| Case Intake | A senior analyst enters customer, alert and transaction details. Parse reasons as JSON. The request accepts an object or array. Trim and omit a blank transaction ID, warn about incomplete evidence and show both returned IDs after success. |
| Investigation | Display the observed status. Only COMPLETE is success. Missing evidence, FAILED and unconfirmed states have distinct advice. Retry a failed run explicitly. A 422 for an existing non-failed run disables duplicate investigation. Load agent runs only on request. |
| Report | Fetch the deterministic report or use the one already loaded during this session. The optional draft has a separate button and panel. |
| Audit Trail | Fetch a read-only snapshot with case status, recorded runs, agent activity and event time, action, actor type, actor ID and run ID. Expand Technical details for JSON. An absent entry gives no proof an agent did or did not execute. |
| Human Decision | Review findings, completeness, evidence count and advisory recommendations. Select an action, enter any required reason and inspect the case, action and reason in the confirmation dialog. Cancel sends nothing. Success shows the previous and new statuses. |

## 3. Progress and uncertainty

“This session” tracks Case Created, Investigated, Report Fetched, Audit Viewed and Decision Submitted independently per case. Only observed outcomes count. A completed incomplete-evidence run counts as investigated while retaining its warning. Loading agents alone does not mark the audit as viewed. A reload resets observations. Unknown run codes stay visible.

A timeout can leave a submitted operation running. Check the audit trail before retrying. Creation without a returned ID cannot be reconciled through the workspace. Do not automatically retry writes.

## 4. Visual design

The [stylesheet](../frontend/src/app/globals.css) defines the navy navigation, blue primary actions, neutral page, bordered white cards and state colors. Use self-hosted Inter, monospace IDs, 24 px page headings, 16 px section headings, 14 px body text and 12 px metadata. Keep keyboard focus visible and combine state colors with text or icons. Tables scroll within their own containers. Review at 375, 768 and 1440 px.

## 5. Human Decision Controls

[Decision enforcement](../src/meridian/review/decisions.py) additionally permits a compliance manager or senior analyst to approve or reject an ESCALATED case. Escalation changes status without an automatic assignment or notification.

Four explicit actions, each requiring the acting analyst's identity to be recorded (`docs/OBSERVABILITY_AND_AUDIT.md`):

| Action | Effect | Who can perform |
|---|---|---|
| Approve | Marks case `CLOSED_APPROVED`; recommendation accepted | Assigned analyst (if OPEN/IN_REVIEW/CLOSED_MORE_INFO) or senior analyst |
| Reject | Marks case `CLOSED_REJECTED`; recommendation rejected with required reason text | Assigned analyst (if OPEN/IN_REVIEW/CLOSED_MORE_INFO) or senior analyst |
| Request More Info | Marks case `CLOSED_MORE_INFO`; records what is missing without automatically starting or extending a run | Assigned analyst on OPEN or IN_REVIEW only. A reason is required. |
| Escalate | Marks case `ESCALATED`; available for escalated review | Assigned analyst (if OPEN/IN_REVIEW/CLOSED_MORE_INFO) or senior analyst |

**Maintainer-approved investigation prerequisites (2026-10-26):**
- APPROVE and REJECT both require exactly one supported COMPLETE investigation,
  a report that passes existing source/evidence/finding validation, and at least
  one supported recommendation. Status alone is insufficient.
- ESCALATE and REQUEST_MORE_INFO may be used for uninvestigated, FAILED or
  INCOMPLETE cases under the existing role/action/case-state matrix below. They
  are triage actions, not assertions of evidential completeness.
- All human decisions are rejected while any run is IN_PROGRESS. The case lock
  serializes decisions with admission of a new investigation. Ambiguous historical
  non-failed runs are rejected for maintainer review; none are silently discarded.
- The selected run ID and its status are retained in the audit record (null only
  when there is no run). Report validation uses the same transaction as the
  case update and audit insert, so any failure rolls the whole decision back.

**F8 Design Clarifications:**
- `CLOSED_MORE_INFO` is re-decidable. Its authorization tier matches `OPEN`/`IN_REVIEW` for Approve/Reject/Escalate.
- `REQUEST_MORE_INFO` remains assigned-analyst-only.
- `ESCALATED` cases may be Approved/Rejected **only** by a `senior_analyst` or `compliance_manager` (ordinary analysts cannot act after escalation).
- `closed_at` represents the current review/decision-cycle closure timestamp and may be overwritten or cleared (e.g. to NULL upon Escalate) when the case re-enters an active state.

None of these controls exist for the AI itself to invoke — they are human-only UI actions gated by RBAC (`docs/SECURITY.md`).

---

## 6. Report formatting

Use the customer name, synthetic label, case and run IDs and server confidence text. Place completeness, Customer KYC rating (source data), watchlist screening and counts above the narrative. The backend maps risk_level to the customer's KYC rating. Never infer a case score or a disposition from it.

- Show the summary once. For each finding, retain Observed Fact → Derived Signal → Interpretation, confidence and evidence IDs. Emphasize LOW confidence. Show missing values honestly.
- Use one PROTOTYPE table for individual risk signals. Separate recommendations from evidence records. List only returned policy reference IDs. There is no export or interactive chart.
- Preserve the screening state and server wording. A candidate is not a confirmed identity. No candidate does not mean clearance. Errors and abstention remain visible.
- Show the draft only after an explicit request for an eligible run. Distinguish the offline deterministic mock from AI-generated, non-authoritative text. Show model, prompt version, package hash, claims with references, limitations and policy provenance as supplied. Preserve the report on ABSTAIN, UNAVAILABLE and network errors.

## 7. Verification

See the [parity map and browser checks](../frontend/VERIFICATION.md). The [server decision rules](../src/meridian/review/decisions.py) remain authoritative even when an action is visible in the form.

## 8. Scope

This workspace covers the six screens above. Assignment administration, graph visualization, aggregate scores, export, notifications and settings are outside the implemented scope.
