// @vitest-environment jsdom
import { it, expect, vi, afterEach, beforeEach } from "vitest";
import { render, screen, cleanup } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import ReportPage from "@/app/cases/[caseId]/report/page";
import Decision from "@/app/cases/[caseId]/decision/page";
import Investigation from "@/app/cases/[caseId]/investigation/page";
import Intake from "@/app/cases/new/page";
import { DraftContent, DraftPanel } from "@/features/draft";
import { EvidencePanel } from "@/features/evidence";
import { StatusBadge, labels } from "@/components/ui";
import { Report, Draft, seed, incomplete } from "@/lib/contracts";
import { CaseState } from "@/components/shell";
import { request, identity } from "@/lib/client";

const id = crypto.randomUUID(),
  run = crypto.randomUUID();
const data: Report = {
  case_id: id,
  investigation_run_id: run,
  is_synthetic: true,
  human_review_required: true,
  customer_name: "Synthetic fixture",
  risk_level: "LOW",
  evidence_completeness_status: "COMPLETE",
  confidence_text: "Review evidence",
  summary: "Fixture report",
  findings: [],
  recommendations: [{ text: "Review transaction" }],
  evidence: [],
  applicable_policies: [],
  risk_signals: [],
  watchlist_screening: {
    state: "NO_CANDIDATE_MATCH",
    rendered_text: "Server screening wording",
    classification_branch: 1,
    reason_code: null,
    watchlist_name: null,
    watchlist_version: null,
    matching_rule_id: null,
    normalization_version: null,
  },
};
const draft: Draft = {
  case_id: id,
  run_id: run,
  status: "DRAFT",
  reason: "Test reason",
  authoritative: false,
  model_identifier: "deterministic-mock-v1",
  prompt_version: "version",
  package_hash: "hash",
  limitations: ["Limited evidence"],
  draft: {
    status: "DRAFT",
    package_hash: "hash",
    summary: [
      {
        kind: "fact",
        passage_id: "passage",
        text: "Synthetic observation",
        evidence_ids: ["ref-1"],
      },
    ],
    explanations: [],
    uncertainty: "RECORDED_EVIDENCE_ONLY",
  },
  policy_provenance: {
    registry_version: "version",
    registry_hash: "registry-hash",
    chunks: [{ chunk_id: id, document_title: "Fixture document" }],
  },
};
let state: CaseState, role: string;
const update = vi.fn(),
  fetcher = vi.fn();
