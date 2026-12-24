"""Attach settled HKJC Benter shadow values to dashboard snapshots only."""
import ast
import json
import math
import re
import sys
import time
from datetime import date
from pathlib import Path
from services.benter_forward_board import read_forward_board, progress, phase_and_label, skip_summary, describe_arm

_HKJC_SCRIPTS = Path(__file__).resolve().parents[3] / '.agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts'
if str(_HKJC_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_HKJC_SCRIPTS))
from hkjc_racing_engine.live_priors import hk_today
from services.meeting_detector import HKJC_FOLDER_VENUE_MAP

_HKJC_STAGE2_SCRIPT = Path(__file__).resolve().parents[3] / '.agents/skills/hkjc_racing/hkjc_daily_auto/hkjc_benter_stage2.py'


def _load_hkjc_stage2_constants():
    scripts_dir = str(_HKJC_STAGE2_SCRIPT.parent)
    added = scripts_dir not in sys.path
    if added:
        sys.path.insert(0, scripts_dir)
    try:
        import hkjc_benter_stage2 as stage2
        return stage2.HKJC_WIN_V2_SWITCH_DAY, stage2.WIN_CODE_VERSION
    except Exception:
        tree = ast.parse(_HKJC_STAGE2_SCRIPT.read_text(encoding='utf-8'))
        found = {}
        for node in tree.body:
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                if node.targets[0].id in ('HKJC_WIN_V2_SWITCH_DAY', 'WIN_CODE_VERSION'):
                    found[node.targets[0].id] = ast.literal_eval(node.value)
        return found['HKJC_WIN_V2_SWITCH_DAY'], found['WIN_CODE_VERSION']
    finally:
        if added and scripts_dir in sys.path:
            sys.path.remove(scripts_dir)


HKJC_WIN_V2_SWITCH_DAY, WIN_CODE_VERSION = _load_hkjc_stage2_constants()


def _load_hkjc_place_constants():
    tree = ast.parse(_HKJC_STAGE2_SCRIPT.with_name('hkjc_benter_place.py').read_text(encoding='utf-8'))
    found = {
        node.targets[0].id: ast.literal_eval(node.value) for node in tree.body
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)
        and node.targets[0].id in ('PLACE_V2_SWITCH_DAY', 'CODE_VERSION')
    }
    return found['PLACE_V2_SWITCH_DAY'], found['CODE_VERSION']


PLACE_V2_SWITCH_DAY, PLACE_CODE_VERSION = _load_hkjc_place_constants()


def _iso_day(value):
    if not isinstance(value, str) or len(value) != 10:
        return None
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        return None


def _summarize_hkjc_skips(rows, skip_kinds):
    dated = [(d, r) for r in rows if (d := _iso_day(r.get('date'))) is not None]
    if not dated:
        return None
    latest_day = max(d for d, _ in dated)
    counts = {}
    latest = {}  # 每場只計最後一個原因；帳只加唔改，舊錯誤之後可能已有正式剔出。
    for i, (d, r) in enumerate(dated):
        if d == latest_day and r.get('kind') in skip_kinds:
            reason = r.get('reason') if isinstance(r.get('reason'), str) and r.get('reason') else r.get('kind')
            race = r.get('race')
            latest[(r.get('venue'), str(race)) if race is not None else i] = reason
    for reason in latest.values():
        counts[reason] = counts.get(reason, 0) + 1
    if not counts:
        return None
    return skip_summary(counts)


