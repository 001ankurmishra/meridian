import type { Report } from "@/lib/contracts";
import { display } from "./report-details";

const escape = (value: unknown) => display(value).replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]!));
const item = (label: string, value: unknown) => `<p><strong>${escape(label)}</strong> ${escape(value)}</p>`;
const list = (items: unknown[]) => items.length ? `<ul>${items.map(v => `<li>${escape(v)}</li>`).join("")}</ul>` : "<p>Unavailable or no records cited.</p>";
const section = (title: string, content: string) => `<section><h2>${escape(title)}</h2>${content}</section>`;
const table = (rows: Record<string, unknown>[]) => {
  if (!rows.length) return "<p>Unavailable or no records cited.</p>";
  const columns = [...new Set(rows.flatMap(Object.keys))];
  return `<table><thead><tr>${columns.map(k => `<th>${escape(k.replaceAll("_", " "))}</th>`).join("")}</tr></thead><tbody>${rows.map(row => `<tr>${columns.map(k => `<td>${escape(row[k])}</td>`).join("")}</tr>`).join("")}</tbody></table>`;
};
export function printableReport(r: Report, bank: string) {
  const c = r.report_context;
  const n = r.narrative;
  return `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Meridian investigation report</title><style>body{font:14px/1.55 system-ui,sans-serif;max-width:1120px;margin:40px auto;padding:24px;color:#14283c}header{border-bottom:3px solid #2454a1;padding-bottom:16px}h1{font-size:32px}h2{font-size:19px;border-bottom:1px solid #bfcbd8;padding-bottom:8px}section{margin:28px 0}p,td,li{overflow-wrap:anywhere}table{border-collapse:collapse;width:100%;font-size:11px;table-layout:fixed}td,th{padding:7px;border:1px solid #d8e1e9;vertical-align:top;overflow-wrap:anywhere}th{text-align:left;background:#edf2f8}article{border-left:3px solid #bfcbd8;padding-left:12px;margin:16px 0}small{color:#516274}@media print{body{margin:0;padding:0}h2{break-after:avoid}article,tr{break-inside:avoid}}</style></head><body>
<header><small>MERIDIAN · SYNTHETIC INVESTIGATION · ${escape(bank)}</small><h1>AML investigation report</h1>${item("Case",r.case_id)}${item("Run",r.investigation_run_id)}${item("Evidence status",r.evidence_completeness_status)}${item("Coverage status",r.coverage?.coverage_status ?? (r.coverage?.history?.complete === true ? "complete" : "unavailable"))}<p>Human review required before any decision.</p>${r.evidence_integrity_issue ? item("Evidence warning",r.evidence_integrity_issue.warning)+item("Original status",r.evidence_integrity_issue.original_status) : ""}${r.subject_integrity_issue ? item("Integrity warning",r.subject_integrity_issue.warning)+item("Original status",r.subject_integrity_issue.original_status) : ""}${r.stale_source_notice?.stale ? item("Stale source warning",r.stale_source_notice.warning) : ""}${r.coverage?.supplementary_warnings?.length ? `<div><strong>Supplementary check warnings</strong>${list(r.coverage.supplementary_warnings)}</div>` : ""}${r.coverage?.subject ? item("Alert transaction direction",r.coverage.subject.direction):""}</header>
${section("Executive summary", `<p>${escape(r.summary)}</p><p>${escape(r.confidence_text)}</p>` + (n ? item("Advisory narrative", `${n.status} · ${n.model_identifier}`) + (n.draft ? n.draft.summary.concat(n.draft.explanations).map(claim => `<article>${escape(claim.text)}${item("Evidence",claim.evidence_ids.join(", "))}</article>`).join("") : item("Reason", n.reason)) + list(n.limitations) : "<p>Advisory narrative unavailable for this report version.</p>"))}
${section("Alert and customer information",item("Customer",r.customer_name)+item("Source KYC rating",r.risk_level)+(c ? Object.entries(c.alert).map(([k,v])=>item(k.replaceAll("_"," "),v)).join("") : "<p>Detailed alert snapshot unavailable.</p>"))}
${section("Transaction analysis",table((c?.transactions ?? []).filter(t=>t.transaction_id===c?.alert.transaction_id)))}
${section("Transaction history and unusual activity",table((c?.transactions ?? []).filter(t=>t.transaction_id!==c?.alert.transaction_id)) + r.findings.map(f=>`<article>${item("Observed fact",f.observed_fact)}${item("Derived signal",f.derived_signal)}${item("Interpretation",f.interpretation)}${item("Confidence",f.confidence)}${item("Evidence",f.evidence_ids.join(", "))}</article>`).join("") + "<h3>Prototype risk signals</h3>" + table(r.risk_signals))}
${section("Account and counterparty relationships / Network analysis",table(c?.relationships ?? []) + ((c?.graph_scope?.unmapped_relationship_ids?.length ?? 0) > 0 ? `<p><strong>Unmapped graph relationship limitation:</strong> ${escape(c?.graph_scope?.unmapped_relationship_ids?.length)} in-scope TRANSACTED_WITH edge(s) have no matching transaction_id (${escape((c?.graph_scope?.unmapped_relationship_ids ?? []).join(", "))}); they cannot be pinned to a transaction version and corrections do not alter those edges.</p>` : ""))}
${section("Watchlist screening",item("Result",r.watchlist_screening.rendered_text)+item("Watchlist version",r.watchlist_screening.watchlist_version))}
${section("Relevant bank policies",table(r.policy_citations ?? []))}
${section("Evidence and source references",table([...r.evidence,...r.applicable_policies]))}
${section("Missing information and coverage limitations", r.coverage ? list(r.coverage.limitations)+item("Unavailable checks",r.coverage.skipped_checks.join(", "))+item("History",r.coverage.history)+table(r.coverage.events) : "<p>Coverage data unavailable for this report version.</p>")}
${section("Suggested investigation follow-up",list(r.recommendations.map(v=>v.text)))}
${section("Investigation configuration and policy versions",r.configuration ? item("Configuration version",r.configuration.version)+item("Parameters",r.configuration.parameters)+table(r.policy_versions ?? []) : "<p>Version information unavailable.</p>")}
${section("Investigation audit information",c ? Object.entries(c.audit).map(([k,v])=>item(k.replaceAll("_"," "),v)).join("")+table(c.checks)+item("Captured at",c.captured_at)+table(c.source_manifest ?? []):"<p>Run-specific audit snapshot unavailable.</p>")}
</body></html>`;
}
export function downloadFile(content: string, mime: string, filename: string) {
  const url = URL.createObjectURL(new Blob([content], { type: mime }));
  const link = document.createElement("a");
  link.href = url; link.download = filename; link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
