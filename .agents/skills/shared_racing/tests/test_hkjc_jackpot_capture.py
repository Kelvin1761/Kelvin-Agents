"""Synthetic only. No real meeting folder, saved profile or browser requests."""
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from test_hkjc_jackpot_summary import BODY
import hkjc_jackpot_capture as c

NOW = datetime(2026, 12, 13, 1, 0, 1, tzinfo=timezone.utc)


def sample(tmp_path):
    folder = tmp_path.resolve() / '2026-12-13_ShaTin'
    folder.mkdir()
    rows = []
    for race in range(1, 12):
        card = f'日期: 2026-12-13\n場次: 第 {race} 場\n地點: 沙田\n時間: {12 + race // 2}:{30 if race % 2 else 0:02d}\n'
        (folder / f'12-13 Race {race} 排位表.md').write_text(card)
        rows.append({'race': race, 'racecard_ok': True})
    (folder / 'Extraction_Readiness.json').write_text(json.dumps({
        'meeting_date': '2026/12/13', 'expected_races': 11, 'races': rows}))
    return folder, {'schema': c.SCHEMA, 'status': 200, 'url': c.URL, 'body': BODY,
                    'independent_time_proof': False, 'sha256': hashlib.sha256(BODY.encode()).hexdigest(),
                    'requested_at': (NOW - timedelta(seconds=2)).isoformat(),
                    'observed_at': NOW.isoformat(), 'server_date': 'Sun, 13 Dec 2026 01:00:01 GMT'}


def test_local_receipt_idempotent_and_rechecked(tmp_path):
    folder, doc = sample(tmp_path)
    root = tmp_path.resolve() / 'control'
    assert c.read_summary(folder, root=root, now=NOW) is None
    for _ in range(2):
        value = c.save_observation(folder, doc, root=root, now=NOW)
        assert value == c.read_summary(folder, root=root, now=NOW)
    assert len(value['starts']) == 11 and value['pools']['三T'][0]['jackpot_hkd'] == 3000000
    assert 'body' not in value and 'server_date' not in value
    path, = root.rglob('*.json')
    assert not list(root.rglob('*.tmp'))
    path.write_bytes(path.read_bytes() + b' ')
    with pytest.raises(ValueError):
        c.read_summary(folder, root=root, now=NOW)


@pytest.mark.parametrize('key,value', [
    ('url', c.URL + '/elsewhere'), ('status', 301), ('status', True), ('schema', 'other'),
    ('sha256', '0' * 64), ('independent_time_proof', True), ('requested_at', '2026-12-13T00:30:00Z'),
    ('observed_at', '2026-12-13T01:00:02Z'), ('requested_at', '2026-12-13T01:00:02Z'),
    ('observed_at', '2026-12-13T01:00:01'), ('server_date', 'Sat, 12 Dec 2026 11:59:59 GMT'),
])
def test_wrong_source_time_or_day(tmp_path, key, value):
    folder, doc = sample(tmp_path)
    doc[key] = value
    with pytest.raises(ValueError):
        c.save_observation(folder, doc, root=tmp_path.resolve(), now=NOW)


@pytest.mark.parametrize('condition', ['wrong_card', 'no_card', 'race_count', 'duplicate_card', 'link', 'first', 'ambiguous'])
def test_no_borrowed_cards_or_older_receipts(tmp_path, condition):
    folder, doc = sample(tmp_path)
    root = tmp_path.resolve() / 'control'
    c.save_observation(folder, doc, root=root, now=NOW)
    card = folder / '12-13 Race 1 排位表.md'
    if condition == 'wrong_card':
        card.write_text(card.read_text().replace('沙田', '跑馬地'))
    elif condition == 'no_card':
        card.unlink()
    elif condition == 'duplicate_card':
        (folder / 'old Race 1 排位表.md').write_text(card.read_text())
    elif condition == 'race_count':
        path = folder / 'Extraction_Readiness.json'
        path.write_text(path.read_text().replace('"expected_races": 11', '"expected_races": 8'))
    elif condition == 'link':
        path, = root.rglob('*.json')
        path.rename(tmp_path / 'elsewhere')
        path.symlink_to(tmp_path / 'elsewhere')
    elif condition == 'first':
        card.write_text(card.read_text().replace('12:30', '12:15'))
    else:
        path, = root.rglob('*.json')
        path.with_name(path.name[:23] + '1' * 64 + '.json').write_text('{}')
    with pytest.raises((ValueError, OSError)):
        c.read_summary(folder, root=root, now=NOW)


def test_exact_first_jump_excluded(tmp_path):
    folder, doc = sample(tmp_path)
    at = datetime.fromisoformat('2026-12-13T04:30:00+00:00')
    doc.update(requested_at=at.isoformat(), observed_at=at.isoformat(),
               server_date='Sun, 13 Dec 2026 04:30:00 GMT')
    with pytest.raises(ValueError):
        c.save_observation(folder, doc, root=tmp_path.resolve(), now=at)


