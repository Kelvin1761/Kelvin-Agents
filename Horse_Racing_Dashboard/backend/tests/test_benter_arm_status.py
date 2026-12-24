"""Tests for AU & HKJC Benter shadow per-arm status summaries."""
import json
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

import services.au_benter_display as au_display  # noqa: E402
import services.hkjc_benter_display as hkjc_display  # noqa: E402


def _switch_label(day):
    from datetime import date
    d = date.fromisoformat(day)
    return f'新版{d.month}月{d.day}日起計'


def _by_arm(items):
    return {item['arm']: item for item in items}


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in rows), encoding='utf-8')


def _au_settled_day_rows(day_s: str, *, races=(1, 2), sb_v2=True):
    meeting = f'{day_s} Randwick Race 1-8'
    sb_win_cv = au_display.CODE_VERSIONS['sb_early'] if sb_v2 else 'au-sb-win-code-v1'
    sb_pla_cv = au_display.CODE_VERSIONS['sb_place_early'] if sb_v2 else 'place-code-v1'
    preds, results = [], []
    for race in races:
        base = {'day': day_s, 'meeting': meeting, 'race': race}
        preds.extend([
            {**base, 'arm': 'bf_t10', 'p': {'Horse A': 0.4}, 'pi': {'Horse A': 0.3}, 'f': {'Horse A': 0.5}},
            {**base, 'arm': 'sb_early', 'code_version': sb_win_cv,
             'p': {'Horse A': 0.4}, 'pi': {'Horse A': 0.3}, 'f': {'Horse A': 0.5}},
            {**base, 'arm': 'bf_place_t10', 'code_version': au_display.CODE_VERSIONS['bf_place_t10'],
             'k': 3, 'field': {'1': 'Horse A'}, 'p': {'Horse A': 0.4}, 'pi': {'Horse A': 0.41}, 'f': {'Horse A': 0.38}},
            {**base, 'arm': 'sb_place_early', 'code_version': sb_pla_cv,
             'k': 3, 'field': {'1': 'Horse A'}, 'p': {'Horse A': 0.4}, 'pi': {'Horse A': 0.41}, 'f': {'Horse A': 0.38}},
        ])
        results.extend([
            {**base, 'status': 'matched', 'winner': 'Horse A'},
            {**base, 'arm': 'bf_place_t10', 'status': 'matched', 'k': 3, 'placed': ['Horse A']},
            {**base, 'arm': 'sb_place_early', 'status': 'matched', 'k': 3, 'placed': ['Horse A']},
        ])
    return preds, results


def _hkjc_settled_day_rows(day_s: str, *, races=(1, 2), win_v2=True):
    runners = [{'no': '1', 'name': '好馬', 'f': 0.5, 'pi': 0.3, 'p': 0.4},
               {'no': '2', 'name': '另一匹', 'f': 0.5, 'pi': 0.7, 'p': 0.6}]
    rows = []
    for race in races:
        key = {'date': day_s, 'venue': 'ShaTin', 'race': race}
        win_seal = {
            **key, 'kind': 'seal', 'alpha': 0.0, 'beta': 1.0, 'calibration': 'warmup',
            'quote_ts': f'{day_s}T12:00:00+08:00', 'runners': runners,
        }
        if win_v2:
            win_seal['code_version'] = hkjc_display.WIN_CODE_VERSION
        rows.extend([
            win_seal,
            {**key, 'kind': 'result', 'winner_no': '1', 'winner_name': '好馬'},
            {**key, 'kind': 'place_seal', 'arm': 'hkjc_pla_t10', 'code_version': hkjc_display.PLACE_CODE_VERSION if win_v2 else 'hkjc-place-code-v1',
             'k': 2, 'runners': runners},
            {**key, 'kind': 'place_result', 'arm': 'hkjc_pla_t10',
             'placed': [{'no': '1', 'name': '好馬'}, {'no': '2', 'name': '另一匹'}]},
        ])
    return rows


