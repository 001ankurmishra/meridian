import { test, expect, Page } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";

test.skip(process.env.MERIDIAN_INTAKE_E2E !== "1", "Requires the guarded two-bank intake demo");
test.use({ baseURL: "http://127.0.0.1:3002" });

async function signIn(page: Page, email: string) {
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
  await page.getByRole("link", { name: "Data imports" }).click();
}

async function preview(page: Page, file: string | { name: string; mimeType: string; buffer: Buffer }) {
  await page.getByLabel("CSV or Excel (.xlsx) file").setInputFiles(file);
  await page.getByRole("button", { name: "Preview file" }).click();
  await expect(page.getByRole("heading", { name: "Source preview" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Review field mappings" })).toBeVisible();
}

async function confirm(page: Page) {
  await page.getByRole("button", { name: "Validate mapped records" }).click();
  await expect(page.getByRole("heading", { name: "Validation results" })).toBeVisible();
  await page.getByRole("button", { name: "Confirm import and save mapping" }).click();
  await expect(page.getByRole("heading", { name: "Import complete" })).toBeVisible();
}

test("CSV and XLSX import, manual mapping, template reuse, changed schema and cross-bank cases", async ({ page }) => {
  await signIn(page, "rhea@alder.example");
  await preview(page, "../samples/intake/alder/customers.csv");
  await expect(page.getByText("Approved template", { exact: true })).toBeVisible();
  await page.getByLabel("Map full_name").selectOption("");
  await page.getByLabel("Map full_name").selectOption("display_label");
  await page.getByLabel("Mapping name").fill("Browser customer correction");
  await confirm(page);
  await expect(page.getByText(/date_of_birth/).first()).toBeVisible();
  const history = page.getByRole("button", { name: /customers\.csv · customer/ }).first();
  await history.click();
  await expect(page.getByText("CUSTOMER-2001", { exact: true }).last()).toBeVisible();
  await history.click();
  await preview(page, "../samples/intake/alder/customers.csv");
  await expect(page.getByText("Approved template", { exact: true })).toBeVisible();
  await expect(page.getByLabel("Map full_name")).toHaveValue("display_label");
  await page.getByRole("button", { name: "Abandon upload" }).click();
  await expect(page.getByText("Staged upload abandoned and cleared.")).toBeVisible();

  const csv = readFileSync("../samples/intake/alder/alerts.csv", "utf8").trim().split(/\r?\n/);
  const changed = csv.map((line, i) => line + (i ? ",Browser review" : ",browser_extra")).join("\n");
  await preview(page, { name: "alerts-browser.csv", mimeType: "text/csv", buffer: Buffer.from(changed) });
  // A fresh schema prompts a review. Subsequent executions reuse the saved version.
  await expect(page.getByText(/Unmapped source columns:.*browser_extra/)).toBeVisible();
  await confirm(page);
  const alderRow = page.getByRole("row").filter({ hasText: "ALERT-2001" }).last();
  const alderLink = alderRow.getByRole("link", { name: "Open investigation" });
  const alderPath = (await alderLink.getAttribute("href"))!;
  await alderLink.click();
  await expect(page.getByRole("heading", { name: "Imported source records" })).toBeVisible();
  await expect.poll(async () => (await (await page.request.get(`/api/cases/${new URL(page.url()).pathname.split("/")[2]}/jobs`)).json())[0]?.status, {timeout:120000}).toMatch(/COMPLETED/);
  await page.getByRole("link", { name: "Open report" }).click();
  await page.getByRole("button", { name: "Fetch Report" }).click();
  await expect(page.getByRole("heading", { name: "Alder Imported Customer" })).toBeVisible();
  await page.getByRole("button", { name: "Sign out" }).click();

  await signIn(page, "mila@birch.example");
  await preview(page, "../samples/intake/birch/alerts.xlsx");
  await expect(page.getByText("Approved template", { exact: true })).toBeVisible();
  await confirm(page);
  const birchRow = page.getByRole("row").filter({ hasText: "ALERT-2001" }).last();
  const birchLink = birchRow.getByRole("link", { name: "Open investigation" });
  expect(await birchLink.getAttribute("href")).not.toBe(alderPath);
  await birchLink.click();
  await expect(page.getByRole("heading", { name: "Imported source records" })).toBeVisible();
  await expect.poll(async () => (await (await page.request.get(`/api/cases/${new URL(page.url()).pathname.split("/")[2]}/jobs`)).json())[0]?.status, {timeout:120000}).toMatch(/COMPLETED/);
  await page.getByRole("link", { name: "Open report" }).click();
  await page.getByRole("button", { name: "Fetch Report" }).click();
  await expect(page.getByRole("heading", { name: "Birch Imported Customer" })).toBeVisible();
  const foreignCase = alderPath.split("/")[2];
  expect((await page.request.get("/api/imports/case/" + foreignCase)).status()).toBe(404);
  expect((await page.request.get("/api/cases/" + foreignCase + "/report")).status()).toBe(404);
  await page.setViewportSize({ width: 375, height: 812 });
  await page.goto("/imports");
  await expect(page.getByRole("heading", { name: "Data imports" })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
});
