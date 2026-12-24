import { Report } from "@/lib/contracts";
import { Alert, DataTable, Empty } from "@/components/ui";
export function Findings({ data }: { data: Report }) {
  return (
    <section className="card stack">
      <h2>Findings</h2>
      {!data.findings.length && (
        <Empty>No findings recorded for this investigation.</Empty>
      )}
      {data.findings.map((f, i) => (
        <article className="finding" key={f.finding_id}>
          <div className="split">
            <h3>Finding {i + 1}</h3>
            <span
              className={"badge " + (f.confidence === "LOW" ? "warning" : "")}
            >
              Confidence · {f.confidence}
            </span>
          </div>
          <dl>
            <dt>Observed Fact</dt>
            <dd>{f.observed_fact}</dd>
            <dt>Derived Signal</dt>
            <dd>{f.derived_signal ?? "Not determined"}</dd>
            <dt>Interpretation</dt>
            <dd>{f.interpretation ?? "Not determined"}</dd>
          </dl>
          <details>
            <summary>Technical details ({f.evidence_ids.length} evidence reference(s))</summary>
            <code>Finding ID · {f.finding_id}</code>
            <br />
            <code>Evidence IDs · {f.evidence_ids.join(", ") || "None"}</code>
          </details>
        </article>
      ))}
    </section>
  );
}
export function Recommendations({ data }: { data: Report }) {
  return (
    <section className="card stack">
      <h2>Recommendations</h2>
      <small>Advisory only. An authorized human makes the decision.</small>
      {data.recommendations.length ? (
        <ol>
          {data.recommendations.map((r, i) => (
            <li key={i}>{r.text}</li>
          ))}
        </ol>
      ) : (
        <Empty>No recommendations recorded.</Empty>
      )}
    </section>
  );
}
export function EvidencePanel({ data }: { data: Report }) {
  const s = data.watchlist_screening;
  return (
    <>
      <Findings data={data} />
      <section className="card stack">
        <h2>Risk signals</h2>
        {data.risk_signals.length ? (
          <>
            <Alert tone="warning">
              PROTOTYPE — not a validated risk score or AML determination
            </Alert>
            <DataTable
              headers={[
                "Signal type",
                "Value",
                "Methodology",
                "Transaction ID",
              ]}
              rows={data.risk_signals.map((r) => [
                r.signal_type,
                r.value ?? "Not determined",
                r.methodology,
                <code key="id">{r.transaction_id ?? "None"}</code>,
              ])}
            />
          </>
        ) : (
          <Empty>No computed risk signals for this investigation run</Empty>
        )}
      </section>
      <Recommendations data={data} />
      <section className="card stack">
        <h2>Evidence</h2>
        {data.evidence.length ? (
          <details>
            <summary>Technical evidence table ({data.evidence.length} items with IDs)</summary>
            <DataTable
              headers={[
                "Evidence ID",
                "Evidence type",
                "Reference table",
                "Reference ID",
              ]}
              rows={data.evidence.map((e) => [
                <code key="e">{e.evidence_id}</code>,
                e.evidence_type,
                e.reference_table,
                <code key="r">{e.reference_id}</code>,
              ])}
            />
          </details>
        ) : (
          <Empty>No evidence references recorded.</Empty>
        )}
      </section>
      <section className="card stack">
        <h2>Policy references</h2>
        {data.applicable_policies.length ? (
          <details>
            <summary>Technical policy reference IDs ({data.applicable_policies.length})</summary>
            {data.applicable_policies.map((p) => (
              <div key={p.evidence_id}><code>{p.reference_id}</code></div>
            ))}
          </details>
        ) : (
          <Empty>No policy references recorded.</Empty>
        )}
      </section>
      <section className="card stack">
        <h2>Screening</h2>
        <strong>{s.state}</strong>
        <div>
          {s.rendered_text ||
            "Screening information unavailable. Not determined."}
        </div>
        <Alert>
          Exact-name candidate screening on a synthetic watchlist. A candidate
          is not a confirmed identity. No candidate does not mean clearance.
        </Alert>
        <details>
          <summary>Technical details</summary>
          <dl>
            {Object.entries(s)
              .filter(([k]) => !["state", "rendered_text"].includes(k))
              .map(([k, v]) => (
                <div key={k}>
                  <dt>{k.replaceAll("_", " ")}</dt>
                  <dd>{v ?? "—"}</dd>
                </div>
              ))}
          </dl>
        </details>
      </section>
    </>
  );
}
