"""Attach sealed, settled Betfair shadow probabilities to AU display only."""
import ast
import json
import math
import re
import sys
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo
from services.benter_forward_board import read_forward_board, progress

SYD = ZoneInfo('Australia/Sydney')
_AU_STAGE2_SCRIPT = Path(__file__).resolve().parents[3] / '.agents/skills/au_racing/au_wong_choi_auto/scripts/au_benter_stage2.py'
_AU_ARMS = ('bf_t10', 'sb_early', 'bf_place_t10', 'sb_place_early')
_SB_V2_ARMS = frozenset({'sb_early', 'sb_place_early'})
_WIN_ARMS = frozenset({'bf_t10', 'sb_early'})
_PLACE_ARMS = frozenset({'bf_place_t10', 'sb_place_early'})


def _load_au_stage2_constants():
    scripts_dir = str(_AU_STAGE2_SCRIPT.parent)
    added = scripts_dir not in sys.path
    if added:
        sys.path.insert(0, scripts_dir)
    try:
        import au_benter_stage2 as stage2
        return stage2.SB_V2_SWITCH_DAY, dict(stage2.CODE_VERSIONS)
    except Exception:
        tree = ast.parse(_AU_STAGE2_SCRIPT.read_text(encoding='utf-8'))
        found = {}
        for node in tree.body:
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                if node.targets[0].id in ('SB_V2_SWITCH_DAY', 'CODE_VERSIONS'):
                    found[node.targets[0].id] = ast.literal_eval(node.value)
        return found['SB_V2_SWITCH_DAY'], dict(found.get('CODE_VERSIONS') or {})
    finally:
        if added and scripts_dir in sys.path:
            sys.path.remove(scripts_dir)


SB_V2_SWITCH_DAY, CODE_VERSIONS = _load_au_stage2_constants()


def au_today() -> date:
    return datetime.now(SYD).date()


def _iso_day(value):
    if not isinstance(value, str) or len(value) != 10:
        return None
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        return None


def _latest_au_status(root):
    path = Path(root) / 'AU_Benter_Stage2_Status.jsonl'
    if not path.exists():
        return None
    try:
        with path.open(encoding='utf-8') as f:
            rows = [json.loads(line) for line in f if line.strip()]
    except (OSError, ValueError, TypeError):
        return None
    dicts = [r for r in rows if isinstance(r, dict)]
    if not dicts:
        return None
    dated = [(d, r) for r in dicts if (d := _iso_day(r.get('day'))) is not None]
    if not dated:
        return dicts[-1]
    latest_day = max(d for d, _ in dated)
    return [r for d, r in dated if d == latest_day][-1]


def _format_au_last_skip(latest_status, arm):
    if not isinstance(latest_status, dict):
        return None
    arms = latest_status.get('arms')
    info = arms.get(arm) if isinstance(arms, dict) else None
    if isinstance(info, dict):
        skipped = info.get('skipped')
        if isinstance(skipped, int) and not isinstance(skipped, bool) and skipped > 0:
            reasons = info.get('skip_reasons')
            if isinstance(reasons, dict):
                parts = [
                    f'{k} {v} 場'
                    for k, v in sorted(reasons.items())
                    if isinstance(k, str) and k and isinstance(v, int) and not isinstance(v, bool) and v > 0
                ]
                if parts:
                    return ', '.join(parts)
            return f'{skipped} 場'
    if latest_status.get('status') == 'offline':
        return 'offline'
    return None


