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
  const transactionColumns = ["Transaction", "Amount", "Currency", "Occurred at", "Source", "Destination", "Provenance"];
  const transactionRow = (t: Record<string, unknown>) => [t.transaction_id,t.amount,t.currency,t.occurred_at,t.source_account_id,t.destination_account_id,t.source].map(display);
  return <>
    <section className="card stack">
      <h2>Alert and customer information</h2>
      <dl><dt>Alert reference</dt><dd>{display(alert.alert_id)}</dd><dt>Alert type</dt><dd>{display(alert.alert_type)}</dd><dt>Raised at</dt><dd>{display(alert.raised_at)}</dd><dt>Source system</dt><dd>{display(alert.source_system)}</dd></dl>
    </section>
    <section className="card stack">
      <h2>Transaction analysis</h2>
      {trigger ? <DataTable headers={transactionColumns} rows={[transactionRow(trigger)]} /> : <Empty>Triggering transaction details are unavailable in the recorded evidence.</Empty>}
      <h3>Transaction history and unusual activity</h3>
      {history.length ? <DataTable headers={transactionColumns} rows={history.map(transactionRow)} /> : <Empty>No historical transaction records cited by this report.</Empty>}
      <small>These are the transaction records cited by the investigation. See data coverage for the history window and gaps.</small>
    </section>
    <section className="card stack">
      <h2>Account and counterparty relationships</h2>
      {context.relationships.length ? <DataTable headers={["Source entity", "Relationship", "Target entity", "Evidence reference"]} rows={context.relationships.map(e => [display(e.source_type) + " · " + display(e.source_reference), display(e.relationship_type), display(e.target_type) + " · " + display(e.target_reference), display(e.relationship_id)])} /> : <Empty>No recorded network relationship evidence.</Empty>}
      <h3>Network analysis</h3>
      {context.relationships.length > 0 && <div className="network-list" aria-label="Recorded directed relationships">{context.relationships.map(e => <div key={display(e.relationship_id)} className="network-edge"><span>{display(e.source_type)}<small>{display(e.source_reference)}</small></span><span>{display(e.relationship_type)} →</span><span>{display(e.target_type)}<small>{display(e.target_reference)}</small></span></div>)}</div>}
      <p>Review the supporting graph findings and evidence references for the observed relationship patterns.</p>
    </section>
    <section className="card stack">
      <h2>Investigation audit information</h2>
      <dl>{Object.entries(context.audit).map(([k,v]) => <div key={k}><dt>{k.replaceAll("_", " ")}</dt><dd>{display(v)}</dd></div>)}</dl>
      {context.source_manifest && <details><summary>Source record versions ({context.source_manifest.length})</summary><p>Captured {display(context.captured_at)}</p><DataTable headers={["Kind", "External reference", "Imported", "Source hash"]} rows={context.source_manifest.map(r => [r.kind,r.external_id,r.imported_at,r.canonical_sha256].map(display))}/></details>}
      <DataTable headers={["Check", "Status", "Started", "Completed"]} rows={context.checks.map(a => [a.agent_name,a.status,a.started_at,a.completed_at].map(display))}/>
    </section>
  </>;
}
