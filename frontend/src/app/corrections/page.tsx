"use client";

import { useEffect, useState } from "react";
import { z } from "zod";
import { identity, request } from "@/lib/client";
import { Alert, ErrorMessage, Loading, PageHeader } from "@/components/ui";

const proposalSchema = z.object({
  proposal_id: z.uuid(),
  kind: z.string(),
  external_id: z.string(),
  internal_id: z.uuid(),
  base_version: z.number(),
  changed_fields: z.array(z.string()),
  source: z.string(),
  channel: z.string(),
  source_effective_at: z.string().nullable(),
  reason: z.string().nullable(),
  status: z.string(),
  proposed_at: z.string(),
  reviewed_at: z.string().nullable(),
  decision_reason: z.string().nullable(),
  applied_version: z.number().nullable(),
  moved_head: z.boolean(),
  before_canonical: z.record(z.string(), z.unknown()).nullable(),
  after_canonical: z.record(z.string(), z.unknown()),
});

type Proposal = z.infer<typeof proposalSchema>;

export default function CorrectionsPage() {
  const [permissions, setPermissions] = useState<string[]>([]);
  const canApprove = permissions.includes("approve_corrections");
  const [items, setItems] = useState<Proposal[]>();
  const [reasons, setReasons] = useState<Record<string, string>>({});
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);

  async function refresh() {
    setItems(await request("corrections", z.array(proposalSchema)));
  }

  useEffect(() => {
    request("me", identity)
      .then((u) => setPermissions(u.entitlements ?? []))
      .catch((e) => setError((e as Error).message));
    Promise.resolve().then(refresh).catch((e) => setError((e as Error).message));
  }, []);

  async function decide(proposalId: string, action: "approve" | "reject") {
    setBusy(true);
    setError("");
    setMessage("");
    try {
      const reason = (reasons[proposalId] ?? "").trim();
      if (action === "reject" && !reason) {
        setError("Enter a rejection reason.");
        return;
      }
      const res = await request(
        `corrections/${proposalId}/${action}`,
        z.looseObject({
          moved_head: z.boolean().optional(),
          message: z.string().optional(),
        }),
        "POST",
        action === "reject" ? { reason } : { reason: reason || null },
      );
      if (action === "approve") {
        setMessage(
          res.message ??
            (res.moved_head === false
              ? "Correction recorded, not applied (older or undated effective time does not move the current head)."
              : "Correction approved and applied."),
        );
      } else {
        setMessage("Correction rejected.");
      }
      await refresh();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <PageHeader
        title="Record corrections"
        text="Review proposed customer and transaction corrections before applying them to current records."
      />
      <ErrorMessage message={error} />
      {message && <Alert>{message}</Alert>}
      {!canApprove && (
        <Alert>
          Approving or rejecting corrections requires bank-approved{" "}
          <code>approve_corrections</code> entitlement.
        </Alert>
      )}
      {!items && !error && <Loading>Loading correction proposals…</Loading>}
      {items && items.length === 0 && (
        <section className="card">
          <p>No correction proposals recorded.</p>
        </section>
      )}
      {items?.map((p) => (
        <section key={p.proposal_id} className="card stack">
          <div className="split">
            <strong>
              {p.kind} · {p.external_id} (base v{p.base_version})
            </strong>
            <span className="badge">{p.status}</span>
          </div>
          <p>
            Channel: {p.channel} · Source: {p.source} · Changed:{" "}
            {p.changed_fields.join(", ")}
            {p.source_effective_at
              ? ` · Effective: ${p.source_effective_at}`
              : ""}
            {p.applied_version !== null
              ? ` · Applied v${p.applied_version} (${p.moved_head ? "head moved" : "recorded, not applied; head unchanged"})`
              : ""}
          </p>
          {p.reason && <p>Proposal reason: {p.reason}</p>}
          {p.decision_reason && <p>Review note: {p.decision_reason}</p>}
          <div className="table-scroll">
            <table>
              <thead>
                <tr>
                  <th>Field</th>
                  <th>Before (v{p.base_version})</th>
                  <th>Proposed</th>
                </tr>
              </thead>
              <tbody>
                {p.changed_fields.map((field) => (
                  <tr key={field}>
                    <td>{field}</td>
                    <td>{String(p.before_canonical?.[field] ?? "—")}</td>
                    <td>{String(p.after_canonical[field] ?? "—")}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {p.status === "PENDING" && (
            <div className="line">
              <label>
                Review note
                <input
                  value={reasons[p.proposal_id] ?? ""}
                  maxLength={2000}
                  disabled={!canApprove || busy}
                  onChange={(e) =>
                    setReasons({ ...reasons, [p.proposal_id]: e.target.value })
                  }
                />
              </label>
              <button
                className="primary"
                disabled={!canApprove || busy}
                onClick={() => void decide(p.proposal_id, "approve")}
              >
                Approve and apply
              </button>
              <button
                disabled={!canApprove || busy}
                onClick={() => void decide(p.proposal_id, "reject")}
              >
                Reject
              </button>
            </div>
          )}
        </section>
      ))}
    </>
  );
}
