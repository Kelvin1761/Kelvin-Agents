import copy

import pytest

import prior_page_identity as page


def raw(names=('Alpha', 'Beta')):
    header = '<div data-component="mobile-sectional-times">'
    blocks = ''.join(f'<a class="sectionals__runner"><span class="runner-number">{i}</span>'
                     f'<span class="runner-info">{name} (1)</span></a>'
                     for i, name in enumerate(names, 1))
    return (header + blocks + ' ' * page.mobile.MIN_BYTES).encode()


def options():
    return {'slot': 'before_score', 'event_id': 71, 'day': '2026-11-20',
            'venue': 'Test Park', 'race': 3, 'captured_at': '2026-11-19T21:00:00Z',
            'scored_at': '2026-11-19T21:01:00Z', 'jump_at': '2026-11-20T03:00:00Z',
            'roster': [{'number': 1, 'name': 'Alpha'}, {'number': 2, 'name': 'Beta'}]}


def test_stable_metadata_without_content_or_names():
    args = options()
    obj = page.make_receipt(raw(), **args)
    assert obj == page.make_receipt(raw(), **copy.deepcopy(args))
    assert 'Alpha' not in str(obj) and 'Beta' not in str(obj)
    assert page.verify_receipt(obj, raw(), **args) == {
        'status': 'matched_conditional_on_external_evidence',
        'independent_source_and_clock_verified': False}
    assert obj['venue'] == 'testpark' and obj['runner_count'] == 2


@pytest.mark.parametrize('kind', ['wrong_name', 'duplicate_number', 'duplicate_name', 'wrong_event',
                                  'late', 'scored_at_jump', 'naive', 'missing_marker', 'bool_number'])
def test_reject_unverified_or_changed_input(kind):
    args = options()
    content = raw()
    if kind == 'wrong_name':
        args['roster'][0]['name'] = 'Someone Else'
    elif kind == 'duplicate_number':
        args['roster'][1]['number'] = 1
    elif kind == 'duplicate_name':
        args['roster'][1]['name'] = 'Alpha'
    elif kind == 'wrong_event':
        args['event_id'] = 0
    elif kind == 'late':
        args['captured_at'] = args['scored_at']
    elif kind == 'scored_at_jump':
        args['scored_at'] = args['jump_at']
    elif kind == 'naive':
        args['captured_at'] = '2026-11-19T21:00:00'
    elif kind == 'missing_marker':
        content = b' ' * page.mobile.MIN_BYTES
    else:
        args['roster'][0]['number'] = True
    with pytest.raises(ValueError):
        page.make_receipt(content, **args)


def test_changed_bytes_and_same_time_conflict():
    args = options()
    content = raw()
    receipt = page.make_receipt(content, **args)
    changed = content + b' '
    with pytest.raises(ValueError, match='receipt mismatch'):
        page.verify_receipt(receipt, changed, **args)
    second = page.make_receipt(changed, **args)
    second['captured_at'] = '2026-11-20T08:00:00+11:00'
    with pytest.raises(ValueError, match='conflicting content'):
        page.verify_receipt(receipt, content, peers=[second], **args)
    second['captured_at'] = '2026-11-19T21:00:01Z'
    assert page.verify_receipt(receipt, content, peers=[second], **args)['status'].startswith('matched')


def test_changed_metadata_never_verifies():
    args = options()
    receipt = page.make_receipt(raw(), **args)
    for key, value in [('event_id', 72), ('race', 4), ('slot', 'other'),
                       ('day', '2026-11-21'), ('venue', 'Other Park')]:
        altered = dict(args, **{key: value})
        with pytest.raises(ValueError):
            page.verify_receipt(receipt, raw(), **altered)


def test_same_number_swapped_horse_and_boolean_receipt_fail():
    args = options()
    with pytest.raises(ValueError, match='roster mismatch'):
        page.make_receipt(raw(('Beta', 'Alpha')), **args)
    receipt = page.make_receipt(raw(), **args)
    receipt['version'] = True
    with pytest.raises(ValueError, match='receipt mismatch'):
        page.verify_receipt(receipt, raw(), **args)
