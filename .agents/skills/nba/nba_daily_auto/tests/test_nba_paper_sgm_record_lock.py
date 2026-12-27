"""K221：四個紙上 SGM arm 嘅 record 共用 `_record_day_jsonl`；搶鎖要等（有上限），超時要 raise，唔准靜靜漏紀錄。"""
import fcntl
import hashlib
import json
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import nba_sgm_buffer_shadow as buffer_shadow  # noqa: E402
import nba_sgm_edge as edge  # noqa: E402
from nba_daily_auto import nba_ou_sgm as ou  # noqa: E402
from nba_daily_auto import nba_ou_sgm_ladbrokes as lb  # noqa: E402

DAY = '2026-12-25'
CREATED = '2026-12-24T10:05:00+00:00'          # 悉尼 2026-12-24 21:05（AEDT）
NOW = datetime(2026, 12, 24, 10, 6, tzinfo=timezone.utc)
TAG = 'NYK_MIA'
STAMP = '20261224-210500-123456'               # 同 nba_daily_schedule 封印目錄一樣嘅格式


def _leg(player):
    return {'player': player, 'market': 'pts', 'line': 15, 'side': 'over', 'p_final': .8,
            'probability_model_id': 'nba_engine:ms2:prod', 'minutes_ratio': 1,
            'explain': {'expect': {'mu': 21.0}}, 'signed_buffer': 3, 'price': 1.8}


