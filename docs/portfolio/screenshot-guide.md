# Meridian workspace capture guide

Use the [local Docker demo](../../README.md#local-docker-demonstration) with synthetic seed data and the mock provider. Open http://127.0.0.1:3000/overview and sign in with a short-lived senior analyst token. Exclude the terminal, sign-in form, browser developer tools and cookies from the capture. Keep the prototype notice visible.

## Manual capture sequence

Use a consistent viewport such as 1440 × 900. Capture the state the server actually returns. Never substitute a success message or fabricated result.

| File | Capture |
| --- | --- |
| 01-case-creation.png | Open Case Intake and show the seeded customer, alert and transaction. |
| 02-investigation-state.png | Create a case, follow Go to Investigation, click Investigate and capture the observed status. Load agent runs only if desired. |
| 03-evidence-and-findings.png | Open Report, click Fetch Report and show completeness, Customer KYC rating (source data), confidence and the evidence chain. |
| 04-policy-and-screening.png | Show reference IDs and screening text with both caveats. To include a draft, click Generate draft and preserve its mock label, limitations or abstention. |
| 05-human-review-decision.png | Review the findings and show the confirmation dialog. Cancel unless you intend to record a synthetic decision. |
| 06-audit-trail.png | Fetch Audit Trail after the decision. Show recorded events and agent runs. Hide technical details unless specifically needed. |

The [responsive tests](../../frontend/e2e/responsive.spec.ts) also produce local Chromium screenshots at 375, 768 and 1440 px against a separate disposable database. Review any images before sharing. Sign out and revoke the demo credential by its token ID using the [maintenance command](../../README.md#local-docker-demonstration).
