"use client";
import { useEffect, useState } from "react";
import { FileText } from "lucide-react";
import { useCase } from "@/components/shell";
import {
  CaseId,
  PageHeader,
  StatCard,
  Alert,
  ErrorMessage,
  Empty,
  StatusBadge,
  coverageLabel,
} from "@/components/ui";
import { request } from "@/lib/client";
import { reportSchema, sameCase } from "@/lib/contracts";
import { z } from "zod";
import { report } from "@/features/actions";
import { EvidencePanel } from "@/features/evidence";
import { ReportDetails } from "@/features/report-details";
import { downloadFile, printableReport } from "@/features/report-export";
import { DraftPanel } from "@/features/draft";
const historical = z.object({investigation_run_id:z.uuid(), status:z.string(), started_at:z.string(), completed_at:z.string().nullable(), configuration_version:z.number().nullable(), run_number:z.number().nullish(), supersedes_run_id:z.uuid().nullish()});
const exportReceipt = z.object({ exported: z.literal(true), format: z.enum(["html", "json"]) });
export default function ReportPage() {
  const { id, state, update, user } = useCase(),
    [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  const [history, setHistory] = useState<z.infer<typeof historical>[]>([]);
  const r = state.report;
  useEffect(() => {
    if (!user.bank_id || !id || r) return;
    let active = true;
    report(id).then(data => { if (active) update({report: data}, 2); }).catch(e => { if (active) setError(e.message); });
    return () => { active = false; };
  }, [user.bank_id, id, r, update]);
  return (
    <>
      <PageHeader
        title="Investigation report"
        text={
          r
            ? "Deterministic report · Synthetic data"
            : "Review evidence, findings and recommendations."
        }
      >
        <button
          className="primary"
          disabled={busy}
          onClick={async () => {
            setBusy(true);
            setError("");
            try {
              const data = await report(id);
              update(
                {
                  report: data,
                  draft:
                    state.draft?.run_id === data.investigation_run_id
                      ? state.draft
                      : undefined,
                },
                2,
              );
            } catch (e) {
              setError((e as Error).message);
            } finally {
              setBusy(false);
            }
          }}
        >
          <FileText />
          {busy ? "Fetching…" : "Fetch Report"}
        </button>
      </PageHeader>
      <ErrorMessage message={error} />
      {!r ? (
        <div className="card">
          <Empty>
            No report loaded for this case. Click ‘Fetch Report’ to retrieve
            findings.
          </Empty>
        </div>
      ) : (
        <>
          <section className="card stack">
            <div className="split">
              <h2>{r.customer_name}</h2>
              <span className="badge">Synthetic</span>
            </div>
            <div className="line">
              <button className="primary" disabled={busy} onClick={async () => {
                setError("");
                try {
                  await request(`cases/${id}/reports/${r.investigation_run_id}/export`, exportReceipt, "POST", { format: "html" });
                  downloadFile(printableReport({...r, narrative: state.draft?.run_id === r.investigation_run_id ? state.draft : r.narrative}, user.bank_name ?? "Synthetic workspace"), "text/html", `meridian-report-${id}-${r.investigation_run_id}.html`);
                } catch (e) { setError((e as Error).message); }
              }}>Download printable report</button>
              <button className="button" disabled={busy} onClick={async () => {
                setError("");
                try {
                  await request(`cases/${id}/reports/${r.investigation_run_id}/export`, exportReceipt, "POST", { format: "json" });
                  downloadFile(JSON.stringify(r, null, 2), "application/json", `meridian-report-${id}-${r.investigation_run_id}.json`);
                } catch (e) { setError((e as Error).message); }
              }}>Download report</button>
            </div>
            <div className="stats">
              <StatCard label="Evidence completeness">
                <StatusBadge value={r.evidence_completeness_status} />
              </StatCard>
              <StatCard label="Coverage completeness">
                {coverageLabel(
                  r.coverage?.coverage_status,
                  typeof r.coverage?.history?.complete === "boolean"
                    ? r.coverage.history.complete
                    : null,
                )}
              </StatCard>
              <StatCard label="Customer KYC rating (source data)">
                {r.risk_level}
              </StatCard>
              <StatCard label="Watchlist screening">
                {r.watchlist_screening.state
                  .replaceAll("_", " ")
                  .toLowerCase()
                  .replace(/^./, (s) => s.toUpperCase())}
              </StatCard>
              <StatCard label="Findings & evidence">
                {r.findings.length} findings · {r.evidence.length} evidence items
                · {r.applicable_policies.length} policies
              </StatCard>
            </div>
          </section>
          {r.evidence_integrity_issue && <Alert tone="warning">{r.evidence_integrity_issue.warning} Original status: {r.evidence_integrity_issue.original_status}</Alert>}
          {r.subject_integrity_issue && <Alert tone="warning">{r.subject_integrity_issue.warning} Original status: {r.subject_integrity_issue.original_status}</Alert>}
          {r.stale_source_notice?.stale && <Alert tone="warning">{r.stale_source_notice.warning}</Alert>}
          {(r.report_context?.graph_scope?.unmapped_relationship_ids?.length ?? 0) > 0 && (
            <Alert tone="warning">
              Graph scope includes {r.report_context?.graph_scope?.unmapped_relationship_ids?.length} unmapped relationship(s) without a matching transaction ID; their version cannot be pinned to a transaction record and corrections do not alter those edges.
            </Alert>
          )}
          {r.coverage?.supplementary_warnings?.map((warning) => (
            <Alert key={warning} tone="warning">{warning}</Alert>
          ))}
          {r.evidence_completeness_status !== "COMPLETE" && (
            <Alert tone="warning">
              This report does not establish a complete investigation.
            </Alert>
          )}
          <section className="card stack">
            <h2>Executive summary</h2>
            <div>{r.summary}</div>
            {r.coverage?.subject && <p>Alert transaction direction: {r.coverage.subject.direction}</p>}
            <p>{r.confidence_text}</p>
            <details>
              <summary>Technical identifiers & configuration</summary>
              <div>
                Case ID · <CaseId id={id} />
                <br />
                Run ID · <code>{r.investigation_run_id}</code>
                {r.configuration && <><br />Configuration version {r.configuration.version} · <code>{r.configuration.configuration_id}</code></>}
              </div>
              {r.policy_citations && r.policy_citations.length > 0 && <details><summary>Cited policy passages ({r.policy_citations.length})</summary>{r.policy_citations.map(p => <p key={p.evidence_id}>{p.title} · {p.version} · passage {p.chunk_index} · {p.source_url_or_ref} · Evidence {p.evidence_id}</p>)}</details>}
              {r.policy_versions && <details><summary>Policy source versions ({r.policy_versions.length})</summary>{r.policy_versions.map(p => <p key={p.document_id}>{p.title} · {p.version} · {p.source_url_or_ref}</p>)}</details>}
            </details>
          </section>
          {r.narrative && <section className="card stack"><h2>Advisory narrative summary</h2>{r.narrative.draft ? r.narrative.draft.summary.map(c => <p key={c.passage_id}>{c.text}</p>) : <Alert tone="warning">Narrative unavailable. The deterministic report remains available.</Alert>}</section>}
          <ReportDetails data={r} />
          {r.coverage && <section className="card stack">
            <h2>Data availability and coverage</h2>
            {r.coverage.limitations.map((warning) => <Alert key={warning} tone="warning">{warning}</Alert>)}
            <p>Triggering transaction: {r.coverage.transaction_available ? "Available" : "Missing"}</p>
            {r.coverage.check_outcomes && <p>Disabled checks: {Object.entries(r.coverage.check_outcomes).filter(([,status]) => status === "disabled").map(([name]) => name).join(", ") || "None"}</p>}
            {r.coverage.skipped_checks.length > 0 && <p>Checks unavailable: {r.coverage.skipped_checks.join(", ")}</p>}
            {r.coverage.history && <><p>Requested history: {String(r.coverage.history.requested_start)} to {String(r.coverage.history.requested_end)}</p>
              <p>Confirmed coverage: {typeof r.coverage.history.coverage_percent === "number" ? `${r.coverage.history.coverage_percent.toFixed(1)}%` : "Unknown"}</p>
              {Array.isArray(r.coverage.history.unconfirmed_ranges) && r.coverage.history.unconfirmed_ranges.map((range, index) => <p key={index}>Unconfirmed history: {String(range.start)} to {String(range.end)}</p>)}
              {Array.isArray(r.coverage.history.available_after) && r.coverage.history.available_after.map((source, index) => <p key={index}>Source: {String(source.source ?? "Local record")} · {String(source.records)} historical records</p>)}</>}
            {r.coverage.events.map((event, index) => <div className="split" key={index}><strong>{String(event.capability)} · {String(event.status)}</strong><span>{String(event.reason ?? `${event.retrieved ?? 0} records`)}</span></div>)}
            <details><summary>Coverage and source details</summary><pre>{JSON.stringify(r.coverage, null, 2)}</pre></details>
          </section>}
          <EvidencePanel data={r} />
          <DraftPanel key={r.investigation_run_id} data={r} />
        </>
      )}
      {user.bank_id && <section className="card stack">
        <details>
          <summary>Report history and reruns</summary>
          <div className="stack">
            <button onClick={() => request(`cases/${id}/reports`, z.array(historical)).then(setHistory).catch(e => setError(e.message))}>Load report versions</button>
            {history.map(j => <button key={j.investigation_run_id} onClick={() => request(`cases/${id}/reports/${j.investigation_run_id}`, sameCase(reportSchema,id)).then(data => update({report:data,draft:undefined})).catch(e => setError(e.message))}>{j.run_number ? `Run #${j.run_number} · ` : ""}{j.supersedes_run_id ? "Rerun · " : ""}{j.started_at} · {j.status.replaceAll("_"," ")} · Configuration {j.configuration_version ?? "Legacy"}</button>)}
          </div>
        </details>
      </section>}
    </>
  );
}