@pytest.mark.parametrize('key,value', [
    ('status', 200.0), ('status', '200'), ('status', None),
    ('server_date', None), ('server_date', '2026-12-13T01:00:01Z'),
    ('server_date', 'Mon, 13 Dec 2026 01:00:01 GMT'),
    ('server_date', 'Sun, 13 Dec 2026 01:00:01 +0000'),
    ('observed_at', '2026-12-13 01:00:01+00:00'),
    ('observed_at', '20261213T010001+0000'),
    ('requested_at', '2026-12-13T01:00Z'),
    ('body', 'X' * (c.MAX_BYTES + 1)),
])
def test_receipt_types_and_precise_times_fail_closed(tmp_path, key, value):
    folder, doc = sample(tmp_path)
    doc[key] = value
    if key == 'body':
        doc['sha256'] = c._sha(value.encode())
    with pytest.raises(ValueError):
        c._validate(doc, folder, NOW)


@pytest.mark.parametrize('key', ['requested_at', 'observed_at', 'server_date', 'body', 'status'])
def test_missing_receipt_key_is_always_value_error(tmp_path, key):
    folder, doc = sample(tmp_path)
    doc.pop(key)
    with pytest.raises(ValueError):
        c._validate(doc, folder, NOW)


def test_invalid_newest_receipt_does_not_fall_back(tmp_path):
    folder, doc = sample(tmp_path)
    root = tmp_path.resolve() / 'control'
    c.save_observation(folder, doc, root=root, now=NOW)
    base = c._archive(root, folder)
    later = NOW + timedelta(seconds=1)
    bad = {**doc, 'observed_at': later.isoformat(), 'status': 200.0}
    raw = json.dumps(bad).encode()
    (base / (c._stamp(later) + '-' + c._sha(raw) + '.json')).write_bytes(raw)
    with pytest.raises(ValueError):
        c.read_summary(folder, root=root, now=later)


def test_invalid_meeting_and_now_are_value_errors_even_with_no_receipts(tmp_path):
    root = tmp_path.resolve() / 'control'
    for name in ('2026-12-13XShaTin', '2026-12-13_Unknown', '2026-12-99_ShaTin'):
        with pytest.raises(ValueError):
            c.read_summary(tmp_path.resolve() / name, root=root, now=NOW)
    with pytest.raises(ValueError):
        c.read_summary(tmp_path.resolve() / '2026-12-13_ShaTin', root=root, now=None)


@pytest.mark.parametrize('name', [
    '2026-12-13_ShaTin (Kelvin)', '2026-12-13 Sha Tin (Heison)',
    '2026-12-13_沙田', '2026-12-13 沙田 (Kelvin)',
])
def test_analyst_folder_aliases_share_receipt_but_validate_each_cards(tmp_path, name):
    import shutil
    folder, doc = sample(tmp_path)
    alias = tmp_path.resolve() / name
    shutil.copytree(folder, alias)
    root = tmp_path.resolve() / 'control'
    c.save_observation(folder, doc, root=root, now=NOW)
    assert c.read_summary(alias, root=root, now=NOW) == c.read_summary(folder, root=root, now=NOW)
    card = alias / '12-13 Race 3 排位表.md'
    card.write_text(card.read_text().replace('沙田', '跑馬地'))
    with pytest.raises(ValueError):
        c.read_summary(alias, root=root, now=NOW)


@pytest.mark.parametrize('name', ['2026-12-13_ShaTin (Other)', '2026-12-13_ShaTin (Kelvin) extra',
                                  '2026-12-13_ShaTin (Kelvin) (Heison)', '2026-12-13_Sha TinBad'])
def test_unrecognized_meeting_aliases_rejected(tmp_path, name):
    with pytest.raises(ValueError):
        c.read_summary(tmp_path.resolve() / name, root=tmp_path.resolve() / 'control', now=NOW)


def test_valid_receipt_cannot_be_reused_once_first_race_starts(tmp_path):
    folder, doc = sample(tmp_path)
    root = tmp_path / 'control'
    first = datetime(2026, 12, 13, 4, 30, tzinfo=timezone.utc)
    c.save_observation(folder, doc, root=root, now=NOW)
    assert c.read_summary(folder, root=root, now=first - timedelta(seconds=1))
    for now in (first, first + timedelta(minutes=1)):
        with pytest.raises(ValueError, match='pre-start'):
            c.read_summary(folder, root=root, now=now)
        with pytest.raises(ValueError, match='pre-start'):
            c.save_observation(folder, doc, root=root, now=now)
