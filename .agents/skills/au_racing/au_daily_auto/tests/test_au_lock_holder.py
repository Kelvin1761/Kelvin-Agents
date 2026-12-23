import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import au_daily_schedule as S  # noqa: E402


def test_waiter_can_name_the_holder_and_never_erases_it(tmp_path, monkeypatch):
    monkeypatch.setattr(S, 'AU_RACING', str(tmp_path))
    monkeypatch.setattr(S.sys, 'argv', ['au_daily_schedule.py', '--mode', 'midday'])
    assert S.lock_holder() == '冇紀錄'
    with S.single_run_lock() as held:
        assert held
        with S.single_run_lock() as second:
            assert second is False
        said = S.lock_holder()
        assert f'pid {os.getpid()}（仲跑緊）' in said and '--mode midday' in said
    record = tmp_path / '.au_daily_schedule.lock.holder.json'
    record.write_text(json.dumps({**json.loads(record.read_text()), 'pid': 2 ** 22 + 12345}))
    assert '已經完咗' in S.lock_holder()


def test_unwritable_record_does_not_stop_the_run(tmp_path, monkeypatch):
    monkeypatch.setattr(S, 'AU_RACING', str(tmp_path))
    (tmp_path / '.au_daily_schedule.lock.holder.json').mkdir()
    with S.single_run_lock() as held:
        assert held
