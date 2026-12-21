import type { Audit } from "@/lib/contracts";
import { DataTable, Empty, StatusBadge } from "@/components/ui";
export function time(value: string | null) {
  return value ? new Date(value).toLocaleString() : "—";
}
export function Runs({
  data,
  details = false,
}: {
  data: Audit;
  details?: boolean;
}) {
  if (!data.investigation_runs.length)
    return <Empty>No investigation runs recorded.</Empty>;
  return (
    <div className="timeline stack">
      {data.investigation_runs.map((run) => (
        <article key={run.investigation_run_id} className="stack">
          <div className="split">
            <code>{run.investigation_run_id}</code>
            <StatusBadge value={run.status} />
          </div>
          <small>
            Started {time(run.started_at)} · Completed {time(run.completed_at)}
          </small>
          {run.agent_runs.length ? (
            <DataTable
              headers={["Agent", "Status", "Started", "Completed"]}
              rows={run.agent_runs.map((a) => [
                a.agent_name,
                a.status,
                time(a.started_at),
                time(a.completed_at),
              ])}
            />
          ) : (
            <p>No agent runs recorded.</p>
          )}
          {details && (
            <details>
              <summary>Technical details</summary>
              <pre>{JSON.stringify(run, null, 2)}</pre>
            </details>
          )}
        </article>
      ))}
    </div>
  );
}
