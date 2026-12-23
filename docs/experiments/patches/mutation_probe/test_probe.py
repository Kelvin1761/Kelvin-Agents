import ast
import json
import subprocess
import sys
from pathlib import Path
import mutate

HERE = Path(__file__).parent


def test_all_kinds_parse_and_ids_stable():
    source = 'def f(date, other, x, y):\n    if date < other and x <= 3:\n        return x + 2\n    return y - 4\n'
    mutants = mutate.generate(source, 'example.py')
    assert {'date_compare', 'compare', 'arithmetic', 'boolean', 'constant', 'return_60'} <= {m['kind'] for m in mutants}
    assert mutants == mutate.generate(source, 'example.py')
    assert len({m['id'] for m in mutants}) == len(mutants)
    for m in mutants:
        ast.parse(mutate.apply(source, m))


def test_fixture_end_to_end(tmp_path):
    root = tmp_path / 'source'
    engine = root / mutate.ENGINE
    engine.mkdir(parents=True)
    for name in mutate.MODULES:
        (engine / name).write_text('value = 0\n')
    (engine / 'scoring.py').write_text('def caught():\n    return 1 + 2\ndef unseen():\n    return 4 + 5\n')
    suite = root / 'suite.py'
    suite.write_text('import importlib.util\np="' + str(mutate.ENGINE / 'scoring.py') + '"\ns=importlib.util.spec_from_file_location("target", p)\nm=importlib.util.module_from_spec(s); s.loader.exec_module(m)\ndef test_caught():\n    assert m.caught() == 3\n')
    # pytest exit 1 is required for classification of assertion failures.
    cmd = tmp_path / 'commands.json'
    cmd.write_text(json.dumps([[sys.executable, '-m', 'pytest', '-q', 'suite.py']]))
    out = tmp_path / 'out'
    run = [sys.executable, str(HERE / 'run_mutants.py'), '--root', str(root), '--output', str(out), '--scratch', str(tmp_path), '--workers', '1', '--commands-json', str(cmd), '--total-seconds', '120']
    subprocess.run(run, check=True, capture_output=True, text=True)
    statuses = {json.loads(p.read_text())['status'] for p in out.glob('*.json') if p.stem not in ('manifest', 'baseline')}
    assert {'killed', 'survived'} <= statuses
    subprocess.run(run, check=True, capture_output=True, text=True)
    text = subprocess.check_output([sys.executable, str(HERE / 'report.py'), str(out)], text=True)
    assert '存活變異' in text and 'scoring.py' in text
