import { test, expect, Page, request } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { randomUUID } from "node:crypto";

test.skip(process.env.MERIDIAN_INTEGRATIONS_E2E !== "1", "Requires the two-bank integration demo");
test.use({ baseURL: "http://127.0.0.1:3002", trace: "off", screenshot: "off", video: "off" });

async function signIn(page: Page, email: string) {
  const credentials = JSON.parse(readFileSync("../.env.demo-employees.json", "utf8"));
  const code = execFileSync("../.venv/bin/python", ["-c", "import json,pyotp,sys; print(pyotp.TOTP(json.load(open('../.env.demo-employees.json'))[sys.argv[1]]['secret']).now())", email], { encoding: "utf8" }).trim();
  await page.goto("/overview");
  await page.getByLabel("Work email").fill(email);
  await page.getByLabel("Password", { exact: true }).fill(credentials[email].password);
  await page.getByLabel("Authenticator code").fill(code);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Overview" })).toBeVisible();
  await page.getByRole("link", { name: "Integrations" }).click();
}

test("Employee credential, mapped connector, partial coverage and cross-bank report denial", async ({ page }) => {
  await signIn(page, "rhea@alder.example");
  await expect(page.getByText("integration@alder.example", { exact: true })).toBeVisible();
  await page.getByLabel("investigate", { exact: true }).check();
  const issuedResponse = page.waitForResponse((response) => response.url().includes("/credentials") && response.request().method() === "POST");
  await page.getByRole("button", { name: "Create credential" }).click();
  const credentialId = (await (await issuedResponse).json()).credential_id;
  await expect(page.getByRole("heading", { name: "Copy new credential" })).toBeVisible();
  const integrationToken = await page.getByLabel("New API credential").inputValue();
  await page.getByRole("button", { name: "Dismiss" }).click();
  await expect(page.getByLabel("New API credential")).toHaveCount(0);
  const machine = await request.newContext({ baseURL: "http://127.0.0.1:8002", extraHTTPHeaders: { Authorization: `Bearer ${integrationToken}` } });
  try {
    const templateResponse = await page.request.get("/api/imports/templates");
    expect(templateResponse.ok()).toBe(true);
    const templates = await templateResponse.json();
    const config = { base_url: "http://127.0.0.1:8911", auth: "bearer", enabled: true, endpoints: Object.fromEntries(["customer", "account", "transaction", "history"].map((capability) => [capability, { path: `/${capability}`, reference_parameter: "number", records_field: "payments", template_id: templates.find((entry: { name: string; kind: string }) => entry.name === `Synthetic bank-a ${capability === "history" ? "transaction" : capability} API`).template_id }])) };
    await page.getByText("Advanced: edit raw connector JSON").click();
    await page.getByLabel("Connector configuration JSON").fill(JSON.stringify(config, null, 2));
    await page.getByLabel("Bank API bearer credential").fill(process.env.MERIDIAN_TEST_A_TOKEN!);
    await page.getByLabel("Confirm saving connector configuration for this bank").check();
    await page.getByRole("button", { name: "Save connector" }).click();
    await expect(page.getByText("Connector saved", { exact: true })).toBeVisible();
    await expect(page.getByLabel("Bank API bearer credential")).toHaveValue("");
    await page.getByRole("combobox", { name: "Endpoint", exact: true }).selectOption("customer");
    await page.getByLabel("Test reference").fill("CUSTOMER-1001");
    await page.getByRole("button", { name: "Test connection" }).click();
    await expect(page.getByText(/Connection successful/)).toBeVisible();
    const ref = `T08-BROWSER-${randomUUID()}`;
    const tx = `TX-PARTIAL-${ref}`;
    const customer = `CUST-${tx}`;
    const result = await machine.post("/v1/alerts", { data: { alert: { external_id: ref, customer_external_id: customer, transaction_external_id: tx, alert_type: "large_transaction", reason: "Browser synthetic alert", raised_at: "2026-06-15T13:00:00Z" }, supporting: [{ kind: "customer", records: [{ external_id: customer, full_name: "Browser synthetic Alder customer", kyc_risk_rating: "LOW" }] }], investigate: true } });
    expect(result.ok()).toBe(true);
    const receipt = await result.json();
    const caseId = receipt.records[0].case_id;
    await expect.poll(async () => (await (await machine.get(`/v1/jobs/${receipt.job_id}`)).json()).status, {timeout: 120000}).toBe("COMPLETED_WITH_MISSING_DATA");
    await page.goto(`/cases/${caseId}/report`);
    await page.getByRole("button", { name: "Fetch Report" }).click();
    await expect(page.getByRole("heading", { name: "Data availability and coverage" })).toBeVisible();
    await expect(page.getByText(/Confirmed coverage: 66\.7%/)).toBeVisible();
    await expect(page.getByText(/90-day history coverage is partial/).first()).toBeVisible();
    await page.getByRole("link", { name: "Integrations" }).click();
    await expect(page.getByText("INTEGRATION SUBMITTED", { exact: true }).first()).toBeVisible();
    const creds = await (await page.request.get("/api/integrations/credentials")).json();
    const active = creds.find((entry: { credential_id: string }) => entry.credential_id === credentialId);
    await page.getByText(active.credential_id, { exact: true }).locator("../..").getByRole("button", { name: "Revoke", exact: true }).click();
    await page.getByRole("button", { name: "Confirm revoke", exact: true }).click();
    await expect(page.getByText("Credential revoked", { exact: true })).toBeVisible();
    expect((await machine.get(`/v1/alerts/${ref}`)).status()).toBe(401);
    await page.getByRole("button", { name: "Sign out" }).click();
    await signIn(page, "mila@birch.example");
    await expect(page.getByText("integration@birch.example", { exact: true })).toBeVisible();
    await expect(page.getByText("integration@alder.example", { exact: true })).toHaveCount(0);
    expect((await page.request.get(`/api/cases/${caseId}/report`)).status()).toBe(404);
    await page.setViewportSize({ width: 375, height: 812 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  } finally {
    try {
      const listed = await page.request.get("/api/integrations/credentials");
      if (listed.ok()) {
        const active = (await listed.json()).find((entry: { credential_id: string; revoked_at: string | null }) => entry.credential_id === credentialId && !entry.revoked_at);
        if (active) await page.request.post(`/api/integrations/${active.identity_id}/credentials/${credentialId}/revoke`, { headers: { Origin: "http://127.0.0.1:3002" }, data: {} });
      }
    } finally { await machine.dispose(); }
  }
});
