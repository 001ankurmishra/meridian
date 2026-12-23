const { chromium } = require(process.cwd() + '/node_modules/playwright');
const { execFileSync } = require('child_process');
const fs = require('fs');
const { randomUUID } = require('crypto');
const assert = require('assert/strict');
const origin = 'http://127.0.0.1:3000';
const dest = process.env.MERIDIAN_PROBE_DEST || '../docs/verification/v1.1-remediation';
fs.mkdirSync(dest, { recursive: true });
const creds = JSON.parse(fs.readFileSync('../.env.demo-employees.json', 'utf8'));
async function main() {
    const browser = await chromium.launch();
    const results = {};
    try {
        for (const [bank, email] of [['alder', 'rhea@alder.example'], ['birch', 'mila@birch.example']]) {
            const context = await browser.newContext({ viewport: { width: 1440, height: 960 } });
            const page = await context.newPage();
            page.setDefaultTimeout(12000);
            const get = async (path) => { const r = await page.request.get(origin + path); assert(r.ok(), path + ' ' + r.status()); return r.json(); };
            const post = async (path, data) => { const r = await page.request.post(origin + path, { data, headers: { Origin: origin } }); assert(r.ok(), path + ' ' + r.status()); return r.json(); };
            await page.goto(origin + '/overview');
            await page.getByLabel('Work email').waitFor();
            if (bank === 'alder')
                await page.screenshot({ path: dest + '/sign-in.png' });
            await page.getByLabel('Work email').fill(email);
            await page.getByLabel('Password', { exact: true }).fill(creds[email].password);
            const code = execFileSync('../.venv/bin/python', ['-c', "import json,pyotp,sys; print(pyotp.TOTP(json.load(open('../.env.demo-employees.json'))[sys.argv[1]]['secret']).now())", email], { encoding: 'utf8' }).trim();
            await page.getByLabel('Authenticator code').fill(code);
            await page.getByRole('button', { name: 'Sign in', exact: true }).click();
            await page.getByLabel('Bank dashboard').waitFor();
            await page.getByRole('heading', { name: 'Shared investigation history' }).waitFor();
            await page.locator('#history').getByRole('link', { name: 'Report', exact: true }).first().waitFor();
            await page.locator('#history').screenshot({ path: dest + '/' + bank + '-history.png' });
            await page.getByRole('link', { name: 'Investigation settings' }).click();
            await page.getByRole('heading', { name: /Active configuration/ }).waitFor();
            await page.getByRole('heading', { name: 'Policy documents' }).waitFor();
            await page.screenshot({ path: dest + '/' + bank + '-settings.png', fullPage: true });
            const settings = await get('/api/settings');
            const policies = await get('/api/settings/policies');
            await page.getByRole('link', { name: 'Integrations' }).click();
            await page.getByRole('heading', { name: 'Bank data connector' }).waitFor();
            await page.getByLabel('Test reference').fill('CUSTOMER-1001');
            await page.locator('select').last().selectOption('customer');
            await page.getByRole('button', { name: 'Test connection' }).click();
            await page.getByText(/Connection successful/).waitFor({ timeout: 12000 });
            await page.screenshot({ path: dest + '/' + bank + '-integrations.png' });
            const bad = await page.request.post(origin + '/api/imports/upload', { data: { filename: 'invalid.csv', content: Buffer.from('id,id\na,b\n').toString('base64') }, headers: { Origin: origin } });
            assert.equal(bad.status(), 422);
            const csrf = await page.request.post(origin + '/api/cases/history', { data: { offset: 0 }, headers: { Origin: 'http://example.invalid' } });
            assert.equal(csrf.status(), 403);
            const reference = 'REVIEW-INCOMING-' + randomUUID();
            const upload = await post('/api/imports/upload', { filename: 'review-incoming.csv', content: Buffer.from(`external_id,customer_external_id,transaction_external_id,alert_type,reason,raised_at\n${reference},CUSTOMER-1002,TX-1001,large_transaction,Synthetic incoming review,2026-06-15T13:00:00Z\n`).toString('base64') });
            const suggestion = await post('/api/imports/' + upload.batch_id + '/suggest', { kind: 'alert' });
            const validated = await post('/api/imports/' + upload.batch_id + '/validate', { kind: 'alert', mapping: suggestion.mapping, template_name: 'V1.1 incoming review' });
            assert.equal(validated.errors.length, 0);
            const imported = await post('/api/imports/' + upload.batch_id + '/confirm', { receipt: validated.receipt });
            const caseId = imported.records[0].case_id;
            let jobs = [];
            for (let i = 0; i < 90; i++) {
                jobs = await get('/api/cases/' + caseId + '/jobs');
                if (jobs[0]?.status?.startsWith('COMPLETED') || jobs[0]?.status === 'FAILED')
                    break;
                await new Promise(r => setTimeout(r, 1000));
            }
            assert(jobs[0].status.startsWith('COMPLETED'), JSON.stringify(jobs));
            const report = await get('/api/cases/' + caseId + '/report');
            const { findings, evidence, applicable_policies, coverage, report_context } = report;
            const ids = new Set([...evidence, ...applicable_policies].map(e => e.evidence_id));
            const missing = findings.flatMap(f => f.evidence_ids).filter(id => !ids.has(id));
            assert.equal(missing.length, 0);
            assert.equal(report.evidence_completeness_status, 'INCOMPLETE_INSUFFICIENT_EVIDENCE');
            assert.equal(coverage.subject.direction, 'incoming');
            assert.equal(coverage.history, null);
            for (const name of ['amount deviation', 'transaction velocity', 'beneficiary age', 'graph analysis'])
                assert.equal(coverage.check_outcomes[name], 'insufficient or unavailable');
            assert.equal(report.risk_signals.length, 0);
            assert.equal(report_context.transactions.length, 1);
            const priorCase = bank === 'alder' ? 'd89811c2-e871-4713-838c-e7d26a4b2381' : '55fe1cfe-36aa-4716-8b11-9d0c8ec4aab7';
            const prior = await get('/api/cases/' + priorCase + '/report');
            assert.equal(prior.evidence_completeness_status, 'INCOMPLETE_INSUFFICIENT_EVIDENCE');
            assert.equal(prior.subject_integrity_issue.original_status, 'COMPLETE');
            assert(prior.findings.length > 0);
            const decision = await page.request.post(origin + '/api/cases/' + priorCase + '/decision', { data: { action: 'APPROVE' }, headers: { Origin: origin } });
            assert.equal(decision.status(), 422);

            await page.goto(origin + '/cases/' + caseId + '/report');
            await page.getByRole('heading', { name: 'Executive summary' }).waitFor();
            await page.getByText('Alert transaction direction: incoming').waitFor();
            await page.screenshot({ path: dest + '/' + bank + '-incoming-report.png' });
            results[bank] = { historyDays: settings.active.parameters.history_days, velocityHours: settings.active.parameters.velocity_hours, policyCount: policies.length, connector: 'connection successful', badCsv: bad.status(), foreignOrigin: csrf.status(), incoming: { caseId, reference, customer: report.customer_name, status: report.evidence_completeness_status, coverage: coverage.history, subjectDirection: coverage.subject.direction, checkOutcomes: coverage.check_outcomes, originalCase: priorCase, originalStatus: prior.subject_integrity_issue.original_status, quarantinedStatus: prior.evidence_completeness_status, priorDecision: decision.status(), findings: findings.map(f => ({ observed_fact: f.observed_fact, derived_signal: f.derived_signal, evidence_ids: f.evidence_ids })), transactionRefs: report_context.transactions.map(t => ({ transaction_id: t.transaction_id, amount: t.amount, currency: t.currency, source_account_id: t.source_account_id, destination_account_id: t.destination_account_id })), unresolvedFindingReferences: missing, narrative: report.narrative.status } };
            await page.getByRole('button', { name: 'Sign out' }).click();
            await page.getByLabel('Work email').waitFor();
            const denied = await page.request.get(origin + '/api/cases/' + caseId + '/report');
            assert.equal(denied.status(), 401);
            results[bank].signedOutReport = denied.status();
            await context.close();
            fs.writeFileSync(dest + '/independent-probe.json', JSON.stringify(results, null, 2));
            console.log(bank, 'completed', caseId, report.customer_name, report.evidence_completeness_status);
        }
    }
    finally {
        await browser.close();
    }
}
main().catch(e => { console.error(e.message); process.exit(1); });
