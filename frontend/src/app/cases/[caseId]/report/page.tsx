"use client";
import { useState } from "react";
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
} from "@/components/ui";
import { report } from "@/features/actions";
import { EvidencePanel } from "@/features/evidence";
import { DraftPanel } from "@/features/draft";
export default function ReportPage() {
  const { id, state, update } = useCase(),
    [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  const r = state.report;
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
            <div>
              Case ID · <CaseId id={id} />
              <br />
              Run ID · <code>{r.investigation_run_id}</code>
            </div>
            <p>{r.confidence_text}</p>
          </section>
          <div className="stats">
            <StatCard label="Evidence completeness">
              <StatusBadge value={r.evidence_completeness_status} />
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
          {r.evidence_completeness_status !== "COMPLETE" && (
            <Alert tone="warning">
              This report does not establish a complete investigation.
            </Alert>
          )}
          <section className="card stack">
            <h2>Summary</h2>
            <div>{r.summary}</div>
          </section>
          <EvidencePanel data={r} />
          <DraftPanel key={r.investigation_run_id} data={r} />
        </>
      )}
    </>
  );
}
