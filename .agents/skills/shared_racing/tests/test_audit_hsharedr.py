import json
import multiprocessing
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import field_health as F
import ledger_io as L
import miss_autopsy as A


def _write(path, n, start):
    start.wait()
    F.write_ledger(Path(path), [{'week': f'2026-W{n:02}', 'source': 'leaf', 'field': 'x'}])


def test_parallel_and_rerun(tmp_path):
    path = tmp_path / 'ledger'
    start = multiprocessing.Event()
    ps = [multiprocessing.Process(target=_write, args=(str(path), n, start)) for n in (1, 2)]
    for p in ps: p.start()
    start.set()
    for p in ps:
        p.join(10)
        assert p.exitcode == 0
    rows = L.read_jsonl(path)
    assert len(rows) == 2
    assert {r['week'] for r in rows} == {'2026-W01', '2026-W02'}
    F.write_ledger(path, [{'week': '2026-W01', 'source': 'leaf', 'field': 'x'}])
    rows = L.read_jsonl(path)
    assert len(rows) == 2
    assert {r['week'] for r in rows} == {'2026-W01', '2026-W02'}


def test_corrupt_quarantine_and_failure_preserves_original(tmp_path, monkeypatch):
    path = tmp_path / 'ledger'
    original = '{broken\n' + json.dumps({'week': '2026-W01', 'source': 'leaf', 'field': 'x'}) + '\n'
    path.write_text(original)
    target = L.quarantine_path(path)
    target.mkdir()
    with pytest.raises(OSError): F.write_ledger(path, [])
    assert path.read_text() == original
    target.rmdir()
    F.write_ledger(path, [])
    assert target.read_text() == '{broken\n'
    assert len(L.read_jsonl(path)) == 1


def test_atomic_failure_keeps_old_report(tmp_path, monkeypatch):
    path = tmp_path / 'report'
    path.write_text('old')
    monkeypatch.setattr(L.os, 'replace', lambda *args: (_ for _ in ()).throw(OSError('fail')))
    with pytest.raises(OSError): L.atomic_write_text(path, 'new')
    assert path.read_text() == 'old'
    assert list(tmp_path.iterdir()) == [path]


def test_missing_csv_fails_record_and_cli(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(F.dc, 'logic_files', lambda *args: [])
    monkeypatch.setattr(F.dc, 'resolve_root', lambda *args: tmp_path)
    monkeypatch.setattr(F, 'results_csv_path', lambda *args: tmp_path / 'missing.csv')
    with pytest.raises(FileNotFoundError): F.record('au', tmp_path, None, tmp_path / 'ledger')
    assert F.main(['--platform', 'au', '--record', '--ledger', str(tmp_path / 'ledger')]) != 0
    assert 'CSV' in capsys.readouterr().err


def test_skip_messages_distinct():
    msgs = [A.render_markdown({'status': s}) for s in ('no_results', 'unverifiable', 'excluded')]
    assert len(set(msgs)) == 3
    assert '未有賽果' in msgs[0] and '核唔到' in msgs[1] and '排除' in msgs[2]


def test_unreadable_logic_fails_record(tmp_path):
    meeting = tmp_path / '2026-12-20_Test'
    meeting.mkdir()
    (meeting / 'Race_1_Logic.json').write_text('{broken')
    with pytest.raises(ValueError, match='Logic'):
        F.record('hkjc', tmp_path, '2026-12-01', tmp_path / 'ledger')
    assert not (tmp_path / 'ledger').exists()

@pytest.mark.parametrize('failed_read', [2, 3])
def test_later_logic_read_failure_does_not_write_ledger(tmp_path, monkeypatch, failed_read):
    import builtins
    meeting = tmp_path / '2026-12-20_Test'
    meeting.mkdir()
    logic = meeting / 'Race_1_Logic.json'
    logic.write_text(json.dumps({'horses': {str(i): {'python_auto': {
        'feature_scores': {'jockey_score': 50 + i},
        'feature_evidence_state': {'jockey_score': 'full'},
        'score_provenance': {'jockey_score': 'observed'},
    }} for i in range(3)}}))
    real_open = builtins.open
    reads = 0

    def flaky_open(path, *args, **kwargs):
        nonlocal reads
        if str(path) == str(logic):
            reads += 1
            if reads == failed_read:
                raise OSError('simulated read failure')
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr(builtins, 'open', flaky_open)
    with pytest.raises((OSError, ValueError)):
        F.record('hkjc', tmp_path, '2026-12-01', tmp_path / 'ledger')
    assert not (tmp_path / 'ledger').exists()
