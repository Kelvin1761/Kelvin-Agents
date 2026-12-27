import json
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import colab_llm
import colab_smoke_llm as smoke


def test_resolve_requires_unique_model():
    assert colab_llm.resolve_files('qwen38', lambda _: ['model-Q4_K_M.gguf', 'mmproj-Q4_K_M.gguf']) == ['model-Q4_K_M.gguf']
    with pytest.raises(ValueError):
        colab_llm.resolve_files('qwen38', lambda _: [])
    with pytest.raises(ValueError):
        colab_llm.resolve_files('qwen4', lambda _: ['config.json'])


def test_score_invalid_json_counts_as_wrong():
    result = {'load_seconds': 2, 'results': [
        {'raw': '{"subject":"A","status":"out"}', 'answer': {'subject': 'A', 'status': 'out'}, 'seconds': 1},
        {'raw': 'invalid', 'answer': {'subject': 'B', 'status': 'out'}, 'seconds': 3}]}
    assert smoke.score(result) == {'samples': 2, 'json_valid_rate': .5, 'field_accuracy': .5, 'seconds_per_sample': 2, 'load_seconds': 2}


def test_smoke_fake_runner_stops_and_records(tmp_path, monkeypatch):
    monkeypatch.setenv('WONGCHOI_CONTROL_STATE_ROOT', str(tmp_path))
    calls = []
    from test_colab_job import finished

    def runner(cmd, **kwargs):
        calls.append(cmd)
        if cmd[1] == 'usage':
            return Mock(returncode=0, stdout='Current balance: 80 compute units\nUsage rate: 0/hr\nActive assignments: 0', stderr='')
        if cmd[1] == 'download':
            Path(cmd[-1]).write_text(json.dumps({'load_seconds': 1, 'results': [{'raw': json.dumps(smoke.SAMPLES[0]['answer']), 'answer': smoke.SAMPLES[0]['answer'], 'seconds': 2}]}))
        return Mock(returncode=0, stdout='', stderr='')
    assert smoke.run('qwen38', 1, runner=finished(runner)) == 0
    assert any(cmd[1] == 'stop' for cmd in calls)
    record = json.loads((tmp_path / 'colab_llm_smoke.jsonl').read_text())
    assert record['field_accuracy'] == 1 and record['cu_before']['balance'] == 80


def test_smoke_invalid_samples():
    with pytest.raises(ValueError):
        smoke.run('qwen4', 19, dry_run=True)