def test_au_pre_switch_label_and_ignores_v1_sb_rows(tmp_path, monkeypatch):
    switch = date.fromisoformat(au_display.SB_V2_SWITCH_DAY)
    monkeypatch.setattr(au_display, 'au_today', lambda: switch - timedelta(days=1))

    preds, results = _au_settled_day_rows((switch - timedelta(days=2)).isoformat(), sb_v2=False)
    _write_jsonl(tmp_path / 'AU_Benter_Stage2.jsonl', preds)
    _write_jsonl(tmp_path / 'AU_Benter_Stage2_Results.jsonl', results)

    payload = {'meetings': [], 'races': {}}
    au_display.attach_benter(payload, tmp_path)
    arms = _by_arm(payload['benter_arm_status'])

    assert set(arms) == {'bf_t10', 'sb_early', 'bf_place_t10', 'sb_place_early'}
    for arm in ('sb_early', 'sb_place_early'):
        assert arms[arm]['phase'] == 'pre_switch'
        assert arms[arm]['settled_days'] == 0
        assert arms[arm]['label'] == _switch_label(au_display.SB_V2_SWITCH_DAY)
        assert arms[arm]['code_version'] == au_display.CODE_VERSIONS[arm]

    assert arms['bf_t10']['phase'] == 'warmup'
    assert arms['bf_t10']['settled_days'] == 1
    assert arms['bf_t10']['label'] == '累積緊 1／20 個賽日，夠數先校準'
    assert arms['bf_t10']['code_version'] == 'v1'

    assert arms['bf_place_t10']['phase'] == 'warmup'
    assert arms['bf_place_t10']['settled_days'] == 1
    assert arms['bf_place_t10']['label'] == '累積緊 1／20 個賽日，夠數先校準'
    assert arms['bf_place_t10']['code_version'] == au_display.CODE_VERSIONS['bf_place_t10']


def test_au_warmup_5_days_and_last_skip(tmp_path, monkeypatch):
    switch = date.fromisoformat(au_display.SB_V2_SWITCH_DAY)
    monkeypatch.setattr(au_display, 'au_today', lambda: switch + timedelta(days=10))

    preds, results = [], []
    # Include a pre-switch v1 day to ensure it does not inflate SB v2 counts.
    p0, r0 = _au_settled_day_rows((switch - timedelta(days=1)).isoformat(), sb_v2=False)
    preds.extend(p0)
    results.extend(r0)
    for offset in range(5):
        p, r = _au_settled_day_rows((switch + timedelta(days=offset)).isoformat(), races=(1, 2, 3), sb_v2=True)
        preds.extend(p)
        results.extend(r)
    _write_jsonl(tmp_path / 'AU_Benter_Stage2.jsonl', preds)
    _write_jsonl(tmp_path / 'AU_Benter_Stage2_Results.jsonl', results)
    _write_jsonl(tmp_path / 'AU_Benter_Stage2_Status.jsonl', [
        {
            'day': (switch + timedelta(days=3)).isoformat(),
            'status': 'ok',
            'arms': {
                'bf_t10': {'candidates': 8, 'written': 8, 'skipped': 0, 'skip_reasons': {}},
                'sb_early': {'candidates': 8, 'written': 8, 'skipped': 0, 'skip_reasons': {}},
                'bf_place_t10': {'candidates': 8, 'written': 8, 'skipped': 0, 'skip_reasons': {}},
                'sb_place_early': {'candidates': 8, 'written': 8, 'skipped': 0, 'skip_reasons': {}},
            },
        },
        {
            'day': (switch + timedelta(days=4)).isoformat(),
            'status': 'ok',
            'arms': {
                'bf_t10': {'candidates': 8, 'written': 7, 'skipped': 1, 'skip_reasons': {'no_quote': 1}},
                'sb_early': {'candidates': 8, 'written': 6, 'skipped': 2, 'skip_reasons': {'runner_mismatch': 2}},
                'bf_place_t10': {'candidates': 8, 'written': 8, 'skipped': 0, 'skip_reasons': {}},
                'sb_place_early': {'candidates': 8, 'written': 8, 'skipped': 0, 'skip_reasons': {}},
            },
        },
    ])

    payload = {'meetings': [], 'races': {}}
    au_display.attach_benter(payload, tmp_path)
    arms = _by_arm(payload['benter_arm_status'])

    for arm in ('sb_early', 'sb_place_early'):
        assert arms[arm]['phase'] == 'warmup'
        assert arms[arm]['settled_days'] == 5
        assert arms[arm]['label'] == '累積緊 5／20 個賽日，夠數先校準'

    assert arms['bf_t10']['phase'] == 'warmup'
    assert arms['bf_t10']['settled_days'] == 6  # 1 pre-switch + 5 post-switch
    assert arms['bf_t10']['label'] == '累積緊 6／20 個賽日，夠數先校準'
    assert arms['bf_t10']['last_skip'] == '欠報價或評分快照 1 場'
    assert arms['sb_early']['last_skip'] == '場次或馬匹對唔上 2 場'
    assert arms['bf_place_t10']['last_skip'] is None
    assert arms['sb_place_early']['last_skip'] is None


