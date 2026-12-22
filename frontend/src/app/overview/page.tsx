"use client";
import { useState, useRef, useEffect } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  ArrowRight,
  Play,
  Check,
  FolderOpen,
  FilePlus2,
  FileText,
  Scale,
  Sparkles,
  ScanSearch,
  ShieldCheck,
} from "lucide-react";
import { useCase } from "@/components/shell";
import {
  CaseId,
  PageHeader,
  ErrorMessage,
  Loading,
  Alert,
} from "@/components/ui";
import { request, identity } from "@/lib/client";
import { eligible, seed } from "@/lib/contracts";
import { create, investigate, report, generate } from "@/features/actions";
const stages = [
  "Check senior access",
  "Create seeded case",
  "Investigate",
  "Fetch report",
  "Generate draft",
  "Open report",
];
const icons = [
  ShieldCheck,
  FilePlus2,
  ScanSearch,
  FileText,
  Sparkles,
  FolderOpen,
];
function Guided() {
  const { id, state, update } = useCase(),
    router = useRouter();
  const [index, setIndex] = useState(0),
    [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  const active = useRef(true);
  useEffect(() => {
    active.current = true;
    return () => {
      active.current = false;
    };
  }, []);
  async function start() {
    let step = 0;
    setError("");
    setBusy(true);
    setIndex(0);
    try {
      const me = await request("me", identity);
      if (me.role !== "senior_analyst")
        throw new Error("This demo flow requires a senior analyst token.");
      if (!active.current) return;
      setIndex(++step);
      const { case_id: key, alert_id } = await create(seed);
      if (!active.current) return;
      update({ receipt: alert_id }, 0, key);
      window.history.replaceState(null, "", "/overview?caseId=" + key);
      setIndex(++step);
      const { status } = await investigate(key);
      if (!active.current) return;
      update(
        { status, locked: status !== "FAILED" },
        eligible(status) ? 1 : undefined,
        key,
      );
      if (!eligible(status))
        throw new Error(status + " · Check the audit trail before retrying.");
      if (!active.current) return;
      setIndex(++step);
      const data = await report(key);
      if (!active.current) return;
      update({ report: data }, 2, key);
      setIndex(++step);
    } catch (e) {
      setError(stages[step] + " · " + (e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  async function draft() {
    if (!state.report) return;
    setBusy(true);
    setError("");
    try {
      const result = await generate(id, state.report.investigation_run_id);
      if (!active.current) return;
      update({ draft: result });
      setIndex(5);
      router.push("/cases/" + id + "/report");
    } catch (e) {
      setError("Generate draft · " + (e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <section className="card stack guided">
      <div className="split">
        <div className="line">
          <div className="icon">
            <Play />
          </div>
          <h2>Guided demo</h2>
        </div>
        <span className="badge">Synthetic data</span>
      </div>
      <div>
        <h2>Create a case and prepare it for review</h2>
        <p>
          Use the seeded transfer from Rahul Sharma to Tech Solutions Inc.
          Meridian gathers evidence and assembles a report. You make the final
          decision.
        </p>
      </div>
      <ol className="guide">
        {stages.map((s, i) => {
          const Icon = icons[i];
          return (
            <li
              key={s}
              aria-current={i === index ? "step" : undefined}
              className={
                i < index
                  ? "done"
                  : i === index
                    ? error
                      ? "failed"
                      : "current"
                    : ""
              }
            >
              <b>{i < index ? <Check aria-label="Done" /> : <Icon />}</b>
              {s}
            </li>
          );
        })}
      </ol>
      <ErrorMessage message={error} />
      {busy ? (
        <Loading>{stages[index]}…</Loading>
      ) : index === 4 && state.report ? (
        <>
          <Alert>
            Your report is ready. Generate an optional advisory draft or open
            the report directly.
          </Alert>
          <div className="line">
            <button className="primary" onClick={draft}>
              <Sparkles />
              Generate draft
            </button>
            <Link className="button" href={"/cases/" + id + "/report"}>
              Open report
            </Link>
          </div>
        </>
      ) : (
        <button className="primary" onClick={start}>
          Create case and investigate <ArrowRight />
        </button>
      )}
    </section>
  );
}
export default function Overview() {
  const { id, user, state } = useCase();
  const senior = user.role === "senior_analyst";
  return (
    <>
      <PageHeader
        title="Overview"
        text="Start an investigation or find a case by ID or customer name."
      >
        {senior && (
          <Link className="button" href="/cases/new">
            <FilePlus2 />
            Case Intake
          </Link>
        )}
      </PageHeader>
      <div className={senior ? "columns" : ""}>
        {senior && <Guided />}
        <section className="card stack">
          <h2 className="line">
            <FolderOpen />
            Active case
          </h2>
          {id ? (
            <>
              <CaseId id={id} />
              {state.report && (
                <Alert tone="success">Your report is ready.</Alert>
              )}
              <Link className="button" href={"/cases/" + id + "/investigation"}>
                Investigation <ArrowRight />
              </Link>
              {state.report && (
                <>
                  <Link className="button" href={"/cases/" + id + "/report"}>
                    <FileText />
                    Review report
                  </Link>
                  {user.role !== "admin" && (
                    <Link
                      className="button"
                      href={"/cases/" + id + "/decision"}
                    >
                      <Scale />
                      Make human decision
                    </Link>
                  )}
                </>
              )}
            </>
          ) : (
            <div className="empty">
              <FolderOpen />
              <h3>No case selected</h3>
              <p>
                Search by case ID or customer name in the top bar
                {senior ? " or create a new case in Case Intake" : ""}.
              </p>
            </div>
          )}
        </section>
      </div>
    </>
  );
}
