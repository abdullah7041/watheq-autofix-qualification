/** @param {(model: string) => Response} request @param {() => void} charge */
export async function optimize(request, charge) {
  const response = request('google/gemini-3.5-flash-lite');
  if (!response.ok) return { code: 'AI_PROVIDER_ERROR' };
  const result = await response.json();
  if (typeof result.summary !== 'string') return { code: 'AI_CONTRACT_VALIDATION_FAILED' };
  charge();
  return result;
}
