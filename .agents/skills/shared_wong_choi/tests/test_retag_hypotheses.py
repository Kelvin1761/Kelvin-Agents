import importlib.util
import json
from pathlib import Path
import pytest

path = Path(__file__).resolve().parents[1] / 'scripts' / 'retag_hypotheses.py'
spec = importlib.util.spec_from_file_location('retag_hypotheses', path)
retag = importlib.util.module_from_spec(spec)
spec.loader.exec_module(retag)


def _rows():
    return [{'id': retag.EXPECTED.get(i, f'other-{i}'), 'state': 'covered'} for i in range(1, 20)]


def test_dry_run_and_guarded_apply(tmp_path, capsys):
    ledger = tmp_path / 'hypotheses.jsonl'
    rows = _rows()
    rows[6]['note'] = '舊備註'
    rows[8]['cohort'] = ['days:休 >90 日']
    rows[5].update(cohort=['gap:x'], why='child-why', evidence=[{'date': '2026-11-26', 'why': 'ev1'}])
    rows[13].update(cohort=['days:休 >90 日'], why='au-why', source_day='2026-11-28')
    original = ''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in rows)
    ledger.write_text(original, encoding='utf-8')
    retag.execute(ledger)
    assert ledger.read_text(encoding='utf-8') == original and '#19' in capsys.readouterr().out
    retag.execute(ledger, apply=True)
    result = [json.loads(line) for line in ledger.read_text(encoding='utf-8').splitlines()]
    assert result[13]['merged_into'] == result[8]['id']
    assert result[5]['merged_into'] == result[6]['id'] and result[6]['state'] == 'watching'
    assert '舊備註' in result[6]['note'] and '市場收縮假設' in result[6]['note']
    assert result[8]['cohort'] == ['days:休 ≥90 日'] and '≥90' in result[8]['note']
    assert any(e.get('id') == result[5]['id'] and e.get('cohort') == ['gap:x'] and e.get('why') == 'child-why'
               for e in result[6]['evidence'])
    assert any(e.get('why') == 'ev1' for e in result[6]['evidence'])
    assert any(e.get('id') == result[13]['id'] and e.get('why') == 'au-why' for e in result[8]['evidence'])
    assert list(tmp_path.glob('*.bak_*'))[0].read_text(encoding='utf-8') == original


def test_refuses_judged_or_unexpected_state():
    for bad in ({'state': 'supported'}, {'state': 'watching', 'judged_at': '2026-11-30'}, {'state': 'merged'}):
        rows = _rows()
        rows[2].update(bad)
        with pytest.raises(ValueError):
            retag.retag(rows)
