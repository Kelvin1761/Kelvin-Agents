import json
import sys
from pathlib import Path

import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import dev_judge
import colab_job


def test_triage_keeps_drafts_and_sports_pending(tmp_path):
    path = tmp_path / 'hypothesis_queue.jsonl'
    rows = [{'id': 'a', 'domain': 'au', 'state': 'pending_review'},
            {'id': 'b', 'domain': 'nba', 'state': 'pending_review'},
            {'id': 'c', 'domain': 'tennis', 'state': 'dev_rejected'}]
    path.write_text(''.join(json.dumps(x) + '\n' for x in rows))
    before = path.read_bytes()
    preview = dev_judge.run_queue(path, limit=2)
    assert path.read_bytes() == before
    assert preview[0]['state'] == 'pending_review'
    assert preview[1]['state'] == 'pending_pack'
    assert dev_judge.run_queue(path, dry_run=False, limit=2) == preview
    assert json.loads(path.read_text().splitlines()[2]) == rows[2]


def test_pack_checks_all_dates_and_duplicates(monkeypatch, tmp_path):
    split = {'keys': ['2024-01-01', '2024-01-02'], 'manifest_sha256': 'a' * 64}
    rows = [{'date': '2024-01-01', 'meeting': 'm', 'race': 1}]
    monkeypatch.setattr(dev_judge.learning_split, 'read_split', lambda *args: split)
    monkeypatch.setattr(dev_judge.learning_split, 'read_dev', lambda *args, **kwargs: (rows, 'b' * 64))
    with pytest.raises(ValueError, match='every'):
        dev_judge.racing_pack(tmp_path, 'hkjc')
    rows.append({'date': '2024-01-02', 'meeting': 'n', 'race': 1})
    pack = dev_judge.racing_pack(tmp_path, 'hkjc')
    dev_judge.write_pack(tmp_path, 'hkjc')
    assert (tmp_path / 'learning/splits_v2/hkjc.dev.json').exists()
    with pytest.raises(FileExistsError):
        dev_judge.write_pack(tmp_path, 'hkjc')
    rows.append(rows[-1])
    with pytest.raises(ValueError, match='duplicate'):
        dev_judge.racing_pack(tmp_path, 'hkjc')


def test_paired_bootstrap_direction_and_validation():
    pairs = [{'id': str(i), 'date': f'2024-01-{i:02d}', 'baseline_loss': 1., 'candidate_loss': .9} for i in range(1, 6)]
    result = colab_job.paired_bootstrap(pairs, seed=7, iterations=1000)
    assert result['effect_candidate_minus_baseline'] == pytest.approx(-.1)
    assert result['p_one_sided'] == pytest.approx(1 / 1001)
    assert colab_job.paired_bootstrap(pairs, seed=7, iterations=1000) == result
    with pytest.raises(ValueError, match='duplicate'):
        colab_job.paired_bootstrap(pairs + [pairs[0]], seed=7)


def test_queue_requires_specificity_and_explicit_path(tmp_path, monkeypatch, capsys):
    proposal = {'id': 'valid', 'domain': 'hkjc', 'state': 'pending_review',
                'field': 'speed_score', 'condition': {'distance': 1200},
                'comparator': {'op': 'gt', 'value': 50}, 'direction': 'model_under',
                'mechanism': 'speed', 'pit_safe': True}
    path = tmp_path / 'queue.jsonl'
    path.write_text(json.dumps(proposal) + '\n')
    assert dev_judge.main(['--queue', str(path)]) == 0
    assert json.loads(capsys.readouterr().out)[0]['state'] == 'queued'
    assert json.loads(path.read_text())['state'] == 'pending_review'
    dev_judge.main(['--queue', str(path), '--apply'])
    assert json.loads(path.read_text())['state'] == 'queued'


def test_replay_respects_frozen_dates_and_does_not_decode_later_record(tmp_path, monkeypatch):
    import replay_dev_pack as packs
    day = '2024-07-14'
    replay = tmp_path / 'hk.jsonl'
    race = {'date': day, 'meeting': 'm', 'race': 1, 'venue': '沙田', 'distance': 1200,
            'awt': False, 'picks': [1], 'horses': [{'n': 1, 'pos': 1, 'f': {'speed_score': 60}}]}
    replay.write_text(json.dumps(race) + '\n' + '{"date": "2024-08-01", invalid later content\n')
    monkeypatch.setattr(packs.learning_split, 'read_split', lambda *args: {'keys': [day], 'manifest_sha256': 'a' * 64})
    pack = packs.build(tmp_path, 'hkjc', replay)
    assert pack['race_count'] == 1
    assert pack['records'][0]['rows'][0]['features']['speed_score'] == 60


def test_au_replay_is_not_opened_when_frozen_dates_differ(tmp_path):
    import replay_dev_pack as packs
    folder = tmp_path / 'pack'
    folder.mkdir()
    (folder / 'manifest.json').write_text(json.dumps({'dev_end': '2026-11-23', 'dev_dates_count': 1}))
    (folder / 'dev_dates.json').write_text(json.dumps(['2026-11-23']))
    with pytest.raises(ValueError, match='replay not opened'):
        list(packs.au_records(tmp_path, {'2026-11-19'}))
