"use client";

import { useEffect, useState } from "react";
import { z } from "zod";
import { request } from "@/lib/client";
import { ErrorMessage } from "@/components/ui";

const sources = z.array(z.object({
  kind: z.string(), external_id: z.string(), internal_id: z.uuid(),
  missing: z.array(z.string()), current_missing: z.array(z.string()).optional(), first_source: z.string(), imported_at: z.string(),
  occurrences: z.array(z.object({ source: z.string(), digest: z.string(), row_number: z.number(),
    completed_at: z.string() })),
}));

export function IntakeSources({ id }: { id: string }) {
  const [data, setData] = useState<z.infer<typeof sources>>([]);
  const [error, setError] = useState("");
  useEffect(() => {
    request("imports/case/" + id, sources).then(setData).catch(e => setError(e.message));
  }, [id]);
  if (!error && !data.length) return null;
  return <section className="card stack">
    <h2>Imported source records</h2>
    <ErrorMessage message={error} />
    {data.map(record => <details key={record.internal_id}>
      <summary>{record.kind} · {record.external_id} · {(record.current_missing ?? record.missing).length ? "Missing information" : "No missing fields recorded"}</summary>
      <p>Source: {record.first_source} · Imported {new Date(record.imported_at).toLocaleString()}</p>
      {record.missing.length > 0 && <p>Original import warnings: {record.missing.join(", ")}</p>}
      {record.current_missing && <p>Current gaps: {record.current_missing.join(", ") || "None"}</p>}
      <ul>{record.occurrences.map((entry, index) => <li key={index}>
        {entry.source} · row {entry.row_number} · {new Date(entry.completed_at).toLocaleString()}
      </li>)}</ul>
    </details>)}
  </section>;
}
