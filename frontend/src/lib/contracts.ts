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
export const creation = z.object({ case_id: id, alert_id: id, job_id: id.nullish() });
export const investigation = z.object({ status: str, job_id: id.nullish() });
export const jobSchema = z.object({job_id: id, case_id: id, status: str, stage: str, attempt_count: z.number(), configuration_id: id, failure_code: str.nullable(), run_id: id.nullable(), created_at: date, started_at: date.nullable(), completed_at: date.nullable(), evidence_completeness_status: str.nullish(), coverage_complete: z.boolean().nullish(), coverage_status: str.nullish(), customer_name: str.nullish(), external_alert_ref: str.nullish(), alert_type: str.nullish(), raised_at: str.nullish(), run_number: z.number().nullish(), run_count: z.number().nullish()});
export type Job = z.infer<typeof jobSchema>;
export const decision = z.object({
  case_id: id,
  previous_status: str,
  new_status: str,
  audit_event_id: id,
  decided_at: date,
});
export const CASE_STATUSES = [
  "OPEN",
  "IN_REVIEW",
  "ESCALATED",
  "CLOSED_APPROVED",
  "CLOSED_REJECTED",
  "CLOSED_MORE_INFO",
] as const;
export const EVIDENCE_STATUSES = [
  "COMPLETE",
  "INCOMPLETE_INSUFFICIENT_EVIDENCE",
  "FAILED",
  "IN_PROGRESS",
  "NOT_RUN",
] as const;
export const HISTORY_SORTS = ["newest", "oldest", "customer"] as const;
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
const graphScopeSchema = z.looseObject({
  subject_account_id: str.optional(),
  max_hops: z.number().optional(),
  relationship_hops: z.number().optional(),
  scope_hops: z.number().optional(),
  graph_as_of: str.nullable().optional(),
  truncated: z.boolean().optional(),
  reachable_account_ids: z.array(str).optional(),
  pinned_transaction_ids: z.array(str).optional(),
  unmapped_relationship_ids: z.array(str).optional(),
});
const contextSchema = z.looseObject({ snapshot_version: z.number().optional(), captured_at: str.optional(), graph_scope: graphScopeSchema.nullish(), source_manifest: json.array().optional(), alert: json, transactions: json.array(), relationships: json.array(), audit: json, checks: json.array() });
export interface Report {
  report_context?: z.infer<typeof contextSchema> | null;
  narrative?: Draft | null;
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
  policy_citations?: {evidence_id: string; chunk_id: string; chunk_index: number; document_id: string; title: string; version: string; source_url_or_ref: string | null}[] | null;
  configuration?: { configuration_id: string; version: number; parameters: Record<string, unknown> } | null;
  policy_versions?: {document_id: string; title: string; version: string; source_url_or_ref: string | null}[] | null;
  subject_integrity_issue?: {warning: string; original_status: string} | null;
  evidence_integrity_issue?: {warning: string; original_status: string} | null;
  stale_source_notice?: {stale: boolean; warning: string; corrections: Record<string, unknown>[]} | null;
  coverage?: {subject?: {direction: string; customer_id: string | null; transaction_id: string | null}; check_outcomes?: Record<string, string>; coverage_status?: string; supplementary_warnings?: string[]; limitations: string[]; skipped_checks: string[]; transaction_available: boolean; history: Record<string, unknown> | null; events: Record<string, unknown>[] } | null;
}
const evidence = z.looseObject({
  evidence_id: id,
  evidence_type: str,
  reference_table: str,
  reference_id: id,
});
const finding = z.looseObject({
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
  report_context: contextSchema.nullish(),
  narrative: z.lazy(() => draftSchema).nullish(),
  case_id: id,
  investigation_run_id: id,
  customer_name: str,
  is_synthetic: z.literal(true),
  human_review_required: z.literal(true),
  risk_level: str,
  evidence_completeness_status: str,
  policy_citations: z.array(z.object({evidence_id:id, chunk_id:id, chunk_index:z.number(), document_id:id, title:str, version:str, source_url_or_ref:str.nullable()})).nullish(),
  configuration: z.object({configuration_id: id, version: z.number(), parameters: json}).nullish(),
  policy_versions: z.array(z.object({document_id: id, title: str, version: str, source_url_or_ref: str.nullable()})).nullish(),
  evidence_integrity_issue: z.looseObject({warning: str, original_status: str}).nullable().optional(),
  subject_integrity_issue: z.looseObject({warning: str, original_status: str}).nullable().optional(),
  stale_source_notice: z.looseObject({stale: z.boolean(), warning: str, corrections: json.array()}).nullable().optional(),
  coverage: z.looseObject({ subject: z.looseObject({direction: str, customer_id: z.uuid().nullable(), transaction_id: z.uuid().nullable()}).optional(), check_outcomes: z.record(str,str).optional(), coverage_status: str.optional(), supplementary_warnings: str.array().optional(), limitations: str.array(), skipped_checks: str.array(), transaction_available: z.boolean(), history: z.record(str, z.unknown()).nullable(), events: z.record(str, z.unknown()).array() }).nullable().optional(),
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
  recommendations: z.looseObject({ text: str }).array(),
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
