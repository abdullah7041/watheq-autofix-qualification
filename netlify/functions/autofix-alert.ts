import type { Handler } from '@netlify/functions';
import { createHash, createHmac, timingSafeEqual } from 'node:crypto';
import { z } from 'zod';
import { autofixProbeStatus } from '../lib/autofix-probe.js';
import signals from '../../src/types/autofix-signals.json';

const alert = z.object({
  action: z.literal('triggered'),
  data: z.object({ event: z.object({
    issue_id: z.coerce.string().regex(/^\d{1,20}$/),
    project: z.coerce.string(),
    tags: z.array(z.tuple([z.string(), z.string()])).default([]),
    environment: z.string().nullish(), release: z.string().nullish(),
    metadata: z.object({ type: z.string().optional() }).nullish(),
    exception: z.object({ values: z.array(z.object({
      stacktrace: z.object({ frames: z.array(z.object({
        filename: z.string().nullish(), lineno: z.number().int().positive().nullish(),
      })) }).nullish(),
    })) }).nullish(),
  }) }),
});

const supportedFunctions = new Set(['ai-match', 'optimize', 'optimize-background', 'optimize-dispatch', 'job-search', 'feed-match', 'generate-pdf']);
const supportedBrowser = new Set(['analyzeResumeWithAI', 'optimizeResume', 'optimize', 'pdf-extract', 'refresh-assessment']);
const errorTypes = new Set(['TypeError', 'ReferenceError', 'RangeError', 'SyntaxError', 'AbortError', 'TimeoutError']);

export function incidentInputs(body: unknown, project: string) {
  const parsed = alert.safeParse(body);
  if (!parsed.success) return null;
  const event = parsed.data.data.event;
  const tags = Object.fromEntries(event.tags);
  if (event.project !== project || (event.environment ?? tags.environment) !== 'production') return null;
  const origin = tags['watheq.origin'];
  const fn = tags['watheq.function'];
  const outcome = tags['watheq.outcome'];
  const feature = tags.api_function ?? tags.feature ?? tags.area ?? tags.stage;
  let signal: string;
  if (origin === 'browser') {
    if (signals.outcomes.includes(outcome)) signal = outcome;
    else if (supportedBrowser.has(feature)) signal = feature;
    else return null;
  } else if (origin === 'user-function' && supportedFunctions.has(fn)) {
    signal = fn;
  } else return null;
  const release = event.release ?? tags.release ?? '';
  const type = event.metadata?.type ?? '';
  let location = 'none';
  for (const entry of [...(event.exception?.values ?? [])].reverse()) {
    for (const frame of [...(entry.stacktrace?.frames ?? [])].reverse()) {
      const path = frame.filename?.replace(/\\/g, '/').match(/(?:^|\/)((?:src|netlify\/(?:lib|functions))\/[\w./-]+\.[jt]sx?)$/)?.[1];
      if (path && !path.includes('..') && frame.lineno && frame.lineno <= 999999) {
        // The runner resolves this digest against files actually tracked in the affected release.
        location = createHash('sha256').update(path).digest('hex') + ':' + frame.lineno;
        break;
      }
    }
    if (location !== 'none') break;
  }
  return { issue: event.issue_id, signal, release: /^[0-9a-f]{40}$/.test(release) ? release : 'unknown',
    kind: errorTypes.has(type) ? type : 'Error', location };
}

export const handler: Handler = async event => {
  const reply = (statusCode: number) => ({ statusCode, body: '' });
  const { AUTOFIX_SENTRY_SECRET: secret, AUTOFIX_SENTRY_PROJECT: project,
    AUTOFIX_DISPATCH_TOKEN: token, AUTOFIX_REPOSITORY: repo } = process.env;
  const enabled = process.env.AUTOFIX_ENABLED === 'true';
  const configured = Boolean(secret && project && /^\d{1,20}$/.test(project) && token && repo && /^[\w.-]+\/[\w.-]+$/.test(repo));
  if (event.httpMethod === 'GET') {
    if (autofixProbeStatus(event.headers['x-watheq-autofix-probe']) !== 'authorized') return reply(404);
    const health = (statusCode: number, reason: string) => ({
      statusCode, headers: { 'x-watheq-intake': reason, 'cache-control': 'no-store' }, body: '',
    });
    if (process.env.AUTOFIX_ENABLED === 'false') return health(423, 'disabled');
    if (!enabled || !configured) return health(503, 'intake_configuration');
    try {
      const response = await fetch(`https://api.github.com/repos/${repo}/actions/workflows/autofix.yml`, {
        headers: { Authorization: `Bearer ${token}`, Accept: 'application/vnd.github+json' },
        signal: AbortSignal.timeout(5000),
      });
      if (response.status === 200) {
        const workflow = z.object({ state: z.string() }).safeParse(await response.json());
        if (workflow.success && workflow.data.state === 'active') return health(200, 'workflow_readable');
        if (workflow.success && workflow.data.state.startsWith('disabled_')) return health(423, 'workflow_disabled');
        return health(503, 'workflow_access');
      }
      if (response.status === 429 || response.status >= 500 || response.headers.has('retry-after') ||
          response.headers.get('x-ratelimit-remaining') === '0') return health(503, 'github_unavailable');
      return health(503, 'workflow_access');
    } catch {
      return health(503, 'github_unavailable');
    }
  }
  if (event.httpMethod !== 'POST') return reply(405);
  if (!enabled) return reply(204);
  if (!configured || !secret || !project || !token || !repo) {
    console.error('[autofix] intake configuration incomplete');
    return reply(503);
  }
  if ((event.body?.length ?? 0) > 4_000_000) return reply(413);
  const bytes = Buffer.from(event.body ?? '', event.isBase64Encoded ? 'base64' : 'utf8');
  const signature = event.headers['sentry-hook-signature'] ?? '';
  if (!/^[a-f0-9]{64}$/i.test(signature) ||
    !timingSafeEqual(createHmac('sha256', secret).update(bytes).digest(), Buffer.from(signature, 'hex'))) return reply(401);
  if (event.headers['sentry-hook-resource'] !== 'event_alert') return reply(204);
  let payload: unknown;
  try { payload = JSON.parse(bytes.toString('utf8')); } catch { return reply(400); }
  const inputs = incidentInputs(payload, project);
  if (!inputs) return reply(204);
  try {
    const response = await fetch('https://api.github.com/repos/' + repo + '/actions/workflows/autofix.yml/dispatches', {
      method: 'POST', headers: { Authorization: 'Bearer ' + token, Accept: 'application/vnd.github+json',
        'Content-Type': 'application/json' }, body: JSON.stringify({ ref: 'main', inputs }),
      signal: AbortSignal.timeout(5000),
    });
    console.info(JSON.stringify({ workflow: 'autofix', issue: inputs.issue, outcome: response.ok ? 'dispatch_accepted' : 'dispatch_failed', status: response.status }));
    return reply(response.ok ? 202 : 503);
  } catch {
    console.error(JSON.stringify({ workflow: 'autofix', issue: inputs.issue, outcome: 'dispatch_failed', reason: 'network_or_timeout' }));
    return reply(503);
  }
};
