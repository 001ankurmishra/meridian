import { test, expect, Page } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";

const enabled = process.env.MERIDIAN_BANKS_E2E === "1";
test.skip(!enabled, "Run against the disposable bank-routed demo");
test.use({ baseURL: "http://127.0.0.1:3001" });

async function passwordSignIn(page: Page, email: string) {
  const credentials = JSON.parse(readFileSync("../.env.demo-employees.json", "utf8"));
  const code = execFileSync("../.venv/bin/python", ["-c",
    "import json,pyotp,sys; print(pyotp.TOTP(json.load(open('../.env.demo-employees.json'))[sys.argv[1]]['secret']).now())",
    email], { encoding: "utf8" }).trim();
  await page.goto("/overview");
  await page.getByLabel("Work email").fill(email);
  await page.getByLabel("Password", { exact: true }).fill(credentials[email].password);
  await page.getByLabel("Authenticator code").fill(code);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Overview" })).toBeVisible();
}

test("password MFA, shared report download, bank SSO and cross-bank denial", async ({ page }) => {
  await passwordSignIn(page, "rhea@alder.example");
  await expect(page.locator("aside").first()).toContainText("Alder Harbor Bank");
  await page.getByRole("button", { name: "Create case and investigate" }).click();
  await expect(page.getByRole("link", { name: "Open report" })).toBeVisible({ timeout: 120000 });
  const caseId = new URL(page.url()).searchParams.get("caseId")!;
  expect(caseId).toBeTruthy();
  await page.getByRole("link", { name: "Open report" }).click();
  await expect(page.getByRole("heading", { name: "Alder Synthetic Customer" })).toBeVisible();
  const download = page.waitForEvent("download");
  await page.getByRole("button", { name: "Download report" }).click();
  const exported = await download;
  expect(exported.suggestedFilename()).toContain(caseId);
  const payload = JSON.parse(readFileSync((await exported.path())!, "utf8"));
  expect(payload.case_id).toBe(caseId);
  expect(payload.customer_name).toBe("Alder Synthetic Customer");
  expect(payload.findings.length).toBeGreaterThan(0);
  expect(payload.evidence.length).toBeGreaterThan(0);
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page.getByLabel("Work email")).toBeVisible();
  expect((await page.request.get("/api/me")).status()).toBe(401);

  await passwordSignIn(page, "samir@alder.example");
  await page.goto("/cases/" + caseId + "/report");
  await page.getByRole("button", { name: "Fetch Report" }).click();
  await expect(page.getByRole("heading", { name: "Alder Synthetic Customer" })).toBeVisible();
  await page.getByRole("link", { name: "Integrations" }).click();
  await expect(page.getByText("integration@alder.example")).toBeVisible();
  await expect(page.getByText("integration@birch.example")).toHaveCount(0);
  await page.getByRole("button", { name: "Sign out" }).click();

  await page.getByLabel("Bank SSO").selectOption("bank-b");
  await page.getByRole("button", { name: "Sign in with bank SSO" }).click();
  await expect(page.getByRole("heading", { name: "Overview" })).toBeVisible();
  await expect(page.locator("aside").first()).toContainText("Birch Valley Bank");
  const me = await page.request.get("/api/me", { headers: { "X-Bank-ID": "bank-a" } });
  expect((await me.json()).bank_id).toBe("bank-b");
  await page.goto("/cases/" + caseId + "/report");
  await page.getByRole("button", { name: "Fetch Report" }).click();
  await expect(page.getByText(/HTTP 404/)).toBeVisible();
  await expect(page.getByRole("heading", { name: "Alder Synthetic Customer" })).toHaveCount(0);
});
