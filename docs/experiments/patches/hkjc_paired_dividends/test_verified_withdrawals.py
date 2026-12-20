from collections import Counter
import sys
from pathlib import Path
import pytest

sys.path.insert(0, str(Path(__file__).parent))
import three_leg as m


def row(status, number, code, visible=None):
    code_text = code.rsplit('_', 1)[-1] if code else 'A001'
    href = f'<a href="/horse?horseid={code}">Horse</a>' if code else 'Horse'
    return f'<tr><td>{status}</td><td>{number}</td><td>{href} ({visible or code_text})</td></tr>'


def page(extra):
    return ('<div class="raceMeeting_select">synthetic</div><div class="performance"><table>'
            + row('1', '1', 'HK_2020_A001') + row('2', '2', 'HK_2020_A002') + extra + '</table></div>')


@pytest.fixture
def patch_identity(monkeypatch):
    monkeypatch.setattr(m.base.historic, '_page_identity', lambda *args: True)
    monkeypatch.setattr(m.base.historic, 'parse_html', lambda *_: {'WIN': []})


def race():
    return {'date': '2023-01-01', 'race': 1, 'venue': '沙田', 'positions': {1: 1, 2: 2}}


def test_verified_withdrawal_is_opt_in(patch_identity):
    html = page(row('WV-A', '3', 'HK_2020_A003'))
    with pytest.raises(ValueError, match='invalid performance row'):
        m.base.historic.html_result(html, race())
    audit = Counter()
    assert m.base.historic.html_result(html, race(), withdrawal_audit=audit) == {'WIN': []}
    assert audit['verified_withdrawal_races'] == 1


@pytest.mark.parametrize('extra,error', [
    (row('WV', '', 'HK_2020_A003'), 'withdrawal_missing_number'),
    (row('SCR', '3', 'HK_2020_A003'), 'withdrawal_unsupported_status'),
    (row('WV', '1', 'HK_2020_A003'), 'withdrawal_number_collision'),
    (row('WV', '3', None), 'withdrawal_identity_missing'),
    (row('WV', '3', 'HK_2020_A003', 'A004'), 'withdrawal_identity_mismatch'),
    (row('WV', '3', 'HK_2020_A001'), 'withdrawal_identity_collision'),
    (row('WV', '3', 'HK_2020_A003') + row('WX', '3', 'HK_2020_A004'), 'withdrawal_number_collision'),
])
def test_fails_closed_for_ambiguous_rows(patch_identity, extra, error):
    with pytest.raises(ValueError, match=error):
        m.base.historic.html_result(page(extra), race(), withdrawal_audit=Counter())


def test_mismatched_active_results_are_rejected(patch_identity):
    bad = race(); bad['positions'] = {1: 2, 2: 1}
    with pytest.raises(ValueError, match='runner and finish mismatch'):
        m.base.historic.html_result(page(row('WX', '3', 'HK_2020_A003')), bad, withdrawal_audit=Counter())


def test_heading_must_match(patch_identity, monkeypatch):
    monkeypatch.setattr(m.base.historic, '_page_identity', lambda *args: False)
    with pytest.raises(ValueError, match='race/date/venue mismatch'):
        m.base.historic.html_result(page(row('WV', '3', 'HK_2020_A003')), race(), withdrawal_audit=Counter())


def test_six_starters_three_place_entries_remain_unsettled(tmp_path, monkeypatch):
    import gzip
    path = tmp_path / '2023-01-01_1.html.gz'
    with gzip.open(path, 'wt') as f:
        f.write('synthetic')
    pools = {'PLA': [{'combination': str(i), 'dividend_hkd_per_10': 20} for i in (1, 2, 3)]}
    monkeypatch.setattr(m.base.historic, 'html_result', lambda *a, **kw: pools)
    monkeypatch.setattr(m.base.historic, 'payouts', lambda *a: {(1,): 20})
    audit = Counter()
    race_data = {'date': '2023-01-01', 'race': 1, 'positions': {i: i for i in range(1, 7)}, 'finish': [1, 2, 3]}
    assert set(m.dividend_tables(race_data, tmp_path, tmp_path, withdrawal_audit=audit)) == {'WIN'}
    assert audit['six_starters_three_place_dividends'] == 1
    assert audit['excluded_invalid_PLA_pool'] == 1


def test_blank_number_needs_verified_active_roster(patch_identity):
    h = page(row('WV', '', 'HK_2020_A003'))
    a = Counter()
    roster = {1:'HK_2020_A001', 2:'HK_2020_A002'}
    assert m.base.historic.html_result(h, race(), withdrawal_audit=a, roster=roster) == {'WIN': []}
    assert a == {'verified_withdrawal_races': 1, 'verified_blank_number_races': 1}
    for invalid in ({}, {1:roster[1]}, {1:roster[2], 2:roster[1]}):
        with pytest.raises(ValueError):
            m.base.historic.html_result(h, race(), withdrawal_audit=Counter(), roster=invalid)
    with pytest.raises(ValueError, match='withdrawal_identity_collision'):
        m.base.historic.html_result(page(row('WX', '', 'HK_2020_A002')), race(),
                                    withdrawal_audit=Counter(), roster=roster)


def test_unknown_source_cannot_count_as_independent_id(patch_identity):
    h = page(row('WX', '3', 'HK_2020_A003')).replace('href="/horse?', 'href="https://example.invalid/horse?')
    with pytest.raises(ValueError, match='withdrawal_identity_invalid'):
        m.base.historic.html_result(h, race(), withdrawal_audit=Counter())


def test_even_no_scratches_must_match_checked_roster(patch_identity):
    with pytest.raises(ValueError, match='starter_identity_mismatch'):
        m.base.historic.html_result(page(''), race(), withdrawal_audit=Counter(),
                                    roster={1:'HK_2019_A001',2:'HK_2020_A002'})
    with pytest.raises(ValueError, match='withdrawal_unsupported_status'):
        m.base.historic.html_result(page(row('1 平頭馬', '3', 'HK_2020_A003')), race(),
                                    withdrawal_audit=Counter(), roster={1:'HK_2020_A001',2:'HK_2020_A002'})


def test_declared_places_require_whole_page_hash_and_exact_receipt():
    import hashlib
    q = dict(date='2023-12-31', race=1, venue='跑馬地', positions={i:i for i in range(1,7)})
    html = "verified example"
    r = {'page_digest': hashlib.sha256(html.encode()).hexdigest(),
         'starters':6, 'declared':7, 'withdrawn':[7], 'paid':{1:1.4, 2:1.1, 3:2.6}}
    receipts = {(q['date'], 1, q['venue']):r}
    found = r['paid']
    resolve = m._verified_place_count
    assert resolve(q,6,html,q['positions'],found,receipts)==3
    assert resolve(q,6,html,q['positions'],found,None)==2
    for page_text, entries in [(html+'!',found),(html,{1:1.4,2:1.1})]:
        with pytest.raises(ValueError):
            resolve(q,6,page_text,q['positions'],entries,receipts)
    r['withdrawn']=[4]
    with pytest.raises(ValueError):
        resolve(q,6,html,q['positions'],found,receipts)
