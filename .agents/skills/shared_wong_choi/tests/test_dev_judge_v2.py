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
