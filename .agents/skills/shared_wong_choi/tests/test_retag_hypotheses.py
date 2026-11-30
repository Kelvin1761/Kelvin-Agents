import copy
import importlib.util
import json
import sys
from pathlib import Path
import pytest

HERE = Path(__file__).resolve()
path = HERE.parents[1] / 'scripts' / 'retag_hypotheses.py'
spec = importlib.util.spec_from_file_location('retag_hypotheses', path)
retag = importlib.util.module_from_spec(spec)
spec.loader.exec_module(retag)
sys.path.insert(0, str(HERE.parents[3] / 'shared_racing' / 'scripts'))


def _rows():
    rows = [{'id': f'other-{i}', 'state': 'watching'} for i in range(1, 20)]
    for i, (ident, state, cohort, direction) in retag.LOCK.items():
        domain = ident.split('-')[1]
        rows[i - 1] = {'id': ident, 'domain': domain, 'state': state, 'cohort': list(cohort),
                       'direction': direction, 'arm': None, 'born': '2026-11-28'}
    return rows


def test_dry_run_and_guarded_apply(tmp_path, capsys):
    ledger = tmp_path / 'hypotheses.jsonl'
    rows = _rows()
    rows[6]['note'] = '舊備註'
    rows[5].update(why='child-why', evidence=[{'date': '2026-11-26', 'why': 'ev1'}])
    rows[13].update(why='au-why', source_day='2026-11-28')
    original = ''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in rows)
    ledger.write_text(original, encoding='utf-8')
    retag.execute(ledger)
    assert ledger.read_text(encoding='utf-8') == original and '#19' in capsys.readouterr().out
    retag.execute(ledger, apply=True)
    result = [json.loads(line) for line in ledger.read_text(encoding='utf-8').splitlines()]
    assert result[13]['merged_into'] == result[8]['id']
    assert result[5]['merged_into'] == result[6]['id'] and result[6]['state'] == 'watching'
    assert '舊備註' in result[6]['note'] and '獨立預先登記 forward' in result[6]['note'] and '0.9 市場' in result[6]['note']
    assert result[6]['cohort'] == ['gap:模型低過市場 ≥5pp'] and result[6]['direction'] == 'model_under'
    assert result[8]['cohort'] == ['days:休 ≥90 日'] and '≥90' in result[8]['note']
    assert any(e.get('old_cohort') == ['prep:久休復出'] for e in result[8]['evidence'])
    assert result[8]['state'] == 'watching' and result[8]['arm'] is None and result[8]['born'] == '2026-12-01'
    assert any(e.get('old_born') == '2026-11-28' for e in result[8]['evidence'])
    assert any(e.get('id') == result[5]['id'] and e.get('why') == 'child-why' for e in result[6]['evidence'])
    assert any(e.get('why') == 'ev1' for e in result[6]['evidence'])
    assert any(e.get('id') == result[13]['id'] and e.get('why') == 'au-why' for e in result[8]['evidence'])
    assert result[10]['state'] == 'watching'          # NBA row 11：舊 covered 冇 arm → watching
    assert list(tmp_path.glob('*.bak_*'))[0].read_text(encoding='utf-8') == original


def test_refuses_judged_or_changed_old_values_per_row():
    for bad in ({'state': 'supported'}, {'judged_at': '2026-11-30'}, {'state': 'merged'},
                {'cohort': ['tag:改咗']}, {'direction': 'model_under'}):
        rows = _rows()
        before = copy.deepcopy(rows)
        rows[2].update(bad)                       # row 3（單獨）
        after = copy.deepcopy(rows)
        refused = []
        retag.retag(rows, refused)
        assert len(refused) == 1 and 'H-au-2026-11-26-1' in refused[0]
        assert rows[2] == after[2] and rows[3]['state'] == 'watching' != before[3]['state']   # 嗰列唔郁，其他照做


def test_changed_member_blocks_whole_merge_group():
    rows = _rows()
    rows[13]['cohort'] = ['days:休 ≥90 日', 'x']          # row 14 改咗
    refused = []
    retag.retag(rows, refused)
    assert rows[8]['cohort'] == ['prep:久休復出'] and rows[13].get('merged_into') is None
    assert any('AU 9/14' in r for r in refused)
    rows = _rows()
    rows[9]['state'] = 'watching'                          # 網球 row 10 唔係預期
    refused = []
    retag.retag(rows, refused)
    assert rows[5].get('merged_into') is None and rows[6]['state'] == 'watching'
    assert any('tennis merge' in r for r in refused)


def test_id_mismatch_is_fatal():
    rows = _rows()
    rows[8]['id'] = 'x'
    with pytest.raises(ValueError):
        retag.retag(rows)


def test_legacy_covered_with_valid_arm_is_kept(monkeypatch):
    rows = _rows()
    rows[2]['arm'] = 'a1'
    monkeypatch.setattr(retag.review_ai, 'arm_covers', lambda *a: True)
    retag.retag(rows)
    assert rows[2]['state'] == 'covered' and rows[3]['state'] == 'watching'


def test_exact_90_day_boundary_belongs_to_merged_cohort():
    import post_review
    assert retag.NEW_COHORT_9 == ['days:休 ≥90 日']
    assert post_review._days_bin(90) == 'days:休 ≥90 日'.split(':', 1)[1]      # 啱啱 90 日入主列
    assert post_review._days_bin(89) == '隔 36–89 日'
    assert post_review._days_bin(91) == '休 ≥90 日'
