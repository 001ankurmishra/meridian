"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { z } from "zod";
import { request } from "@/lib/client";
import { ErrorMessage, Field, PageHeader } from "@/components/ui";

const kind = z.enum(["customer", "account", "transaction", "alert"]);
const mapping = z.record(z.string(), z.string());
const template = z.object({
  template_id: z.uuid(), name: z.string(), format: z.string(), kind,
  version: z.number(), headers: z.array(z.string()), mapping,
  confirmed_by: z.uuid(), created_at: z.string(), updated_at: z.string(),
});
const upload = z.object({
  batch_id: z.uuid(), format: z.string(), headers: z.array(z.string()),
  preview: z.array(z.record(z.string(), z.string())), row_count: z.number(),
  kind: kind.nullable(), digest: z.string(),
});
const suggestions = z.object({
  mapping, confidence: z.record(z.string(), z.number()), provider: z.string(),
  template: template.nullable(), fields: z.array(z.object({ name: z.string(), required: z.boolean() })),
  added: z.array(z.string()), removed: z.array(z.string()), unmapped: z.array(z.string()),
  withheld_headers: z.array(z.string()).optional(),
});
const record = z.object({
  row: z.number(), external_id: z.string(), duplicate: z.boolean(), missing: z.array(z.string()),
  internal_id: z.uuid().optional(), case_id: z.uuid().nullable().optional(),
});
const result = z.object({
  created: z.number(), duplicates: z.number(), records: z.array(record),
  errors: z.array(z.object({ row: z.number(), field: z.string(), message: z.string() })),
  corrections: z.array(z.object({
    row: z.number(), external_id: z.string(), base_version: z.number(),
    changed_fields: z.array(z.string()),
    before: z.record(z.string(), z.unknown()), after: z.record(z.string(), z.unknown()),
  })).optional(),
  correction_proposals: z.array(z.object({
    proposal_id: z.uuid(), external_id: z.string(), base_version: z.number(),
    changed_fields: z.array(z.string()), status: z.string(),
  })).optional(),
  batch_id: z.uuid().optional(), template_id: z.uuid().optional(), receipt: z.uuid().optional(),
});
const abandoned = z.object({
  batch_id: z.uuid(), abandoned: z.literal(true), abandoned_at: z.string(),
});
const history = z.array(z.object({
  batch_id: z.uuid(), source: z.string(), format: z.string(), kind,
  completed_at: z.string(), summary: result.omit({ records: true }), employee_id: z.uuid(),
}));
type Result = z.infer<typeof result>;
type Kind = z.infer<typeof kind>;

async function base64(file: File) {
  const bytes = new Uint8Array(await file.arrayBuffer());
  let binary = "";
  for (let index = 0; index < bytes.length; index += 8192)
    binary += String.fromCharCode(...bytes.subarray(index, index + 8192));
  return btoa(binary);
}

function Results({ data, imported = false }: { data: Result; imported?: boolean }) {
  return <div className="stack">
    <p><strong>{data.created}</strong> {imported ? "created" : "new records"} · <strong>{data.duplicates}</strong> duplicates · <strong>{data.errors.length}</strong> errors</p>
    {data.errors.length > 0 && <div className="table-scroll"><table>
      <thead><tr><th>Row</th><th>Field</th><th>Error</th></tr></thead>
      <tbody>{data.errors.map((e, i) => <tr key={i}><td>{e.row}</td><td>{e.field}</td><td>{e.message}</td></tr>)}</tbody>
    </table></div>}
    {data.corrections && data.corrections.length > 0 && <div className="stack">
      <p><strong>{data.corrections.length}</strong> correction(s) detected (require approval before applying)</p>
      <div className="table-scroll"><table>
        <thead><tr><th>Row</th><th>External ID</th><th>Base v</th><th>Changed fields</th></tr></thead>
        <tbody>{data.corrections.map((c, i) => <tr key={i}><td>{c.row}</td><td>{c.external_id}</td><td>v{c.base_version}</td><td>{c.changed_fields.join(", ")}</td></tr>)}</tbody>
      </table></div>
    </div>}
    {data.correction_proposals && data.correction_proposals.length > 0 && <div className="notice">
      {data.correction_proposals.length} pending correction proposal(s) submitted (not auto-applied). <Link href="/corrections">Review pending corrections</Link>
    </div>}
    {data.records.length > 0 && <div className="table-scroll import-records"><table>
      <thead><tr><th>Row</th><th>External ID</th><th>Result</th><th>Missing information</th>{imported && <th>Investigation</th>}</tr></thead>
      <tbody>{data.records.map(r => <tr key={r.row}>
        <td>{r.row}</td><td>{r.external_id}</td><td>{r.duplicate ? "Existing record" : imported ? "Created" : "Ready"}</td>
        <td>{r.missing.length ? r.missing.join(", ") : "None recorded"}</td>
        {imported && <td>{r.case_id && <Link href={"/cases/" + r.case_id + "/investigation"}>Open investigation</Link>}</td>}
      </tr>)}</tbody>
    </table></div>}
  </div>;
}