def test_au_judging_25_days_and_judged_60_days(tmp_path, monkeypatch):
    switch = date.fromisoformat(au_display.SB_V2_SWITCH_DAY)
    monkeypatch.setattr(au_display, 'au_today', lambda: switch + timedelta(days=90))

    preds, results = [], []
    for offset in range(25):
        p, r = _au_settled_day_rows((switch + timedelta(days=offset)).isoformat(), races=(1,), sb_v2=True)
        preds.extend(p)
        results.extend(r)
    _write_jsonl(tmp_path / 'AU_Benter_Stage2.jsonl', preds)
    _write_jsonl(tmp_path / 'AU_Benter_Stage2_Results.jsonl', results)

    payload = {'meetings': [], 'races': {}}
    au_display.attach_benter(payload, tmp_path)
    arms = _by_arm(payload['benter_arm_status'])
    for arm in ('bf_t10', 'sb_early', 'bf_place_t10', 'sb_place_early'):
        assert arms[arm]['phase'] == 'judging'
        assert arms[arm]['settled_days'] == 25
        assert arms[arm]['label'] == '測試中 25／60 個賽日'

    # Extend to 60 settled days -> judged
    for offset in range(25, 60):
        p, r = _au_settled_day_rows((switch + timedelta(days=offset)).isoformat(), races=(1,), sb_v2=True)
        preds.extend(p)
        results.extend(r)
    _write_jsonl(tmp_path / 'AU_Benter_Stage2.jsonl', preds)
    _write_jsonl(tmp_path / 'AU_Benter_Stage2_Results.jsonl', results)

    au_display.attach_benter(payload, tmp_path)
    arms = _by_arm(payload['benter_arm_status'])
    for arm in ('bf_t10', 'sb_early', 'bf_place_t10', 'sb_place_early'):
        assert arms[arm]['phase'] == 'judging'
        assert arms[arm]['settled_days'] == 60
        assert arms[arm]['label'] == '等緊評估'


def test_au_missing_files_defaults_to_zero_without_error(tmp_path, monkeypatch):
    switch = date.fromisoformat(au_display.SB_V2_SWITCH_DAY)
    monkeypatch.setattr(au_display, 'au_today', lambda: switch + timedelta(days=2))

    payload = {'meetings': [], 'races': {}}
    au_display.attach_benter(payload, tmp_path)
    arms = _by_arm(payload['benter_arm_status'])

    for arm in ('bf_t10', 'sb_early', 'bf_place_t10', 'sb_place_early'):
        assert arms[arm]['settled_days'] == 0
        assert arms[arm]['phase'] == 'warmup'
        assert arms[arm]['label'] == '累積緊 0／20 個賽日，夠數先校準'
        assert arms[arm]['last_skip'] is None
    assert arms['bf_t10']['code_version'] == 'v1'
    assert arms['bf_place_t10']['code_version'] == 'v1'


