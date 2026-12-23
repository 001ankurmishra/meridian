# Meridian investigation workspace

## Two-bank demo direction

Design the employee journey around sign-in, alert intake, confirmed mapping, background progress, notification and shared report review. See the [project result and agreed scope](RESULT.MD) and [prioritized tasks](IMPLEMENTATION_TASKS.md). This section governs future demo work where earlier design notes differ.

An authorized reviewer follows the evidence from an alert to a recorded decision. The [Next.js workspace](../frontend/src/app) uses synthetic data only. Keep “Synthetic prototype. Findings and recommendations require authorized human review.” visible throughout the workspace.

## 1. Navigation and identity

Sign in using verified work email, password and an authenticator code, or a configured bank SSO provider. Bank-approved enrollment uses the employee’s emailed invitation and MFA setup. The sidebar displays the verified bank name, employee email, Investigator role and sign-out action. The original single-bank development installation exposes its development-token form. It switches between a 240 px sidebar and 64 px icon rail with titles. At narrower widths, a keyboard-accessible drawer replaces it.

The header shows the current page and a short case UUID that copies the full value. Enter a full UUID to open its investigation. Search by compact case ID or part of a customer name to review accessible matches grouped by customer ID. Each case shows its recorded status and opens its own investigation. The URL alone selects the case. Overview and intake receipts can carry a caseId query parameter. Case screens use /cases/{caseId} followed by /investigation, /report, /audit or /decision. Search requires a nonempty query. Overview lists the current bank’s shared investigation history with pagination. Integrations shows the bank-approved integration identities. Data imports is available for verified bank employees.

## 2. Workflow

| Screen | Interaction |
| --- | --- |
| Overview | Show the active case or instructions to open one. The investigator demo checks access, creates the bank-local seeded case, investigates and fetches the report. The reviewer can open the report immediately or click Generate draft. Failures name the step. |
| Case Intake | An investigator enters customer, alert and transaction details. Parse reasons as JSON. The request accepts an object or array. Trim and omit a blank transaction ID, warn about incomplete evidence and show both returned IDs after success. |
| Data imports | Upload CSV/XLSX, review the first ten rows and inferred or selected record type. Review the AI suggestion or saved template, select source columns, name the mapping, validate the mapped records and confirm import. Missing data and duplicate rows are visible. Changed columns prompt review and new version confirmation. Open the case from an imported alert or expand import history and mapping versions. |
| Investigation | Display the observed status. Only COMPLETE is success. Missing evidence, FAILED and unconfirmed states have distinct advice. Retry a failed run explicitly. A 422 for an existing non-failed run disables duplicate investigation. Load agent runs only on request. Imported cases show source external IDs, missing fields and file/row provenance. |
| Report | Fetch the deterministic report or use the one already loaded during this session. Download the JSON report. The optional draft has a separate button and panel. |
| Audit Trail | Fetch a read-only snapshot with case status, recorded runs, agent activity and event time, action, actor type, actor ID and run ID. Expand Technical details for JSON. An absent entry gives no proof an agent did or did not execute. |
| Review decision | Review findings, completeness, evidence count and advisory recommendations. Select an action, enter any required reason and inspect the case, action and reason in the confirmation dialog. Cancel sends nothing. Success shows the previous and new statuses. |

## 3. Progress and uncertainty

“This session” tracks Case Created, Investigated, Report Fetched, Audit Viewed and Decision Submitted independently per case. Only observed outcomes count. A completed incomplete-evidence run counts as investigated while retaining its warning. Loading agents alone does not mark the audit as viewed. A reload resets observations. Unknown run codes stay visible.

A timeout can leave a submitted operation running. Check the audit trail before retrying. Creation without a returned ID cannot be reconciled through the workspace. Do not automatically retry writes.

The import confirmation is bound to the latest validation receipt for the
upload. A stale receipt or changed bank data requires validation again.
Repeating a successful confirmation returns its original summary. After an
interrupted upload, select the file again or review completed imports in
history. Suggestion confidence is model-reported or deterministic matching confidence
without empirical calibration. The validation errors block confirmation; duplicates and missing
optional data are reviewable warnings. The bank background investigation
is launched explicitly from the imported alert case.

## 4. Visual design

The [stylesheet](../frontend/src/app/globals.css) defines the navy navigation, blue primary actions, neutral page, bordered white cards and state colors. Use self-hosted Inter, monospace IDs, 24 px page headings, 16 px section headings, 14 px body text and 12 px metadata. Keep keyboard focus visible and combine state colors with text or icons. Tables scroll within their own containers. Review at 375, 768 and 1440 px.

## 5. Human Decision Controls

[Decision enforcement](../src/meridian/review/decisions.py) preserves
the optional human review actions. Every verified investigator in the bank
can use the appropriate action given the case state.

