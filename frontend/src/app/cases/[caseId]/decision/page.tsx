"use client";
import { useRef, useState, useEffect } from "react";
import { Scale } from "lucide-react";
import { useCase } from "@/components/shell";
import {
  PageHeader,
  Alert,
  Field,
  ErrorMessage,
  Loading,
  StatusBadge,
} from "@/components/ui";
import { decide, report } from "@/features/actions";
import { Findings, Recommendations } from "@/features/evidence";
import { Report } from "@/lib/contracts";
const actions: Record<string, string[]> = {
  analyst: ["APPROVE", "REJECT", "ESCALATE", "REQUEST_MORE_INFO"],
  senior_analyst: ["APPROVE", "REJECT", "ESCALATE"],
  compliance_manager: ["APPROVE", "REJECT"],
  admin: [],
};
function Summary({ id, data }: { id: string; data?: Report }) {
  const [value, setValue] = useState(data),
    [error, setError] = useState("");
  useEffect(() => {
    if (data) return;
    let active = true;
    report(id)
      .then((r) => {
        if (active) setValue(r);
      })
      .catch((e) => {
        if (active) setError(e.message);
      });
    return () => {
      active = false;
    };
  }, [id, data]);
  if (error)
    return (
      <section className="card stack">
        <h2>Review summary unavailable</h2>
        <p>{error}</p>
        <p>Permitted triage actions remain available.</p>
      </section>
    );
  if (!value) return <Loading>Loading review summary…</Loading>;
  return (
    <div className="stack">
      <div className="card stack">
        <h2>Review summary</h2>
        <strong>{value.customer_name}</strong>
        <div className="split">
          <StatusBadge value={value.evidence_completeness_status} />
          {value.evidence.length} evidence items
        </div>
      </div>
      <Findings data={value} />
      <Recommendations data={value} />
    </div>
  );
}
function ConfirmDialog({
  dialog,
  id,
  action,
  reason,
  submit,
  busy,
}: {
  dialog: React.RefObject<HTMLDialogElement | null>;
  id: string;
  action: string;
  reason: string;
  submit: () => void;
  busy: boolean;
}) {
  return (
    <dialog
      aria-labelledby="confirm"
      ref={dialog}
      onCancel={(e) => {
        if (busy) e.preventDefault();
      }}
    >
      <div className="stack">
        <h2 id="confirm">Confirm human decision</h2>
        <dl>
          <dt>Case ID</dt>
          <dd>
            <code>{id}</code>
          </dd>
          <dt>Action</dt>
          <dd>{action}</dd>
          <dt>Reason</dt>
          <dd>{reason.trim() || "None supplied"}</dd>
        </dl>
        <div className="split">
          <button disabled={busy} onClick={() => dialog.current?.close()}>
            Cancel
          </button>
          <button
            className={action === "REJECT" ? "danger" : "primary"}
            onClick={submit}
            disabled={busy}
          >
            {busy ? "Submitting…" : "Confirm decision"}
          </button>
        </div>
      </div>
    </dialog>
  );
}
export default function Decision() {
  const { id, user, state, update } = useCase(),
    [action, setAction] = useState(""),
    [reason, setReason] = useState(""),
    [error, setError] = useState(""),
    [busy, setBusy] = useState(false);
  const dialog = useRef<HTMLDialogElement>(null);
  const choices = Object.hasOwn(actions, user.role) ? actions[user.role] : [];
  const required = ["REJECT", "REQUEST_MORE_INFO"].includes(action);
  async function submit() {
    setBusy(true);
    try {
      const result = await decide(id, {
        action,
        ...(reason.trim() ? { reason: reason.trim() } : {}),
      });
      update({ decision: result, audit: undefined }, 4);
      setAction("");
      setReason("");
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
      dialog.current?.close();
    }
  }
  return (
    <>
      <PageHeader
        title="Human Decision"
        text="Review the evidence before recording your decision."
      />
      <div className="columns review">
        <Summary id={id} data={state.report} />
        <section className="card stack">
          <h2 className="line">
            <Scale />
            Record decision
          </h2>
          {state.decision && (
            <Alert tone="success">
              Decision submitted successfully.
              <br />
              Previous status · {state.decision.previous_status}
              <br />
              New status · {state.decision.new_status}
            </Alert>
          )}
          {!choices.length ? (
            <Alert>
              {user.role === "admin"
                ? "Admins cannot decide."
                : "Your role is not authorized to submit decisions."}
            </Alert>
          ) : (
            <>
              <p>
                Approve and reject require a COMPLETE investigation and a valid
                report with supported recommendations. Wait for active runs.
                Triage depends on your role and case state.
              </p>
              {user.role === "analyst" && (
                <Alert>
                  Analyst actions require assignment. Assignment administration
                  is unavailable in this demo.
                </Alert>
              )}
              {user.role === "compliance_manager" && (
                <Alert>
                  Compliance managers can approve or reject ESCALATED cases.
                </Alert>
              )}
              <form
                className="stack"
                onSubmit={(e) => {
                  e.preventDefault();
                  if (!action || busy) return;
                  if (required && !reason.trim())
                    return setError("A reason is required for " + action + ".");
                  setError("");
                  dialog.current?.showModal();
                }}
              >
                <Field label="Action">
                  <select
                    required
                    value={action}
                    onChange={(e) => {
                      setAction(e.target.value);
                      setError("");
                    }}
                  >
                    <option value="" disabled>
                      Select an action
                    </option>
                    {choices.map((a) => (
                      <option key={a} value={a}>
                        {a.replaceAll("_", " ")}
                      </option>
                    ))}
                  </select>
                </Field>
                <Field
                  label={"Reason" + (required ? " (required)" : " (optional)")}
                >
                  <textarea
                    aria-required={required}
                    rows={5}
                    value={reason}
                    onChange={(e) => setReason(e.target.value)}
                  />
                </Field>
                <ErrorMessage message={error} />
                <button className="primary" disabled={!action || busy}>
                  Submit Decision
                </button>
              </form>
              <ConfirmDialog
                {...{ dialog, id, action, reason, submit, busy }}
              />
            </>
          )}
        </section>
      </div>
    </>
  );
}