def test_hkjc_pre_switch_warmup_judging_judged_and_missing(tmp_path, monkeypatch):
    switch = date.fromisoformat(hkjc_display.HKJC_WIN_V2_SWITCH_DAY)
    monkeypatch.setattr(hkjc_display, 'PLACE_V2_SWITCH_DAY', switch.isoformat())

    # 1. Missing file before switch day
    monkeypatch.setattr(hkjc_display, 'hk_today', lambda: switch - timedelta(days=1))
    payload = {'meetings': [], 'races': {}}
    hkjc_display.attach_hkjc_benter(payload, tmp_path)
    arms = _by_arm(payload['hkjc_benter_arm_status'])
    assert arms['hkjc_win_t10']['phase'] == 'pre_switch'
    assert arms['hkjc_win_t10']['settled_days'] == 0
    assert arms['hkjc_win_t10']['label'] == _switch_label(hkjc_display.HKJC_WIN_V2_SWITCH_DAY)
    assert arms['hkjc_win_t10']['code_version'] == hkjc_display.WIN_CODE_VERSION
    assert arms['hkjc_win_t10']['last_skip'] is None
    assert arms['hkjc_pla_t10']['phase'] == 'pre_switch'
    assert arms['hkjc_pla_t10']['settled_days'] == 0
    assert arms['hkjc_pla_t10']['label'] == _switch_label(switch.isoformat())
    assert arms['hkjc_pla_t10']['code_version'] == hkjc_display.PLACE_CODE_VERSION
    assert arms['hkjc_pla_t10']['last_skip'] is None

    # 2. Missing file after switch day -> both warmup 0/20
    monkeypatch.setattr(hkjc_display, 'hk_today', lambda: switch + timedelta(days=1))
    hkjc_display.attach_hkjc_benter(payload, tmp_path)
    arms = _by_arm(payload['hkjc_benter_arm_status'])
    assert arms['hkjc_win_t10']['phase'] == 'warmup'
    assert arms['hkjc_win_t10']['label'] == '累積緊 0／20 個賽日，夠數先校準'
    assert arms['hkjc_pla_t10']['label'] == '累積緊 0／20 個賽日，夠數先校準'

    # 3. Warmup 5 days (+ 1 pre-switch v1 day that must not count for WIN v2) + void skip on latest day
    rows = _hkjc_settled_day_rows((switch - timedelta(days=2)).isoformat(), win_v2=False)
    for offset in range(5):
        rows.extend(_hkjc_settled_day_rows((switch + timedelta(days=offset)).isoformat(), races=(1, 2), win_v2=True))
    latest_day = (switch + timedelta(days=4)).isoformat()
    rows.append({'date': latest_day, 'venue': 'ShaTin', 'race': 3, 'kind': 'void', 'reason': 'scratched_after_seal'})
    _write_jsonl(tmp_path / 'HKJC_Benter_Stage2.jsonl', rows)

    monkeypatch.setattr(hkjc_display, 'hk_today', lambda: switch + timedelta(days=10))
    hkjc_display.attach_hkjc_benter(payload, tmp_path)
    arms = _by_arm(payload['hkjc_benter_arm_status'])
    assert arms['hkjc_win_t10']['phase'] == 'warmup'
    assert arms['hkjc_win_t10']['settled_days'] == 5
    assert arms['hkjc_win_t10']['label'] == '累積緊 5／20 個賽日，夠數先校準'
    assert arms['hkjc_win_t10']['last_skip'] == '退賽 1 場'
    assert arms['hkjc_pla_t10']['phase'] == 'warmup'
    assert arms['hkjc_pla_t10']['settled_days'] == 5  # 舊版嗰日唔計
    assert arms['hkjc_pla_t10']['label'] == '累積緊 5／20 個賽日，夠數先校準'
    assert arms['hkjc_pla_t10']['code_version'] == hkjc_display.PLACE_CODE_VERSION
    assert arms['hkjc_pla_t10']['last_skip'] is None

    # 4. Judging 25 days
    rows = []
    for offset in range(25):
        rows.extend(_hkjc_settled_day_rows((switch + timedelta(days=offset)).isoformat(), races=(1,), win_v2=True))
    _write_jsonl(tmp_path / 'HKJC_Benter_Stage2.jsonl', rows)
    monkeypatch.setattr(hkjc_display, 'hk_today', lambda: switch + timedelta(days=40))
    hkjc_display.attach_hkjc_benter(payload, tmp_path)
    arms = _by_arm(payload['hkjc_benter_arm_status'])
    for arm in ('hkjc_win_t10', 'hkjc_pla_t10'):
        assert arms[arm]['phase'] == 'judging'
        assert arms[arm]['settled_days'] == 25
        assert arms[arm]['label'] == '測試中 25／60 個賽日'

    # 5. Judged 60 days
    for offset in range(25, 60):
        rows.extend(_hkjc_settled_day_rows((switch + timedelta(days=offset)).isoformat(), races=(1,), win_v2=True))
    _write_jsonl(tmp_path / 'HKJC_Benter_Stage2.jsonl', rows)
    monkeypatch.setattr(hkjc_display, 'hk_today', lambda: switch + timedelta(days=70))
    hkjc_display.attach_hkjc_benter(payload, tmp_path)
    arms = _by_arm(payload['hkjc_benter_arm_status'])
    for arm in ('hkjc_win_t10', 'hkjc_pla_t10'):
        assert arms[arm]['phase'] == 'judging'
        assert arms[arm]['settled_days'] == 60
        assert arms[arm]['label'] == '等緊評估'


