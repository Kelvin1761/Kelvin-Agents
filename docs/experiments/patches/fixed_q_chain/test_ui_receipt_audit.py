"""Receipt display contracts, using only synthetic data and local JS execution."""
import copy
import json
import subprocess
from datetime import datetime, timedelta
from pathlib import Path

import pytest
import test_live_binding as chain
from services import au_exotic_display as display, ticket_display as tickets

TEMPLATE = chain.ROOT / 'Horse_Racing_Dashboard/static_template.html'


def render_payload(monkeypatch, race_data, *, now=chain.NOW, venue='Test', start=chain.OFF):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None): return chain.NOW
    monkeypatch.setattr(display, 'datetime', Clock)
    field = {i: {'horse_name': n} for i, n in enumerate(chain.NAMES, 1)}
    race = {'race_number': 2, 'horses': [{'horse_number': i, **v} for i, v in field.items()]}
    display.attach_au_exotic(race, Path('2026-12-19 Test Race 2-2'), 2,
                             board={'races': {'2': race_data}})
    dist = {'Q': {(1, 2): .3}, 'QP': {(1, 2): .5}, 'Trifecta': {(1, 2, 3): .1}}
    def render(**kwargs):
        return tickets._attach_prices(race, field, dist, kwargs.get('start', start), 'au', None,
                    meta={'date': '2026-12-19', 'venue': kwargs.get('venue', venue)}, now=kwargs.get('now', now))
    return race, render


def test_valid_then_cached_price_id_and_time_changes_fail_closed(monkeypatch):
    r, _ = chain.produce(monkeypatch)
    race, render = render_payload(monkeypatch, r)
    out = render()
    assert out['fixed_q_evidence']['status'] == 'verified' and out['bonus']['numbers'] == [1, 2]
    race['au_exotic_shadow']['Q'][0]['price'] = 9
    bad = render(); assert bad['fixed_q_evidence']['status'] == 'invalid' and 'bonus' not in bad


def test_cached_equal_instant_offset_and_changed_race(monkeypatch):
    r, _ = chain.produce(monkeypatch)
    race, render = render_payload(monkeypatch, r)
    assert render()['fixed_q_evidence']['status'] == 'verified'
    shadow = race['au_exotic_shadow']
    shadow['Q'][0]['price_captured_at'] = '2026-12-19T14:00:00+11:00'
    # Same instant in a new timezone is valid.
    assert render()['fixed_q_evidence']['status'] == 'verified'
    assert render(venue='Elsewhere')['fixed_q_evidence']['status'] == 'invalid'


def test_stale_future_legacy_and_underround_never_have_bonus(monkeypatch):
    r, _ = chain.produce(monkeypatch)
    _, render = render_payload(monkeypatch, r)
    for t in (chain.NOW - timedelta(seconds=1), chain.NOW + timedelta(seconds=61), chain.OFF):
        out = render(now=t)
        assert out['fixed_q_evidence']['status'] == 'stale' and 'bonus' not in out
    monkeypatch.undo()
    r, _ = chain.produce(monkeypatch); r.pop('fixed_q_evidence')
    _, render = render_payload(monkeypatch, r)
    assert render()['fixed_q_evidence']['status'] == 'unverified' and 'bonus' not in render()
    monkeypatch.undo()
    e = chain.event()
    for sel in e['markets'][0]['selections']: sel['prices'][0]['winPrice'] = 10.
    r, _ = chain.produce(monkeypatch, e=e)
    _, render = render_payload(monkeypatch, r)
    out = render()
    assert out['fixed_q_evidence']['status'] == 'verified' and 'bonus' not in out


