"use client";
import { useEffect, useState } from "react";
import { z } from "zod";
import { identity, request } from "@/lib/client";
import { PageHeader, ErrorMessage, Loading, Alert } from "@/components/ui";

const identities = z.array(z.object({ identity_id: z.uuid(), identity: z.string(), is_active: z.boolean() }));
const credentials = z.array(z.object({ credential_id: z.uuid(), identity_id: z.uuid(), scopes: z.string().array(), created_by: z.uuid(), created_at: z.string(), expires_at: z.string(), revoked_at: z.string().nullable(), last_used_at: z.string().nullable().optional(), label: z.string().nullable().optional() }));
const issued = z.object({ credential_id: z.uuid(), token: z.string(), scopes: z.string().array(), expires_at: z.string(), label: z.string().nullable().optional() });
const activities = z.array(z.object({ actor_id: z.string(), action: z.string(), occurred_at: z.string() }));
const templates = z.array(z.object({ template_id: z.uuid(), name: z.string(), kind: z.string() }));
const settings = z.object({ configuration: z.record(z.string(), z.unknown()), has_secret: z.boolean() }).nullable();
const defaultConfig = { base_url: "", enabled: true, auth: "bearer", endpoints: { transaction: { path: "/transaction", reference_parameter: "reference", records_field: "records" }, history: { path: "/history", reference_parameter: "reference", records_field: "records" } } };

