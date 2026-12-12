import assert from 'node:assert/strict';
import test from 'node:test';
import { heartbeat } from './check-enabled.mjs';

const env = { AUTOFIX_ENABLED: 'true', ORIGIN: 'https://watheqai.app', PROBE: 'x'.repeat(40) };
test('reports local configuration without sending a probe', async () => {
  let calls = 0;
  for (const [setting, result] of [
    [{ AUTOFIX_ENABLED: '' }, 'misconfigured'], [{ AUTOFIX_ENABLED: 'yes' }, 'misconfigured'],
    [{ AUTOFIX_ENABLED: 'false' }, 'disabled'], [{ ORIGIN: 'https://example.test' }, 'misconfigured'],
    [{ PROBE: '' }, 'misconfigured'],
  ]) {
    assert.equal((await heartbeat({ ...env, ...setting }, () => { calls++; })).split(' ')[0], result);
  }
  assert.equal(calls, 0);
});

test('reports only the authenticated readiness contract, including transient failures', async () => {
  for (const [status, reason, outcome] of [
    [200, 'workflow_readable', 'ready'], [200, '', 'misconfigured'], [302, '', 'misconfigured'],
    [404, '', 'misconfigured'], [423, 'disabled', 'disabled'], [423, 'workflow_disabled', 'disabled'], [503, 'intake_configuration', 'misconfigured'],
    [503, 'workflow_access', 'misconfigured'], [503, 'github_unavailable', 'intake_unreachable'],
    [502, '', 'intake_unreachable'],
  ]) {
    const result = await heartbeat(env, async (url, options) => {
      assert.equal(url, env.ORIGIN + '/.netlify/functions/autofix-alert');
      assert.equal(options.redirect, 'manual');
      return new Response(null, { status, headers: { 'x-watheq-intake': reason } });
    });
    assert.equal(result.split(' ')[0], outcome);
    if (outcome === 'ready') assert.match(result, /Dispatch untested/);
  }
  assert.match(await heartbeat(env, () => { throw Error('private details'); }), /^intake_unreachable \(intake connection\)$/);
});