def test_duplicate_q_pair_or_quote_id_cannot_verify(monkeypatch):
    for conflict in ('pair', 'id'):
        monkeypatch.undo()
        r, _ = chain.produce(monkeypatch)
        if conflict == 'pair':
            row = dict(r['Q'][0], combo=[2, 1], quotation_id='q2')
        else:
            row = dict(r['Q'][0], combo=[2, 3])
        r['Q'].append(row)
        _, render = render_payload(monkeypatch, r)
        out = render()
        assert out['fixed_q_evidence']['status'] == 'invalid' and 'bonus' not in out


def js_render(ticket, now):
    script = r'''const fs = require('fs');
const template = fs.readFileSync(process.argv[1], 'utf8');
const start = template.indexOf('function wcNumbers('), end = template.indexOf('function calibSvg(', start);
if (start < 0 || end < 0) throw Error('missing renderer');
const src = template.slice(start,end);
const render = new Function('esc','wcChance',src + ';return renderTicketPreview;')(String, p => String(p));
const payload = JSON.parse(process.argv[2]);
const now = process.argv[3] === 'NaN' ? NaN : Number(process.argv[3]);
process.stdout.write(render({ticket_preview:payload}, now));'''
    return subprocess.check_output(['node', '-e', script, str(TEMPLATE), json.dumps(ticket), str(now)], text=True)


def test_template_rechecks_price_pair_time_scope_and_missing_clock(monkeypatch):
    r, _ = chain.produce(monkeypatch)
    _, render = render_payload(monkeypatch, r)
    ticket = render(); stamp = int(chain.NOW.timestamp()*1000)
    assert '已對照當時獨贏盤' in js_render(ticket, stamp)
    assert '平均轉現' in js_render(ticket, stamp)
    assert '平均轉現' not in js_render(ticket, stamp+60001)
    assert '平均轉現' not in js_render(ticket, 'NaN')
    for field, value in [('price', 9), ('numbers', [1, 3]), ('pool', 'Trifecta'),
                         ('at', '2026-12-19T03:00Z')]:
        changed = copy.deepcopy(ticket); changed['bonus'][field] = value
        assert '平均轉現' not in js_render(changed, stamp)


def test_js_rejects_changed_submillisecond_quote_time(monkeypatch):
    # Sub-millisecond changes must not certify a different quote time.
    r, _ = chain.produce(monkeypatch)
    _, render = render_payload(monkeypatch, r)
    ticket = render()
    a, b = '2026-12-19T03:00:00.000001+00:00', '2026-12-19T03:00:00.000999+00:00'
    ticket['fixed_q_evidence']['captured_at'] = a
    ticket['pools']['Q']['rows'][0]['at'] = b
    ticket['bonus']['at'] = b
    html = js_render(ticket, int(chain.NOW.timestamp() * 1000) + 1)
    assert '已對照當時獨贏盤' not in html and '平均轉現' not in html


def test_js_rejects_cached_bonus_probability_that_disagrees_with_q_row(monkeypatch):
    r, _ = chain.produce(monkeypatch)
    _, render = render_payload(monkeypatch, r)
    ticket = render()
    assert ticket['pools']['Q']['rows'][0]['p'] == pytest.approx(.3)
    ticket['bonus']['p'] = .9
    ticket['bonus']['conversion'] = .9 * (ticket['bonus']['price'] - 1)
    html = js_render(ticket, int(chain.NOW.timestamp() * 1000))
    assert '平均轉現' not in html and '$36.00' not in html


def test_js_same_microsecond_in_different_timezone_stays_valid(monkeypatch):
    r, _ = chain.produce(monkeypatch)
    _, render = render_payload(monkeypatch, r)
    ticket = render()
    ticket['fixed_q_evidence']['captured_at'] = '2026-12-19T03:00:00.123456+00:00'
    same = '2026-12-19T14:00:00.123456+11:00'
    ticket['pools']['Q']['rows'][0]['at'] = same
    ticket['bonus']['at'] = same
    html = js_render(ticket, int(chain.NOW.timestamp() * 1000) + 1000)
    assert '已對照當時獨贏盤' in html and '平均轉現' in html
