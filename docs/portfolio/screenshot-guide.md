# Meridian Portfolio — Screenshot Capture Guide

**Document:** Manual Screenshot Capture & UI Verification Guide  
**Milestone Status:** PARTIALLY COMPLETE (Documentation preparation: COMPLETE; Genuine application screenshots: PENDING)  

This guide provides instructions for manually capturing genuine application screenshots of the running Meridian prototype.

Automated browser capture is currently unsupported in the environment because browser automation drivers (such as Playwright or Selenium) are intentionally not installed in the dependency tree. Follow these steps to generate high-fidelity, authentic UI screenshots.

---

## 1. Setup & Starting the Application

Ensure the Docker demo environment is running with seeded synthetic data:

```bash
# 1. Start the containerized services (database, API, and Streamlit UI)
docker compose up -d --wait db app ui

# 2. Issue a short-lived senior analyst token for the session
docker compose run --rm maintenance python -m meridian.identity.cli issue dev.senior.analyst.1@meridian.local --ttl 1 --label portfolio-screenshots
```

Open your browser to:
**`http://localhost:8501`**

---

## 2. Target Screenshots & Capture Checklist

Capture the following 6 screens to showcase the complete end-to-end investigation lifecycle:

| Filename | Stage / View | Target UI State & Required Visible Elements |
| :--- | :--- | :--- |
| **`01-case-creation.png`** | **Authentication & Intake** | - Section 1: Case Creation form filled with seeded values: Customer ID `04544721-686b-5e18-b4ad-1599f66d6cb3`, Alert Type `large_transaction`, and Transaction ID `beafcbac-3048-5134-ae01-fd7585a5ef49`.<br>- Main page title and prototype warning callout visible.<br>- Seeded customer caption identifying "Rahul Sharma" and "INR 980,000" as synthetic seed data.<br>- *Credential safety:* Prefer excluding the sidebar credential field from the crop where practical, or ensure the bearer token field is rendered masked (`••••••••`). |
| **`02-investigation-state.png`** | **Case Investigation** | - Click **"Create Case"**, then in Section 2 click **"Investigate Case"**.<br>- Investigation status notification displays `Investigation complete. Case status: **COMPLETE**`.<br>- Case ID input and execution controls clearly visible.<br>- Demonstrates automated multi-agent pipeline execution. |
| **`03-evidence-and-findings.png`** | **Report: Facts & Signals** | - In Section 3, click **"Fetch Report"**.<br>- Report sections visible: Summary, Evidence Completeness Status (`COMPLETE`), and Computed Risk Signals.<br>- Findings containers displaying structured `Observed Fact` → `Derived Signal` → `Interpretation` hierarchy.<br>- Recommendations and Evidence References cards showing transaction metrics (INR 980,000 transfer to Tech Solutions Inc.). |
| **`04-policy-and-screening.png`** | **Policy Provenance & Sanctions** | - Section 3 Policy References subheader showing referenced policy evidence tables and IDs.<br>- Watchlist Screening subheader displaying authoritative state `Screening state: NO_CANDIDATE_MATCH` and rendered classification text.<br>- Copilot Investigation Draft expander displaying Referenced Policy Chunks (`chunk_id` and document title), Policy Provenance (`registry_version` and `registry_hash`), and explicit non-authoritative warning banner.<br>*(Note: Raw BGE cosine similarity and RRF fusion scores are backend retrieval metrics; the UI renders referenced chunk IDs and titles, not a score table).* |
| **`05-human-review-decision.png`** | **Human Review & Decision Gate** | - In Section 5 ("5. Human Decision"), select Action `APPROVE`.<br>- Enter a realistic analyst review note (e.g., *"Verified legitimate supplier payment; no watchlist match; approved."*).<br>- Submit decision and verify success notification with `**New Status**: CLOSED_APPROVED`.<br>- Demonstrates that autonomous approval is blocked and requires human analyst review and role authorization. |
| **`06-audit-trail.png`** | **Audit Trail and Event Lineage** | - In Section 4 ("4. Audit Trail"), click **"Fetch Audit Trail"**.<br>- Chronological event list showing case intake, investigation run snapshots, evidence links, and the final human decision event with server-derived actor ID (`Actor: human (...)`) and timestamp.<br>- Demonstrates append-only audit trail reconstruction. |

*Workflow sequence note:* In the Streamlit UI, Audit Trail is Section 4 and Human Decision is Section 5. In the demo workflow, the analyst submits the decision in Section 5 first, then clicks "Fetch Audit Trail" in Section 4 so the audit trail reflects the complete lifecycle including the recorded human decision.

---

## 3. Sensitive Data & Capture Best Practices

1. **Token Hygiene:** Keep the terminal window where the plaintext token was issued hidden. Prefer capturing only the main investigation workspace, excluding the sidebar authentication box from the crop. If the sidebar is included, verify that the token input field remains masked (`••••••••`).
2. **Synthetic Data Integrity:** All data displayed (customer "Rahul Sharma", company "Tech Solutions Inc.", transaction amounts) is entirely synthetic. Confirm that the UI's synthetic prototype caption remains visible. Do not enter real customer names or production tokens.
3. **Framing & Window Size:** Recommended browser viewport: 1280×800 or 1440×900 with clean zoom (100%). Avoid unnecessary browser tabs, bookmarks, or OS taskbars.
4. **Target Destination:** Save the captured PNG images to:
   ```text
   docs/portfolio/screenshots/
   ├── 01-case-creation.png
   ├── 02-investigation-state.png
   ├── 03-evidence-and-findings.png
   ├── 04-policy-and-screening.png
   ├── 05-human-review-decision.png
   └── 06-audit-trail.png
   ```

---

## 4. Teardown

After completing capture, revoke the demo token and stop the demo services:

```bash
# Revoke the token using the TOKEN_ID printed at issuance
docker compose run --rm maintenance python -m meridian.identity.cli revoke <TOKEN_ID>

# Stop containers while preserving the database volume
docker compose stop
```