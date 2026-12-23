"use client";
import { useEffect, useState } from "react";
import { z } from "zod";
import { identity, request } from "@/lib/client";
import { PageHeader, Field, ErrorMessage, Alert } from "@/components/ui";
const parameters = z.object({
  enabled_checks: z.array(z.string()),
  history_days: z.number(),
  velocity_hours: z.number(),
  minimum_history_transactions: z.number(),
  graph_hops: z.number(),
  relationship_hops: z.number(),
  policy_top_k: z.number(),
  policy_categories: z.array(z.string()),
  watchlist_name: z.string(),
  watchlist_version: z.string(),
});
const config = z.object({
  configuration_id: z.uuid(),
  version: z.number(),
  active: z.boolean(),
  created_at: z.string(),
  employee_id: z.uuid().nullable(),
  parameters,
});
const settings = z.object({
  active: config,
  checks: z.array(z.string()),
  history: z.array(config.extend({ parameters: z.unknown() })),
});
const policies = z.array(
  z.object({
    document_id: z.uuid(),
    title: z.string(),
    version: z.string(),
    category: z.string(),
    source_url_or_ref: z.string().nullable(),
    active: z.boolean(),
  }),
);
const numeric = [
  {
    key: "history_days",
    label: "Transaction history (days)",
    min: 1,
    max: 365,
  },
  { key: "velocity_hours", label: "Velocity window (hours)", min: 1, max: 168 },
  {
    key: "minimum_history_transactions",
    label: "Minimum history transactions",
    min: 1,
    max: 100,
  },
  { key: "graph_hops", label: "Graph traversal depth", min: 1, max: 5 },
  {
    key: "relationship_hops",
    label: "Relationship cycle and chain depth",
    min: 2,
    max: 5,
  },
  { key: "policy_top_k", label: "Retrieved policy passages", min: 1, max: 10 },
] as const;
export default function SettingsPage() {
  const [permissions, setPermissions] = useState<string[]>([]);
  const canRules = permissions.includes("manage_rules");
  const canPolicies = permissions.includes("manage_policies");
  const [data, setData] = useState<z.infer<typeof settings>>();
  const [draft, setDraft] = useState<z.infer<typeof parameters>>();
  const [docs, setDocs] = useState<z.infer<typeof policies>>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [confirmed, setConfirmed] = useState(false);
  const [message, setMessage] = useState("");
  useEffect(() => {
    request("me", identity).then(user => setPermissions(user.entitlements ?? [])).catch(e => setError(e.message));
    request("settings", settings)
      .then((d) => {
        setData(d);
        setDraft(d.active.parameters);
      })
      .catch((e) => setError(e.message));
    request("settings/policies", policies)
      .then(setDocs)
      .catch((e) => setError(e.message));
  }, []);
  return (
    <>
      <PageHeader
        title="Investigation settings"
        text="Manage your bank’s investigation checks and approved synthetic policies."
      />
      <ErrorMessage message={error} />
      {(!canRules || !canPolicies) && <Alert>Configuration and policy changes require bank-approved administrative permissions.</Alert>}
      {message && <Alert tone="success">{message}</Alert>}
      {data && draft && (
        <section className="card stack">
          <h2>Active configuration · Version {data.active.version}</h2>
          <form
            className="stack"
            onSubmit={async (e) => {
              e.preventDefault();
              if (!confirmed || !canRules) return;
              setBusy(true);
              setError("");
              try {
                await request("settings", config, "POST", {
                  ...draft,
                  policy_categories: draft.policy_categories
                    .map((c) => c.trim())
                    .filter(Boolean),
                });
                const result = await request("settings", settings);
                setData(result);
                setDraft(result.active.parameters);
                setConfirmed(false);
                setMessage("New configuration activated.");
              } catch (e) {
                setError((e as Error).message);
              } finally {
                setBusy(false);
              }
            }}
          >
            <h3>Enabled investigation checks</h3>
            {data.checks.map((check) => (
              <label key={check}>
                <input
                  type="checkbox"
                  checked={draft.enabled_checks.includes(check)}
                  onChange={(e) =>
                    setDraft({
                      ...draft,
                      enabled_checks: e.target.checked
                        ? [...draft.enabled_checks, check]
                        : draft.enabled_checks.filter((c) => c !== check),
                    })
                  }
                />{" "}
                {check}
              </label>
            ))}
            {numeric.map((field) => (
              <Field key={field.key} label={field.label}>
                <input
                  type="number"
                  required
                  min={field.min}
                  max={field.max}
                  value={draft[field.key]}
                  onChange={(e) =>
                    setDraft({ ...draft, [field.key]: Number(e.target.value) })
                  }
                />
              </Field>
            ))}
            <Field label="Policy categories (comma separated)">
              <input
                value={draft.policy_categories.join(",")}
                onChange={(e) =>
                  setDraft({
                    ...draft,
                    policy_categories: e.target.value.split(","),
                  })
                }
              />
            </Field>
            <Field label="Watchlist source">
              <input
                value={draft.watchlist_name}
                onChange={(e) =>
                  setDraft({ ...draft, watchlist_name: e.target.value })
                }
              />
            </Field>
            <Field label="Watchlist version">
              <input
                value={draft.watchlist_version}
                onChange={(e) =>
                  setDraft({ ...draft, watchlist_version: e.target.value })
                }
              />
            </Field>
            <label>
              <input
                type="checkbox"
                checked={confirmed}
                onChange={(e) => setConfirmed(e.target.checked)}
              />{" "}
              Confirm activation for subsequent investigations
            </label>
            <button className="primary" disabled={busy || !confirmed || !canRules}>
              Activate new version
            </button>
          </form>
          <h3>Configuration history</h3>
          {data.history.map((v) => (
            <details key={v.configuration_id}>
              <summary>
                Version {v.version} · {v.active ? "Active" : "Inactive"} ·{" "}
                {v.created_at}
              </summary>
              <pre>{JSON.stringify(v.parameters, null, 2)}</pre>
            </details>
          ))}
        </section>
      )}
      <section className="card stack">
        <h2 id="policies">Policy documents</h2>
        {docs.map((doc) => (
          <div className="split" key={doc.document_id}>
            <div>
              <strong>
                {doc.title} · {doc.version}
              </strong>
              <p>
                {doc.category} · {doc.source_url_or_ref} ·{" "}
                {doc.active ? "Active" : "Inactive"}
              </p>
            </div>
            <button
              disabled={busy || !canPolicies}
              onClick={async () => {
                setBusy(true);
                try {
                  await request(
                    `settings/policies/${doc.document_id}`,
                    z.object({ active: z.boolean() }),
                    "POST",
                    { active: !doc.active },
                  );
                  setDocs(await request("settings/policies", policies));
                } catch (e) {
                  setError((e as Error).message);
                } finally {
                  setBusy(false);
                }
              }}
            >
              {doc.active ? "Deactivate" : "Activate"}
            </button>
          </div>
        ))}
        <form
          className="stack"
          onSubmit={async (e) => {
            e.preventDefault();
            const form = e.currentTarget;
            const values = new FormData(form);
            setBusy(true);
            setError("");
            try {
              const file = values.get("file") as File;
              if (file.size > 100000)
                throw new Error("Policy file exceeds 100 KB");
              await request(
                "settings/policies",
                z.object({ document_id: z.uuid(), version: z.string() }),
                "POST",
                {
                  title: values.get("title"),
                  category: values.get("category"),
                  source: values.get("source"),
                  content: await file.text(),
                  synthetic: true,
                },
              );
              setDocs(await request("settings/policies", policies));
              form.reset();
              setMessage("Policy uploaded and activated.");
            } catch (e) {
              setError((e as Error).message);
            } finally {
              setBusy(false);
            }
          }}
        >
          <h3>Upload policy version</h3>
          <Field label="Policy title">
            <input name="title" required />
          </Field>
          <Field label="Category">
            <input name="category" required />
          </Field>
          <Field label="Source reference">
            <input name="source" required />
          </Field>
          <Field label="Synthetic policy text file">
            <input
              name="file"
              type="file"
              accept=".txt,.md,text/plain,text/markdown"
              required
            />
          </Field>
          <label>
            <input type="checkbox" required /> I confirm this is synthetic
            internal policy material
          </label>
          <button className="primary" disabled={busy || !canPolicies}>
            Upload and activate policy
          </button>
        </form>
      </section>
    </>
  );
}
