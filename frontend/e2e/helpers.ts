import { Page, expect } from "@playwright/test";
import { execFileSync } from "node:child_process";
import {
  seed,
  creation,
  reportSchema,
  auditSchema,
} from "../src/lib/contracts";
export const origin = "http://127.0.0.1:13100";
export const api = "http://127.0.0.1:18100/cases";
export function auth(role = "senior_analyst") {
  return { Authorization: "Bearer " + process.env[role] };
}
export async function login(page: Page, role = "senior_analyst") {
  await page.goto("/overview");
  await page.getByLabel("Login token").fill(process.env[role]!);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { name: "Overview" })).toBeVisible();
}
export async function createCase(
  page: Page,
  assign = false,
  run = true,
  transaction = true,
) {
  const headers = auth();
  const response = await page.request.post(api, {
    headers,
    data: {
      ...seed,
      transaction_id: transaction ? seed.transaction_id : undefined,
    },
  });
  expect(response.status()).toBe(201);
  const { case_id: id } = creation.parse(await response.json());
  if (assign)
    execFileSync(process.env.TEST_PYTHON!, ["frontend/e2e/assign.py", id], {
      cwd: "..",
      env: { ...process.env, PYTHONPATH: "src" },
    });
  if (run)
    expect(
      (
        await page.request.post(api + "/" + id + "/investigate", {
          headers,
          timeout: 120000,
        })
      ).status(),
    ).toBe(200);
  return id;
}
export async function contracts(page: Page, id: string) {
  const headers = auth();
  const raw = await (
    await page.request.get(api + "/" + id + "/report", { headers })
  ).json();
  const audit = await (
    await page.request.get(api + "/" + id + "/audit-trail", { headers })
  ).json();
  expect(reportSchema.safeParse(raw).error?.issues).toBeUndefined();
  expect(auditSchema.safeParse(audit).error?.issues).toBeUndefined();
  expect(reportSchema.safeParse({ ...raw, findings: null }).success).toBe(
    false,
  );
  expect(auditSchema.safeParse({ ...audit, case_status: 42 }).success).toBe(
    false,
  );
  return { report: reportSchema.parse(raw), audit: auditSchema.parse(audit) };
}
