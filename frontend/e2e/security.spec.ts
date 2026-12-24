import { readFileSync, readdirSync } from "node:fs";
import { test, expect } from "@playwright/test";
import { login, origin, auth, createCase } from "./helpers";
test("session boundary, sign out, no bearer outside entry", async ({
  page,
  context,
}) => {
  const token = process.env.investigator!;
  let exposed = false;
  page.on("console", (msg) => {
    if (msg.text().includes(token)) exposed = true;
  });
  page.on("request", (r) => {
    if (
      !r.url().startsWith(origin + "/") ||
      r.url().includes(token) ||
      r.postData()?.includes(token)
    )
      exposed = true;
  });
  for (const headers of [
    auth(),
    { ...auth(), Origin: "https://other.invalid" },
  ]) {
    expect(
      (await page.request.post("/api/session", { headers })).status(),
    ).toBe(403);
  }
  await login(page);
  for (const file of readdirSync(".next/static", {
    recursive: true,
    encoding: "utf8",
  })) {
    if (!file.endsWith(".js")) continue;
    const content = readFileSync(".next/static/" + file, "utf8");
    expect(
      [
        token,
        "MERIDIAN_SESSION_KEY",
        "LLM_API_KEY",
        "MERIDIAN_API_BASE_URL",
      ].some((s) => content.includes(s)),
    ).toBe(false);
  }
  const [cookie] = await context.cookies();
  expect(
    cookie.httpOnly &&
      cookie.sameSite === "Strict" &&
      cookie.path === "/api" &&
      !cookie.value.includes(token),
  ).toBe(true);
  const storage = await page.evaluate(
    () =>
      document.cookie +
      JSON.stringify(localStorage) +
      JSON.stringify(sessionStorage),
  );
  expect(
    [token, cookie.value, "meridian-session"].some((key) =>
      storage.includes(key),
    ),
  ).toBe(false);
  expect(
    (await page.request.get("/api/me")).headers()["cache-control"],
  ).toContain("no-store");
  expect((await page.content()).includes(token)).toBe(false);
  expect(
    (
      await page.request.post("/api/cases", {
        headers: { Origin: "https://other.invalid" },
      })
    ).status(),
  ).toBe(403);
  for (const path of [
    "/api/me?target=x",
    "/api/health",
    "/api/cases",
    "/api/cases/bad/report",
    "/api/other",
  ])
    expect((await page.request.get(path)).status()).toBe(404);
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page.getByLabel("Login token")).toBeVisible();
  expect((await page.request.get("/api/me")).status()).toBe(401);
  expect(exposed).toBe(false);
});
test("timeout keeps write outcome uncertain, no replay", async ({ page }) => {
  await login(page);
  let calls = 0;
  await page.route("**/api/cases", (route) => {
    calls++;
    return route.fulfill({
      status: 504,
      json: { network: true },
      headers: { "X-Request-ID": "synthetic-timeout" },
    });
  });
  await page.getByText("Create case and investigate").click();
  await expect(
    page.getByText(/A submitted operation may still finish/),
  ).toContainText("Create seeded case");
  await expect(
    page.getByText(/Check the audit trail before retrying/),
  ).toContainText("synthetic-timeout");
  expect(calls).toBe(1);
});
test("case isolation, failed retry, already investigated and generic 422", async ({
  page,
}) => {
  await login(page);
  const first = await createCase(page, false),
    second = await createCase(page);
  await page.goto("/cases/" + first + "/investigation");
  await page.route(
    "**/api/cases/" + first + "/investigate",
    (r) => r.fulfill({ json: { status: "FAILED" } }),
    { times: 1 },
  );
  await page.getByRole("button", { name: "Investigate", exact: true }).click();
  await expect(page.getByText("Retry investigation")).toBeEnabled();
  await page.getByLabel("Search by case ID or customer name").fill(second);
  await page.getByLabel("Search by case ID or customer name").press("Enter");
  await page.waitForURL("**/" + second + "/investigation");
  await expect(page.getByText("Retry investigation")).toHaveCount(0);
  const button = page.getByRole("button", { name: "Investigate", exact: true });
  await page.route(
    "**/api/cases/" + second + "/investigate",
    (r) => r.fulfill({ status: 422, json: {} }),
    { times: 1 },
  );
  await button.click();
  await expect(page.getByText(/Check the supplied values/)).toBeVisible();
  await expect(button).toBeEnabled();
  await button.click();
  await expect(page.getByText(/Already investigated —/)).toBeVisible();
  await expect(button).toBeDisabled();
});
test("test_decision_form_403_maps_to_clear_message", async ({ page }) => {
  const id = await createCase(page);
  await login(page, "colleague");
  await page.goto("/cases/" + id + "/decision");
  await page.route("**/api/cases/**/decision", (r) => r.fulfill({ status: 403, json: {}, headers: { "X-Request-ID": "test-denied" } }));
  await page.getByRole("combobox").selectOption("APPROVE");
  await page.getByText("Submit Decision").click();
  await page.getByText("Confirm decision").click();
  await expect(page.locator("form [role=alert]")).toContainText(
    "HTTP 403 · You are not authorized for this action. Request ID:",
  );
});
test("test_decision_form_me_401_blocks_form", async ({ page }) => {
  await login(page);
  await page.route("**/api/me", (r) =>
    r.fulfill({
      status: 401,
      headers: { "X-Request-ID": "expired-id" },
      json: {},
    }),
  );
  await page.goto("/cases/" + crypto.randomUUID() + "/decision");
  await expect(page.getByLabel("Login token")).toBeVisible();
  await expect(page.getByText(/expired-id/)).toBeVisible();
  await expect(page.getByRole("combobox")).toHaveCount(0);
});
test("test_session_progress_reflects_only_performed_actions", async ({
  page,
}) => {
  const id = await createCase(page);
  await login(page);
  await page.goto("/cases/" + id + "/investigation");
  await page.getByText("Load agent runs").click();
  await expect(page.getByRole("table")).toBeVisible();
  await expect(page.locator(".steps .done")).toHaveCount(0);
  await page.getByRole("link", { name: "Report", exact: true }).click();
  await page.getByRole("button", { name: "Fetch Report" }).click();
  await expect(page.locator(".steps .done")).toHaveText("Report Fetched");
  await page.getByRole("link", { name: "Audit Trail" }).click();
  await page.getByRole("button", { name: "Fetch Audit Trail" }).click();
  await expect(page.locator(".steps .done")).toHaveText([
    "Report Fetched",
    "Audit Viewed",
  ]);
  await page
    .getByLabel("Search by case ID or customer name")
    .fill(crypto.randomUUID());
  await page.getByLabel("Search by case ID or customer name").press("Enter");
  await expect(page.locator(".steps .done")).toHaveCount(0);
});
test("test_investigate_disables_button_and_isolates_per_case", async ({
  page,
}) => {
  const id = await createCase(page, false);
  await login(page);
  await page.goto("/cases/" + id + "/investigation");
  const button = page.getByRole("button", { name: "Investigate", exact: true });
  await button.click();
  await expect(
    page.getByText("Investigation complete. Human review is required."),
  ).toBeVisible({ timeout: 120000 });
  await expect(button).toBeDisabled();
  await page
    .getByLabel("Search by case ID or customer name")
    .fill(crypto.randomUUID());
  await page.getByLabel("Search by case ID or customer name").press("Enter");
  await expect(button).toBeEnabled();
});
for (const [endpoint, step] of [
  ["investigate", "Investigate"],
  ["report", "Fetch report"],
  ["copilot-draft", "Generate draft"],
]) {
  test("guided failure at " + step, async ({ page }) => {
    await login(page);
    await page.route("**/api/cases/**/" + endpoint, (r) =>
      r.fulfill({ status: 503, json: {} }),
    );
    await page.getByText("Create case and investigate").click();
    if (endpoint === "copilot-draft")
      await page.getByRole("button", { name: "Generate draft" }).click();
    await expect(page.getByText(/HTTP 503/)).toContainText(step);
    await expect(page.getByLabel("Copy case ID")).toBeVisible();
    if (endpoint === "copilot-draft") {
      await page.getByRole("link", { name: "Open report" }).click();
      await expect(
        page.getByRole("heading", { name: "Rahul Sharma", exact: true }),
      ).toBeVisible();
    }
  });
}
test("signing out clears case data before another investigator logs in", async ({
  page,
}) => {
  const id = await createCase(page);
  await login(page);
  await page.goto("/cases/" + id + "/report");
  await page.getByRole("button", { name: "Fetch Report" }).click();
  await expect(
    page.getByText("Customer KYC rating (source data)"),
  ).toBeVisible();
  await page.getByRole("button", { name: "Sign out" }).click();
  await page.getByLabel("Login token").fill(process.env.colleague!);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByText(/No report loaded/)).toBeVisible();
  await expect(page.locator(".steps .done")).toHaveCount(0);
  await page.getByRole("button", { name: "Fetch Report" }).click();
  await expect(page.getByText("Customer KYC rating (source data)")).toBeVisible();
});

test("compact case labels copy and open the full UUID", async ({
  page,
  context,
}) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"], {
    origin,
  });
  const id = await createCase(page, false);
  const short = id.slice(0, 4) + "…" + id.slice(-4);
  await login(page);
  await page.goto("/overview?caseId=" + id);
  const copy = page.getByLabel("Copy case ID");
  await expect(copy).toHaveText(short);
  await expect(
    page.getByRole("main").getByText(short, { exact: true }),
  ).toHaveAttribute("title", id);
  await copy.click();
  const full = await page.evaluate(() => navigator.clipboard.readText());
  expect(full).toBe(id);
  const field = page.getByLabel("Search by case ID or customer name");
  await field.fill(short);
  await field.press("Enter");
  await expect(
    page.getByRole("link", { name: "Open case " + id }),
  ).toBeVisible();
  await page.keyboard.press("Escape");
  await field.fill(full);
  await field.press("Enter");
  await expect(page).toHaveURL(origin + "/cases/" + id + "/investigation");
});
