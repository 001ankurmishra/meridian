"use client";
import { useState } from "react";
import { History } from "lucide-react";
import { useCase } from "@/components/shell";
import {
  PageHeader,
  DataTable,
  ErrorMessage,
  Empty,
  StatusBadge,
} from "@/components/ui";
import { audit } from "@/features/actions";
import { Runs, time } from "@/features/runs";
export default function AuditPage() {
  const { state, id, update } = useCase(),
    [error, setError] = useState(""),
    [busy, setBusy] = useState(false);
  const data = state.done?.includes(3) ? state.audit : undefined;
  return (
    <>
      <PageHeader
        title="Audit Trail"
        text="Read-only history of recorded investigations and events."
      >
        <button
          disabled={busy}
          className="primary"
          onClick={async () => {
            setBusy(true);
            setError("");
            try {
              update({ audit: await audit(id) }, 3);
            } catch (e) {
              setError((e as Error).message);
            } finally {
              setBusy(false);
            }
          }}
        >
          <History />
          {busy ? "Fetching…" : "Fetch Audit Trail"}
        </button>
      </PageHeader>
      <ErrorMessage message={error} />
      {data ? (
        <>
          <section className="card stack">
            <div className="split">
              <h2>Investigation runs</h2>
              <div className="line">
                Case status <StatusBadge value={data.case_status} />
              </div>
            </div>
            <Runs data={data} details />
          </section>
          <section className="card stack">
            <h2>Audit events</h2>
            {data.audit_events.length ? (
              <>
                <DataTable
                  headers={["Time", "Action", "Actor type", "Actor ID", "Run"]}
                  rows={data.audit_events.map((a) => [
                    time(a.occurred_at),
                    a.action,
                    a.actor_type,
                    <code key="a">{a.actor_id ?? "—"}</code>,
                    <code key="r">{a.investigation_run_id ?? "—"}</code>,
                  ])}
                />
                <details>
                  <summary>Technical details</summary>
                  <pre>{JSON.stringify(data.audit_events, null, 2)}</pre>
                </details>
              </>
            ) : (
              <Empty>No audit events recorded.</Empty>
            )}
          </section>
        </>
      ) : (
        <div className="card">
          <Empty>
            No audit trail loaded for this case. Click ‘Fetch Audit Trail’ to
            view records.
          </Empty>
        </div>
      )}
    </>
  );
}
