import { test, expect, Page } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { randomUUID } from "node:crypto";

test.skip(process.env.MERIDIAN_FINAL_E2E !== "1", "Requires the packaged two-bank demo");
test.use({baseURL: "http://127.0.0.1:3000"});

async function signIn(page: Page, email: string) {
  await page.goto("/overview");
  const creds = JSON.parse(readFileSync("../.env.demo-employees.json", "utf8"));
  const freshCode = () => execFileSync("../.venv/bin/python", ["-c", "import json,pyotp,sys; print(pyotp.TOTP(json.load(open('../.env.demo-employees.json'))[sys.argv[1]]['secret']).now())", email], {encoding:"utf8"}).trim();
  await page.getByLabel("Work email").fill(email);
  await page.getByLabel("Password", {exact:true}).fill(creds[email].password);
  await page.getByLabel("Authenticator code").fill(freshCode());
  await page.getByRole("button", {name:"Sign in", exact:true}).click();
  await expect(page.getByRole("heading",{name:"Overview"})).toBeVisible();
  await expect(page.getByLabel("Bank dashboard")).toBeVisible();
}

async function importAlert(page: Page, bank: string, ref: string) {
  const source = bank === "alder" ? {name:"final-alder.csv",mimeType:"text/csv",buffer:Buffer.from(`alertNumber,customerNumber,paymentRef,alertCode,alertReason,alertTime\n${ref},CUSTOMER-1001,TX-1001,large_transaction,Synthetic final verification,2026-06-15T13:00:00Z\n`)} : {
    name:"final-birch.xlsx",mimeType:"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    buffer:Buffer.from(execFileSync("../.venv/bin/python", ["-c", "import openpyxl,sys,io,base64; w=openpyxl.Workbook(); w.active.append(['case_ref','client_ref','transfer_ref','rule_code','reason_text','raised_time']); w.active.append([sys.argv[1],'CUSTOMER-1001','TX-1001','large_transaction','Synthetic final verification','2026-06-15T13:00:00Z']); b=io.BytesIO(); w.save(b); print(base64.b64encode(b.getvalue()).decode())",ref],{encoding:"utf8"}).trim(),"base64")};
  await page.getByRole("link",{name:"Data imports"}).click();
  await page.getByLabel("CSV or Excel (.xlsx) file").setInputFiles(source);
  await page.getByRole("button",{name:"Preview file"}).click();
  await expect(page.getByRole("heading",{name:"Review field mappings"})).toBeVisible();
  await page.getByRole("button",{name:"Validate mapped records"}).click();
  await expect(page.getByRole("heading",{name:"Validation results"})).toBeVisible();
  await page.getByRole("button",{name:"Confirm import and save mapping"}).click();
  await expect(page.getByRole("heading",{name:"Import complete"})).toBeVisible();
  const link = page.getByRole("row").filter({hasText:ref}).getByRole("link",{name:"Open investigation"});
  const href = await link.getAttribute("href");
  if (!href) throw new Error("Missing imported investigation link");
  const caseId = href.split("/")[2];
  await link.click();
  await expect(page.getByRole("heading",{name:"Investigation status"})).toBeVisible();
  await expect(page).toHaveURL(new RegExp(caseId));
  return caseId;
}

test("Both packaged bank employees create, import, monitor, receive notification, review and export reports",async ({page},info) => {
  let foreignCase = "";
  for (const [bank,employee,colleague] of [["alder","rhea@alder.example","samir@alder.example"],["birch","mila@birch.example","omar@birch.example"]] as const) {
    await signIn(page,employee);
    await expect(page.getByText("Total investigations")).toBeVisible();
    const {totals} = await (await page.request.get("/api/dashboard")).json();
    expect(totals.total).toBe(totals.queued + totals.running + totals.completed + totals.partial + totals.failed + totals.not_started);
    await page.screenshot({path:info.outputPath(`${bank}-dashboard.png`)});
    if (foreignCase) expect((await page.request.get(`/api/cases/${foreignCase}/report`)).status()).toBe(404);
    await page.getByRole("link",{name:"New investigation"}).click();
    await page.getByRole("button",{name:"Create Case"}).click();
    await page.getByRole("link",{name:"Go to Investigation"}).click();
    await expect(page.getByRole("heading",{name:"Investigation status"})).toBeVisible();
    const manualCase = new URL(page.url()).pathname.split("/")[2];
    const caseId = await importAlert(page,bank,`FINAL-${randomUUID()}`);
    expect(caseId).not.toBe(manualCase);
    await page.reload();
    await expect.poll(async () => (await (await page.request.get(`/api/cases/${caseId}/jobs`)).json())[0]?.status,{timeout:120000}).toMatch(/COMPLETED/);
    await expect(page.getByText(/COMPLETED/).first()).toBeVisible();
    await page.screenshot({path:info.outputPath(`${bank}-progress.png`)});
    await page.getByRole("link",{name:"Notifications",exact:true}).click();
    const note = page.locator(".card .split").filter({has:page.locator(`a[href*='${caseId}']`)});
    await expect(note).toContainText("Unread");
    await note.getByRole("button",{name:"Mark read"}).click();
    await expect(note).toContainText("Read");
    await page.screenshot({path:info.outputPath(`${bank}-notifications.png`)});
    await note.getByRole("link",{name:"Open investigation"}).click();
    await expect(page.getByRole("heading",{name:"Executive summary"})).toBeVisible();
    await expect(page.getByRole("heading",{name:"Advisory narrative summary"})).toBeVisible();
    await expect(page.getByRole("heading",{name:"Transaction analysis"})).toBeVisible();
    const report = await (await page.request.get(`/api/cases/${caseId}/report`)).json();
    expect(report.narrative.status).toBe("DRAFT");
    expect(report.report_context.transactions.length).toBeGreaterThan(0);
    expect(report.coverage.history.complete).toBe(true);
    expect(report.coverage.events.some((event: {source: string; retrieved?: number}) => event.source === "bank_api" && (event.retrieved ?? 0) > 0)).toBe(true);
    expect(report.configuration.parameters.history_days).toBe(bank === "alder" ? 90 : 180);
    const downloaded = page.waitForEvent("download");
    await page.getByRole("button",{name:"Download printable report"}).click();
    const file = await downloaded;
    expect(file.suggestedFilename()).toContain(caseId);
    const html = readFileSync((await file.path())!,"utf8");
    expect(html).toContain(report.customer_name);
    expect(html).toContain(report.investigation_run_id);
    expect(html).toContain("Investigation audit information");
    await page.screenshot({path:info.outputPath(`${bank}-report.png`),fullPage:true});
    await page.setViewportSize({width:390,height:844});
    expect(await page.evaluate(()=>document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
    await page.screenshot({path:info.outputPath(`${bank}-mobile-report.png`)});
    await page.getByRole("button",{name:"Open navigation"}).click();
    await page.getByRole("dialog").getByRole("button",{name:"Sign out"}).click();
    await expect(page.getByLabel("Work email")).toBeVisible();
    await page.setViewportSize({width:1440,height:960});
    await signIn(page,colleague);
    await page.goto(`/cases/${caseId}/report`);
    await expect(page.getByRole("heading",{name:report.customer_name})).toBeVisible();
    await page.getByRole("button",{name:"Sign out"}).click();
    foreignCase = caseId;
  }
});
