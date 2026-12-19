from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import candidate_inputs as audit


def item(**kw):
    return dict({'domain': 'au', 'id': 'draft-a', 'field': 'days_since_last_run',
                 'condition': {'stage': 1}, 'direction': 'model_under', 'pit_safe': True,
                 'mechanism': 'for testing', 'comparator': {'op': 'gt', 'value': '同場賽前中位數'}}, **kw)


def race(stage=1, last=31):
    return dict(date='2026-10-01', prep_stage=stage, field=4, rows=[
        {'features': {'days_since_last': 10}}, {'days_since_last': 15},
        {'days_since_last': 20}, {'days_since_last': last}])


def test_no_predictions_or_results_needed_opposite_directions_preserved():
    same = race()
    for row in same['rows']:
        row['days_since_last'] = 10
    pack = [race(), same, race(None), race(3), race(False), race(last=None), race(last=float('inf'))]
    items = [item(), item(id='draft-b', direction='model_over')]
    result = audit.coverage(pack, items, 'au')
    assert result['evaluated'] == 0 and not result['pit_verified'] and not result['eligible_for_promotion']
    assert result['by_id']['draft-a'] == result['by_id']['draft-b'] == dict(
        constant=1, missing_condition=1, missing_field=2, no_condition_match=2,
        varied=1, varied_days=1, selected_rows=2)
    assert result['by_field']['days_since_last_run']['some_variation'] == 2
    for r in pack:
        r['outcome'] = object()
        for row in r['rows']:
            row['pos'] = object()
    assert audit.coverage(pack, items, 'au') == result


def test_unevaluated_fields_never_use_a_zero_and_median_is_strict():
    r = race()
    del r['rows'][1]['days_since_last']
    unchanged = race()
    for row in unchanged['rows'][1:]:
        row['days_since_last'] = 12
    result = audit.coverage([r, unchanged], [item()], 'au')['by_id']['draft-a']
    assert result == dict(missing_field=1, invariant_group=1, varied_days=0)


@pytest.mark.parametrize('p', [item(field="pos"), item(field="result"), item(direction='increase'),
                               item(pit_safe=False), item(condition={"result": 1}),
                               item(comparator={'op': 'gt', 'value': .5}), item(id='')])
def test_unavailable_or_unsafe_policy_is_rejected(p):
    with pytest.raises(ValueError):
        audit.coverage([race()], [p], 'au')


def test_duplicate_ids_and_unknown_bytes_fail_closed(tmp_path):
    with pytest.raises(ValueError):
        audit.coverage([race()], [item(), item()], 'au')
    p = tmp_path/'sample'
    p.write_text('{invalid json}')
    with pytest.raises(ValueError, match='unverified development'):
        audit._races(p, "au")


@pytest.mark.parametrize('d', ['au', 'hkjc'])
def test_snapshot_identity_and_source_shape(tmp_path, monkeypatch, d):
    path = tmp_path/'sample'
    key = 'rows' if d == 'au' else 'horses'
    event = {'date':'2026-09-10', 'meeting':'Synthetic', 'race': 2, 'field':2, key:[{'n':1},{'n':2}]}

    def seal():
        value = {'races':[event]} if d == 'au' else event
        path.write_text(audit.json.dumps(value))
        monkeypatch.setitem(audit.PIN, d, (audit.hashlib.sha256(path.read_bytes()).hexdigest(),
                                           '2026-09-01','2026-09-20'))
    seal()
    assert audit._races(path, d)[0]['rows'] == event[key]
    event[key][0]['n'] = 2
    seal()
    with pytest.raises(ValueError):
        audit._races(path, d)
    event['date'] = '2026-10-01'
    seal()
    with pytest.raises(ValueError, match='outside development dates'):
        audit._races(path, d)


def test_inconsistent_size_stays_in_denominator_without_accessing_values():
    missing = dict(race(), field=5)
    result = audit.coverage([missing, race()], [item()], 'au')
    assert result['races'] == 2 and result['by_id']['draft-a'] == dict(
        varied=1, selected_rows=2, varied_days=1, field_count_mismatch=1)


def example_hk():
    return {'date': '2022-01-02', 'venue': '沙田', 'distance': 1200, 'field': 4, 'rows': [
        {'f': {'speed_score': x, 'jockey_score': x/2}, 'm': {'sectional': 42},
         'o': {'_draw_group': 'good'}, 'pos': x, 'raw': 110-x} for x in range(1, 5)]}


def test_projection_uses_registered_names_never_derives_from_results_or_draw_score():
    source = example_hk()
    [mapped] = audit.hk_features([source])
    assert set(mapped) == {'date', 'venue', 'distance', 'field', 'rows'}
    assert 'features' not in source['rows'][0]
    assert mapped['rows'][0] == {'features': {'speed_score':1, 'jockey_score':.5, 'sectional':42}}
    a = item(domain='hkjc', field='speed_score', condition={'distance':1200})
    b = item(domain='hkjc', field='sectional', id='other', condition={})
    c = item(domain='hkjc', field='jockey_score', id='draw', condition={'_draw_group':'good'})
    report = audit.coverage([mapped], [a,b,c], 'hkjc')
    assert report['by_id'][a['id']]['selected_rows'] == 2
    assert report['by_id']['other']['constant'] == 1
    assert report['by_id']['draw']['missing_condition'] == 1


@pytest.mark.parametrize("location", ['race','row','features','wrong_block','none'])
def test_no_ambiguous_name_resolution(location):
    r = example_hk()
    first = r['rows'][0]
    if location == 'race':
        r['sectional'] = 32
    elif location == 'row':
        first['sectional'] = 42
    elif location == 'features':
        first['features'] = {'jockey_score': 17}
    elif location == 'wrong_block':
        first['m']['speed_score'] = 43
    else:
        first['m'] = None
    with pytest.raises(ValueError):
        audit.hk_features([r])


@pytest.mark.parametrize("count", [None, True, 0, 3, 4.0, '4'])
def test_denominator_never_guessed(count):
    r = race()
    if count is None:
        del r['field']
    else:
        r['field'] = count
    result = audit.coverage([r], [item()], 'au')
    assert result['by_id']['draft-a'] == {'field_count_mismatch': 1, 'varied_days': 0}


def test_repeat_projection_has_no_path_growth():
    source = example_hk()
    audit.hk_features([source])
    paths = list(sys.path)
    audit.hk_features([source])
    assert sys.path == paths
    source['rows'][0]['features'] = None
    with pytest.raises(ValueError, match='missing matrix block'):
        audit.hk_features([source])
