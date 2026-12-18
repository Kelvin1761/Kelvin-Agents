// Display-only lookup: selectors identify exactly one KV key; never enumerate keys.
const headers = { 'Content-Type': 'application/json; charset=utf-8',
  'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff' };
const reply = (body, status = 200) => new Response(JSON.stringify(body), { status, headers });

export async function onRequestGet({ request, env }) {
  // Match the private research API: missing configuration fails closed.
  if (typeof env.WC_SYNC_TOKEN !== 'string' || !env.WC_SYNC_TOKEN.trim())
    return reply({ error: 'private_access_not_configured' }, 503);
  const origin = request.headers.get('Origin'), site = request.headers.get('Sec-Fetch-Site');
  const sameOrigin = (!origin || origin === new URL(request.url).origin) &&
    (!site || ['same-origin', 'same-site', 'none'].includes(site));
  if (!sameOrigin || request.headers.get('Authorization') !== `Bearer ${env.WC_SYNC_TOKEN}`)
    return reply({ error: 'unauthorized' }, 401);
  const params = new URL(request.url).searchParams;
  const platform = params.get('platform'), day = params.get('date'), venue = params.get('venue');
  if (!['au', 'hkjc'].includes(platform) || !/^\d{4}-\d{2}-\d{2}$/.test(day || '') ||
      !venue || venue.length > 120 || /[\x00-\x1f:]/.test(venue) ||
      ['platform', 'date', 'venue'].some(k => params.getAll(k).length !== 1))
    return reply({ error: 'invalid_selector' }, 400);
  if (!env.WC_STATE?.get) return reply({ error: 'storage_unavailable' }, 503);
  try {
    const raw = await env.WC_STATE.get(`benter:${platform}:${day}:${venue}`);
    if (raw === null) return reply({ error: 'not_found' }, 404);
    const data = JSON.parse(raw);
    if (!data || typeof data !== 'object' || Array.isArray(data) ||
        data.day !== day || !Array.isArray(data.races) ||
        !/^[a-f0-9]{12}$/.test(data.version || '') ||
        !Number.isFinite(Date.parse(data.pushed_at))) throw new Error('invalid projection');
    const pick = (object, keys) => Object.fromEntries(keys.filter(k => Object.hasOwn(object, k)).map(k => [k, object[k]]));
    const projection = pick(data, ['day', 'generated_at', 'label', 'version', 'pushed_at']);
    projection.races = data.races.filter(r => r && typeof r === 'object' && !Array.isArray(r)).map(r => ({
      ...pick(r, ['meeting', 'race', 'arm', 'quote_at', 'locked', 'k', 'warmup']),
      runners: Array.isArray(r.runners) ? r.runners.filter(x => x && typeof x === 'object' && !Array.isArray(x))
        .map(x => pick(x, ['no', 'name', 'f', 'pi', 'p'])) : [],
    }));
    return reply(projection);
  } catch {
    return reply({ error: 'storage_unavailable' }, 503);
  }
}
