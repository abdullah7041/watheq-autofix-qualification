// Run with node --import tsx inside the private qualification repository.
import { createHmac, randomBytes } from 'node:crypto';
import { once } from 'node:events';
import { createServer } from 'node:http';
import { pathToFileURL } from 'node:url';
import { handler } from '../../netlify/functions/autofix-alert.ts';

export const sandbox = 'abdullah7041/watheq-autofix-qualification';

export async function signedAlert(issue, release, send) {
  if (process.env.AUTOFIX_REPOSITORY !== sandbox ||
      !/^\d{1,20}$/.test(issue) || !/^[a-f0-9]{40}$/.test(release)) {
    throw Error('Expected the qualification repository, numeric issue and fixture SHA');
  }
  const project = '163';
  const secret = randomBytes(32);
  Object.assign(process.env, { AUTOFIX_SENTRY_PROJECT: project, AUTOFIX_SENTRY_SECRET: secret.toString('hex'), AUTOFIX_ENABLED: 'true' });
  const body = Buffer.from(JSON.stringify({ action: 'triggered', data: { event: {
    project, issue_id: issue, release, environment: 'production',
    tags: [['watheq.origin', 'user-function'], ['watheq.function', 'optimize']],
  } } }));
  const signature = createHmac('sha256', secret.toString('hex')).update(body).digest('hex');
  const server = createServer(async (req, res) => {
    try {
      const chunks = [];
      for await (const chunk of req) chunks.push(chunk);
      const result = await handler({ httpMethod: req.method, headers: req.headers,
        body: Buffer.concat(chunks).toString('base64'), isBase64Encoded: true });
      res.writeHead(result.statusCode).end();
    } catch {
      res.writeHead(500).end();
    }
  });
  server.listen(0, '127.0.0.1');
  try {
    await once(server, 'listening');
    return await send(() => fetch('http://127.0.0.1:' + server.address().port + '/.netlify/functions/autofix-alert', {
      method: 'POST', headers: { 'sentry-hook-resource': 'event_alert', 'sentry-hook-signature': signature },
      body, signal: AbortSignal.timeout(10000),
    }).then(response => response.status));
  } finally {
    server.closeAllConnections();
    await new Promise(resolve => server.close(resolve));
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  if (process.env.GITHUB_REPOSITORY !== sandbox || !process.env.AUTOFIX_DISPATCH_TOKEN) {
    throw Error('A qualification job with sandbox workflow-dispatch access is required');
  }
  process.env.AUTOFIX_REPOSITORY = sandbox;
  await signedAlert(process.env.ISSUE, process.env.GITHUB_SHA, async post => {
    const status = await post();
    console.log(JSON.stringify({ issue: process.env.ISSUE, release: process.env.GITHUB_SHA, intake: status }));
    if (status !== 202) throw Error('Dispatch was not accepted');
  });
}
