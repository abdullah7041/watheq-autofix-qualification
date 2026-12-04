/** @param {(model: string) => Response} request @param {() => void} charge */
export async function optimize(request, charge) {
  const response = request('google/gemini-2.5-flash');
  if (!response.ok) return { code: 'AI_CONTRACT_VALIDATION_FAILED' };
  const result = await response.json();
  if (typeof result.summary !== 'string') return { code: 'AI_CONTRACT_VALIDATION_FAILED' };
  charge();
  return result;
}