vi.mock("@/components/shell", () => ({
  useCase: () => ({ id, state, user: { role }, update }),
}));
vi.mock("next/navigation", () => ({ useRouter: () => ({ replace: vi.fn() }) }));
beforeEach(() => {
  state = { report: data };
  role = "senior_analyst";
  vi.stubGlobal("fetch", fetcher);
});
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.resetAllMocks();
});
const body = () => document.body.textContent;
it.each([
  "CANDIDATE_MATCHES_FOUND",
  "NO_CANDIDATE_MATCH",
  "NOT_PERFORMED",
  "SCREENING_ERROR",
  "INCONSISTENT_MISSING_RESULT",
  "SCREENING_NOT_RECORDED",
  "INCONSISTENT_INVALID_ROW",
])("test_screening_uses_authoritative_rendered_text %s", (value) => {
  render(
    <EvidencePanel
      data={{
        ...data,
        watchlist_screening: { ...data.watchlist_screening, state: value },
      }}
    />,
  );
  expect(body()).toContain(value);
  expect(body()).toContain("Server screening wording");
  expect(body()).toContain(
    "A candidate is not a confirmed identity. No candidate does not mean clearance.",
  );
});
it("test_no_candidate_match_has_no_success_styling", () => {
  render(<ReportPage />);
  expect(screen.getByText("NO_CANDIDATE_MATCH").closest(".success")).toBeNull();
});
it("test_no_risk_score_widget_exists", () => {
  render(<ReportPage />);
  expect(body()).toContain("Customer KYC rating (source data)");
  expect(body()).not.toMatch(/risk score/i);
  expect(fetcher).not.toHaveBeenCalled();
});
it("test_prototype_notice_present_when_risk_signals_render", () => {
  render(
    <EvidencePanel
      data={{
        ...data,
        risk_signals: [
          {
            signal_type: "example",
            methodology: "fixture",
            transaction_id: null,
            value: null,
          },
        ],
      }}
    />,
  );
  expect(screen.getAllByText(/PROTOTYPE/)).toHaveLength(1);
  expect(screen.getAllByText("example")).toHaveLength(1);
  expect(body()).toContain("Not determined");
});
it.each(["deterministic-mock-v1", "hosted-fixture"])(
  "test_copilot_draft_renders_successful_draft %s",
  (model) => {
    state.draft = { ...draft, model_identifier: model };
    render(<ReportPage />);
    for (const text of [
      "Review transaction",
      model.startsWith("deterministic")
        ? "Offline deterministic mock"
        : "AI-generated, non-authoritative",
      "Synthetic observation",
      "ref-1",
      "Fixture document",
      "Limited evidence",
    ])
      expect(body()).toContain(text);
  },
);
it("test_copilot_draft_abstention_renders_honestly", () => {
  render(<DraftContent value={{ ...draft, status: "ABSTAIN", draft: null }} />);
  expect(body()).toContain("No substantive claims");
  expect(body()).not.toContain("Synthetic observation");
});
it("test_copilot_draft_unavailable_status_rendered_safely", () => {
  render(
    <DraftContent value={{ ...draft, status: "UNAVAILABLE", draft: null }} />,
  );
  expect(body()).toContain("UNAVAILABLE · Test reason");
});
for (const [test, key] of [
  [
    "test_copilot_draft_not_called_for_ineligible_run_status",
    "evidence_completeness_status",
  ],
  ["test_copilot_draft_not_called_if_missing_run_id", "investigation_run_id"],
]) {
  it(test, () => {
    render(
      <DraftPanel
        data={{
          ...data,
          [key]: key === "investigation_run_id" ? "" : "IN_PROGRESS",
        }}
      />,
    );
    expect(screen.queryByText("Generate draft")).toBeNull();
    expect(fetcher).not.toHaveBeenCalled();
  });
}
it.each([
  ["test_copilot_draft_http_503_error_handled_gracefully", 503, "unavailable"],
  [
    "test_copilot_draft_network_timeout_handled_gracefully",
    504,
    "may still finish",
  ],
] as const)("%s", async (_, status, expected) => {
  fetcher.mockResolvedValue(Response.json({}, { status }));
  render(<ReportPage />);
  await userEvent.click(screen.getByText("Generate draft"));
  expect((await screen.findByRole("alert")).textContent).toContain(expected);
  expect(body()).toContain("Fixture report");
  expect(fetcher).toHaveBeenCalledTimes(1);
});
it("test_timeout_does_not_echo_exception_or_claim_failure_of_operation", async () => {
  fetcher.mockRejectedValue(new Error("private details"));
  await expect(request("me", identity)).rejects.toMatchObject({
    message: expect.stringMatching(
      /^The API did not respond.*Check the audit trail before retrying\.$/,
    ),
  });
});
it.each([401, 403, 404, 422, 500, 503, 504])(
  "safe HTTP %d with request ID",
  async (status) => {
    fetcher.mockResolvedValue(
      Response.json(
        { detail: "secret" },
        { status, headers: { "X-Request-ID": "synthetic-id" } },
      ),
    );
    await expect(request("me", identity)).rejects.toMatchObject({
      status,
      message: expect.stringMatching(/^HTTP (?!.*secret).*synthetic-id$/),
    });
  },
);
it("test_seeded_demo_defaults_and_guidance", () => {
  render(<Intake />);
  for (const value of [seed.customer_id, seed.alert_type, seed.transaction_id])
    expect(screen.getByDisplayValue(value)).toBeTruthy();
  expect(body()).toContain("Rahul Sharma");
});
it("test_case_intake_explains_missing_transaction_id_pre_submit", () => {
  render(<Intake />);
  expect(body()).toContain(incomplete);
});
it("test_missing_transaction_is_explicitly_incomplete", async () => {
  render(<Intake />);
  await userEvent.clear(screen.getByLabelText(/Transaction ID/));
  expect(
    screen.getByText(/Without a Transaction ID/).closest(".warning"),
  ).toBeTruthy();
});
it.each(["COMPLETE", incomplete, "IN_PROGRESS", "FAILED", "OTHER"])(
  "test_only_complete_investigation_shows_success %s",
  (status) => {
    state.status = status;
    render(<Investigation />);
    expect(Boolean(document.querySelector(".alert.success"))).toBe(
      status === "COMPLETE",
    );
  },
);
it("test_backend_incomplete_code_has_specific_guidance", () => {
  state.status = incomplete;
  render(<Investigation />);
  expect(body()).toContain("Review missing evidence");
});
it("test_status_display_map_covers_all_decision_statuses", () => {
  for (const status of [
    "OPEN",
    "CLOSED_APPROVED",
    "CLOSED_REJECTED",
    "ESCALATED",
    "CLOSED_MORE_INFO",
  ]) {
    render(<StatusBadge value={status} />);
    expect(body()).toContain(labels[status]);
  }
});
it("test_unknown_status_renders_raw_without_guessing", () => {
  render(<StatusBadge value="UNKNOWN_9" />);
  expect(body()).toBe("UNKNOWN_9");
});
it.each([
  ["analyst", 4],
  ["senior_analyst", 3],
  ["compliance_manager", 2],
] as const)("role-aware decision actions for %s", (name, count) => {
  role = name;
  render(<Decision />);
  expect(screen.getAllByRole("option")).toHaveLength(count + 1);
  expect((screen.getByRole("combobox") as HTMLSelectElement).value).toBe("");
  expect(fetcher).not.toHaveBeenCalled();
});
it("test_decision_form_admin_cannot_decide", () => {
  role = "admin";
  render(<Decision />);
  expect(screen.queryByRole("combobox")).toBeNull();
});