def _snapshot(tmp_path, day=DAY, created=CREATED):
    snap = tmp_path / '_prediction_snapshots' / STAMP
    snap.mkdir(parents=True)
    files = {
        f'Game_{TAG}_Full_Analysis.md.market_legs.json': {'legs': [_leg('Jalen Brunson'), _leg('Tyler Herro')]},
        f'Sportsbet_Odds_{TAG}.json': {'event_start_time': '2026-12-25T17:00:00Z'},
    }
    entries = []
    for name, value in files.items():
        data = json.dumps(value).encode()
        (snap / name).write_bytes(data)
        entries.append({'name': name, 'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()})
    manifest = {'created_at': created, 'snapshot_role': 'production', 'target_date': day,
                'completeness': 'complete', 'blocked_game_tags': [], 'game_tags': [TAG], 'files': entries}
    (snap / 'manifest.json').write_text(json.dumps(manifest))
    return snap


def _hold(lock_path, seconds, ready):
    with open(lock_path, 'a') as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        ready.set()
        time.sleep(seconds)


ARMS = [
    ('sgm_edge', edge, 'sgm_edge_v1.jsonl', '.sgm_edge_v1.lock',
     lambda snap, root: edge.record(DAY, snap, root, now=NOW)),
    ('sgm_buffer', buffer_shadow, 'sgm_buffer_v1.jsonl', '.sgm_buffer_v1.lock',
     lambda snap, root: buffer_shadow.record(DAY, snap, root, now=NOW)),
    ('ou_over', ou, ou.FILES[ou.OVER], ou.LOCKS[ou.OVER],
     lambda snap, root: ou.record(DAY, snap, root, ou.OVER, now=NOW)),
    ('ou_buffer', ou, ou.FILES[ou.BUFFER], ou.LOCKS[ou.BUFFER],
     lambda snap, root: ou.record(DAY, snap, root, ou.BUFFER, now=NOW)),
    ('ou_ladbrokes', lb, lb.FILE, lb.LOCK,
     lambda snap, root: lb.record(DAY, snap, snap.parent.parent, root, now=NOW)),
]


@pytest.mark.parametrize('name,module,file,lock,call', ARMS, ids=[a[0] for a in ARMS])
def test_record_lock_timeout_raises_and_writes_nothing(tmp_path, monkeypatch, name, module, file, lock, call):
    snap = _snapshot(tmp_path)
    root = tmp_path / 'analysis'
    forward = root / 'forward'
    forward.mkdir(parents=True)
    # 改返每個 arm 實際用緊嗰份 helper 嘅上限（nba_sgm_edge 可能以兩個模組名載入）
    monkeypatch.setitem(module._record_day_jsonl.__globals__, 'RECORD_LOCK_WAIT_S', 0.2)
    ready = threading.Event()
    holder = threading.Thread(target=_hold, args=(forward / lock, 1.0, ready))
    holder.start()
    ready.wait(5)
    try:
        with pytest.raises(TimeoutError, match='record_lock_timeout'):
            call(snap, root)
    finally:
        holder.join()
    assert not (forward / file).exists()


def test_record_waits_past_old_two_second_limit_then_records(tmp_path, monkeypatch):
    """settle 揸住鎖 2.5 秒：舊版 2 秒超時會回 lock_timeout 漏紀錄；而家要等到，照常寫入。"""
    snap = _snapshot(tmp_path, day='2026-12-22', created='2026-12-21T10:00:00+00:00')
    root = tmp_path / 'analysis'
    forward = root / 'forward'
    forward.mkdir(parents=True)
    monkeypatch.setattr(buffer_shadow, 'quote_ranked', lambda odds, legs, calibration, **kwargs:
                        [{'legs': legs, 'status': 'quoted', 'price': 2, 'quote': {'decimal_odds': 2}}])
    ready = threading.Event()
    holder = threading.Thread(target=_hold, args=(forward / '.sgm_buffer_v1.lock', 2.5, ready))
    holder.start()
    ready.wait(5)
    started = time.monotonic()
    try:
        result = buffer_shadow.record('2026-12-22', snap, root, now=datetime(2026, 12, 21, 10, 2, tzinfo=timezone.utc))
    finally:
        holder.join()
    assert result == 'recorded', (forward / 'sgm_buffer_v1.jsonl').read_text()
    assert time.monotonic() - started >= 2.0
    rows = [json.loads(x) for x in (forward / 'sgm_buffer_v1.jsonl').read_text().splitlines()]
    assert [r['row_type'] for r in rows] == ['snapshot', 'quote_attempt', 'decision']


def test_record_lock_ceiling_is_far_above_settle_and_below_subprocess_limit():
    assert 60 <= edge.RECORD_LOCK_WAIT_S < 600


def test_blank_line_rule_kept_per_arm(tmp_path):
    """edge／buffer 原本見空行當壞檔；ou 兩個 arm 原本跳過空行。正常檔（冇空行）兩邊都照讀。"""
    good = json.dumps({'row_type': 'snapshot', 'day': '2026-12-24', 'snapshot_id': STAMP}) + '\n'
    path = tmp_path / 'forward' / 'x.jsonl'
    path.parent.mkdir()
    build = lambda: ([{'row_type': 'snapshot', 'day': DAY}], 'recorded')  # noqa: E731
    path.write_text(good)
    assert edge._record_day_jsonl(path, '.x.lock', DAY, build, allow_blank_lines=False) == 'recorded'
    path.write_text(good + '\n' + good)
    with pytest.raises(ValueError):
        edge._record_day_jsonl(path, '.x.lock', DAY, build, allow_blank_lines=False)
    assert edge._record_day_jsonl(path, '.x.lock', DAY, build) == 'recorded'
    path.write_text(good + '[1, 2]\n')
    with pytest.raises(ValueError, match='invalid_jsonl_row'):
        edge._record_day_jsonl(path, '.x.lock', DAY, build)


def test_record_lock_acquired_after_deadline_does_not_write(tmp_path, monkeypatch):
    from datetime import datetime, timedelta, timezone
    from nba_daily_auto import nba_sgm_edge as edge
    end = datetime(2026, 12, 25, 11, tzinfo=timezone.utc)
    path = tmp_path / 'forward.jsonl'
    monkeypatch.setattr(edge, '_acquire_lock', lambda *a, **kw: True)
    with pytest.raises(edge.RecordWindowMissed):
        edge._record_day_jsonl(path, '.lock', '2026-12-26', lambda: ([{'row_type': 'snapshot'}], 'recorded'),
                               window_end=end, clock=lambda: end)
    assert not path.exists()
    assert edge._record_day_jsonl(path, '.lock', '2026-12-26', lambda: ([{'row_type': 'snapshot', 'day': '2026-12-26'}], 'recorded'),
                                  window_end=end, clock=lambda: end - timedelta(microseconds=1)) == 'recorded'
    assert edge._record_day_jsonl(path, '.lock', '2026-12-26', lambda: ([], 'bad'),
                                  window_end=end, clock=lambda: end) == 'already_recorded'