@pytest.mark.parametrize('stale_board', [False, True])
def test_hkjc_place_v1_days_never_shown_as_v2_progress(tmp_path, monkeypatch, stale_board):
    # 覆核 12-24：未有 v2 封印、又冇總板時，舊版兩日唔可以當新版進度。
    assert (hkjc_display.PLACE_V2_SWITCH_DAY, hkjc_display.PLACE_CODE_VERSION) == ('2026-12-26', 'hkjc-place-code-v2')
    monkeypatch.setenv('WC_FORWARD_BOARD_ROOT', str(tmp_path))
    if stale_board:
        (tmp_path / 'hkjc.json').write_text(json.dumps({'domain': 'hkjc', 'tests': [
            {'key': 'benter_place', 'count': 2, 'minimum': 60, 'unit': '賽日', 'status': 'collecting'}]}))
    rows = _hkjc_settled_day_rows('2026-12-20', win_v2=False) + _hkjc_settled_day_rows('2026-12-23', win_v2=False)
    _write_jsonl(tmp_path / 'HKJC_Benter_Stage2.jsonl', rows)
    payload = {'meetings': [], 'races': {}}
    for today, label in ((date(2026, 12, 25), '新版12月26日起計'), (date(2026, 12, 26), '累積緊 0／20 個賽日，夠數先校準')):
        monkeypatch.setattr(hkjc_display, 'hk_today', lambda today=today: today)
        hkjc_display.attach_hkjc_benter(payload, tmp_path)
        arm = _by_arm(payload['hkjc_benter_arm_status'])['hkjc_pla_t10']
        assert (arm['settled_days'], arm['label']) == (0, label)


def test_tracker_published_progress_and_decision(tmp_path, monkeypatch):
    monkeypatch.setenv('WC_FORWARD_BOARD_ROOT', str(tmp_path))
    monkeypatch.setattr(au_display, 'au_today', lambda: date(2027, 5, 1))
    row = {'key': 'benter_stage2', 'count': 61, 'minimum': 60, 'unit': '賽日', 'status': 'ready'}
    path = tmp_path / 'au.json'
    path.write_text(json.dumps({'domain': 'au', 'tests': [row]}))
    arm = _by_arm(au_display._build_au_arm_status([], [], tmp_path))['bf_t10']
    assert (arm['settled_days'], arm['label']) == (61, '等緊評估')
    row['status'] = 'decided'
    path.write_text(json.dumps({'domain': 'au', 'tests': [row]}))
    assert _by_arm(au_display._build_au_arm_status([], [], tmp_path))['bf_t10']['label'] == '已評估'
    row['status'] = 'error'
    path.write_text(json.dumps({'domain': 'au', 'tests': [row]}))
    assert _by_arm(au_display._build_au_arm_status([], [], tmp_path))['bf_t10']['label'] == '進度未更新'


def test_forward_board_stale_and_missing(tmp_path, monkeypatch):
    import os
    import time
    from datetime import datetime, timezone, timedelta
    from services.benter_forward_board import read_forward_board, progress
    monkeypatch.setenv('WC_FORWARD_BOARD_ROOT', str(tmp_path))
    assert read_forward_board('au') is None
    path = tmp_path / 'au.json'
    row = {'key': 'x', 'status': 'decided', 'count': 60, 'minimum': 60, 'unit': '賽日'}
    payload = {'domain': 'au', 'updated_at': datetime.now(timezone.utc).isoformat(), 'tests': [row]}
    path.write_text(json.dumps(payload))
    assert progress(read_forward_board('au')['x'], 4) == (60, True)
    payload['updated_at'] = (datetime.now(timezone.utc) - timedelta(hours=49)).isoformat()
    path.write_text(json.dumps(payload))
    assert read_forward_board('au') == {}
    payload['updated_at'] = datetime.now(timezone.utc).isoformat()
    path.write_text(json.dumps(payload))
    old = time.time() - 49 * 3600
    os.utime(path, (old, old))
    assert read_forward_board('au') == {}
    assert progress({'status': 'stalled'}, 4) == (None, False)