| Action | Effect and eligible case states |
|---|---|
| Approve | `CLOSED_APPROVED`; OPEN, IN_REVIEW, CLOSED_MORE_INFO or ESCALATED |
| Reject | `CLOSED_REJECTED`; same states, with required reason |
| Request More Info | `CLOSED_MORE_INFO`; OPEN or IN_REVIEW, with required reason |
| Escalate | `ESCALATED`; OPEN, IN_REVIEW or CLOSED_MORE_INFO |

**Maintainer-approved investigation prerequisites (2026-10-26):**
- APPROVE and REJECT both require exactly one supported COMPLETE investigation,
  a report that passes existing source/evidence/finding validation, and at least
  one supported recommendation. Status alone is insufficient.
- ESCALATE and REQUEST_MORE_INFO may be used for uninvestigated, FAILED or
  INCOMPLETE cases under the case-state matrix above. They
  are triage actions, not assertions of evidential completeness.
- All human decisions are rejected while any run is IN_PROGRESS. The case lock
  serializes decisions with admission of a new investigation. Ambiguous historical
  non-failed runs are rejected for maintainer review; none are silently discarded.
- The selected run ID and its status are retained in the audit record (null only
  when there is no run). Report validation uses the same transaction as the
  case update and audit insert, so any failure rolls the whole decision back.

**F8 Design Clarifications:**
- `CLOSED_MORE_INFO` is re-decidable for Approve/Reject/Escalate.
- `closed_at` represents the current review/decision-cycle closure timestamp and may be overwritten or cleared (e.g. to NULL upon Escalate) when the case re-enters an active state.

None of these controls exist for the AI itself to invoke — they are human-only UI actions gated by verified bank membership (`docs/SECURITY.md`).

---

## 6. Report formatting

Use the customer name, synthetic label, case and run IDs and server confidence text. Place completeness, Customer KYC rating (source data), watchlist screening and counts above the narrative. The backend maps risk_level to the customer's KYC rating. Never infer a case score or a disposition from it.

- Show the summary once. For each finding, retain Observed Fact → Derived Signal → Interpretation, confidence and evidence IDs. Emphasize LOW confidence. Show missing values honestly.
- Use one PROTOTYPE table for individual risk signals. Separate recommendations from evidence records. List only returned policy reference IDs. The Download report action exports the server report JSON.
- Preserve the screening state and server wording. A candidate is not a confirmed identity. No candidate does not mean clearance. Errors and abstention remain visible.
- Show the draft only after an explicit request for an eligible run. Distinguish the offline deterministic mock from AI-generated, non-authoritative text. Show model, prompt version, package hash, claims with references, limitations and policy provenance as supplied. Preserve the report on ABSTAIN, UNAVAILABLE and network errors.

## 7. Verification

See the [parity map and browser checks](../frontend/VERIFICATION.md). The [server decision rules](../src/meridian/review/decisions.py) remain authoritative even when an action is visible in the form.

## 8. Scope

This workspace covers bank sign-in, shared history, case intake, background execution, report download, audit, optional review, mapped file intake and bank integration management. The investigator workspace includes versioned settings, policy management, live job stages and persistent notifications. The T12 workspace adds bank-specific dashboard counts and recent activity, explicit new-investigation and policy navigation, automatic report loading, record snapshots, advisory explanation and printable report export.

## T07/T08 workspace extensions

The existing Integrations screen now displays preapproved bank identities, scoped credential creation with a one-time copy field, rotation, revocation, approved API mappings, connector configuration and its connection test. The connector editor accepts the base origin and endpoint configuration with explicit mapping selection. The outgoing secret appears only in the write-only input. A bank-local activity list shows integration and credential lifecycle actions. Keep the same white cards, labels, and error treatments as file intake.

The investigation report displays the triggering transaction's availability, requested interval, confirmed percentage when known, missing checks and retrieval failures. Detailed coverage includes local sources and unconfirmed intervals. Pending customer relationships are visible in case history. Source records preserve original import warnings and display current gaps separately. An incomplete open case may be investigated again explicitly; the application retains earlier run IDs and reports. The browser uses the existing fixed same-origin gateway and never receives stored connector secrets.


## Investigation settings and job progress (T09/T10)

Bank investigators use **Investigation settings** to review enabled checks, bounded numeric parameters, policy categories and screening sources. Confirming activation creates a new version; configuration history is visible. Policy text/Markdown uploads require explicit synthetic confirmation and source metadata. A document version can be activated or deactivated. Report views display the pinned configuration version, policy source versions, disabled checks and selected historical reports.

Investigation pages poll actual bank-local status after refresh. Queued and running jobs display their processing stage, attempts and any failure code. An explicit retry or reinvestigation is available after terminal state. Notifications persist alongside case results, with individual read state and a report/status link. No fabricated completion percentages are shown. The optional draft remains a separate user action.