def _build_au_arm_status(predictions, results, root):
    today_s = au_today().isoformat()
    switch_day = SB_V2_SWITCH_DAY
    latest_status = _latest_au_status(root)

    win_bad = set()
    win_matched = set()
    arm_bad = set()
    arm_matched_rows = {}
    for r in results:
        day = _iso_day(r.get('day'))
        if not day:
            continue
        r_arm = r.get('arm')
        rk = (day, r.get('meeting'), str(r.get('race')))
        status = r.get('status')
        if not r_arm:
            if status in ('void', 'settle_error', 'unmatched'):
                win_bad.add(rk)
            elif r.get('winner') and r.get('status', 'matched') == 'matched':
                win_matched.add(rk)
        else:
            ak = (*rk, r_arm)
            if status in ('void', 'settle_error', 'unmatched'):
                arm_bad.add(ak)
            elif (r_arm in _PLACE_ARMS and status == 'matched') or (
                r_arm not in _PLACE_ARMS and r.get('status', 'matched') == 'matched'
                and (r.get('winner') or status == 'matched')
            ):
                arm_matched_rows.setdefault(ak, []).append(r)
    win_matched -= win_bad
    for ak in arm_bad:
        arm_matched_rows.pop(ak, None)

    seal_keys_by_arm = {arm: set() for arm in _AU_ARMS}
    for p in predictions:
        p_arm = p.get('arm')
        day = _iso_day(p.get('day'))
        if p_arm in seal_keys_by_arm and day:
            seal_keys_by_arm[p_arm].add((day, p.get('meeting'), str(p.get('race'))))

    board = read_forward_board('au')
    board_keys = {'bf_t10': 'benter_stage2', 'sb_early': 'benter_stage2_sb_early_v2',
                  'bf_place_t10': 'benter_place_bf_t10', 'sb_place_early': 'benter_place_sb_early_v2'}
    summary = []
    for arm in _AU_ARMS:
        if arm in _SB_V2_ARMS:
            code_version = CODE_VERSIONS[arm]
        else:
            versions = [
                p['code_version'] for p in predictions
                if p.get('arm') == arm and isinstance(p.get('code_version'), str) and p['code_version']
            ]
            if not versions:
                versions = [
                    r['code_version'] for r in results
                    if r.get('arm') == arm and isinstance(r.get('code_version'), str) and r['code_version']
                ]
            code_version = versions[-1] if versions else 'v1'

        valid_days = set()
        for p in predictions:
            if p.get('arm') != arm:
                continue
            day = _iso_day(p.get('day'))
            if not day:
                continue
            p_cv = p.get('code_version') if isinstance(p.get('code_version'), str) and p.get('code_version') else 'v1'
            if p_cv != code_version:
                continue
            if arm in _SB_V2_ARMS and day < switch_day:
                continue
            rk = (day, p.get('meeting'), str(p.get('race')))
            if arm in _WIN_ARMS:
                is_settled = (rk in win_matched) or ((*rk, arm) in arm_matched_rows)
            else:
                is_settled = (*rk, arm) in arm_matched_rows
            if is_settled:
                valid_days.add(day)

        n, judged = progress(board.get(board_keys[arm], {}) if board is not None else None, len(valid_days))
        if n is None:
            phase = 'error'
            label = 'tracker 異常／資料過期'
        elif arm in _SB_V2_ARMS and today_s < switch_day:
            phase = 'pre_switch'
            label = f'v2 由 {switch_day} 起'
        elif judged:
            phase = 'judged'
            label = '已判決'
        elif n >= 60:
            phase = 'judging'
            label = '待判決'
        elif n >= 20:
            phase = 'judging'
            label = f'判決進度 {n}/60'
        else:
            phase = 'warmup'
            label = f'暖身 {n}/20'

        summary.append({
            'arm': arm,
            'code_version': code_version,
            'phase': phase,
            'settled_days': n,
            'label': label,
            'last_skip': _format_au_last_skip(latest_status, arm),
        })
    return summary


def _name(value):
    if not isinstance(value, str):
        return ''
    return re.sub(r'\s*\([A-Za-z]{2,3}\)\s*$', '', value.strip()).strip().casefold()


def _number(value):
    value = str(value).strip()
    return str(int(value)) if value.isascii() and value.isdigit() and int(value) > 0 else ''


def _field_matches(row, horse, name):
    field = row.get('field')
    number = _number(horse.get('horse_number'))
    if not isinstance(field, dict) or not number or not name:
        return False
    matches = [(n, _name(v)) for n, v in field.items() if _number(n) == number]
    return len(matches) == 1 and matches[0][1] == name and sum(_name(v) == name for v in field.values()) == 1


