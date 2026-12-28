import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from hkjc_racing_engine.features.speed import SpeedScorer
from hkjc_racing_engine import foreign_scored


def test_distance_opt_in_requires_current_distance_count(monkeypatch):
    def route(text):
        s = SpeedScorer({'_data': {'best_distance': text}}, {'distance': '1200m'})
        s.compute()
        return s.route_fit

    monkeypatch.setenv('WC_HKJC_FIX_SAMEDIST', '0')
    assert route('1200m | 今仗 1200m = 未跑過')[0] == 1.5
    monkeypatch.delenv('WC_HKJC_FIX_SAMEDIST', raising=False)
    assert route('1200m | 今仗 1200m = 未跑過')[0] == -1.5
    assert route('1400m | 今仗 1200m = 0場')[0] == -1.5
    assert route('1400m | 今仗 1200m = 2場')[0] == 1.5
    assert not route('1200m | 今仗 1200m = 同程適配')


def test_foreign_starts_opt_in_and_local_evidence(monkeypatch):
    h = {'hk_starts': 0, 'hk_starts_source': 'facts_hk_starts', '_data': {'total_starts': 10}}
    monkeypatch.setenv('WC_HKJC_FIX_FOREIGN_STARTS', '0')
    assert foreign_scored.hk_starts(h) == 10
    monkeypatch.delenv('WC_HKJC_FIX_FOREIGN_STARTS', raising=False)
    assert foreign_scored.hk_starts(h) == 0
    assert foreign_scored.hk_starts({'hk_starts': 2, 'hk_starts_source': 'facts_hk_starts', '_data': {'total_starts': 10}}) == 2
    assert foreign_scored.hk_starts({'hk_starts': 0, 'hk_starts_source': 'facts_hk_starts', 'last_6_finishes': '1/3', '_data': {'total_starts': 10}}) == 2
    assert foreign_scored.hk_starts({'hk_starts': 0, '_data': {'total_starts': 10}}) == 10
    assert foreign_scored.hk_starts({**h, 'career_tag': 'HISTORY_UNVERIFIED'}) == 10
    assert foreign_scored.hk_starts({'hk_starts': 0, '_data': {'hk_starts': 2, 'hk_starts_source': 'facts_hk_starts', 'total_starts': 10}}) == 2
    assert foreign_scored.hk_starts({'_data': {'total_starts': 10}}) == 10


def test_verified_hk_starts_counts_actual_runs_in_detail(monkeypatch):
    monkeypatch.delenv('WC_HKJC_FIX_FOREIGN_STARTS', raising=False)
    horse = {'hk_starts': 0, 'hk_starts_source': 'facts_hk_starts', '_data': {}}
    for finishes, expected in [
        (['退出名 -', 'WV名 -', 'WX', 'VOID名 -', '名 -', ''], 0),
        (['5名 2.5', '1 平頭馬名 0', 'PU名 -', 'DNF', 'WV名 -'], 4),
        (['SCR名 -', 'TNP名 -'], 2),  # EXP-20261216-18 count semantics
    ]:
        horse['_data']['recent_6_detail'] = ' | '.join(
            f'第{i}仗(01/11/2026 第三班): {finish}' for i, finish in enumerate(finishes, 1))
        assert foreign_scored.hk_starts(horse, _legacy=True) == len(finishes)
        assert foreign_scored.hk_starts(horse) == expected
        assert foreign_scored.hk_starts(horse) == expected


def test_flags_and_csv_and_tags(monkeypatch):
    import csv
    import io
    from hkjc_racing_engine import renderer, tags

    monkeypatch.delenv('WC_HKJC_FIX_SAMEDIST', raising=False)
    monkeypatch.delenv('WC_HKJC_FIX_FOREIGN_STARTS', raising=False)
    horse = {'horse_name': '測試馬', 'hk_starts': 0, 'hk_starts_source': 'facts_hk_starts',
             '_data': {'best_distance': '1400m | 今仗 1200m = 0場', 'total_starts': 10}}
    SpeedScorer(horse, {'distance': '1200m'}).compute()
    assert foreign_scored.hk_starts(horse) == 0
    assert horse['fix_flags'] == {'foreign_starts_fixed': True}
    horse['python_auto'] = {}
    logic = {'race_analysis': {}, 'horses': {'1': horse}}
    row = next(csv.DictReader(io.StringIO(renderer.render_race_csv(logic))))
    assert set(row['fix_flags'].split(',')) == set(horse['fix_flags'])
    chips = tags.horse_tags('1', horse, {}, runs=[], meta={})['note']
    assert not [t for t in chips if t['key'] in horse['fix_flags']]   # D20：港績修正只影響紙上版，唔出「試上線」
    chips = tags.horse_tags('1', {**horse, 'fix_flags': {'samedist_fixed': True}}, {}, runs=[], meta={})['note']
    assert [t['label'] for t in chips if t['key'] == 'samedist_fixed'] == ['同程修正・試上線']


def test_no_flags_without_local_trigger(monkeypatch):
    monkeypatch.delenv('WC_HKJC_FIX_SAMEDIST', raising=False)
    monkeypatch.delenv('WC_HKJC_FIX_FOREIGN_STARTS', raising=False)
    horse = {'hk_starts': 2, 'hk_starts_source': 'facts_hk_starts',
             '_data': {'best_distance': '1400m | 今仗 1200m = 2場', 'total_starts': 2}}
    SpeedScorer(horse, {'distance': '1200m'}).compute()
    foreign_scored.hk_starts(horse)
    assert not horse.get('fix_flags')


def test_foreign_flag_compares_legacy_and_wins_over_samedist(monkeypatch):
    monkeypatch.delenv('WC_HKJC_FIX_FOREIGN_STARTS', raising=False)
    h = {'hk_starts': 2, 'hk_starts_source': 'facts_hk_starts', '_data': {'total_starts': 10}}
    assert foreign_scored.hk_starts(h) == 2
    assert not h.get('fix_flags')
    h['hk_starts'] = 0
    h['fix_flags'] = {'samedist_fixed': True}
    assert foreign_scored.hk_starts(h) == 0
    assert h['fix_flags'] == {'foreign_starts_fixed': True}
    h['_data']['best_distance'] = '1400m | 今仗 1200m = 0場'
    SpeedScorer(h, {'distance': '1200m'}).compute()
    assert h['fix_flags'] == {'foreign_starts_fixed': True}
