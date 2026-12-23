"use client";
import { useEffect, useState } from "react";
import Link from "next/link";
import { z } from "zod";
import { request } from "@/lib/client";
import { PageHeader, ErrorMessage, StatusBadge, coverageLabel } from "@/components/ui";
const schema = z.array(
  z.object({
    job_id: z.uuid(),
    case_id: z.uuid(),
    status: z.string(),
    identity_id: z.uuid(),
    bank_id: z.string(),
    created_at: z.string(),
    read_at: z.string().nullable(),
    run_id: z.uuid().nullish(),
    evidence_completeness_status: z.string().nullish(),
    coverage_complete: z.boolean().nullish(),
    coverage_status: z.string().nullish(),
  }),
);
export default function Notifications() {
  const [items, setItems] = useState<z.infer<typeof schema>>([]),
    [error, setError] = useState("");
  useEffect(() => {
    let active = true;
    const load = () =>
      request("notifications", schema)
        .then((data) => {
          if (active) setItems(data);
        })
        .catch((e) => {
          if (active) setError(e.message);
        });
    void load();
    const timer = setInterval(load, 3000);
    return () => {
      active = false;
      clearInterval(timer);
    };
  }, []);
  return (
    <>
      <PageHeader
        title="Notifications"
        text="Investigation updates for your bank."
      />
      <ErrorMessage message={error} />
      <section className="card stack">
        {items.length === 0 && <p>No investigation notifications.</p>}
        {items.map((item) => (
          <div className="split" key={item.job_id}>
            <div>
              <StatusBadge value={item.status} />
              <p>
                {item.created_at} · {item.read_at ? "Read" : "Unread"} ·{" "}
                {coverageLabel(item.coverage_status, item.coverage_complete)}
              </p>
              <Link
                href={`/cases/${item.case_id}/${item.status === "FAILED" ? "investigation" : "report"}`}
              >
                Open investigation
              </Link>
            </div>
            {!item.read_at && (
              <button
                onClick={async () => {
                  try {
                    await request(
                      `notifications/${item.job_id}/read`,
                      z.object({ read: z.boolean() }),
                      "POST",
                    );
                    setItems(await request("notifications", schema));
                  } catch (e) {
                    setError((e as Error).message);
                  }
                }}
              >
                Mark read
              </button>
            )}
          </div>
        ))}
      </section>
    </>
  );
}
