import { request } from "@/lib/client";
import {
  auditSchema,
  creation,
  decision,
  draftSchema,
  investigation,
  reportSchema,
  sameCase,
} from "@/lib/contracts";
const path = (id: string) => "cases/" + id + "/";
export const create = (payload: unknown) =>
  request("cases", creation, "POST", payload);
export const investigate = (id: string, followup = false) =>
  request(path(id) + (followup ? "reinvestigate" : "investigate"), investigation, "POST");
export const report = (id: string) =>
  request(path(id) + "report", sameCase(reportSchema, id));
export const audit = (id: string) =>
  request(path(id) + "audit-trail", sameCase(auditSchema, id));
export const decide = (id: string, body: unknown) =>
  request(path(id) + "decision", sameCase(decision, id), "POST", body);
export const generate = (id: string, run: string) =>
  request(
    path(id) + "investigations/" + run + "/copilot-draft",
    sameCase(draftSchema, id).refine((x) => x.run_id === run),
    "POST",
  );

import { z } from "zod";
import { seed } from "@/lib/contracts";

const seedSchema = z.object({
  customer_id: z.uuid(),
  transaction_id: z.uuid(),
  alert_type: z.string(),
  alert_reasons: z.record(z.string(), z.unknown()),
});
export const bankSeed = (bank?: string) =>
  bank ? request("cases/demo-seed", seedSchema) : Promise.resolve(seed);
export type HistoryFilter = {
  query?: string;
  status?: string;
  evidence_status?: string;
  alert_type?: string;
  sort?: "newest" | "oldest" | "customer";
};
export const history = (offset: number, filter: HistoryFilter = {}) =>
  request("cases/history", z.object({
    matches: z.array(z.object({
      customer_id: z.uuid().nullable(),
      customer_name: z.string(),
      case_id: z.uuid(),
      case_status: z.string(),
      external_alert_ref: z.string().nullish(),
      alert_type: z.string().nullish(),
      raised_at: z.string().nullish(),
      case_created_at: z.string().nullish(),
      current_run_id: z.uuid().nullish(),
      run_count: z.number().optional(),
      evidence_completeness_status: z.string().nullish(),
      coverage_complete: z.boolean().nullish(),
      coverage_status: z.string().nullish(),
    })),
    next_offset: z.number().nullable(),
  }), "POST", {
    offset,
    query: filter.query?.trim() ?? "",
    status: filter.status || null,
    evidence_status: filter.evidence_status || null,
    alert_type: filter.alert_type || null,
    sort: filter.sort ?? "newest",
  });

export const retryNarrative = (id: string, run: string) => request(
  path(id) + "reports/" + run + "/retry-narrative",
  sameCase(draftSchema, id).refine(x => x.run_id === run), "POST",
);
