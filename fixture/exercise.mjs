import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { appendFileSync } from 'node:fs';
import { setTimeout as sleep } from 'node:timers/promises';
import { sandbox, signedAlert } from '../scripts/autofix/signed-fixture.mjs';

const release = process.env.GITHUB_SHA;
assert.equal(process.env.GITHUB_REPOSITORY, sandbox);
const api = path => JSON.parse(execFileSync('gh', ['api', 'repos/' + sandbox + '/' + path], { encoding: 'utf8' }));
const runs = () => api('actions/workflows/autofix.yml/runs?event=workflow_dispatch&branch=main&per_page=100').workflow_runs;
const pulls = () => api('pulls?state=all&per_page=100').filter(pr => pr.head.repo?.full_name === sandbox);
const report = line => { console.log(line); appendFileSync(process.env.GITHUB_STEP_SUMMARY, line + '\n'); };
const incidentPr = issue => pulls().filter(pr => pr.head.ref === 'codex/autofix-' + issue + '-' + release + '-optimize');

async function exercise(issue, post, expected) {
  const previous = new Set(runs().map(run => run.id));
  const intake = await post();
  report('Synthetic issue ' + issue + ', intake HTTP ' + intake);
  assert.equal(intake, 202);
  const deadline = Date.now() + 75 * 60000;
  while (Date.now() < deadline) {
    const run = runs().find(run => !previous.has(run.id) && run.head_sha === release && run.display_title === 'Watheq incident ' + issue);
    if (!run || run.status !== 'completed') { await sleep(15000); continue; }
    report(run.html_url);
    const jobs = api('actions/runs/' + run.id + '/jobs').jobs;
    const conclusion = name => jobs.find(job => job.name === name)?.conclusion;
    assert.equal(conclusion('claim'), 'success');
    const preflight = ['duplicate','budget_exhausted','budget_unconfirmed'].includes(expected);
    assert.equal(conclusion('repair'), preflight ? 'skipped' : 'success');
    assert.equal(conclusion('verify'), expected === 'ready' ? 'success' : expected === 'verification_failed' ? 'failure' : 'skipped');
    assert.equal(conclusion('publish'), expected === 'ready' ? 'success' : 'skipped');
    assert.equal(conclusion('report'), preflight ? 'skipped' : 'success');
    const prs = incidentPr(issue);
    assert.equal(prs.length, ['ready','duplicate'].includes(expected) ? 1 : 0);
    if (prs.length) {
      assert.equal(prs[0].draft, true);
      assert.match(prs[0].body, /RED assertion failure then GREEN pass/);
      assert.ok(prs[0].body.includes(release));
      assert.match(prs[0].body, /Synthetic Sentry issue.*Expected RED: retired provider.*GREEN: passed.*Patch digest: [a-f0-9]{64}/s);
      assert.ok(prs[0].body.includes('autofix-' + issue + '.test.ts'));
      if (expected === 'ready') assert.ok(prs[0].body.includes(run.html_url));
      report(prs[0].html_url);
    }
    if (expected !== 'ready') {
      let log;
      for (let attempt = 1; attempt <= 5; attempt++) {
        try {
          log = execFileSync('gh', ['run','view', String(run.id),'--repo',sandbox,'--log'], {encoding:'utf8', maxBuffer:32*1024*1024});
          break;
        } catch (error) {
          if (attempt === 5) throw error;
          await sleep(5000);
        }
      }
      const reason = { duplicate: 'existing_pr', unreproduced: 'could not be reproduced', verification_failed: 'failed independent verification',
        budget_exhausted: 'budget_exhausted', budget_unconfirmed: 'budget_unconfirmed' }[expected];
      assert.ok(log.includes(reason), 'Expected workflow decision ' + expected);
    }
    report(expected + ', matching PR count ' + prs.length);
    return;
  }
  throw Error('Timed out waiting for issue ' + issue);
}

const history = pulls();
const openRepairs = history.filter(pr => pr.state === 'open' && /^codex\/autofix-\d+-/.test(pr.head.ref));
const paid = process.env.PAID_TRIAL === 'true';
assert.ok(openRepairs.length + (paid ? 1 : 2) <= 3, 'Insufficient draft slots under the three-PR limit');
const initial = history.filter(pr => pr.head.ref.startsWith('codex/autofix-')).length;
if (paid) {
  assert.equal(incidentPr('3163').length, 1, 'Missing deterministic evidence on this revision');
  assert.equal(incidentPr('3263').length, 0, 'No repeat trial');
  await signedAlert('3263', release, async post => {
    await exercise('3263', post, 'ready');
    await exercise('3263', post, 'duplicate');
  });
} else {
  for (const [issue, expected] of [['3166','budget_exhausted'],['3167','budget_unconfirmed']]) {
    await signedAlert(issue, release, post => exercise(issue, post, expected));
  }
  await signedAlert('3163', release, async post => {
    await exercise('3163', post, 'ready');
    await exercise('3163', post, 'duplicate');
  });
  for (const [issue, expected] of [['3164','unreproduced'],['3165','verification_failed'],['3168','verification_failed']]) {
    await signedAlert(issue, release, post => exercise(issue, post, expected));
  }
}
assert.equal(pulls().filter(pr => pr.head.ref.startsWith('codex/autofix-')).length, initial + 1);
