import { appendFileSync } from 'node:fs';
import { pathToFileURL } from 'node:url';

export async function heartbeat(env, request = fetch) {
  const { AUTOFIX_ENABLED: enabled, ORIGIN: origin, PROBE: probe } = env;
  if (enabled === 'false') return 'disabled (Actions)';
  if (enabled !== 'true') return 'misconfigured (AUTOFIX_ENABLED)';
  if (origin !== 'https://watheqai.app') return 'misconfigured (AUTOFIX_PRODUCTION_ORIGIN)';
  if (!/^[a-zA-Z0-9_-]{32,128}$/.test(probe ?? '')) return 'misconfigured (AUTOFIX_PROBE_TOKEN)';
  try {
    const response = await request(origin + '/.netlify/functions/autofix-alert', {
      headers: { 'x-watheq-autofix-probe': probe }, redirect: 'manual', signal: AbortSignal.timeout(15000),
    });
    const reason = response.headers.get('x-watheq-intake');
    if (response.status === 200 && reason === 'workflow_readable') return 'ready (workflow readable). Dispatch untested.';
    if (response.status === 423 && reason === 'workflow_disabled') return 'disabled (GitHub workflow)';
    if (response.status === 423 && reason === 'disabled') return 'disabled (intake)';
    if (response.status === 503 && reason === 'github_unavailable') return 'intake_unreachable (GitHub lookup)';
    if (response.status === 503 && reason === 'workflow_access') return 'misconfigured (GitHub workflow access)';
    if (response.status === 503 && reason === 'intake_configuration') return 'misconfigured (intake configuration)';
    if (response.status >= 500 || response.status === 429 || response.status === 408) return 'intake_unreachable (intake service)';
    return 'misconfigured (probe rejected or unexpected endpoint)';
  } catch {
    return 'intake_unreachable (intake connection)';
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const outcome = await heartbeat(process.env);
  console.log(outcome);
  if (process.env.GITHUB_STEP_SUMMARY) appendFileSync(process.env.GITHUB_STEP_SUMMARY, outcome + '\n');
  process.exitCode = outcome.startsWith('ready ') ? 0 : 1;
}
