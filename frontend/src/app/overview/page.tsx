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
  StatusBadge,
  coverageLabel,
} from "@/components/ui";
import { request, identity } from "@/lib/client";
import { eligible, jobSchema, complete, incomplete } from "@/lib/contracts";
import { BankDashboard } from "@/features/dashboard";
import { bankSeed, create, investigate, report, generate, history } from "@/features/actions";
const stages = [
  "Check employee access",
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
      if (!active.current) return;
      setIndex(++step);
      const { case_id: key, alert_id } = await create(await bankSeed(me.bank_id));
      if (!active.current) return;
      update({ receipt: alert_id }, 0, key);
      window.history.replaceState(null, "", "/overview?caseId=" + key);
      setIndex(++step);
      const result = await investigate(key);
      let status = result.status;
      const job_id = result.job_id;
      if (me.bank_id && job_id) {
        while (active.current && ["QUEUED","RUNNING"].includes(status)) {
          await new Promise(resolve => setTimeout(resolve, 1000));
          status = (await request("jobs/" + job_id, jobSchema)).status;
        }
        if (status === "COMPLETED") status = complete;
        if (status === "COMPLETED_WITH_MISSING_DATA") status = incomplete;
      }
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
          Use the seeded transfer for your workspace.
          Meridian gathers evidence and assembles a report for review.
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
  const { id, state, user } = useCase();
  return (
    <>
      <PageHeader
        title="Overview"
        text="Start an investigation or find a case by ID or customer name."
      >
        {(          <Link className="button" href="/cases/new">
            <FilePlus2 />
            Case Intake
          </Link>
        )}
      </PageHeader>
      {user.bank_id && <BankDashboard />}
      <div className="columns">
        <Guided />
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
                  {(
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
                 or create a new case in Case Intake.
              </p>
            </div>
          )}
        </section>
      </div>
      <SharedHistory />
    </>
  );
}

function SharedHistory() {
  const [rows, setRows] = useState<Awaited<ReturnType<typeof history>>>();
  const [offset, setOffset] = useState(0);
  const [query, setQuery] = useState("");
  const [caseStatus, setCaseStatus] = useState("");
  const [evidenceStatus, setEvidenceStatus] = useState("");
  const [sort, setSort] = useState<"newest" | "oldest" | "customer">("newest");
  const [error, setError] = useState("");
  const { id } = useCase();
  useEffect(() => {
    let active = true;
    history(offset, {
      query,
      status: caseStatus || undefined,
      evidence_status: evidenceStatus || undefined,
      sort,
    }).then((data) => { if (active) setRows(data); })
      .catch((e) => { if (active) setError(e.message); });
    return () => { active = false; };
  }, [offset, id, query, caseStatus, evidenceStatus, sort]);
  return <section className="card stack" id="history">
    <h2>Shared investigation history</h2>
    <div className="history-filters">
      <label className="history-search">
        Search cases
        <input
          type="search"
          placeholder="Customer, alert ref, or case ID"
          value={query}
          onChange={(e) => { setQuery(e.target.value); setOffset(0); }}
        />
      </label>
      <label>
        Case status
        <select value={caseStatus} onChange={(e) => { setCaseStatus(e.target.value); setOffset(0); }}>
          <option value="">All statuses</option>
          <option value="OPEN">Open</option>
          <option value="IN_REVIEW">In review</option>
          <option value="ESCALATED">Escalated</option>
          <option value="CLOSED_APPROVED">Closed (Approved)</option>
          <option value="CLOSED_REJECTED">Closed (Rejected)</option>
          <option value="CLOSED_MORE_INFO">More information requested</option>
        </select>
      </label>
      <label>
        Evidence status
        <select value={evidenceStatus} onChange={(e) => { setEvidenceStatus(e.target.value); setOffset(0); }}>
          <option value="">All runs</option>
          <option value="COMPLETE">Complete</option>
          <option value="INCOMPLETE_INSUFFICIENT_EVIDENCE">Incomplete</option>
          <option value="FAILED">Failed</option>
          <option value="IN_PROGRESS">In progress</option>
          <option value="NOT_RUN">Not run</option>
        </select>
      </label>
      <label>
        Sort by
        <select value={sort} onChange={(e) => { setSort(e.target.value as "newest" | "oldest" | "customer"); setOffset(0); }}>
          <option value="newest">Newest first</option>
          <option value="oldest">Oldest first</option>
          <option value="customer">Customer (A–Z)</option>
        </select>
      </label>
    </div>
    <ErrorMessage message={error} />
    {!rows ? <Loading>Loading investigations…</Loading> : rows.matches.length ? <>
      {rows.matches.map((item) => <div className="split" key={item.case_id}>
        <div>
          <strong>{item.customer_name}</strong>
          {item.external_alert_ref ? <> · <span className="badge">{item.external_alert_ref}</span></> : null}
          {(item.run_count ?? 0) > 1 ? <> · <span className="badge">{item.run_count} runs</span></> : null}
          <br />
          <small>
            {item.alert_type ? `${item.alert_type.replaceAll("_", " ")} · ` : ""}
            {item.raised_at ? `Alert ${new Date(item.raised_at).toLocaleString()} · ` : item.case_created_at ? `Opened ${new Date(item.case_created_at).toLocaleString()} · ` : ""}
            {item.current_run_id ? `Run ${item.current_run_id.slice(0, 8)} · ` : "No run yet · "}
            {coverageLabel(item.coverage_status, item.coverage_complete)}
          </small>
          <details>
            <summary>Case ID</summary>
            <code>{item.case_id}</code>
            {item.current_run_id ? <> · Run <code>{item.current_run_id}</code></> : null}
          </details>
        </div>
        <div className="line">
          <StatusBadge value={item.evidence_completeness_status ?? "NOT_STARTED"} />
          <span>{item.case_status}</span>
          <Link className="button" href={"/cases/" + item.case_id + "/investigation"}>Open case</Link>
          <Link className="button" href={"/cases/" + item.case_id + "/report"}>Report</Link>
        </div>
      </div>)}
      <div className="line">
        <button disabled={!offset} onClick={() => setOffset(Math.max(0, offset - 25))}>Previous</button>
        <button disabled={rows.next_offset === null} onClick={() => setOffset(rows.next_offset ?? offset)}>Next</button>
      </div>
    </> : <p>No matching investigations found.</p>}
  </section>;
}
