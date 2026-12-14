import { expect, it, vi } from 'vitest';
import { optimize } from '../../lib/model-registry.js';

it('selects the successor and validates its output before charging', async () => {
  const charge = vi.fn();
  const request = vi.fn((model: string) => model === 'google/gemini-3.5-flash-lite'
    ? Response.json({summary: 'Prepared weekly reports.'})
    : Response.json({error: 'No endpoints found'}, {status: 404}));
  const result = await optimize(request, charge);
  expect(request.mock.calls, request.mock.calls[0]?.[0] === 'google/gemini-2.5-flash' ? 'retired provider' : 'unexpected route').toEqual([['google/gemini-3.5-flash-lite']]);
  expect(result).toEqual({summary: 'Prepared weekly reports.'});
  expect(charge).toHaveBeenCalledOnce();
});
it('returns a provider error before charging on a forced 404', async () => {
  const charge = vi.fn();
  expect(await optimize(() => new Response(null, {status: 404}), charge)).toEqual({code: 'AI_PROVIDER_ERROR'});
  expect(charge).not.toHaveBeenCalled();
});