export default function Imports() {
  const [file, setFile] = useState<File>(), [stage, setStage] = useState<z.infer<typeof upload>>();
  const [type, setType] = useState<Kind | "">(""), [suggestion, setSuggestion] = useState<z.infer<typeof suggestions>>();
  const [mapped, setMapped] = useState<z.infer<typeof mapping>>({}), [name, setName] = useState("");
  const [review, setReview] = useState<Result>(), [imported, setImported] = useState<Result>();
  const [jobs, setJobs] = useState<z.infer<typeof history>>([]), [saved, setSaved] = useState<z.infer<typeof template>[]>([]);
  const [expanded, setExpanded] = useState(""), [historyResult, setHistoryResult] = useState<Result>(), [pending, setPending] = useState(false), [error, setError] = useState(""), [notice, setNotice] = useState("");

  async function refresh() {
    const [jobs, saved] = await Promise.all([request("imports", history), request("imports/templates", z.array(template))]);
    setJobs(jobs); setSaved(saved);
  }
  useEffect(() => {
    Promise.all([request("imports", history), request("imports/templates", z.array(template))])
      .then(([jobs, saved]) => { setJobs(jobs); setSaved(saved); })
      .catch(e => setError(e.message));
  }, []);
  async function perform(operation: () => Promise<void>) {
    setPending(true); setError(""); setNotice("");
    try { await operation(); } catch (e) { setError((e as Error).message); }
    finally { setPending(false); }
  }
  function clearReview() { setReview(undefined); setImported(undefined); }
  async function propose(id: string, selected: Kind) {
    setType(selected); clearReview(); setSuggestion(undefined); setMapped({});
    const data = await request("imports/" + id + "/suggest", suggestions, "POST", { kind: selected });
    setSuggestion(data); setMapped(data.mapping);
    setName(data.template?.name ?? selected + " import");
  }

  return <>
    <PageHeader title="Data imports" text="Upload synthetic source records, review field mappings and confirm bank-local imports." />
    <ErrorMessage message={error} />
    {notice && <div className="notice">{notice}</div>}
    <section className="card stack">
      <h2>Upload source file</h2>
      <Field label="CSV or Excel (.xlsx) file"><input type="file" accept=".csv,.xlsx" disabled={pending}
        onChange={e => { setFile(e.target.files?.[0]); setStage(undefined); setType(""); setSuggestion(undefined); clearReview(); }} /></Field>
      <small>Up to 5 MiB, 5,000 rows and 80 columns. Import customers before accounts, transactions and alerts.</small>
      <button className="primary" disabled={!file || pending} onClick={() => perform(async () => {
        if (!file) return;
        if (file.size > 5 * 1024 * 1024) throw new Error("File exceeds 5 MiB.");
        clearReview(); setSuggestion(undefined);
        const data = await request("imports/upload", upload, "POST", { filename: file.name, content: await base64(file) });
        setStage(data); setType(data.kind ?? "");
        if (data.kind) await propose(data.batch_id, data.kind);
      })}>{pending ? "Working…" : "Preview file"}</button>
    </section>
    {stage && <section className="card stack">
      <h2>Source preview</h2><p>{stage.row_count} rows · {stage.format.toUpperCase()} · first {stage.preview.length} rows</p>
      <div className="table-scroll"><table>
        <thead><tr>{stage.headers.map(h => <th key={h}>{h}</th>)}</tr></thead>
        <tbody>{stage.preview.map((r, i) => <tr key={i}>{stage.headers.map(h => <td key={h}>{r[h] || "—"}</td>)}</tr>)}</tbody>
      </table></div>
      <Field label="Record type"><select value={type} disabled={pending || !!imported} onChange={e => {
        const selected = kind.safeParse(e.target.value);
        if (selected.success) void perform(() => propose(stage.batch_id, selected.data));
      }}><option value="" disabled>Select record type</option>{kind.options.map(k => <option key={k}>{k}</option>)}</select></Field>
      {!imported && <button type="button" disabled={pending} onClick={() => perform(async () => {
        await request("imports/" + stage.batch_id + "/abandon", abandoned, "POST");
        setStage(undefined); setType(""); setSuggestion(undefined); setMapped({}); clearReview();
        setNotice("Staged upload abandoned and cleared.");
      })}>Abandon upload</button>}
    </section>}
    {stage && suggestion && <section className="card stack">
      <h2>Review field mappings</h2>
      <p>{suggestion.provider}</p>
      {suggestion.withheld_headers && suggestion.withheld_headers.length > 0 && <div className="notice">
        Headers withheld from AI mapping (kept local for manual mapping): {suggestion.withheld_headers.join(", ")}
      </div>}
      {(suggestion.added.length > 0 || suggestion.removed.length > 0) && <div className="notice">
        Source schema changed. Added: {suggestion.added.join(", ") || "none"} · Removed: {suggestion.removed.join(", ") || "none"}. Review and confirm a new version.
      </div>}
      <Field label="Mapping name"><input value={name} maxLength={120} disabled={pending || !!imported}
        onChange={e => { setName(e.target.value); clearReview(); }} /></Field>
      <div className="table-scroll"><table>
        <thead><tr><th>Meridian field</th><th>Source column</th><th>Suggestion confidence</th></tr></thead>
        <tbody>{suggestion.fields.map(f => <tr key={f.name}>
          <td>{f.name}{f.required ? " *" : ""}</td>
          <td><select aria-label={"Map " + f.name} value={mapped[f.name] ?? ""} disabled={pending || !!imported}
            onChange={e => { const next = { ...mapped }; if (e.target.value) next[f.name] = e.target.value; else delete next[f.name]; setMapped(next); clearReview(); }}>
            <option value="">Unmapped</option>{stage.headers.map(h => <option key={h} disabled={Object.entries(mapped).some(([key, value]) => key !== f.name && value === h)}>{h}</option>)}
          </select></td>
          <td>{mapped[f.name] === suggestion.mapping[f.name] && suggestion.confidence[f.name] !== undefined ? Math.round(suggestion.confidence[f.name] * 100) + "%" : "—"}</td>
        </tr>)}</tbody>
      </table></div>
      <small>Unmapped source columns: {stage.headers.filter(h => !Object.values(mapped).includes(h)).join(", ") || "None"}</small>
      <button className="primary" disabled={pending || !!imported || !name.trim()} onClick={() => perform(async () => {
        clearReview();
        setReview(await request("imports/" + stage.batch_id + "/validate", result, "POST", { kind: type, mapping: mapped, template_name: name }));
      })}>Validate mapped records</button>
    </section>}
    {stage && review && !imported && <section className="card stack">
      <h2>Validation results</h2><Results data={review} />
      <p>Confirming imports the reviewed records and saves the approved bank mapping. Missing optional information remains visible.</p>
      <button className="primary" disabled={pending || review.errors.length > 0 || !review.receipt} onClick={() => perform(async () => {
        setImported(await request("imports/" + stage.batch_id + "/confirm", result, "POST", { receipt: review.receipt }));
        await refresh();
      })}>Confirm import and save mapping</button>
    </section>}
    {imported && <section className="card stack"><h2>Import complete</h2><Results data={imported} imported /></section>}
    <section className="card stack"><h2>Import history</h2>
      {!jobs.length && <p>No completed imports.</p>}
      {jobs.map(job => <div key={job.batch_id} className="stack">
        <button disabled={pending} onClick={() => perform(async () => {
          if (expanded === job.batch_id) { setExpanded(""); setHistoryResult(undefined); return; }
          setExpanded(job.batch_id); setHistoryResult(undefined);
          setHistoryResult(await request("imports/history/" + job.batch_id, result));
        })}>
          {job.source} · {job.kind} · {job.summary.created} new · {job.summary.duplicates} duplicates · {new Date(job.completed_at).toLocaleString()}
        </button>
        {expanded === job.batch_id && historyResult && <Results data={historyResult} imported />}
      </div>)}
    </section>
    <section className="card stack"><h2>Saved mapping templates</h2>
      {!saved.length && <p>No approved templates.</p>}
      {saved.map(item => <details key={item.template_id}>
        <summary>{item.name} · {item.kind} · {item.format.toUpperCase()} · v{item.version}</summary>
        <p>Confirmed by {item.confirmed_by} · {new Date(item.updated_at).toLocaleString()}</p>
        <ul>{Object.entries(item.mapping).map(([dest, source]) => <li key={dest}>{source} → {dest}</li>)}</ul>
      </details>)}
    </section>
  </>;
}
