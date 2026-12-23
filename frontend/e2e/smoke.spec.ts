import { test, expect } from "@playwright/test";
import { login, createCase, contracts, api, auth } from "./helpers";
test("test_ui_smoke_startup", async ({ page }) => {
  await page.goto("/");
  await expect(
    page.getByRole("heading", { name: "Sign in to Meridian" }),
  ).toBeVisible();
});
test("test_guided_demo_creates_investigates_and_opens_report", async ({
  page,
}) => {
  await login(page);
  let drafts = 0;
  page.on("request", (r) => {
    if (r.url().endsWith("/copilot-draft")) drafts++;
  });
  await page.getByText("Create case and investigate").click();
  await expect(
    page.getByRole("button", { name: "Generate draft" }),
  ).toBeVisible({ timeout: 120000 });
  expect(drafts).toBe(0);
  const id = new URL(page.url()).searchParams.get("caseId")!;
  const data = await contracts(page, id);
  await page.getByRole("button", { name: "Generate draft" }).click();
  await expect(page).toHaveURL("/cases/" + id + "/report");
  await expect(page.getByText("Offline deterministic mock")).toBeVisible();
  await expect(
    page.getByText(data.report.customer_name, { exact: true }),
  ).toBeVisible();
  await expect(
    page.getByText("Customer KYC rating (source data)"),
  ).toBeVisible();
  expect(drafts).toBe(1);
  await page.getByRole("link", { name: "Audit Trail" }).click();
  await page.getByRole("button", { name: "Fetch Audit Trail" }).click();
  await expect(page.getByText("Case status")).toBeVisible();
  await page.getByRole("link", { name: "Report", exact: true }).click();
  await expect(page.getByText("Offline deterministic mock")).toBeVisible();
  expect(drafts).toBe(1);
});
test("test_ui_smoke_auth_boundary", async ({ page }) => {
  const id = await createCase(page, false);
  await login(page, "colleague");
  await page.goto("/cases/" + id + "/decision");
  await expect(page.getByText("Review summary unavailable")).toBeVisible();
  await page.getByRole("combobox").selectOption("APPROVE");
  await page.getByText("Submit Decision").click();
  await page.getByText("Confirm decision").click();
  await expect(page.locator("form [role=alert]")).toContainText("422");
  const audit = await (
    await page.request.get(api + "/" + id + "/audit-trail", { headers: auth() })
  ).json();
  expect(audit.case_status).toBe("OPEN");
  expect(audit.audit_events.map((event: {action: string}) => event.action)).toEqual(["CASE_CREATED"]);
});
