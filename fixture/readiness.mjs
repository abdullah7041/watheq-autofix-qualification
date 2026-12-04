import { randomBytes } from 'node:crypto';
import { handler } from '../netlify/functions/autofix-alert.ts';
import { heartbeat } from '../scripts/autofix/check-enabled.mjs';
import { sandbox } from '../scripts/autofix/signed-fixture.mjs';

if (process.env.GITHUB_REPOSITORY !== sandbox) throw Error('Unexpected repository');
const probe = randomBytes(32).toString('hex');
Object.assign(process.env, { AUTOFIX_SENTRY_SECRET: randomBytes(32).toString('hex'), AUTOFIX_SENTRY_PROJECT: '163',
  AUTOFIX_PROBE_TOKEN: probe, AUTOFIX_REPOSITORY: sandbox });
const result = await heartbeat({ AUTOFIX_ENABLED: process.env.AUTOFIX_ENABLED, ORIGIN: 'https://watheqai.app', PROBE: probe },
  async (_url, options) => {
    const response = await handler({ httpMethod: 'GET', headers: options.headers });
    return new Response(null, { status: response.statusCode, headers: response.headers });
  });
console.log(result);
if (!result.startsWith('ready ')) process.exitCode = 1;
