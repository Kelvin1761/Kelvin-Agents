import assert from 'node:assert/strict';
import fs from 'node:fs';
import test from 'node:test';

const source = fs.readFileSync(new URL('../static_template.html', import.meta.url), 'utf8');
const fn = source.match(/function renderAuExoticShadow\(race\) \{[\s\S]*?\n\}/);
assert.ok(fn, 'AU shadow renderer exists');
const render = new Function('esc', `${fn[0]}; return renderAuExoticShadow`)(String);

for (const status of ['verified', 'stale', 'unverified', 'invalid', undefined]) {
  test(`AU historical shadow omits prices and returns for ${status ?? 'legacy'} evidence`, () => {
    const race = {au_exotic_shadow: {status: 'ok', race_start: '2020-01-01T00:00:00Z',
      fixed_q_status: status ? {status} : undefined,
      runners: [{no: 1, name: 'Alpha', p_win: .3, p_place: .6}],
      Q: [{combo: [1, 2], p: .2, fair_odds: 5, price: 7.25}],
      Duet: [{combo: [1, 3], p: .2, fair_odds: 5, price: 7.25}],
      Trifecta: [{combo: [1, 2, 3], p: .2, fair_odds: 5, price: 7.25}]}};
    const html = render(race);
    assert.match(html, /20\.0%/); // a historical model probability remains useful
    assert.match(html, /5\.00/); // theoretical fair odds may remain
    assert.doesNotMatch(html, /實價|現金 EV|Bonus 轉現|7\.25|\+45\.0%|125\.0%/);
  });
}

test('malformed archived inputs do not reintroduce price or conversion', () => {
  const html = render({au_exotic_shadow: {status: 'ok', fixed_q_status: {status: 'stale'},
    Q: [{combo: [1, 2], p: NaN, price: 7.25}, {combo: [1, 3], p: Infinity, price: 7.25}],
    Trifecta: [{combo: [1, 2, 3], p: .2, price: 7.25}]}});
  assert.doesNotMatch(html, /實價|現金 EV|Bonus 轉現|7\.25/);
});

test('archived probabilities outside [0,1] are not shown in either racing domain', () => {
  const html = render({au_exotic_shadow: {status: 'ok', runners: [
    {no: 1, name: 'A', p_win: 1.4, p_place: -.1}, {no: 2, name: 'B', p_win: 0, p_place: 1}],
    Q: [{combo: [1, 2], p: 1.4, fair_odds: 7.25}]}});
  assert.doesNotMatch(html, /140\.0%|-10\.0%|7\.25/);
  assert.match(html, />0\.0%<.*>100\.0%</s);
  const hk = fs.readFileSync(new URL('../static_template.html', import.meta.url), 'utf8')
    .match(/function renderExoticShadow\(shadow\) \{[\s\S]*?\n\}/);
  const renderHk = new Function('esc', hk[0] + ';return renderExoticShadow')(String);
  const out = renderHk({Q: [null, {combination: [1, 3], model_probability: 1.4,
    market_probability: -.1, ev: -.25}]});
  assert.doesNotMatch(out, /140\.0%|-10\.0%/);
  assert.match(out, /-25\.0%/); // a return can be negative
});
