import { Alert, DataTable, Empty } from "@/components/ui";
import type { Report } from "@/lib/contracts";

export function display(value: unknown): string {
  if (value === null || value === undefined || value === "") return "Unavailable";
  return typeof value === "object" ? JSON.stringify(value) : String(value);
}

export function ReportDetails({ data }: { data: Report }) {
  const context = data.report_context;
  if (!context) return <Alert>Detailed record snapshots were unavailable for this report version. See the original evidence and findings below.</Alert>;
  const alert = context.alert;
  const trigger = context.transactions.find(t => t.transaction_id === alert.transaction_id);
  const history = context.transactions.filter(t => t.transaction_id !== alert.transaction_id);
  const summaryCols = ["Amount", "Currency", "Occurred at", "Provenance"];
  const summaryRow = (t: Record<string, unknown>) => [t.amount, t.currency, t.occurred_at, t.source].map(display);
  const transactionColumns = ["Transaction", "Amount", "Currency", "Occurred at", "Source", "Destination", "Provenance"];
  const transactionRow = (t: Record<string, unknown>) => [t.transaction_id,t.amount,t.currency,t.occurred_at,t.source_account_id,t.destination_account_id,t.source].map(display);
  return <>
    <section className="card stack">
      <h2>Alert and customer information</h2>
      <dl><dt>Alert type</dt><dd>{display(alert.alert_type)}</dd><dt>Raised at</dt><dd>{display(alert.raised_at)}</dd><dt>Source system</dt><dd>{display(alert.source_system)}</dd></dl>
      <details><summary>Technical alert identifier</summary><code>{display(alert.alert_id)}</code></details>
    </section>
    <section className="card stack">
      <h2>Transaction analysis</h2>
      {trigger ? <DataTable headers={summaryCols} rows={[summaryRow(trigger)]} /> : <Empty>Triggering transaction details are unavailable in the recorded evidence.</Empty>}
      <h3>Transaction history and unusual activity</h3>
      <p>{history.length} historical transaction record(s) cited by this report.</p>
      <small>These are the transaction records cited by the investigation. See data coverage for the history window and gaps.</small>
      <details>
        <summary>Technical transaction table ({context.transactions.length} records with IDs)</summary>
        {trigger && <DataTable headers={transactionColumns} rows={[transactionRow(trigger)]} />}
        {history.length > 0 && <DataTable headers={transactionColumns} rows={history.map(transactionRow)} />}
      </details>
    </section>
    <section className="card stack">
      <h2>Account and counterparty relationships</h2>
      {context.relationships.length > 0 ? <div className="network-list" aria-label="Recorded directed relationships">{context.relationships.map(e => <div key={display(e.relationship_id)} className="network-edge"><span>{display(e.source_type)}<small>{display(e.source_reference)}</small></span><span>{display(e.relationship_type)} →</span><span>{display(e.target_type)}<small>{display(e.target_reference)}</small></span></div>)}</div> : <Empty>No recorded network relationship evidence.</Empty>}
      {context.relationships.length > 0 && <details><summary>Technical relationship table ({context.relationships.length} edges with IDs)</summary><DataTable headers={["Source entity", "Relationship", "Target entity", "Evidence reference"]} rows={context.relationships.map(e => [display(e.source_type) + " · " + display(e.source_reference), display(e.relationship_type), display(e.target_type) + " · " + display(e.target_reference), display(e.relationship_id)])} /></details>}
      <p>Review the supporting graph findings and evidence references for the observed relationship patterns.</p>
    </section>
    <section className="card stack">
      <h2>Investigation audit information</h2>
      <details>
        <summary>Audit metadata and check execution ({context.checks.length} checks)</summary>
        <dl>{Object.entries(context.audit).map(([k,v]) => <div key={k}><dt>{k.replaceAll("_", " ")}</dt><dd>{display(v)}</dd></div>)}</dl>
        {context.source_manifest && <details><summary>Source record versions ({context.source_manifest.length})</summary><p>Captured {display(context.captured_at)}</p><DataTable headers={["Kind", "External reference", "Imported", "Source hash"]} rows={context.source_manifest.map(r => [r.kind,r.external_id,r.imported_at,r.canonical_sha256].map(display))}/></details>}
        <DataTable headers={["Check", "Status", "Started", "Completed"]} rows={context.checks.map(a => [a.agent_name,a.status,a.started_at,a.completed_at].map(display))}/>
      </details>
    </section>
  </>;
}
