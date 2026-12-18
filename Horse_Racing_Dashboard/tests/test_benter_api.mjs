import assert from 'node:assert/strict';
import test from 'node:test';
import { onRequestGet } from '../functions/api/benter.js';

const meeting = { day: '2026-12-18', pushed_at: '2026-12-18T12:00:00+08:00', version: 'abcdef123456', races: [] };
const url = 'https://example.com/api/benter?platform=hkjc&date=2026-12-18&venue=ShaTin';
const call = (target, value) => onRequestGet({ request: new Request(target, {headers: {Authorization: 'Bearer test-token'}}), env: {
  WC_SYNC_TOKEN: 'test-token',
  WC_STATE: { get: async key => { assert.equal(key, 'benter:hkjc:2026-12-18:ShaTin'); return value; } },
} });

test('returns only the selected key', async () => {
  const response = await call(url, JSON.stringify(meeting));
  assert.equal(response.status, 200);
  assert.deepEqual(await response.json(), meeting);
  assert.match(response.headers.get('Cache-Control'), /no-store/);
});

test('rejects invalid selectors and missing or malformed data', async () => {
  assert.equal((await call(url + '&platform=au', null)).status, 400);
  assert.equal((await call(url.replace('hkjc', 'bad'), null)).status, 400);
  assert.equal((await call(url, null)).status, 404);
  assert.equal((await call(url, '{')).status, 503);
  assert.equal((await call(url, JSON.stringify({ ...meeting, day: '2026-12-17' }))).status, 503);
});

test('authorizes access and strips private fields at every level', async () => {
  const data = {...meeting, secret: 'private', races: [{meeting: 'x', secret: 1, runners: [{no: 1, name: 'A', pi: .2, secret: 2}]}]};
  const env = {WC_SYNC_TOKEN: 'secret-token', WC_STATE: {get: async () => JSON.stringify(data)}};
  assert.equal((await onRequestGet({request: new Request(url), env})).status, 401);
  const response = await onRequestGet({request: new Request(url, {headers: {Authorization: 'Bearer secret-token'}}), env});
  assert.deepEqual(await response.json(), {...meeting, races: [{meeting: 'x', runners: [{no: 1, name: 'A', pi: .2}]}]});
  assert.equal((await onRequestGet({request: new Request(url, {headers: {Origin: 'https://evil.example'}}), env: {...env, WC_SYNC_TOKEN: ''}})).status, 503);
});

test('missing token fails closed even without origin headers', async () => {
  let reads = 0;
  const response = await onRequestGet({request: new Request(url), env: {WC_STATE: {get: async () => { reads++; }}}});
  assert.equal(response.status, 503);
  assert.equal(reads, 0);
});
