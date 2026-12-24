"use client";
import { useEffect, useState } from "react";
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

import { seed as legacySeed } from "@/lib/contracts";
import { bankSeed, create } from "@/features/actions";
export default function Intake() {
  const { user } = useCase();
  const [fixture, setFixture] = useState<Awaited<ReturnType<typeof bankSeed>>>();
  const [error, setError] = useState("");
  useEffect(() => {
    if (!user.bank_id) return;
    let active = true;
    bankSeed(user.bank_id).then((data) => { if (active) setFixture(data); })
      .catch((e) => { if (active) setError(e.message); });
    return () => { active = false; };
  }, [user.bank_id]);
  if (!user.bank_id) return <IntakeForm seed={legacySeed} legacy />;
  if (!fixture && !error) return <Alert>Loading synthetic example…</Alert>;
  return <IntakeForm seed={fixture ?? {customer_id: "", transaction_id: "", alert_type: "large_transaction", alert_reasons: {}}} />;
}
function IntakeForm({seed, legacy = false}: {seed: Awaited<ReturnType<typeof bankSeed>>; legacy?: boolean}) {
  const { update, state, id } = useCase(), router = useRouter();
  const [transaction, setTransaction] = useState<string>(seed.transaction_id),
    [busy, setBusy] = useState(false),
    [error, setError] = useState("");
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
              reasons = legacy ? JSON.parse(String(form.get("reasons"))) : { reason: String(form.get("reasons")).trim() };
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
            <Field label={legacy ? "Alert Reasons (JSON)" : "Alert reason"}>
              <textarea
                name="reasons"
                rows={3}
                defaultValue={legacy ? JSON.stringify(seed.alert_reasons, null, 2) : String(seed.alert_reasons.reason ?? "")}
                required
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
          {!legacy && <Link className="button" href="/imports">Import alert or supporting data</Link>}
          <p>The prefilled IDs require the synthetic seed data.</p>
          <dl>
            <dt>Customer</dt>
            <dd>{legacy ? "Rahul Sharma" : "Bank-local customer"}</dd>
            <dt>Transfer</dt>
            <dd>{legacy ? "INR 980,000 to Tech Solutions Inc." : "Transaction linked to the fixture alert"}</dd>
          </dl>
          <hr />
          <h3>After creation</h3>
          <p>
            {legacy ? "Investigate and fetch the report." : "An investigation starts automatically. Follow its progress or return when notified."} Review transaction velocity,
            amount deviation, other evidence and screening before deciding.
            All verified investigators in your bank can view the investigation.
          </p>
        </section>
      </div>
    </>
  );
}
