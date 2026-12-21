"use client";
import Link from "next/link";
import { useState } from "react";
import { Play, FileText, Layers } from "lucide-react";
import {
  PageHeader,
  Alert,
  ErrorMessage,
  Loading,
  StatusBadge,
} from "@/components/ui";
import { useCase } from "@/components/shell";
import { Problem } from "@/lib/client";
import { eligible, complete, incomplete } from "@/lib/contracts";
import { investigate, audit } from "@/features/actions";
import { Runs } from "@/features/runs";
export default function Investigation() {
  const { user, id, state, update } = useCase(),
    [error, setError] = useState(""),
    [busy, setBusy] = useState(""),
    [show, setShow] = useState(false);
  const status = state.status;
  const allowed = ["analyst", "senior_analyst"].includes(user.role);
  async function act(load: boolean) {
    setBusy(load ? "Loading agent runs…" : "Investigating…");
    setError("");
    try {
      if (load) {
        const data = await audit(id);
        const failed =
          data.investigation_runs.length > 0 &&
          data.investigation_runs.every((r) => r.status === "FAILED");
        update({
          audit: data,
          ...(failed ? { status: "FAILED", locked: false } : {}),
        });
        setShow(true);
      } else {
        const { status } = await investigate(id);
        update(
          {
            status,
            locked: status !== "FAILED",
            report: undefined,
            draft: undefined,
            audit: undefined,
          },
          eligible(status) ? 1 : undefined,
        );
      }
    } catch (e) {
      if (e instanceof Problem && e.already)
        update({ locked: true, status: undefined });
      setError((e as Error).message);
    } finally {
      setBusy("");
    }
  }
  return (
    <>
      <PageHeader
        title="Investigation"
        text="Collect evidence and run the deterministic investigation."
      />
      <section className="card stack">
        <div className="split">
          <h2>Investigation status</h2>
          {status ? (
            <StatusBadge value={status} />
          ) : (
            <small>
              {state.locked
                ? "Already investigated"
                : "No status observed this session"}
            </small>
          )}
        </div>
        <p>
          Transaction, Graph, Sanctions, Policy and Report agents assemble
          evidence, compute signals and prepare findings.
        </p>
        {status && (
          <Alert
            tone={
              status === complete
                ? "success"
                : status === "FAILED"
                  ? "danger"
                  : "warning"
            }
          >
            {status === complete
              ? "Investigation complete. Human review is required."
              : status === incomplete
                ? "Investigation incomplete. Review missing evidence."
                : status === "FAILED"
                  ? "Investigation failed. Check the audit trail."
                  : "Completion is not confirmed. Check the audit trail."}
          </Alert>
        )}
        {state.locked && !status && !error && (
          <Alert>Already investigated — open the Report view.</Alert>
        )}
        <ErrorMessage message={error} />
        <div className="line">
          {allowed && (
            <button
              className="primary"
              disabled={!!busy || state.locked}
              onClick={() => act(false)}
            >
              <Play />
              {status === "FAILED" ? "Retry investigation" : "Investigate"}
            </button>
          )}
          <Link className="button" href={"/cases/" + id + "/report"}>
            <FileText />
            Open report
          </Link>
          <Link href={"/cases/" + id + "/audit"}>View audit trail</Link>
        </div>
        {busy && <Loading>{busy}</Loading>}
      </section>
      <section className="card stack">
        <div className="split">
          <h2>Agent runs</h2>
          <button onClick={() => act(true)} disabled={!!busy}>
            <Layers />
            Load agent runs
          </button>
        </div>
        {show && state.audit ? (
          <Runs data={state.audit} />
        ) : (
          <p>Load recorded runs from the audit trail for this case.</p>
        )}
      </section>
    </>
  );
}
