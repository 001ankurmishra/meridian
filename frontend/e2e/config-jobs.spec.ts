import { test, expect, Page } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";

test.skip(
  process.env.MERIDIAN_CONFIG_JOBS_E2E !== "1",
  "Requires the two-bank job demo",
);
test.use({
  baseURL: "http://127.0.0.1:3002",
  trace: "off",
  screenshot: "off",
  video: "off",
});

async function signIn(page: Page, email: string) {
  const credentials = JSON.parse(
    readFileSync("../.env.demo-employees.json", "utf8"),
  );
  const code = execFileSync(
    "../.venv/bin/python",
    [
      "-c",
      "import json,pyotp,sys; print(pyotp.TOTP(json.load(open('../.env.demo-employees.json'))[sys.argv[1]]['secret']).now())",
      email,
    ],
    { encoding: "utf8" },
  ).trim();
  await page.goto("/overview");
  await page.getByLabel("Work email").fill(email);
  await page
    .getByLabel("Password", { exact: true })
    .fill(credentials[email].password);
  await page.getByLabel("Authenticator code").fill(code);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Overview" })).toBeVisible();
}

test("Bank settings, queued investigation, refresh, report lineage and notification", async ({
  page,
}, testInfo) => {
  let foreign = "";
  for (const [email, days] of [
    ["rhea@alder.example", 90],
    ["mila@birch.example", 180],
  ] as const) {
    await signIn(page, email);
    await page.getByRole("link", { name: "Investigation settings" }).click();
    await expect(
      page.getByRole("heading", { name: /Active configuration/ }),
    ).toBeVisible();
    const original = (await (await page.request.get("/api/settings")).json())
      .active.parameters;
    await page.getByLabel("Transaction history (days)").fill(String(days));
    await page
      .getByLabel("Confirm activation for subsequent investigations")
      .check();
    await page.getByRole("button", { name: "Activate new version" }).click();
    await expect(page.getByText("New configuration activated.")).toBeVisible();
    const active = (await (await page.request.get("/api/settings")).json())
      .active;
    expect(active.parameters.history_days).toEqual(days);
    await page.screenshot({
      path: testInfo.outputPath(`settings-${days}.png`),
      fullPage: true,
    });
    const seed = await (await page.request.get("/api/cases/demo-seed")).json();
    const result = await page.request.post("/api/cases", {
      data: seed,
      headers: { Origin: "http://127.0.0.1:3002" },
    });
    expect(result.ok()).toBeTruthy();
    const { case_id, job_id } = await result.json();
    if (foreign)
      expect((await page.request.get(`/api/jobs/${foreign}`)).status()).toBe(
        404,
      );
    foreign = job_id;
    await page.goto(`/cases/${case_id}/investigation`);
    await expect(
      page.getByRole("heading", { name: "Investigation status" }),
    ).toBeVisible();
    await page.reload();
    await expect
      .poll(
        async () =>
          (await (await page.request.get(`/api/jobs/${job_id}`)).json()).status,
        { timeout: 120000 },
      )
      .toMatch(/COMPLETED/);
    await expect(page.getByText(/COMPLETED/).first()).toBeVisible();
    await page.screenshot({
      path: testInfo.outputPath(`progress-${days}.png`),
      fullPage: true,
    });
    await page.getByRole("link", { name: "Open report" }).click();
    await page.getByRole("button", { name: "Fetch Report" }).click();
    await page.getByText("Technical identifiers & configuration").click();
    await expect(
      page.getByText(`Configuration version ${active.version}`, {
        exact: false,
      }),
    ).toBeVisible();
    await expect(page.getByText(/Requested history:/)).toBeVisible();
    await page.getByText("Report history and reruns").click();
    await page.getByRole("button", { name: "Load report versions" }).click();
    const version = page.getByRole("button", {
      name: new RegExp(`Configuration ${active.version}$`),
    });
    await expect(version).toBeVisible();
    await version.click();
    await expect(
      page.getByText(`Configuration version ${active.version}`, {
        exact: false,
      }),
    ).toBeVisible();
    await page.screenshot({
      path: testInfo.outputPath(`report-${days}.png`),
      fullPage: true,
    });
    await page.getByRole("link", { name: "Notifications" }).click();
    await expect(
      page.getByRole("heading", { name: "Notifications" }),
    ).toBeVisible();
    const notification = page
      .locator(".card .split")
      .filter({
        has: page
          .getByRole("link", { name: "Open investigation" })
          .and(page.locator(`a[href*='${case_id}']`)),
      });
    await expect(notification).toContainText("Unread");
    await notification.getByRole("button", { name: "Mark read" }).click();
    await expect(notification).toContainText("Read");
    await page.reload();
    await expect(notification).toContainText("Read");
    await page.screenshot({
      path: testInfo.outputPath(`notifications-${days}.png`),
      fullPage: true,
    });
    expect(
      (
        await page.request.post("/api/settings", {
          data: original,
          headers: { Origin: "http://127.0.0.1:3002" },
        })
      ).ok(),
    ).toBeTruthy();
    await page.getByRole("button", { name: "Sign out" }).click();
  }
});
