"""Offline, append-only AU exotic settlement recovery from two result sources.

Never edits the meeting, its original result, shadow, evidence or forward board.
The caller supplies independently captured Racing Australia HTML and Sportsbet
RacecardWithContext JSON for each race. Output is a reviewable overlay only.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent / 'au_wong_choi_auto' / 'scripts'
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))
from au_benter_stage2 import normalise_name
from au_venue_state import STATE_TIMEZONES, venue_state_exact
import au_exotic_settlement as settlement


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _ra_races(raw, day, venue):
    soup = BeautifulSoup(raw.decode('utf-8'), 'html.parser')
    if not soup.title or 'Racing Australia' not in soup.title.get_text():
        raise ValueError('not a Racing Australia results page')
    text = soup.get_text(' ', strip=True)
    heading = text.split('Race 1 -', 1)[0]
    calendar_day = datetime.fromisoformat(day)
    day_pattern = (rf'(?<!\d){calendar_day.day:02d}(?!\d)' if calendar_day.day >= 10
                   else rf'(?<!\d)0?{calendar_day.day}(?!\d)')
    pattern = day_pattern + r'\s+' + calendar_day.strftime('%B') + r'\s+' + str(calendar_day.year) + r'(?!\d)'
    if not re.search(pattern, heading, re.I) or normalise_name(venue) not in normalise_name(heading):
        raise ValueError('official meeting identity mismatch')
    races, current = {}, None
    for row in soup.find_all('tr'):
        value = row.get_text(' ', strip=True)
        h = re.match(r'^Race\s+(\d+)\s+-', value)
        if h:
            current = int(h.group(1))
            if current in races:
                raise ValueError('duplicate official race')
            races[current] = {'rows': {}, 'comments': []}
            continue
        if current is None:
            continue
        if 'Official Comments:' in value:
            races[current]['comments'].append(value)
        finish = row.select_one('span.Finish')
        cells = row.find_all('td', recursive=False)
        horse = row.select_one('td.horse')
        if not finish or len(cells) < 4 or not horse:
            continue
        position, number = finish.get_text(strip=True), cells[2].get_text(strip=True)
        name = horse.get_text(' ', strip=True)
        # Emergency runner numbers can carry an "e" suffix; SB is an
        # unplaced scratch, not a finish or refund decision on its own.
        if position.upper() == 'SB':
            continue
        if not position.isdigit() or not re.fullmatch(r'\d+[eE]?', number):
            races[current]['invalid'] = True
            continue
        number, position = int(number.rstrip('eE')), int(position)
        if number in races[current]['rows']:
            raise ValueError('duplicate official runner')
        races[current]['rows'][number] = (position, normalise_name(name))
    return races


def _result_sections(text):
    parts = re.split(r'^## Race (\d+)\s*$', text, flags=re.M)
    out = {}
    for i in range(1, len(parts), 2):
        race = int(parts[i])
        if race in out:
            raise ValueError('duplicate reflector race')
        rows = {}
        for line in parts[i + 1].splitlines():
            if not line.strip():
                continue
            m = re.match(r'^(\d+)(?:st|nd|rd|th):\s*#(\d+)\s+(.+?)\s*$', line.strip())
            if m:
                pos = int(m.group(1))
            else:
                # Preserve prior non-finishes verbatim. Their race cannot be
                # reconciled as a regular finish, but a different one can.
                m = re.fullmatch(r'(-[1-9]\d*(?:st|nd|rd|th)|未列名次（來源代碼 (?:0|-[1-9]\d*)）):\s*#(\d+)\s+(.+?)\s*', line.strip())
                if not m:
                    raise ValueError('unknown or dead-heat reflector row')
                pos = m.group(1)
            num = int(m.group(2))
            name = re.split(r'\s+(?:\([^)]*\)|SP\$)', m.group(3), maxsplit=1)[0]
            if num in rows or not normalise_name(name):
                raise ValueError('ambiguous reflector runner')
            rows[num] = (pos, normalise_name(name))
        out[race] = rows
    return out


def _verify_event(raw, day, venue, race, shadow, official, proposed):
    zone = STATE_TIMEZONES.get(venue_state_exact(venue))
    if not zone:
        raise ValueError('unknown venue timezone')
    event = json.loads(raw)['racecardEvent']
    try:
        epoch = int(event['startTime'])
        start = datetime.fromtimestamp(epoch / (1000 if epoch > 10**11 else 1), timezone.utc)
        shadow_start = datetime.fromisoformat(shadow['race_start'].replace('Z', '+00:00'))
        if (not event.get('id') or event.get('country') != 'Australia'
                or normalise_name(event.get('competitionName') or '') != normalise_name(venue)
                or int(event['raceNumber']) != race or start != shadow_start
                or start.astimezone(ZoneInfo(zone)).date().isoformat() != day
                or event.get('statusCode') != 'R' or event.get('nonLivePriceSettled') is not True
                or event.get('livePriceResultConfirmed') is not True):
            raise ValueError('Sportsbet result identity or finality mismatch')
    except (TypeError, KeyError, OverflowError, OSError) as exc:
        raise ValueError('invalid Sportsbet event') from exc
    if not official or official.get('invalid') or not proposed or proposed != official['rows']:
        raise ValueError('official and reflector results disagree or are incomplete')
    positions = [p for p, _ in proposed.values()]
    if any(positions.count(place) != 1 for place in (1, 2, 3)) or any(p < 1 for p in positions):
        raise ValueError('dead heat in top three or incomplete finish')
    # Sportsbet reports at least the first three: cross-check number and name.
    top = [x for x in event.get('results') or [] if type(x.get('place')) is int and x['place'] in (1, 2, 3)]
    if len(top) != 3 or {x['place'] for x in top} != {1, 2, 3}:
        raise ValueError('Sportsbet podium missing')
    for x in top:
        if proposed.get(int(x['runnerNumber'])) != (x['place'], normalise_name(x.get('name') or '')):
            raise ValueError('Sportsbet podium disagrees')
    markets = [x for x in event.get('markets') or [] if normalise_name(x.get('name') or '') == 'winorplace']
    if len(markets) != 1:
        raise ValueError('ambiguous Sportsbet market')
    runners = {}
    for item in markets[0].get('selections') or []:
        n = int(item['runnerNumber'])
        if n in runners:
            raise ValueError('duplicate Sportsbet runner')
        runners[n] = item
    all_names = [normalise_name(item.get('name') or '') for item in runners.values()]
    if not all(all_names) or len(all_names) != len(set(all_names)):
        raise ValueError('ambiguous Sportsbet runner names')
    shadow_runners = shadow.get('runners') or []
    shadow_numbers = [int(item['no']) for item in shadow_runners]
    if not shadow_runners or len(shadow_numbers) != len(set(shadow_numbers)):
        raise ValueError('ambiguous shadow runners')
    for item in shadow_runners:
        n = int(item['no'])
        if (n not in runners or not isinstance(item.get('name'), str) or not item['name'].strip()
                or normalise_name(item['name']) != normalise_name(runners[n].get('name') or '')):
            raise ValueError('shadow runner identity mismatch')
    scratches = set()
    void_markers = {n for n, item in runners.items() if item.get('result') == 'V'}
    comments = ' '.join(official['comments'])
    for n, item in runners.items():
        if item.get('result') != 'V':
            continue
        name = item.get('name') or ''
        if re.search(r'Late\s+Scratching\s*\(\s*' + re.escape(name) + r'\s*\)', comments, re.I):
            scratches.add(n)
    # Even without matching V, official late scratches may affect deductions.
    deduction_risk = bool(void_markers or re.search(r'\bLate\s+Scratch(?:ing|ings|ed)?\b', comments, re.I))
    return scratches, deduction_risk, str(event['id'])


def _identity(row):
    return str(row['race']), row['type'], tuple(int(n) for n in row['combo'])


def recover_pending(meeting, corrected_result, official_html, event_files, output_dir):
    """Create immutable review overlay; `event_files` maps race number to captured JSON.

    All output, including scratch work, is under output_dir. Repeated identical
    inputs return the same artifact; differing existing bytes are never replaced.
    """
    meeting, corrected_result, official_html, output_dir = map(Path, (meeting, corrected_result, official_html, output_dir))
    if output_dir.resolve() == meeting.resolve() or meeting.resolve() in output_dir.resolve().parents:
        raise ValueError('output must be outside source meeting')
    m = re.fullmatch(r'(\d{4}-\d{2}-\d{2}) (.+) Race 1-[1-9]\d*', meeting.name)
    if not m:
        raise ValueError('invalid meeting')
    day, venue = m.groups()
    shadow_raw = (meeting / 'AU_Exotic_Shadow.json').read_bytes()
    saved_path = meeting / 'AU_Exotic_Shadow_Settlement.json'
    saved_raw = saved_path.read_bytes() if saved_path.is_file() else None
    original_raw = (meeting / 'Race_Results_Reflector.md').read_bytes()
    corrected_raw = corrected_result.read_bytes()
    official_raw = official_html.read_bytes()
    shadow = json.loads(shadow_raw)
    old = _result_sections(original_raw.decode('utf-8'))
    proposed = _result_sections(corrected_raw.decode('utf-8'))
    for race, rows in old.items():
        if not set(rows.items()) <= set(proposed.get(race, {}).items()):
            raise ValueError('corrected result changes existing placing or identity')
    ra = _ra_races(official_raw, day, venue)
    verified, hashes = {}, {}
    for number, path in event_files.items():
        race = int(number)
        raw = Path(path).read_bytes()
        hashes[str(race)] = _sha(raw)
        verified[race] = _verify_event(raw, day, venue, race, shadow['races'][str(race)], ra.get(race), proposed.get(race))
    if not verified:
        raise ValueError('no verified race evidence')
    output_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.au-recovery-', dir=output_dir) as work:
        a = Path(work) / 'before' / meeting.name
        b = Path(work) / 'after' / meeting.name
        a.mkdir(parents=True)
        b.mkdir(parents=True)
        (a / 'AU_Exotic_Shadow.json').write_bytes(shadow_raw)
        (a / 'Race_Results_Reflector.md').write_bytes(original_raw)
        temp_shadow = json.loads(shadow_raw)
        for race, (scratches, _has_void_markers, _event_id) in verified.items():
            entry = temp_shadow['races'][str(race)]
            entry['scratched'] = sorted({int(n) for n in entry.get('scratched') or []} | scratches)
        (b / 'AU_Exotic_Shadow.json').write_text(json.dumps(temp_shadow), encoding='utf-8')
        (b / 'Race_Results_Reflector.md').write_bytes(corrected_raw)
        before = settlement.settle_meeting(a)['rows']
        after = settlement.settle_meeting(b)['rows']
    if saved_raw is not None:
        saved = json.loads(saved_raw)
        if saved.get('meeting') != meeting.name or saved.get('rows') != before:
            raise ValueError('existing settlement differs from original evidence; review required')
    old_by = {_identity(r): r for r in before}
    new_by = {_identity(r): r for r in after}
    if len(old_by) != len(before) or len(new_by) != len(after) or set(old_by) != set(new_by):
        raise ValueError('ambiguous settlement rows')
    changes = []
    for key, prior in old_by.items():
        new = new_by[key]
        race = int(key[0])
        if race not in verified or prior['result'] != 'pending':
            continue
        # Late scratches may change fixed-odds winnings through deductions.
        # Losses and legs including the verified scratching are unambiguous.
        if new['result'] == 'win' and verified[race][1]:
            continue
        if new['result'] not in ('win', 'loss', 'void') or not new['priced']:
            continue
        try:
            seal_at = datetime.fromisoformat(shadow['races'][str(race)]['sealed_at'].replace('Z', '+00:00'))
            quote_at = datetime.fromisoformat(new['price_captured_at'].replace('Z', '+00:00'))
            start_at = datetime.fromisoformat(new['race_start'].replace('Z', '+00:00'))
            if not all(t.utcoffset() is not None for t in (seal_at, quote_at, start_at)) or not seal_at <= quote_at < start_at:
                continue
        except (ValueError, TypeError, KeyError, AttributeError):
            continue
        changes.append({'race': key[0], 'type': key[1], 'combo': list(key[2]),
                        'from': 'pending', 'result': new['result'], 'void_reason': new.get('void_reason')})
    evidence = {'shadow_sha256': _sha(shadow_raw), 'original_result_sha256': _sha(original_raw),
                'corrected_result_sha256': _sha(corrected_raw), 'official_result_sha256': _sha(official_raw),
                'sportsbet_event_sha256': hashes,
                'sportsbet_event_ids': {str(race): item[2] for race, item in verified.items()},
                'previous_settlement_sha256': _sha(saved_raw) if saved_raw is not None else None}
    payload = {'version': 'au-exotic-recovery-v1', 'meeting': meeting.name, 'evidence': evidence,
               'changes': changes, 'policy': 'overlay_only_no_official_write'}
    return _write_overlay(output_dir, day, venue, payload)


def _write_overlay(output_dir, day, venue, payload):
    output_dir.mkdir(parents=True, exist_ok=True)
    data = (json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2) + '\n').encode('utf-8')
    path = output_dir / (f'{day}-{normalise_name(venue)}-{_sha(data)[:20]}.json')
    fd, name = tempfile.mkstemp(prefix='.recovery-', dir=output_dir)
    try:
        with os.fdopen(fd, 'wb') as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            os.link(name, path)
        except FileExistsError:
            if path.read_bytes() != data:
                raise ValueError('existing recovery artifact differs')
    finally:
        os.unlink(name)
    return path, payload


def recover_official_results(meeting, corrected_result, official_html, output_dir):
    """Verify additional Racing Australia finishers without rewriting results.

    Outputs an immutable diagnostic overlay, not a historical result mutation.
    Race logic is checked for number/name identity only; no scoring is changed.
    """
    meeting, corrected_result, official_html, output_dir = map(Path, (meeting, corrected_result, official_html, output_dir))
    if output_dir.resolve() == meeting.resolve() or meeting.resolve() in output_dir.resolve().parents:
        raise ValueError('output must be outside source meeting')
    match = re.fullmatch(r'(\d{4}-\d{2}-\d{2}) (.+) Race 1-[1-9]\d*', meeting.name)
    if not match:
        raise ValueError('invalid meeting')
    day, venue = match.groups()
    original_raw = (meeting / 'Race_Results_Reflector.md').read_bytes()
    proposed_raw, official_raw = corrected_result.read_bytes(), official_html.read_bytes()
    before, after = _result_sections(original_raw.decode('utf-8')), _result_sections(proposed_raw.decode('utf-8'))
    ra = _ra_races(official_raw, day, venue)
    added, logic_sha = [], {}
    for race in sorted(set(before) | set(after)):
        old, new = before.get(race, {}), after.get(race, {})
        if not set(old.items()) <= set(new.items()):
            raise ValueError('corrected result changes existing placing or identity')
        if old == new:
            continue
        official = ra.get(race)
        if not official or official.get('invalid') or official['rows'] != new:
            raise ValueError('corrected race does not match complete official page')
        raw_logic = (meeting / f'Race_{race}_Logic.json').read_bytes()
        horses = json.loads(raw_logic)['horses']
        for number, (pos, name) in new.items():
            if str(number) not in horses or normalise_name(horses[str(number)]['horse_name']) != name:
                raise ValueError('official result and race identity differ')
            if number not in old:
                added.append({'race': race, 'horse_number': number, 'position': pos, 'horse_name': horses[str(number)]['horse_name']})
        logic_sha[str(race)] = _sha(raw_logic)
    payload = {'version': 'au-official-result-recovery-v1', 'meeting': meeting.name,
               'evidence': {'original_result_sha256': _sha(original_raw), 'corrected_result_sha256': _sha(proposed_raw),
                            'official_result_sha256': _sha(official_raw), 'race_logic_sha256': logic_sha},
               'added_finishes': added, 'policy': 'overlay_only_no_official_write'}
    return _write_overlay(output_dir, day, venue, payload)
