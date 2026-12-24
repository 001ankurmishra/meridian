// @vitest-environment jsdom
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { ReportDetails } from "@/features/report-details";
import { EvidencePanel } from "@/features/evidence";
import type { Report } from "@/lib/contracts";

const sampleReport: Report = {
  case_id: "00000000-0000-4000-8000-000000000001",
  investigation_run_id: "00000000-0000-4000-8000-000000000002",
  customer_name: "Alder Synthetic Customer",
  is_synthetic: true,
  risk_level: "LOW",
  evidence_completeness_status: "COMPLETE",
  summary: "Synthetic executive summary.",
  confidence_text: "Prototype confidence.",
  human_review_required: true,
  findings: [
    {
      finding_id: "00000000-0000-4000-8000-000000000003",
      confidence: "LOW",
      evidence_ids: ["00000000-0000-4000-8000-000000000004"],
      observed_fact: "Observed transfer fact.",
      derived_signal: "Derived signal.",
      interpretation: "Human interpretation required.",
    },
  ],
  evidence: [
    {
      evidence_id: "00000000-0000-4000-8000-000000000004",
      evidence_type: "ALERTED_TRANSACTION",
      reference_table: "transactions",
      reference_id: "00000000-0000-4000-8000-000000000005",
    },
  ],
  applicable_policies: [
    {
      evidence_id: "00000000-0000-4000-8000-000000000006",
      evidence_type: "POLICY_CHUNK",
      reference_table: "document_chunks",
      reference_id: "00000000-0000-4000-8000-000000000007",
    },
  ],
  recommendations: [{ text: "Analyst review required." }],
  risk_signals: [],
  watchlist_screening: {
    state: "UNAVAILABLE",
    rendered_text: "Watchlist screening unavailable.",
    classification_branch: 0,
    reason_code: "NO_WATCHLIST",
    watchlist_name: null,
    watchlist_version: null,
    matching_rule_id: null,
    normalization_version: null,
  },
  report_context: {
    snapshot_version: 5,
    captured_at: "2026-06-15T12:00:00Z",
    alert: {
      alert_id: "00000000-0000-4000-8000-000000000008",
      transaction_id: "00000000-0000-4000-8000-000000000005",
      alert_type: "large_transaction",
      raised_at: "2026-06-15T12:00:00Z",
      source_system: "bank_api",
    },
    transactions: [
      {
        transaction_id: "00000000-0000-4000-8000-000000000005",
        amount: "18000.00",
        currency: "USD",
        occurred_at: "2026-06-15T12:00:00Z",
        source_account_id: "00000000-0000-4000-8000-000000000009",
        destination_account_id: "00000000-0000-4000-8000-000000000010",
        source: "bank_api",
      },
    ],
    relationships: [],
    audit: { configuration_version: 1 },
    checks: [{ agent_name: "TransactionAgent", status: "COMPLETED", started_at: "2026-06-15T12:00:00Z", completed_at: "2026-06-15T12:00:01Z" }],
  },
};

describe("M07 progressive disclosure", () => {
  it("keeps technical transaction and audit tables collapsed by default", () => {
    render(<ReportDetails data={sampleReport} />);
    expect(screen.getAllByText("18000.00").length).toBeGreaterThanOrEqual(1);
    const txDetails = screen.getByText(/Technical transaction table/i).closest("details");
    const auditDetails = screen.getByText(/Audit metadata and check execution/i).closest("details");
    expect(txDetails?.hasAttribute("open")).toBe(false);
    expect(auditDetails?.hasAttribute("open")).toBe(false);
  });

  it("keeps raw evidence and policy UUID tables collapsed while findings remain visible", () => {
    render(<EvidencePanel data={sampleReport} />);
    expect(screen.getByText("Observed transfer fact.")).toBeTruthy();
    const evDetails = screen.getByText(/Technical evidence table/i).closest("details");
    const polDetails = screen.getByText(/Technical policy reference IDs/i).closest("details");
    expect(evDetails?.hasAttribute("open")).toBe(false);
    expect(polDetails?.hasAttribute("open")).toBe(false);
  });
});