def attach_benter(payload, root):
    def read(name):
        path = Path(root) / name
        if not path.exists():
            return []
        with path.open(encoding='utf-8') as f:
            return [json.loads(line) for line in f if line.strip()]

    # Do not retain stale values when rendering a reused snapshot.
    for entry in (payload.get('races') or {}).values():
        for races in (entry.get('races_by_analyst') or {}).values():
            for race in races:
                for horse in race.get('horses') or []:
                    horse.pop('benter_stage2', None)
                    horse.pop('benter_place_stage2', None)
                    horse.pop('benter_win_preview', None)
                    horse.pop('benter_place_preview', None)
                    horse.pop('benter_preview_status', None)
                    horse.pop('benter_unavailable_arms', None)
    try:
        results = read('AU_Benter_Stage2_Results.jsonl')
        predictions = read('AU_Benter_Stage2.jsonl')
    except (OSError, ValueError, TypeError):
        payload['benter_arm_status'] = _build_au_arm_status([], [], root)
        return payload
    if not all(isinstance(r, dict) for r in results + predictions):
        payload['benter_arm_status'] = _build_au_arm_status([], [], root)
        return payload
    payload['benter_arm_status'] = _build_au_arm_status(predictions, results, root)

    def event_key(row):
        match = re.fullmatch(r'\d{4}-\d{2}-\d{2}\s+(.+?)(?:\s+Race\s+\d+-\d+)?', str(row.get('meeting') or ''), re.I)
        if not match:
            return None
        return (row.get('day'), match.group(1).casefold(), str(row.get('race')))

    settled = {event_key(r) for r in results if r.get('winner') and r.get('status', 'matched') == 'matched'}
    settled_records = {(r.get('day'), r.get('meeting'), str(r.get('race'))) for r in results
                       if r.get('winner') and r.get('status', 'matched') == 'matched'}
    void = {event_key(r) for r in results if not r.get('arm') and r.get('status') == 'void'}
    day_races = {}
    for row in predictions + results:
        key = event_key(row)
        if key:
            day_races.setdefault(key[:2], set()).add(key)
    for meeting in payload.get('meetings') or []:
        if str(meeting.get('region', '')).lower() != 'au':
            continue
        day, venue = meeting.get('date'), meeting.get('venue')
        entry = (payload.get('races') or {}).get(f'{day}|{venue}') or {}
        for races in (entry.get('races_by_analyst') or {}).values():
            for race in races:
                key = (day, str(venue).casefold(), str(race.get('race_number')))
                day_races.setdefault(key[:2], set()).add(key)
                if race.get('abandoned') is True:
                    void.add(key)
    settled_days = {day for day, keys in day_races.items() if all(key in settled or key in void for key in keys)}
    try:
        preview = json.loads((Path(root) / 'AU_Benter_Preview.json').read_text(encoding='utf-8'))
        if not isinstance(preview, dict):
            preview = {}
        preview_rows = preview.get('races', [])
        if not isinstance(preview_rows, list):
            preview_rows = []
    except (OSError, ValueError, TypeError):
        preview = {}
        preview_rows = []
    preparing_day = (preview.get('day') if isinstance(preview, dict)
                     and preview.get('status') in ('calibration_preparing', 'calibration_failed', 'betfair_unavailable') else None)
    preview_entries = {}
    for row in preview_rows:
        if not isinstance(row, dict) or row.get('arm') not in ('bf_t10', 'bf_place_t10', 'sb_place_early'):
            continue
        key = event_key({**row, 'day': str(row.get('meeting') or '')[:10]})
        if key:
            preview_entries.setdefault((key, row['arm']), []).append(row)

    def preview_candidate(key, arms):
        candidates = []
        for arm in arms:
            rows = preview_entries.get((key, arm), [])
            if len(rows) != 1:
                continue
            row = rows[0]
            runners = row.get('runners')
            if not isinstance(runners, list) or not runners or not all(isinstance(r, dict) for r in runners):
                continue
            numbers = [_number(r.get('no')) for r in runners]
            names = [_name(r.get('name')) for r in runners]
            if not all(numbers) or not all(names) or len(set(numbers)) != len(numbers) or len(set(names)) != len(names):
                continue
            def valid(v):
                return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and 0 <= v <= 1
            market = all(valid(r.get('pi')) for r in runners)
            if market or any(valid(r.get('f')) for r in runners):
                candidates.append((market, row))
        return next((row for market, row in candidates if market), candidates[0][1] if candidates else None)

    for meeting in payload.get('meetings') or []:
        if str(meeting.get('region', '')).lower() != 'au':
            continue
        day, venue = meeting.get('date'), meeting.get('venue')
        if (day, str(venue).casefold()) in settled_days:
            continue
        entry = (payload.get('races') or {}).get(f'{day}|{venue}') or {}
        for races in (entry.get('races_by_analyst') or {}).values():
            for race in races:
                key = (day, str(venue).casefold(), str(race.get('race_number')))
                if key in settled or key in void:
                    continue
                if day == preview.get('day') and preview.get('unavailable_arms'):
                    for horse in race.get('horses') or []:
                        horse['benter_unavailable_arms'] = preview['unavailable_arms']
                if day == preparing_day:
                    for horse in race.get('horses') or []:
                        horse['benter_preview_status'] = preview['status']
                for arms, field in ((('bf_t10',), 'benter_win_preview'),
                                    (('bf_place_t10', 'sb_place_early'), 'benter_place_preview')):
                    row = preview_candidate(key, arms)
                    if not row:
                        continue
                    for horse in race.get('horses') or []:
                        number = _number(horse.get('horse_number'))
                        name = _name(horse.get('horse_name_en') or horse.get('horse_name'))
                        matches = [r for r in row['runners'] if _number(r.get('no')) == number and _name(r.get('name')) == name]
                        if not number or not name or len(matches) != 1:
                            continue
                        runner = matches[0]
                        def value(v):
                            return v if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and 0 <= v <= 1 else None
                        horse[field] = {'combined': value(runner.get('p')), 'market': value(runner.get('pi')),
                                        'model': value(runner.get('f')), 'arm': row['arm'],
                                        'k': row.get('k'), 'quote_ts': row.get('quote_at'),
                                        'calibration': row.get('warmup')}
    entries = {}
    for row in predictions:
        market_key = event_key(row)
        record_key = (row.get('day'), row.get('meeting'), str(row.get('race')))
        arm = row.get('arm')
        if arm not in ('bf_t10', 'bf_place_t10', 'sb_place_early') or record_key not in settled_records or market_key in void:
            continue
        key = (market_key, arm)
        if key in entries:
            entries[key] = None  # ambiguous seal: never guess
        else:
            entries[key] = row
    place_results = {}
    place_fields = {}
    for row in predictions:
        if row.get('arm') in ('bf_place_t10', 'sb_place_early'):
            place_fields.setdefault(event_key(row), []).append(row)
    for result in results:
        if result.get('arm') not in ('bf_place_t10', 'sb_place_early'):
            continue
        key = (result.get('day'), result.get('meeting'), str(result.get('race')), result['arm'])
        place_results.setdefault(key, []).append(result)

    for meeting in payload.get('meetings') or []:
        if str(meeting.get('region', '')).lower() != 'au':
            continue
        day, venue = meeting.get('date'), meeting.get('venue')
        if (day, str(venue).casefold()) not in settled_days:
            continue
        entry = (payload.get('races') or {}).get(f'{day}|{venue}') or {}
        for races in (entry.get('races_by_analyst') or {}).values():
            for race in races:
                key = (day, str(venue).casefold(), str(race.get('race_number')))
                win = entries.get((key, 'bf_t10'))
                place = None
                for arm in ('bf_place_t10', 'sb_place_early'):
                    candidate = entries.get((key, arm))
                    if not candidate:
                        continue
                    rk = (candidate.get('day'), candidate.get('meeting'), str(candidate.get('race')), arm)
                    matches = place_results.get(rk, [])
                    if (len(matches) == 1 and matches[0].get('status') == 'matched'
                            and isinstance(candidate.get('k'), int) and not isinstance(candidate['k'], bool)
                            and candidate['k'] > 0 and matches[0].get('k') == candidate['k']):
                        place = candidate
                        break
                for horse in race.get('horses') or []:
                    name = _name(horse.get('horse_name_en') or horse.get('horse_name'))
                    for row, field in ((win, 'benter_stage2'), (place, 'benter_place_stage2')):
                        if not row or not name:
                            continue
                        if field == 'benter_place_stage2':
                            if not _field_matches(row, horse, name):
                                continue
                        elif any(not _field_matches(seal, horse, name) for seal in place_fields.get(key, [])):
                            continue
                        try:
                            matched = [[original for original in row[k] if _name(original) == name]
                                       for k in ('p', 'pi', 'f')]
                            if any(len(names) != 1 for names in matched):
                                continue
                            vals = [float(row[k][names[0]]) for k, names in zip(('p', 'pi', 'f'), matched)]
                            if not all(math.isfinite(v) and 0 <= v <= 1 for v in vals):
                                continue
                        except (KeyError, TypeError, ValueError):
                            continue
                        values = dict(zip(('combined', 'market', 'model'), vals))
                        if field == 'benter_place_stage2':
                            values.update(arm=row['arm'], k=row['k'],
                                          calibration=(row.get('coefficients') or {}).get('version'),
                                          quote_ts=(row.get('source') or {}).get('captured_at'))
                        horse[field] = values
    return payload
