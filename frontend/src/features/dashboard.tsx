import { useEffect, useState } from "react";
import Link from "next/link";
import { z } from "zod";
import { request } from "@/lib/client";
import { jobSchema } from "@/lib/contracts";
import { ErrorMessage, Loading, StatCard, StatusBadge, coverageLabel } from "@/components/ui";

const dashboard = z.object({
  totals: z.object({total:z.number(),queued:z.number(),running:z.number(),completed:z.number(),partial:z.number(),failed:z.number(),not_started:z.number()}),
  recent: jobSchema.array(),
  notifications: z.array(z.object({job_id:z.uuid(),case_id:z.uuid(),status:z.string(),created_at:z.string(),read_at:z.string().nullable(),run_id:z.uuid().nullish(),evidence_completeness_status:z.string().nullish(),coverage_complete:z.boolean().nullish(),coverage_status:z.string().nullish()})),
});
const metrics = [["total","Total investigations"],["queued","Queued"],["running","Running"],["completed","Job finished"],["partial","Finished (missing data)"],["failed","Failed"],["not_started","Not started"]] as const;
export function BankDashboard() {
  const [data, setData] = useState<z.infer<typeof dashboard>>();
  const [error, setError] = useState("");
  useEffect(() => {
    let active = true;
    function load() {
      request("dashboard", dashboard).then(value => { if (active) { setData(value); setError(""); } }).catch(e => { if (active) setError(e.message); });
    }
    load();
    const interval = setInterval(load, 5000);
    return () => { active = false; clearInterval(interval); };
  }, []);
  return <section className="stack" aria-label="Bank dashboard">
    <ErrorMessage message={error} />
    {!data ? (!error && <Loading>Loading bank activity…</Loading>) : <>
      <div className="stats dashboard-stats">{metrics.map(([key,label]) => <StatCard key={key} label={label}>{data.totals[key]}</StatCard>)}</div>
      <div className="columns">
        <section className="card stack"><h2>Recent investigations</h2>
          {data.recent.length ? data.recent.map(job => <div className="split" key={job.job_id}><div><Link href={`/cases/${job.case_id}/investigation`}>{job.customer_name ? `${job.customer_name}` : `Investigation ${job.case_id.slice(0,8)}`}</Link>{job.run_number && job.run_number > 1 ? <> <span className="badge">Rerun #{job.run_number}</span></> : null}<br/><small>{job.external_alert_ref ? `${job.external_alert_ref} · ` : ""}{job.alert_type ? `${job.alert_type.replaceAll("_", " ")} · ` : ""}{new Date(job.created_at).toLocaleString()} · {coverageLabel(job.coverage_status, job.coverage_complete)}</small></div><StatusBadge value={job.status}/></div>) : <p>No investigation jobs yet.</p>}
          <Link href="#history">View investigation history</Link>
        </section>
        <section className="card stack"><h2>Recent notifications</h2>
          {data.notifications.length ? data.notifications.map(n => <div className="split" key={n.job_id}><div><Link href={`/cases/${n.case_id}/${n.status === "FAILED" ? "investigation" : "report"}`}>Investigation {n.case_id.slice(0,8)}</Link><br/><small>{new Date(n.created_at).toLocaleString()} · {n.read_at ? "Read" : "Unread"} · {coverageLabel(n.coverage_status, n.coverage_complete)}</small></div><StatusBadge value={n.status}/></div>) : <p>No notifications yet.</p>}
          <Link href="/notifications">View notifications</Link>
        </section>
      </div>
    </>}
  </section>;
}
