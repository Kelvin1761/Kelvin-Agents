import importlib.util
import json
from pathlib import Path

path = Path(__file__).resolve().parents[1] / 'scripts' / 'retag_hypotheses.py'
spec = importlib.util.spec_from_file_location('retag_hypotheses', path)
retag = importlib.util.module_from_spec(spec)
spec.loader.exec_module(retag)


def test_dry_run_and_guarded_apply(tmp_path, capsys):
    ledger = tmp_path / 'hypotheses.jsonl'
    rows = [{'id': retag.EXPECTED.get(i, f'other-{i}'), 'state': 'covered'} for i in range(1, 20)]
    original = ''.join(json.dumps(r) + '\n' for r in rows)
    ledger.write_text(original)
    retag.execute(ledger)
    assert ledger.read_text() == original and '#19' in capsys.readouterr().out
    retag.execute(ledger, apply=True)
    result = [json.loads(line) for line in ledger.read_text().splitlines()]
    assert result[13]['merged_into'] == result[8]['id']
    assert result[5]['merged_into'] == result[6]['id'] and result[6]['state'] == 'watching'
    assert list(tmp_path.glob('*.bak_*'))[0].read_text() == original
