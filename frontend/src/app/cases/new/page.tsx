"use client";
import { useState } from "react";
import { useRouter } from "next/navigation";
import Link from "next/link";
import {
  ArrowRight,
  FilePlus2,
  UserRound,
  ReceiptText,
  BellRing,
} from "lucide-react";
import {
  CaseId,
  PageHeader,
  Field,
  Alert,
  ErrorMessage,
} from "@/components/ui";
import { useCase } from "@/components/shell";
import { seed } from "@/lib/contracts";
import { create } from "@/features/actions";
export default function Intake() {
  const { user, update, state, id } = useCase(),
    router = useRouter();
  const [transaction, setTransaction] = useState<string>(seed.transaction_id),
    [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  if (user.role !== "senior_analyst")
    return <Alert>Case creation requires a senior analyst token.</Alert>;
  if (state.receipt)
    return (
      <section className="card stack">
        <Alert tone="success">Case created successfully!</Alert>
        <h2>Case ID registered</h2>
        <code>Alert ID · {state.receipt}</code>
        <span>
          Case ID · <CaseId id={id} />
        </span>
        <Link
          className="button primary"
          href={"/cases/" + id + "/investigation"}
        >
          Go to Investigation <ArrowRight />
        </Link>
      </section>
    );
  return (
    <>
      <PageHeader
        title="Case Intake"
        text="Register a synthetic alert and create a case for investigation."
      />
      <div className="columns">
        <form
          className="card stack"
          onSubmit={async (e) => {
            e.preventDefault();
            if (busy) return;
            const form = new FormData(e.currentTarget);
            let reasons;
            try {
              reasons = JSON.parse(String(form.get("reasons")));
            } catch {
              return setError("Invalid JSON in Alert Reasons.");
            }
            setBusy(true);
            setError("");
            try {
              const result = await create({
                customer_id: form.get("customer"),
                alert_type: form.get("type"),
                alert_reasons: reasons,
                ...(transaction.trim()
                  ? { transaction_id: transaction.trim() }
                  : {}),
              });
              update({ receipt: result.alert_id }, 0, result.case_id);
              router.replace("/cases/new?caseId=" + result.case_id);
            } catch (e) {
              setError((e as Error).message);
              setBusy(false);
            }
          }}
        >
          <fieldset className="stack" disabled={busy}>
            <h2 className="line">
              <UserRound />
              Customer
            </h2>
            <Field label="Customer ID (UUID)">
              <input name="customer" defaultValue={seed.customer_id} />
            </Field>
            <hr />
            <h2 className="line">
              <BellRing />
              Alert
            </h2>
            <Field label="Alert Type">
              <input name="type" defaultValue={seed.alert_type} />
            </Field>
            <Field label="Alert Reasons (JSON)">
              <textarea
                name="reasons"
                rows={3}
                defaultValue={JSON.stringify(seed.alert_reasons, null, 2)}
              />
            </Field>
            <hr />
            <h2 className="line">
              <ReceiptText />
              Transaction
            </h2>
            <Field label="Transaction ID (UUID)">
              <input
                value={transaction}
                onChange={(e) => setTransaction(e.target.value)}
              />
            </Field>
            <Alert tone={transaction.trim() ? "info" : "warning"}>
              Without a Transaction ID, transaction analysis is skipped and the
              investigation result will be INCOMPLETE_INSUFFICIENT_EVIDENCE.
            </Alert>
            <ErrorMessage message={error} />
            <button className="primary">
              <FilePlus2 />
              {busy ? "Creating case…" : "Create Case"}
            </button>
          </fieldset>
        </form>
        <section className="card stack">
          <h2>Seeded example</h2>
          <p>The prefilled IDs require the synthetic seed data.</p>
          <dl>
            <dt>Customer</dt>
            <dd>Rahul Sharma</dd>
            <dt>Transfer</dt>
            <dd>INR 980,000 to Tech Solutions Inc.</dd>
          </dl>
          <hr />
          <h3>After creation</h3>
          <p>
            Investigate and fetch the report. Review transaction velocity,
            amount deviation, other evidence and screening before deciding.
            Assignment and role permissions apply.
          </p>
        </section>
      </div>
    </>
  );
}
