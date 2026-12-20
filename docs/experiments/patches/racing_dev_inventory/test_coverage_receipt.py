import copy
from datetime import datetime, timezone
import json
from pathlib import Path
from unittest.mock import patch

import pytest
import coverage_receipt as receipt


def test_replay_and_detect_mutations(tmp_path):
    queue, au, hk = (tmp_path / x for x in ('q', 'au', 'hk'))
    rows = [{'id': d, 'domain': d, 'field': 'x', 'direction': 'model_over',
             'condition': {}, 'comparator': {'op': 'gt', 'value': 'median'}} for d in ('au', 'hkjc')]
    queue.write_text('\n'.join(map(json.dumps, rows)))
    au.write_text('synthetic au')
    hk.write_text('synthetic hk')
    clock = datetime(2026, 1, 1, tzinfo=timezone.utc)
    def output(domain):
        return {'by_id': {domain: {'varied': 1, 'missing_field': 2}}, 'races': 3}
    kwargs = dict(au_dev=au, hk_dev=hk, source_version='v', recorded_at=clock, as_of=clock)
    with patch.object(receipt.research_worklist, 'inspect', return_value={
             'source_sha256': receipt._file(queue), 'evaluated': 0, 'model_promotion_allowed': False}), \
         patch.object(receipt.candidate_inputs, 'audit', return_value=output('au')), \
         patch.object(receipt.candidate_inputs, 'hk_diagnostic', return_value=output('hkjc')):
        original = receipt.create(tmp_path, queue, **kwargs)
        assert receipt.verify(original, tmp_path, queue, **kwargs)
        assert all(not Path(key).is_absolute() for key in original['code_sha256'])
        assert receipt.verify(json.loads(json.dumps(original)), tmp_path, queue, **kwargs)
        bad = dict(original, eligible_for_promotion=0)
        with pytest.raises(ValueError):
            receipt.verify(bad, tmp_path, queue, **kwargs)
        changed = copy.deepcopy(original)
        changed['coverage']['au']['by_id']['au']['varied'] = 2
        with pytest.raises(ValueError):
            receipt.verify(changed, tmp_path, queue, **kwargs)
        au.write_text('changed')
        with pytest.raises(ValueError):
            receipt.verify(original, tmp_path, queue, **kwargs)


def test_comparison_ignores_ids_and_preserves_counts():
    row = {'id': 'a', 'domain': 'au', 'field': 'x', 'direction': 'model_over',
           'condition': {}, 'comparator': {'op': 'gt', 'value': 'median'}}
    one = receipt._comparison([row], {'by_id': {'a': {'missing_field': 2}}}, 'au')
    row['id'] = 'b'
    assert one == receipt._comparison([row], {'by_id': {'b': {'missing_field': 2}}}, 'au')
    assert one != receipt._comparison([row], {'by_id': {'b': {'missing_field': 1}}}, 'au')
