import { z } from "zod";
const id = z.uuid(),
  str = z.string(),
  date = z.iso.datetime({ offset: true }),
  json = z.record(str, z.unknown());
export const seed = {
  customer_id: "04544721-686b-5e18-b4ad-1599f66d6cb3",
  alert_type: "large_transaction",
  alert_reasons: { reason: "High value transfer to new beneficiary" },
  transaction_id: "beafcbac-3048-5134-ae01-fd7585a5ef49",
};
export const creation = z.object({ case_id: id, alert_id: id });
export const investigation = z.object({ status: str });
export const decision = z.object({
  case_id: id,
  previous_status: str,
  new_status: str,
  audit_event_id: id,
  decided_at: date,
});
export const complete = "COMPLETE",
  incomplete = "INCOMPLETE_INSUFFICIENT_EVIDENCE";
export function eligible(status: string) {
  return status === complete || status === incomplete;
}
export function sameCase<T extends { case_id: string }>(
  schema: z.ZodType<T>,
  caseId: string,
) {
  return schema.refine((data) => data.case_id === caseId);
}
type Evidence = {
  evidence_id: string;
  evidence_type: string;
  reference_table: string;
  reference_id: string;
};
type Finding = {
  finding_id: string;
  confidence: string;
  evidence_ids: string[];
};
type Screening = {
  state: string;
  rendered_text: string;
  classification_branch: number;
  reason_code: string | null;
  watchlist_name: string | null;
  watchlist_version: string | null;
  matching_rule_id: string | null;
  normalization_version: string | null;
};
export interface Report {
  case_id: string;
  investigation_run_id: string;
  customer_name: string;
  is_synthetic: true;
  risk_level: string;
  evidence_completeness_status: string;
  summary: string;
  confidence_text: string;
  human_review_required: true;
  findings: (Finding & {
    observed_fact: string;
    derived_signal: string | null;
    interpretation: string | null;
  })[];
  evidence: Evidence[];
  applicable_policies: Evidence[];
  recommendations: { text: string }[];
  risk_signals: {
    signal_type: string;
    value: number | string | null;
    transaction_id: string | null;
    methodology: string;
  }[];
  watchlist_screening: Screening;
}
const evidence = z.object({
  evidence_id: id,
  evidence_type: str,
  reference_table: str,
  reference_id: id,
});
const finding = z.object({
  finding_id: id,
  confidence: str,
  evidence_ids: id.array(),
});
const screening = z.object({
  state: str,
  rendered_text: str,
  classification_branch: z.number(),
  reason_code: str.nullable(),
  watchlist_name: str.nullable(),
  watchlist_version: str.nullable(),
  matching_rule_id: str.nullable(),
  normalization_version: str.nullable(),
});
export const reportSchema: z.ZodType<Report> = z.object({
  case_id: id,
  investigation_run_id: id,
  customer_name: str,
  is_synthetic: z.literal(true),
  human_review_required: z.literal(true),
  risk_level: str,
  evidence_completeness_status: str,
  summary: str,
  confidence_text: str,
  findings: finding
    .extend({
      observed_fact: str,
      derived_signal: str.nullable(),
      interpretation: str.nullable(),
    })
    .array(),
  evidence: evidence.array(),
  applicable_policies: evidence.array(),
  recommendations: z.object({ text: str }).array(),
  risk_signals: z
    .object({
      signal_type: str,
      value: z.union([str, z.number()]).nullable(),
      transaction_id: id.nullable(),
      methodology: str,
    })
    .array(),
  watchlist_screening: screening,
});
type Times = {
  status: string;
  started_at: string;
  completed_at: string | null;
};
type Data = Record<string, unknown>;
export interface Audit {
  case_id: string;
  case_status: string;
  investigation_runs: (Times & {
    investigation_run_id: string;
    agent_runs: (Times & {
      agent_run_id: string;
      agent_name: string;
      tool_calls: Data;
      error: string | null;
    })[];
    evidence: (Evidence & { produced_by_agent_run_id: string | null })[];
    findings: Finding[];
    screening_result: Data | null;
  })[];
  audit_events: {
    audit_event_id: string;
    actor_type: string;
    actor_id: string | null;
    action: string | null;
    input_summary: Data | null;
    output_summary: Data | null;
    occurred_at: string | null;
    investigation_run_id: string | null;
  }[];
}
const times = { status: str, started_at: date, completed_at: date.nullable() };
export const auditSchema: z.ZodType<Audit> = z.object({
  case_id: id,
  case_status: str,
  investigation_runs: z
    .object({
      ...times,
      investigation_run_id: id,
      agent_runs: z
        .object({
          ...times,
          agent_run_id: id,
          agent_name: str,
          tool_calls: json,
          error: str.nullable(),
        })
        .array(),
      evidence: evidence
        .extend({ produced_by_agent_run_id: id.nullable() })
        .array(),
      findings: finding.array(),
      screening_result: json.nullable(),
    })
    .array(),
  audit_events: z
    .object({
      audit_event_id: id,
      actor_type: str,
      actor_id: str.nullable(),
      action: str.nullable(),
      input_summary: json.nullable(),
      output_summary: json.nullable(),
      occurred_at: date.nullable(),
      investigation_run_id: id.nullable(),
    })
    .array(),
});
const claim = z.object({
  text: str,
  kind: str,
  passage_id: str,
  evidence_ids: str.array(),
});
export const draftSchema = z
  .object({
    case_id: id,
    run_id: id,
    status: z.enum(["DRAFT", "ABSTAIN", "UNAVAILABLE"]),
    authoritative: z.literal(false),
    reason: str,
    package_hash: str,
    prompt_version: str,
    model_identifier: str,
    limitations: str.array(),
    draft: z
      .object({
        summary: claim.array(),
        explanations: claim.array(),
        uncertainty: str,
        package_hash: str,
        status: str,
      })
      .nullable(),
    policy_provenance: z
      .object({
        registry_version: str,
        registry_hash: str,
        chunks: z.object({ chunk_id: id, document_title: str }).array(),
      })
      .nullable(),
  })
  .refine(
    (x) =>
      x.status !== "DRAFT" ||
      (x.draft?.status === "DRAFT" && x.draft.package_hash === x.package_hash),
  );
export type Draft = z.infer<typeof draftSchema>;