def _build_hkjc_arm_status(rows, events):
    today_s = hk_today().isoformat()
    switch_day = HKJC_WIN_V2_SWITCH_DAY
    board = read_forward_board('hkjc')

    # hkjc_win_t10 (v2 switch on HKJC_WIN_V2_SWITCH_DAY)
    win_cv = WIN_CODE_VERSION
    win_days = set()
    for (day, _venue_key, _race_no), group in events.items():
        day_iso = _iso_day(day)
        if not day_iso or day_iso < switch_day:
            continue
        if group.get('void') or group.get('settle_error'):
            continue
        seals = [s for s in group.get('seal', []) if s.get('code_version') == win_cv]
        if len(seals) == 1 and len(group.get('result', [])) == 1:
            win_days.add(day_iso)
    win_rows = [
        r for r in rows
        if r.get('kind') in ('seal', 'result', 'void', 'settle_error')
        and (d := _iso_day(r.get('date'))) is not None and d >= switch_day
    ]
    win_n, win_judged = progress(board.get('benter_stage2_v2', {}) if board is not None else None, len(win_days))
    win_phase, win_label = phase_and_label(win_n, today_s=today_s, switch_day=switch_day, judged=win_judged)
    win_status = {
        'arm': 'hkjc_win_t10',
        'code_version': win_cv,
        'phase': win_phase,
        'settled_days': win_n,
        'label': win_label,
        'last_skip': _summarize_hkjc_skips(win_rows, ('void', 'settle_error')),
    }

    # hkjc_pla_t10 (v2 switch on PLACE_V2_SWITCH_DAY)
    pla_cv = PLACE_CODE_VERSION
    pla_days = set()
    for (day, _venue_key, _race_no), group in events.items():
        day_iso = _iso_day(day)
        if not day_iso or day_iso < PLACE_V2_SWITCH_DAY:
            continue
        if any(r.get('arm') in (None, 'hkjc_pla_t10') for r in group.get('place_void', []) + group.get('place_settle_error', [])):
            continue
        seals = [
            s for s in group.get('place_seal', [])
            if s.get('arm') == 'hkjc_pla_t10' and s.get('code_version') == pla_cv
        ]
        results = [r for r in group.get('place_result', []) if r.get('arm') == 'hkjc_pla_t10']
        if len(seals) == 1 and len(results) == 1:
            pla_days.add(day_iso)
    pla_rows = [
        r for r in rows
        if r.get('kind') in ('place_seal', 'place_result', 'place_void', 'place_settle_error')
        and r.get('arm') in (None, 'hkjc_pla_t10')
        and (d := _iso_day(r.get('date'))) is not None and d >= PLACE_V2_SWITCH_DAY
    ]
    pla_n, pla_judged = progress(board.get('benter_place', {}) if board is not None else None, len(pla_days))
    if pla_n is not None:
        pla_n = min(pla_n, len(pla_days))  # 總板未更新前仲係舊版日數，唔可以多過帳入面新版日數
    pla_phase, pla_label = phase_and_label(pla_n, today_s=today_s, switch_day=PLACE_V2_SWITCH_DAY, judged=pla_judged)
    pla_status = {
        'arm': 'hkjc_pla_t10',
        'code_version': pla_cv,
        'phase': pla_phase,
        'settled_days': pla_n,
        'label': pla_label,
        'last_skip': _summarize_hkjc_skips(pla_rows, ('place_void', 'place_settle_error')),
    }
    return [describe_arm(win_status), describe_arm(pla_status)]


def _name(value):
    return re.sub(r'\s+', '', re.sub(r'\([A-Za-z]\d{3}\)', '', value)).casefold()


def _venue(value):
    value = str(value or '')
    return HKJC_FOLDER_VENUE_MAP.get(value, value).casefold()


def _number(value):
    return str(value).strip()


def _attach_place(race, group):
    """入位同獨贏分開判：平頭冠軍令獨贏計唔到，但入位照樣有效（I171）。"""
    places, results = group.get('place_seal', []), group.get('place_result', [])
    if len(places) != 1 or len(results) != 1 or group.get('place_void') or group.get('place_settle_error'):
        return
    ps, pr = places[0], results[0]
    if ps.get('arm') != 'hkjc_pla_t10' or pr.get('arm') != 'hkjc_pla_t10':
        return
    runners, placed, k = ps.get('runners'), pr.get('placed'), ps.get('k')
    if (not isinstance(runners, list) or not all(isinstance(x, dict) for x in runners)
            or not isinstance(k, int) or isinstance(k, bool) or k not in (2, 3)
            or not isinstance(placed, list) or len(placed) < k
            or not all(isinstance(x, dict) and isinstance(x.get('name'), str) for x in placed)):
        return
    identities = {_number(x.get('no')): _name(x['name']) for x in runners if isinstance(x.get('name'), str)}
    if (len(identities) != len(runners) or len({_number(x.get('no')) for x in placed}) != len(placed)
            or any(identities.get(_number(x.get('no'))) != _name(x['name']) for x in placed)):
        return
    for horse in race.get('horses') or []:
        name = horse.get('horse_name')
        if not isinstance(name, str) or not _name(name):
            continue
        found = [x for x in runners if _number(x.get('no')) == _number(horse.get('horse_number')) and _name(x['name']) == _name(name)]
        if len(found) != 1:
            continue
        values = [found[0].get(key) for key in ('f', 'pi', 'p')]
        if not all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and 0 <= v <= 1 for v in values):
            continue
        horse['hkjc_benter_place_stage2'] = dict(zip(('model', 'market', 'combined'), values),
            arm=ps['arm'], k=k, calibration=ps.get('version'), quote_ts=ps.get('quote_ts'))