export default function Integrations() {
  const [permissions, setPermissions] = useState<string[]>([]);
  const canCredentials = permissions.includes("manage_credentials");
  const canConnectors = permissions.includes("manage_connectors");
  const [items, setItems] = useState<z.infer<typeof identities>>();
  const [keys, setKeys] = useState<z.infer<typeof credentials>>([]);
  const [history, setHistory] = useState<z.infer<typeof activities>>([]);
  const [mappingList, setMappingList] = useState<z.infer<typeof templates>>([]);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [secret, setSecret] = useState("");
  const [token, setToken] = useState("");
  const [lifetime, setLifetime] = useState(30);
  const [scope, setScope] = useState(["submit", "read"]);
  const [config, setConfig] = useState(JSON.stringify(defaultConfig, null, 2));
  const [mapping, setMapping] = useState(JSON.stringify({ name: "Bank alert API", kind: "alert", headers: ["ref", "customer", "transaction", "type", "reason", "date"], mapping: { external_id: "ref", customer_external_id: "customer", transaction_external_id: "transaction", alert_type: "type", reason: "reason", raised_at: "date" } }, null, 2));
  const [reference, setReference] = useState("");
  const [mappingEndpoint, setMappingEndpoint] = useState("transaction");
  const [selectedTemplate, setSelectedTemplate] = useState("");
  const [capability, setCapability] = useState("transaction");
  async function refresh() {
    const [a, b, c, d] = await Promise.all([request("integrations", identities), request("integrations/credentials", credentials), request("integrations/activity", activities), request("imports/templates", templates)]);
    setItems(a); setKeys(b); setHistory(c); setMappingList(d);
  }
  useEffect(() => {
    request("me", identity).then(user => setPermissions(user.entitlements ?? [])).catch(e => setError(e.message));
    Promise.resolve().then(refresh).catch((e) => setError(e.message));
    request("integrations/connector", settings).then((value) => { if (value) setConfig(JSON.stringify(value.configuration, null, 2)); }).catch((e) => setError(e.message));
  }, []);
  async function action(fn: () => Promise<void>) {
    setError(""); setMessage(""); setToken("");
    try { await fn(); await refresh(); } catch (e) { setError(e instanceof SyntaxError ? "Enter valid JSON." : (e as Error).message); }
  }
  async function issue(identity: string, credential?: string) {
    await action(async () => {
      const result = await request(`integrations/${identity}/credentials${credential ? `/${credential}/rotate` : ""}`, issued, "POST", { scopes: scope, lifetime_days: lifetime });
      setToken(result.token);
    });
  }
  return <>
    <PageHeader title="Bank integrations" text="Configure API access and supporting-data retrieval for your bank." />
    <ErrorMessage message={error} />
    {message && <Alert>{message}</Alert>}
    {token && <section className="card stack"><h2>Copy new credential</h2><Alert tone="warning">This credential is shown once. Store it securely before dismissing.</Alert><input readOnly aria-label="New API credential" value={token} /><button onClick={() => setToken("")}>Dismiss</button></section>}
    <section className="card stack"><h2>Integration credentials</h2>{!canCredentials && <Alert>Credential changes require bank-approved administrative permission.</Alert>}<label>Credential lifetime (days)<input type="number" min={1} max={90} value={lifetime} onChange={e => setLifetime(Number(e.target.value))} /></label>
      {!items && !error && <Loading>Loading bank integration settings…</Loading>}
      <div className="line">{["submit", "read", "investigate"].map((s) => <label key={s}><input type="checkbox" checked={scope.includes(s)} onChange={(e) => setScope(e.target.checked ? [...scope, s] : scope.filter((v) => v !== s))} /> {s}</label>)}</div>
      {items?.map((item) => <div key={item.identity_id} className="stack"><div className="split"><strong>{item.identity}</strong><button disabled={!canCredentials || !item.is_active || !scope.length || lifetime < 1 || lifetime > 90} onClick={() => issue(item.identity_id)}>Create credential</button></div>
        {keys.filter((k) => k.identity_id === item.identity_id).map((key) => <div key={key.credential_id} className="split"><div><code>{key.credential_id}</code>{key.label ? <> · <strong>{key.label}</strong></> : null}<p>{key.scopes.join(", ")} · {key.revoked_at ? "Revoked" : Date.parse(key.expires_at) <= Date.now() ? "Expired" : "Active"} · Expires {new Date(key.expires_at).toLocaleDateString()}{key.last_used_at ? ` · Last used ${new Date(key.last_used_at).toLocaleString()}` : " · Never used"}</p></div>{!key.revoked_at && <div className="line"><button disabled={!canCredentials || !scope.length || lifetime < 1 || lifetime > 90} onClick={() => issue(item.identity_id, key.credential_id)}>Rotate</button><button disabled={!canCredentials} onClick={() => action(async () => { await request(`integrations/${item.identity_id}/credentials/${key.credential_id}/revoke`, z.object({ revoked: z.boolean() }), "POST", {}); setMessage("Credential revoked"); })}>Revoke</button></div>}</div>)}
      </div>)}
    </section>
    <section className="card stack"><h2>Approved API mappings</h2><p>Confirm field names and their canonical destinations. Templates are bank-local and versioned.</p>
      <label>Mapping JSON<textarea rows={12} value={mapping} onChange={(e) => setMapping(e.target.value)} /></label>
      <button disabled={!canConnectors} onClick={() => action(async () => { await request("integrations/templates", z.object({ template_id: z.uuid() }), "POST", JSON.parse(mapping)); setMessage("Mapping approved"); })}>Approve mapping</button>
      {mappingList.map((item) => <div key={item.template_id}><strong>{item.name} · {item.kind}</strong><br/><code>{item.template_id}</code></div>)}
    </section>
    <section className="card stack"><h2>Bank data connector</h2><p>Choose an approved base URL and endpoint paths. Set template_id for each mapped response.</p>
      <label>Connector configuration JSON<textarea rows={18} value={config} onChange={(e) => setConfig(e.target.value)} /></label>
      <div className="line"><label>Mapping endpoint<select value={mappingEndpoint} onChange={(e) => { setMappingEndpoint(e.target.value); setSelectedTemplate(""); }}>{["customer", "account", "transaction", "history", "counterparty"].map((v) => <option key={v}>{v}</option>)}</select></label>
        <label>Approved response mapping<select value={selectedTemplate} onChange={(e) => setSelectedTemplate(e.target.value)}><option value="">Canonical JSON</option>{mappingList.filter((t) => t.kind === (mappingEndpoint === "history" ? "transaction" : mappingEndpoint === "counterparty" ? "customer" : mappingEndpoint)).map((t) => <option key={t.template_id} value={t.template_id}>{t.name}</option>)}</select></label>
        <button onClick={() => { try { const next = JSON.parse(config); if (!next.endpoints?.[mappingEndpoint]) { setError("Define that endpoint before selecting a mapping."); return; } next.endpoints[mappingEndpoint].template_id = selectedTemplate || null; setConfig(JSON.stringify(next, null, 2)); setError(""); } catch { setError("Enter valid connector JSON."); } }}>Apply mapping</button></div>
      <label>Bank API bearer credential<input type="password" value={secret} autoComplete="new-password" onChange={(e) => setSecret(e.target.value)} /></label>
      <button disabled={!canConnectors} onClick={() => action(async () => { await request("integrations/connector", z.object({ saved: z.boolean() }), "POST", { configuration: JSON.parse(config), secret: secret || null }); setSecret(""); setMessage("Connector saved"); })}>Save connector</button>
      <div className="line"><label>Endpoint<select value={capability} onChange={(e) => setCapability(e.target.value)}>{["customer", "account", "transaction", "history", "counterparty"].map((v) => <option key={v}>{v}</option>)}</select></label><label>Test reference<input value={reference} onChange={(e) => setReference(e.target.value)} /></label><button disabled={!canConnectors || !reference} onClick={() => action(async () => { const result = await request("integrations/connector/test", z.object({ connected: z.boolean(), transport_ok: z.boolean().optional(), contract_valid: z.boolean().optional(), contract_reason: z.string().nullable().optional(), records: z.number().optional(), partial: z.boolean().optional(), reason: z.string().optional() }), "POST", { capability, reference }); const transportLabel = result.transport_ok === false ? "Transport failed" : "Transport OK"; const contractLabel = result.contract_valid === true ? "Contract valid" : result.contract_valid === false ? `Contract invalid${result.contract_reason ? `: ${result.contract_reason}` : ""}` : ""; const partialNote = result.partial ? " · Partial page returned" : ""; setMessage(result.connected ? `Connection successful · ${transportLabel} · ${contractLabel} · ${result.records ?? 0} records${partialNote}` : result.transport_ok === true ? `${transportLabel} · ${contractLabel}${partialNote}` : `${transportLabel}: ${result.reason ?? "Connection failed"}`); })}>Test connection</button></div>
    </section>
    <section className="card stack"><h2>Integration activity</h2>{history.length ? history.map((event, index) => <div className="split" key={index}><div><strong>{event.action.replaceAll("_", " ")}</strong><br/><code>{event.actor_id}</code></div><span>{event.occurred_at}</span></div>) : <p>No recorded activity.</p>}</section>
  </>;
}
