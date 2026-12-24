"use client";
import { useEffect, useState } from "react";
import Link from "next/link";
import { z } from "zod";
import { request } from "@/lib/client";
import { Job, jobSchema } from "@/lib/contracts";
import { useCase } from "@/components/shell";
import { PageHeader, ErrorMessage, StatusBadge } from "@/components/ui";
import { IntakeSources } from "@/features/intake-sources";
import { investigate } from "@/features/actions";

export function BankInvestigation() {
  const { id } = useCase();
  const [jobs, setJobs] = useState<Job[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      try {
        const data = await request(`cases/${id}/jobs`, z.array(jobSchema));
        if (active) {
          setJobs(data);
          setError("");
        }
      } catch (e) {
        if (active) setError((e as Error).message);
      }
      if (active) timer = setTimeout(poll, 1500);
    }
    void poll();
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [id]);
  const latest = jobs[0];
  const pending = latest && ["QUEUED", "RUNNING"].includes(latest.status);
  return (
    <>
      <PageHeader
        title="Investigation"
        text="Background investigation and evidence progress."
      />
      <section className="card stack">
        <div className="split">
          <h2>Investigation status</h2>
          {latest && <StatusBadge value={latest.status} />}
        </div>
        {latest && (
          <>
            <p aria-live="polite">
              {latest.stage.replaceAll("_", " ")} · Attempt{" "}
              {latest.attempt_count}
            </p>
            {latest.failure_code && <p>Failure: {latest.failure_code}</p>}
            {pending && (
              <p>
                You can leave this page and return while the investigation
                continues.
              </p>
            )}
          </>
        )}
        <ErrorMessage message={error} />
        <div className="line">
          <button
            className="primary"
            disabled={pending || busy}
            onClick={async () => {
              setBusy(true);
              try {
                await investigate(id, !!latest);
                setJobs(await request(`cases/${id}/jobs`, z.array(jobSchema)));
              } catch (e) {
                setError((e as Error).message);
              } finally {
                setBusy(false);
              }
            }}
          >
            {latest?.status === "FAILED"
              ? "Retry investigation"
              : latest
                ? "Investigate again"
                : "Investigate"}
          </button>
          <Link className="button" href={`/cases/${id}/report`}>
            Open report
          </Link>
          <Link href={`/cases/${id}/audit`}>View audit trail</Link>
        </div>
      </section>
      <section className="card stack">
        <h2>Job history</h2>
        {jobs.map((job) => (
          <div className="split" key={job.job_id}>
            <span>
              {job.created_at} · {job.stage}
            </span>
            <StatusBadge value={job.status} />
          </div>
        ))}
      </section>
      <IntakeSources id={id} />
    </>
  );
}
