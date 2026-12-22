import { test, expect, Page } from "@playwright/test";
import { api, origin, login, createCase, auth, contracts } from "./helpers";
import { auditSchema, decision } from "../src/lib/contracts";

async function submit(page: Page, action: string) {
  const select = page.getByRole("combobox");
  await expect(select).toHaveValue("");
  await expect(page.getByText("Submit Decision")).toBeDisabled();
  await select.selectOption(action);
  if (action === "REQUEST_MORE_INFO" || action === "REJECT") {
    await page.getByText("Submit Decision").click();
    await expect(page.getByText(/A reason is required/)).toBeVisible();
  }
  await page
    .getByRole("textbox", { name: /Reason/ })
    .fill("  Review evidence  ");
  await page.getByText("Submit Decision").click();
  const dialog = page.getByRole("dialog");
  await expect(dialog).toContainText(action);
  await expect(dialog).toContainText("Review evidence");
  await expect(dialog).toContainText(page.url().split("/")[4]);
  await dialog.getByText("Cancel").click();
  await expect(dialog).not.toBeVisible();
  await page.getByText("Submit Decision").click();
  const response = page.waitForResponse(
    (r) => r.url().includes("/api/cases/") && r.url().endsWith("/decision"),
  );
  await page.getByText("Confirm decision").click();
  return response;
}
for (const withTransaction of [true, false])
  test(
    "test_ui_smoke_happy_path transaction=" + withTransaction,
    async ({ page }) => {
      await login(page);
      await page.getByRole("link", { name: "Case Intake" }).first().click();
      const transaction = page.getByLabel(/Transaction ID/);
      await expect(transaction).toHaveValue(
        "beafcbac-3048-5134-ae01-fd7585a5ef49",
      );
      if (!withTransaction) await transaction.fill("");
      await page.getByLabel(/Reasons/).fill("{");
      await page.getByRole("button", { name: "Create Case" }).click();
      await expect(
        page.getByText("Invalid JSON in Alert Reasons."),
      ).toBeVisible();
      await page.getByLabel(/Reasons/).fill('{"reason":"Synthetic review"}');
      const sent = page.waitForRequest((r) => r.url().endsWith("/api/cases"));
      await page.getByRole("button", { name: "Create Case" }).click();
      expect("transaction_id" in (await sent).postDataJSON()).toBe(
        withTransaction,
      );
      await page.getByText("Go to Investigation").click();
      await page.waitForURL("**/investigation");
      const id = page.url().split("/")[4];
      await page
        .getByRole("button", { name: "Investigate", exact: true })
        .click();
      await expect(
        page.getByText(
          withTransaction
            ? "Investigation complete. Human review is required."
            : "Investigation incomplete. Review missing evidence.",
        ),
      ).toBeVisible({ timeout: 120000 });
      await page.getByText("Load agent runs").click();
      await expect(
        page.getByRole("columnheader", { name: "Agent" }),
      ).toBeVisible();
      await page.getByText("Open report").click();
      await page.getByRole("button", { name: "Fetch Report" }).click();
      const { report } = await contracts(page, id);
      await expect(
        page.getByText(report.watchlist_screening.rendered_text, {
          exact: true,
        }),
      ).toBeVisible();
      await expect(page.getByText(/PROTOTYPE —/)).toHaveCount(
        report.risk_signals.length ? 1 : 0,
      );
      await page.getByRole("link", { name: "Human Decision" }).click();
      const result = await submit(page, "APPROVE");
      expect(result.status()).toBe(withTransaction ? 200 : 422);
      if (!withTransaction) {
        await expect(page.locator("form [role=alert]")).toContainText("422");
        expect((await contracts(page, id)).audit.case_status).toBe("OPEN");
        await page.reload();
      }
      const receipt = decision.parse(
        await (
          withTransaction ? result : await submit(page, "ESCALATE")
        ).json(),
      );
      expect(receipt.previous_status).toBe("OPEN");
      expect(receipt.new_status).toBe(
        withTransaction ? "CLOSED_APPROVED" : "ESCALATED",
      );
      const { audit } = await contracts(page, id);
      expect(
        audit.audit_events.find(
          (a) => a.audit_event_id === receipt.audit_event_id,
        )?.investigation_run_id,
      ).toBe(report.investigation_run_id);
    },
  );
for (const [role, action, expected] of [
  ["analyst", "APPROVE", "CLOSED_APPROVED"],
  ["analyst", "REJECT", "CLOSED_REJECTED"],
  ["analyst", "REQUEST_MORE_INFO", "CLOSED_MORE_INFO"],
  ["analyst", "ESCALATE", "ESCALATED"],
  ["senior_analyst", "REJECT", "CLOSED_REJECTED"],
  ["compliance_manager", "APPROVE", "CLOSED_APPROVED"],
  ["compliance_manager", "REJECT", "CLOSED_REJECTED"],
])
  test(role + " " + action, async ({ page }) => {
    const id = await createCase(
      page,
      role === "analyst",
      action !== "REQUEST_MORE_INFO",
    );
    if (role === "compliance_manager")
      expect(
        (
          await page.request.post(api + "/" + id + "/decision", {
            headers: auth(),
            data: { action: "ESCALATE" },
          })
        ).status(),
      ).toBe(200);
    await login(page, role);
    await page.goto("/cases/" + id + "/decision");
    const response = await submit(page, action);
    expect(response.status()).toBe(200);
    const receipt = decision.parse(await response.json());
    expect(receipt.new_status).toBe(expected);
    await expect(
      page.getByText(/Decision submitted successfully/),
    ).toContainText(expected);
    const trail = auditSchema.parse(
      await (
        await page.request.get(api + "/" + id + "/audit-trail", {
          headers: auth(),
        })
      ).json(),
    );
    expect(trail.case_status).toBe(expected);
    expect(
      trail.audit_events.some(
        (e) => e.audit_event_id === receipt.audit_event_id,
      ),
    ).toBe(true);
  });
test("admin read-only and server-side authorization", async ({ page }) => {
  const id = await createCase(page);
  await login(page, "admin");
  await page.goto("/cases/" + id + "/decision");
  await expect(page.getByText("Admins cannot decide.")).toBeVisible();
  await expect(page.getByRole("combobox")).toHaveCount(0);
  for (const path of ["decision", "investigate"]) {
    const r = await page.request.post("/api/cases/" + id + "/" + path, {
      headers: { Origin: origin },
      data: { action: "APPROVE" },
    });
    expect(r.status()).toBe(403);
    expect(r.headers()["x-request-id"]).toBeTruthy();
  }
});
