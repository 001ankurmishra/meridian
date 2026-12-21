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
export const investigate = (id: string) =>
  request(path(id) + "investigate", investigation, "POST");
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
