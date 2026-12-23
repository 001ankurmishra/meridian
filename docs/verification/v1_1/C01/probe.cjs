const { chromium } = require(process.cwd() + '/node_modules/playwright');
const { execFileSync } = require('child_process');
const fs = require('fs');
const { randomUUID } = require('crypto');
const assert = require('assert/strict');
const origin = 'http://127.0.0.1:3000';
const dest = process.env.MERIDIAN_PROBE_DEST || '../docs/verification/v1_1/C01/baseline';
fs.mkdirSync(dest, { recursive: true });
const creds = JSON.parse(fs.readFileSync('../.env.demo-employees.json', 'utf8'));

async function main() {
  const browser = await chromium.launch();
  const results = {};
  try {
    for (const [bank, email] of [['alder', 'rhea@alder.example'], ['birch', 'mila@birch.example']]) {
      const context = await browser.newContext({ viewport: { width: 1440, height: 960 } });
      const page = await context.newPage();
      page.setDefaultTimeout(15000);
      const get = async (path) => {
        const r = await page.request.get(origin + path);
        assert(r.ok(), path + ' ' + r.status());
        return r.json();
      };
      const post = async (path, data) => {
        const r = await page.request.post(origin + path, { data, headers: { Origin: origin } });
        assert(r.ok(), path + ' ' + r.status() + ' ' + await r.text());
        return r.json();
      };
      await page.goto(origin + '/overview');
      await page.getByLabel('Work email').waitFor();
      await page.getByLabel('Work email').fill(email);
      await page.getByLabel('Password', { exact: true }).fill(creds[email].password);
      const code = execFileSync(
        '../.venv/bin/python',
        ['-c', "import json,pyotp,sys; print(pyotp.TOTP(json.load(open('../.env.demo-employees.json'))[sys.argv[1]]['secret']).now())", email],
        { encoding: 'utf8' }
      ).trim();
      await page.getByLabel('Authenticator code').fill(code);
      await page.getByRole('button', { name: 'Sign in', exact: true }).click();
      await page.getByLabel('Bank dashboard').waitFor();

      const reference = 'V11-SLICE1-C01-' + bank.toUpperCase() + '-' + randomUUID();
      const csv = `external_id,customer_external_id,transaction_external_id,alert_type,reason,raised_at\n${reference},CUSTOMER-1002,TX-1001,large_transaction,Synthetic C01 verification,2026-06-15T13:00:00Z\n`;
      const upload = await post('/api/imports/upload', { filename: 'c01-recipient.csv', content: Buffer.from(csv).toString('base64') });
      const suggestion = await post('/api/imports/' + upload.batch_id + '/suggest', { kind: 'alert' });
      const validated = await post('/api/imports/' + upload.batch_id + '/validate', {
        kind: 'alert',
        mapping: suggestion.mapping,
        template_name: 'V1.1 incoming review',
      });
      assert.equal(validated.errors.length, 0, JSON.stringify(validated.errors));
      const imported = await post('/api/imports/' + upload.batch_id + '/confirm', { receipt: validated.receipt });
      const caseId = imported.records[0].case_id;

      let jobs = [];
      for (let i = 0; i < 90; i++) {
        jobs = await get('/api/cases/' + caseId + '/jobs');
        if (jobs[0]?.status?.startsWith('COMPLETED') || jobs[0]?.status === 'FAILED') break;
        await new Promise((r) => setTimeout(r, 1000));
      }
      assert(jobs[0]?.status?.startsWith('COMPLETED'), JSON.stringify(jobs));
      const report = await get('/api/cases/' + caseId + '/report');

      const priorCase = bank === 'alder' ? 'd89811c2-e871-4713-838c-e7d26a4b2381' : '55fe1cfe-36aa-4716-8b11-9d0c8ec4aab7';
      const prior = await get('/api/cases/' + priorCase + '/report');

      const evidenceIds = new Set([...report.evidence, ...report.applicable_policies].map((e) => e.evidence_id));
      const missingRefs = report.findings.flatMap((f) => f.evidence_ids).filter((id) => !evidenceIds.has(id));
      const senderHistoryEvents = (report.coverage?.events || []).filter((e) => e.capability === 'history');

      await page.goto(origin + '/cases/' + caseId + '/report');
      await page.getByRole('heading', { name: 'Executive summary' }).waitFor();
      await page.screenshot({ path: dest + '/' + bank + '-incoming-report.png' });

      await page.goto(origin + '/cases/' + priorCase + '/report');
      await page.getByRole('heading', { name: 'Executive summary' }).waitFor();
      await page.screenshot({ path: dest + '/' + bank + '-prior-case-report.png' });

      results[bank] = {
        newRecipient: {
          caseId,
          reference,
          jobStatus: jobs[0].status,
          runId: report.investigation_run_id,
          customer: report.customer_name,
          status: report.evidence_completeness_status,
          subjectDirection: report.coverage?.subject?.direction ?? null,
          history: report.coverage?.history ?? null,
          checkOutcomes: report.coverage?.check_outcomes ?? null,
          limitations: report.coverage?.limitations ?? [],
          senderHistoryEvents,
          riskSignalCount: report.risk_signals.length,
          findingCount: report.findings.length,
          findings: report.findings.map((f) => ({ observed_fact: f.observed_fact, derived_signal: f.derived_signal })),
          recommendationCount: report.recommendations.length,
          unresolvedFindingReferences: missingRefs,
          contextTransactions: (report.report_context?.transactions || []).map((t) => ({
            transaction_id: t.transaction_id,
            amount: t.amount,
            currency: t.currency,
            source_account_id: t.source_account_id,
            destination_account_id: t.destination_account_id,
          })),
          narrativeStatus: report.narrative?.status ?? null,
        },
        priorCase: {
          caseId: priorCase,
          runId: prior.investigation_run_id,
          status: prior.evidence_completeness_status,
          subjectIntegrityIssue: prior.subject_integrity_issue ?? null,
          evidenceIntegrityIssue: prior.evidence_integrity_issue ?? null,
          summary: prior.summary,
          confidenceText: prior.confidence_text,
          findingCount: prior.findings.length,
          decisionAttempted: false,
        },
      };

      await page.getByRole('button', { name: 'Sign out' }).click();
      await page.getByLabel('Work email').waitFor();
      await context.close();
      fs.writeFileSync(dest + '/probe-results.json', JSON.stringify(results, null, 2));
      console.log(bank, 'OK', caseId, report.evidence_completeness_status, 'direction=' + results[bank].newRecipient.subjectDirection);
    }
  } finally {
    await browser.close();
  }
}

main().catch((e) => {
  console.error(e);
  process.exit(1);
});
