const json = (body, status = 200) => new Response(JSON.stringify(body), {status, headers: {'Content-Type':'application/json', 'Cache-Control':'no-store'}});
const validId = n => Number.isSafeInteger(n) && n > 0;
const validAnswer = x => x && typeof x === 'object' && !Array.isArray(x) && Object.keys(x).sort().join(',') === 'action,digest12,n' && validId(x.n) && /^[a-f0-9]{12}$/.test(x.digest12) && ['yes','no','later'].includes(x.action);

async function authenticate(request, env) {
  if (!/^\d{6}$/.test(env.WC_DECISION_PIN || '') || !env.WC_STATE) return json({error:'not_configured'}, 503);
  const origin = request.headers.get('Origin');
  if ((origin && origin !== new URL(request.url).origin) || ['cross-site','same-site'].includes(request.headers.get('Sec-Fetch-Site'))) return json({error:'cross_origin'}, 403);
  const ip = request.headers.get('CF-Connecting-IP') || 'unknown';
  const hash = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(ip));
  const key = 'kelvin-decision-lock:' + Array.from(new Uint8Array(hash), b=>b.toString(16).padStart(2,'0')).join('');
  let state;
  try { state = JSON.parse(await env.WC_STATE.get(key) || '{}'); } catch { state = {}; }
  if (state.lockedUntil > Date.now()) return json({error:'locked'}, 429);
  const supplied = request.headers.get('Authorization') || '';
  const expected = 'Bearer ' + env.WC_DECISION_PIN;
  const a = new TextEncoder().encode(supplied), b = new TextEncoder().encode(expected);
  // Hash to fixed length before comparing all bytes, including for different input lengths.
  const [ah,bh] = await Promise.all([crypto.subtle.digest('SHA-256', a), crypto.subtle.digest('SHA-256', b)]);
  const av = new Uint8Array(ah), bv = new Uint8Array(bh); let diff = 0;
  for (let i=0;i<32;i++) diff |= av[i] ^ bv[i];
  if (diff) {
    const count = state.expires > Date.now() ? (state.count || 0) + 1 : 1;
    const expires = state.expires > Date.now() ? state.expires : Date.now() + 900000;
    await env.WC_STATE.put(key, JSON.stringify({count, expires, lockedUntil: count >= 5 ? Date.now()+900000 : 0}), {expirationTtl: 900});
    return json({error:count >= 5 ? 'locked' : 'unauthorized'}, count >= 5 ? 429 : 401);
  }
  if (state.count) await env.WC_STATE.put(key, JSON.stringify({count:0, expires:0, lockedUntil:0}), {expirationTtl: 900});
  return null;
}

export async function onRequestGet({request, env}) {
  const error = await authenticate(request, env); if (error) return error;
  const url = new URL(request.url), params = [...url.searchParams.keys()];
  const ids = url.searchParams.get('ids');
  if (params.length !== 1 || params[0] !== 'ids' || !ids || !/^[1-9]\d*(,[1-9]\d*){0,19}$/.test(ids)) return json({error:'invalid_ids'}, 400);
  const nums = ids.split(',').map(Number);
  if (nums.some(n=>!validId(n)) || new Set(nums).size !== nums.length) return json({error:'invalid_ids'}, 400);
  const answers = [];
  for (const n of nums) {
    try { const x = JSON.parse(await env.WC_STATE.get('kelvin-decision:D'+n) || 'null');
      if (x && validAnswer({n:x.n,digest12:x.digest12,action:x.action}) && x.n === n && typeof x.at === 'string') answers.push(x);
    } catch { return json({error:'invalid_storage'}, 503); }
  }
  return json({answers});
}

export async function onRequestPost({request, env}) {
  const error = await authenticate(request, env); if (error) return error;
  if (!(request.headers.get('Content-Type') || '').toLowerCase().startsWith('application/json')) return json({error:'invalid_content_type'}, 400);
  if (Number(request.headers.get('Content-Length') || 0) > 1024) return json({error:'body_too_large'}, 413);
  const reader = request.body?.getReader(); if (!reader) return json({error:'invalid_body'}, 400);
  let size = 0, chunks = [];
  while (true) { const {done,value} = await reader.read(); if (done) break; size += value.length; if (size > 1024) { await reader.cancel(); return json({error:'body_too_large'}, 413); } chunks.push(value); }
  let body; try { const bytes = new Uint8Array(size); let offset=0; for (const c of chunks) {bytes.set(c,offset); offset+=c.length;} body = JSON.parse(new TextDecoder().decode(bytes)); } catch { return json({error:'invalid_body'}, 400); }
  if (!validAnswer(body)) return json({error:'invalid_schema'}, 400);
  const key = 'kelvin-decision:D' + body.n;
  let prior; try { prior = JSON.parse(await env.WC_STATE.get(key) || 'null'); } catch { return json({error:'invalid_storage'},503); }
  if (prior && (prior.digest12 !== body.digest12 || (prior.action !== 'later' && prior.action !== body.action))) return json({error:'already_recorded'},409);
  // A repeated 'later' is a fresh answer (it restarts the seven days).
  if (prior && prior.action === body.action && body.action !== 'later') return json(prior);
  const answer = {...body, at:new Date().toISOString()};
  await env.WC_STATE.put(key, JSON.stringify(answer)); return json(answer);
}