def attach_hkjc_benter(payload, root):
    for meeting in payload.get('meetings') or []:
        if str(meeting.get('region', '')).lower() != 'hkjc':
            continue
        entry = (payload.get('races') or {}).get(f"{meeting.get('date')}|{meeting.get('venue')}") or {}
        for races in (entry.get('races_by_analyst') or {}).values():
            for race in races:
                for horse in race.get('horses') or []:
                    for field in ('hkjc_benter_stage2', 'hkjc_benter_place_stage2', 'benter_win_preview', 'benter_place_preview'):
                        horse.pop(field, None)
    try:
        with (Path(root) / 'HKJC_Benter_Stage2.jsonl').open(encoding='utf-8') as handle:
            rows = [json.loads(line) for line in handle if line.strip()]
        if not all(isinstance(row, dict) for row in rows):
            payload['hkjc_benter_arm_status'] = _build_hkjc_arm_status([], {})
            return payload
    except FileNotFoundError:
        rows = []
    except (OSError, ValueError, TypeError):
        payload['hkjc_benter_arm_status'] = _build_hkjc_arm_status([], {})
        return payload

    events = {}
    last_event = {}  # 最後一件係錯誤（例如結算後官方改賽果）＝未結算，要人手核實
    for row in rows:
        if row.get('kind') not in ('seal', 'result', 'void', 'settle_error', 'place_seal', 'place_result', 'place_void', 'place_settle_error'):
            continue
        key = (row.get('date'), _venue(row.get('venue')), _number(row.get('race')))
        group = events.setdefault(key, {})
        group.setdefault(row['kind'], []).append(row)
        if row['kind'] in ('result', 'void', 'settle_error'):
            last_event[key] = row['kind']
    payload['hkjc_benter_arm_status'] = _build_hkjc_arm_status(rows, events)
    # A day is publishable only after every non-void race has a result.
    # Include dashboard races as well as event rows so missing seals cannot
    # make an unfinished race disappear from the completeness check.
    day_races = {}
    for key, group in events.items():
        if not any(kind in group for kind in ('seal', 'result', 'void', 'settle_error')):
            continue
        day_races.setdefault(key[0], set()).add(key)
    for meeting in payload.get('meetings') or []:
        if str(meeting.get('region', '')).lower() != 'hkjc':
            continue
        day, venue = meeting.get('date'), meeting.get('venue')
        entry = (payload.get('races') or {}).get(f'{day}|{venue}') or {}
        for races in (entry.get('races_by_analyst') or {}).values():
            for race in races:
                day_races.setdefault(day, set()).add((day, _venue(venue), _number(race.get('race_number'))))
    settled_days = {
        day for day, keys in day_races.items()
        if all(last_event.get(key) == 'void'
               or last_event.get(key) == 'result' and len(events[key]['result']) == 1 for key in keys)
    }
    for meeting in payload.get('meetings') or []:
        if str(meeting.get('region', '')).lower() != 'hkjc':
            continue
        day, venue = meeting.get('date'), meeting.get('venue')
        if day not in settled_days:
            if day != hk_today().isoformat():
                continue
            # Meeting folders may use a localized venue name; require exactly one match.
            folders = [p for p in Path(root).glob(f'{day}_*') if p.is_dir() and _venue(p.name[11:]) == _venue(venue)]
            if len(folders) != 1:
                continue
            try:
                preview = json.loads((folders[0] / 'HKJC_Benter_Preview.json').read_text(encoding='utf-8'))
                if preview.get('day') != day:
                    continue
                preview_rows = preview['races']
                if not isinstance(preview_rows, list):
                    continue
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                continue
            entry = (payload.get('races') or {}).get(f'{day}|{venue}') or {}
            for races in (entry.get('races_by_analyst') or {}).values():
                for race in races:
                    start = race.get('start_time')
                    if (not isinstance(start, (int, float)) or isinstance(start, bool)
                            or not math.isfinite(start) or start <= time.time() or race.get('abandoned')):
                        continue
                    group = events.get((day, _venue(venue), _number(race.get('race_number'))) ) or {}
                    if group.get('result') or group.get('void') or group.get('settle_error'):
                        continue
                    for arm, field in (('hkjc_win_t10', 'benter_win_preview'), ('hkjc_pla_t10', 'benter_place_preview')):
                        matches = [r for r in preview_rows if isinstance(r, dict) and r.get('meeting') == folders[0].name
                                   and _number(r.get('race')) == _number(race.get('race_number')) and r.get('arm') == arm]
                        if len(matches) != 1 or not isinstance(matches[0].get('runners'), list):
                            continue
                        row = matches[0]
                        runners = row['runners']
                        if not all(isinstance(r, dict) for r in runners):
                            continue
                        numbers = [_number(r.get('no')) for r in runners]
                        names = [_name(r.get('name')) if isinstance(r.get('name'), str) else '' for r in runners]
                        if not all(numbers) or not all(names) or len(set(numbers)) != len(numbers) or len(set(names)) != len(names):
                            continue
                        for horse in race.get('horses') or []:
                            name = horse.get('horse_name')
                            found = [r for r in runners if _number(r.get('no')) == _number(horse.get('horse_number'))
                                     and isinstance(name, str) and isinstance(r.get('name'), str) and _name(name) and _name(name) == _name(r['name'])]
                            if len(found) != 1:
                                continue
                            values = [found[0].get(k) for k in ('f', 'pi', 'p')]
                            if not all(v is None or isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and 0 <= v <= 1 for v in values):
                                continue
                            horse[field] = dict(zip(('model', 'market', 'combined'), values), arm=arm, k=row.get('k'),
                                                quote_ts=row.get('quote_at'), calibration=row.get('warmup'))
            continue
        entry = (payload.get('races') or {}).get(f'{day}|{venue}') or {}
        for races in (entry.get('races_by_analyst') or {}).values():
            for race in races:
                group = events.get((day, _venue(venue), _number(race.get('race_number')))) or {}
                _attach_place(race, group)
                if group.get('void') or group.get('settle_error') or len(group.get('seal', [])) != 1 or len(group.get('result', [])) != 1:
                    continue
                seal, result = group['seal'][0], group['result'][0]
                runners = seal.get('runners')
                if not isinstance(runners, list) or not all(isinstance(x, dict) for x in runners):
                    continue
                if seal.get('calibration') not in ('warmup', 'mle'):
                    continue
                alpha, beta = seal.get('alpha'), seal.get('beta')
                if not all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in (alpha, beta)):
                    continue
                if not isinstance(seal.get('quote_ts'), str) or not seal['quote_ts']:
                    continue
                by_no = {_number(x.get('no')): x for x in runners}
                if len(by_no) != len(runners):
                    continue
                winner = by_no.get(_number(result.get('winner_no')))
                if not winner or not isinstance(winner.get('name'), str) or not isinstance(result.get('winner_name'), str) or not _name(winner['name']) or _name(winner['name']) != _name(result['winner_name']):
                    continue
                for horse in race.get('horses') or []:
                    runner = by_no.get(_number(horse.get('horse_number')))
                    name = horse.get('horse_name')
                    if not runner or not isinstance(name, str) or not isinstance(runner.get('name'), str) or not _name(name) or _name(name) != _name(runner['name']):
                        continue
                    values = [runner.get(k) for k in ('f', 'pi', 'p')]
                    if not all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and 0 <= v <= 1 for v in values):
                        continue
                    horse['hkjc_benter_stage2'] = {'model': values[0], 'market': values[1], 'combined': values[2], 'alpha': alpha, 'beta': beta,
                                                   'calibration': seal['calibration'], 'quote_ts': seal['quote_ts']}
    return payload
