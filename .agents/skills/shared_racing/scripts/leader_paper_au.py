"""AU prospective paper quote evidence, not connected to the official board.

A hash establishes integrity only, not independent proof of publication. Until a
verified dashboard publication receipt is bound to the scoring snapshot this
module intentionally exposes no ledger-writing entry point. Historic Odds.json
without paper_sources cannot be authenticated and is never reconstructed.
"""
from __future__ import annotations

import hashlib
import json
import math
from datetime import datetime, timezone
from zoneinfo import ZoneInfo


def _name(value):
    return ''.join(c for c in str(value or '').casefold() if c.isalnum())


def _time(value):
    parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if parsed.utcoffset() is None:
        raise ValueError('timezone required')
    return parsed


def _verified_quote(source, *, day, venue, race, runners, now):
    """Authenticate captured event shape and cross-check every runner identity.

    `runners` is the independently validated scoring snapshot's full field.
    This helper does not establish publication or permit a paper bet by itself.
    """
    if source.get('version') != 1 or source.get('date') != day or _name(source.get('venue')) != _name(venue):
        raise ValueError('source meeting mismatch')
    event = source['event']
    body = json.dumps(event, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode()
    if hashlib.sha256(body).hexdigest() != source.get('event_sha256'):
        raise ValueError('source checksum mismatch')
    if (str(event.get('id')) != str(source.get('event_id')) or not source.get('event_id')
            or int(event.get('raceNumber') or 0) != int(race)
            or int(source.get('race_number') or 0) != int(race)):
        raise ValueError('source race mismatch')
    start_num = event.get('startTime')
    if isinstance(start_num, bool) or not isinstance(start_num, (int, float)) or not math.isfinite(start_num):
        raise ValueError('invalid start')
    start = datetime.fromtimestamp(start_num / (1000 if start_num > 10**11 else 1), timezone.utc)
    captured = _time(source['captured_at'])
    if start.astimezone(ZoneInfo('Australia/Sydney')).date().isoformat() != day or not captured <= now < start:
        raise ValueError('late or future capture')
    market = [m for m in event.get('markets', []) if isinstance(m, dict) and _name(m.get('name')) == 'winorplace']
    if len(market) != 1:
        raise ValueError('ambiguous win market')
    expected = {}
    for item in runners:
        n, name = str(item['no']), _name(item['name'])
        if not n.isdigit() or int(n) < 1 or not name or n in expected or name in expected.values():
            raise ValueError('ambiguous scoring runners')
        expected[n] = name
    actual, prices = {}, {}
    for item in market[0].get('selections', []):
        n, name = str(item.get('runnerNumber') or ''), _name(item.get('name'))
        if not n.isdigit() or int(n) < 1 or not name or n in actual or name in actual.values():
            raise ValueError('ambiguous source runners')
        if item.get('isOut') is True or item.get('statusCode') == 'S':
            raise ValueError('scratch requires review')
        if item.get('isOut') is not False and item.get('statusCode') != 'A':
            raise ValueError('unknown runner status')
        actual[n] = name
        latest = [p for p in item.get('prices', []) if p.get('priceCode') == 'L']
        if len(latest) != 1 or isinstance(latest[0].get('winPrice'), bool):
            raise ValueError('ambiguous fixed win price')
        price = float(latest[0]['winPrice'])
        if not math.isfinite(price) or price <= 1:
            raise ValueError('invalid fixed win price')
        prices[n] = price
    if len(expected) < 2 or expected != actual:
        raise ValueError('source runner identity mismatch')
    return {'captured_at': captured.isoformat(), 'start': start.isoformat(),
            'event_sha256': source['event_sha256'], 'event_id': str(source['event_id']), 'prices': prices}


def verified_quote(source, *, day, venue, race, runners):
    return _verified_quote(source, day=day, venue=venue, race=race, runners=runners,
                           now=datetime.now(timezone.utc))


def seal_au(path, meeting, race, expected_manifest_sha256, expected_leader):
    """Seal a prospective pick at the caller's verified publication boundary.

    The caller must invoke only after successful verified publication and pass
    the exact manifest digest and published leader. A digest alone does not
    prove publication. Missing old quote provenance fails closed.
    """
    import csv
    import re
    import leader_paper as core
    from wongchoi_paths import prediction_snapshot_dir

    meeting = __import__('pathlib').Path(meeting)
    race = int(race)
    match = re.fullmatch(r'(\d{4}-\d{2}-\d{2}) (.+) Race 1-([1-9]\d*)', meeting.name)
    if not match or not 1 <= race <= int(match.group(3)):
        raise ValueError('invalid meeting identity')
    day, venue = match.group(1), match.group(2)
    key = f'au:{meeting.name}:{race}'
    ledger = __import__('pathlib').Path(path)
    if ledger.exists():
        events = core.read_events(ledger)
        previous = [item for item in events if item.get('kind') == 'seal' and item.get('key') == key]
        if previous:
            if (len(previous) == 1 and previous[0]['candidate'].get('source_sha256') == expected_manifest_sha256
                    and previous[0]['candidate'].get('leader') == str(expected_leader)):
                return False
            raise ValueError('conflicting published selection')
    now = datetime.now(timezone.utc)
    root = prediction_snapshot_dir(meeting)
    manifests = [p for p in root.glob('*/manifest.json') if not p.is_symlink()
                 and not p.parent.is_symlink() and hashlib.sha256(p.read_bytes()).hexdigest() == expected_manifest_sha256]
    if len(manifests) != 1:
        raise ValueError('missing or ambiguous scoring manifest')
    manifest_path = manifests[0]
    manifest = json.loads(manifest_path.read_bytes())
    if manifest.get('domain') != 'au' or manifest.get('event_id') != meeting.name:
        raise ValueError('manifest identity mismatch')
    created, completed = _time(manifest['created_at']), _time(manifest['sealed_completed_at'])
    if created > completed or completed > now:
        raise ValueError('invalid scoring seal time')
    files = manifest.get('files') or []
    def verified(name):
        found = [item for item in files if item.get('name') == name]
        p = manifest_path.parent / name
        if len(found) != 1 or p.is_symlink() or not p.is_file():
            raise ValueError('missing sealed source')
        raw = p.read_bytes()
        if hashlib.sha256(raw).hexdigest() != found[0].get('sha256') or len(raw) != found[0].get('bytes'):
            raise ValueError('sealed source mismatch')
        return raw
    scope = [x for x in files if x.get('name') == 'Race_Snapshot_Scope.json']
    if scope:
        info = json.loads(verified('Race_Snapshot_Scope.json'))
        if info.get('scope') != 'per_race' or info.get('race') != race:
            raise ValueError('wrong race scope')
    timetable = json.loads(verified('Race_Start_Times.sealed.json'))
    sealed_start = _time(timetable['races'][str(race)])
    if sealed_start.astimezone(ZoneInfo('Australia/Sydney')).date().isoformat() != day:
        raise ValueError('sealed start mismatch')
    rows = list(csv.DictReader(verified(f'Race_{race}_Auto_Scoring.csv').decode('utf-8-sig').splitlines()))
    runners, ranked = [], []
    for row in rows:
        if int(row['race_number']) != race:
            raise ValueError('scoring race mismatch')
        number, name = str(int(row['horse_number'])), row['horse_name'].strip()
        rank, score = int(row['rank']), float(row['ability_score'])
        if not math.isfinite(score):
            raise ValueError('invalid score')
        runners.append({'no': number, 'name': name})
        ranked.append((rank, number, score))
    ranked.sort()
    if len(ranked) < 2 or [r[0] for r in ranked] != list(range(1, len(ranked) + 1)):
        raise ValueError('ambiguous rankings')
    if ranked[0][1] != str(expected_leader) or ranked[0][2] < ranked[1][2]:
        raise ValueError('published leader mismatch')
    gap = core.classify_gap(ranked[0][2], ranked[1][2], 'au')
    if gap['category'] != 'clear':
        raise ValueError('gap below threshold')
    odds_raw = (meeting / 'Odds.json').read_bytes()
    odds = json.loads(odds_raw)
    if odds.get('date') != day or _name(odds.get('venue')) != _name(venue):
        raise ValueError('odds meeting mismatch')
    eligible = []
    for snap in odds.get('snapshots') or []:
        try:
            source = (snap.get('paper_sources') or {}).get(str(race))
            if not source:
                continue
            quote = _verified_quote(source, day=day, venue=venue, race=race, runners=runners, now=now)
            at = _time(quote['captured_at'])
            start = min(sealed_start, _time(quote['start']))
            if not completed <= at <= now < start:
                continue
            expected_prices = {str(n): float(v['Sportsbet-FixedWin']) for n, v in snap['races'][str(race)].items()}
            if expected_prices != quote['prices']:
                continue
            eligible.append((at, start, quote))
        except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
            continue
    if not eligible:
        raise ValueError('no verified prospective fixed quote')
    latest = max(x[0] for x in eligible)
    choices = [x for x in eligible if x[0] == latest]
    if len(choices) != 1:
        raise ValueError('ambiguous quote time')
    quote_at, start, quote = choices[0]
    now = datetime.now(timezone.utc)
    if now >= start:
        raise ValueError('race already started')
    candidate = {'key': f'au:{meeting.name}:{race}', 'platform': 'au', 'meeting': meeting.name,
                 'race': race, 'start': start.isoformat(), 'score_at': completed.isoformat(),
                 'published_at': now.isoformat(), 'quote_at': quote_at.isoformat(),
                 'price': quote['prices'][ranked[0][1]], 'leader': ranked[0][1],
                 'second': ranked[1][1], 'leader_score': ranked[0][2], 'second_score': ranked[1][2],
                 'runners': runners, 'source_sha256': expected_manifest_sha256,
                 'odds_sha256': hashlib.sha256(odds_raw).hexdigest(),
                 'quote_event_sha256': quote['event_sha256'], 'quote_event_id': quote['event_id']}
    return core._prototype_seal(path, candidate, now.isoformat(), enforce_clock=True)


def settle_au(path, key, result_path):
    """Use the canonical AU reflector result, keeping uncertain fields pending.

    The reflector is the existing au_betting settlement source. Its content is
    derived from Sportsbet cache; this verifies its race and complete identity,
    not an independently signed Racing Australia result. The selected fixed
    quote, never an unverified SP, determines the return.
    """
    import re
    from pathlib import Path
    import leader_paper as core

    ledger = Path(path)
    events = core.read_events(ledger)
    seals = [e for e in events if e.get('kind') == 'seal' and e.get('key') == key]
    if len(seals) != 1 or seals[0]['candidate'].get('platform') != 'au':
        raise ValueError('missing or ambiguous AU seal')
    candidate = seals[0]['candidate']
    result_path = Path(result_path)
    if result_path.name != 'Race_Results_Reflector.md' or result_path.parent.name != candidate['meeting']:
        raise ValueError('result file identity mismatch')
    raw = result_path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    existing = [e for e in events if e.get('kind') == 'settlement' and e.get('key') == key]
    if existing:
        if len(existing) == 1 and existing[0]['result'].get('source_sha256') == digest:
            return False
        raise ValueError('settlement already frozen; result changed')
    now = datetime.now(timezone.utc)
    if now < _time(candidate['start']):
        raise ValueError('race not started')
    text = raw.decode('utf-8')
    match = re.fullmatch(r'(\d{4}-\d{2}-\d{2}) (.+) Race 1-([1-9]\d*)', candidate['meeting'])
    if not match:
        raise ValueError('meeting identity invalid')
    first_line = text.splitlines()[0] if text else ''
    if first_line != f'# {match.group(2)} Race Results — {match.group(1)}':
        raise ValueError('result header mismatch')
    sections = re.split(r'^## Race (\d+)\s*$', text, flags=re.M)
    race_sections = [sections[i + 1] for i in range(1, len(sections), 2)
                     if int(sections[i]) == int(candidate['race'])]
    if len(race_sections) != 1:
        raise ValueError('missing or ambiguous race')
    body = race_sections[0]
    if re.search(r'(?:scratched|scratching|withdrawn|void|abandoned|dead[ -]?heat|退款|退出|腰斬|=\s*:)', body, flags=re.I):
        raise ValueError('scratch, dead heat or void needs review')
    rows = []
    pattern = re.compile(r'^(\d+)(?:st|nd|rd|th):\s*#(\d+)\s+(.+?)\s*$')
    for line in body.splitlines():
        if not line.strip():
            continue
        m = pattern.fullmatch(line.strip())
        if not m:
            raise ValueError('unrecognised result row')
        pos, number, tail = int(m.group(1)), str(int(m.group(2))), m.group(3)
        # Reflector appends optional margin and SP; neither supplies settlement price.
        name = re.split(r'\s+(?:\([^)]*\)|SP\$)', tail, maxsplit=1)[0].strip()
        if not name:
            raise ValueError('missing result name')
        rows.append((pos, number, name))
    expected = core._runners(candidate['runners'])
    actual = {number: _name(name) for _, number, name in rows}
    if (len(rows) != len(expected) or len(actual) != len(rows)
            or actual != {number: _name(name) for number, name in expected.items()}
            or sorted(pos for pos, _, _ in rows) != list(range(1, len(rows) + 1))):
        raise ValueError('incomplete, ambiguous or changed result field')
    winner = next(number for pos, number, _ in rows if pos == 1)
    result = {'result_at': now.isoformat(), 'source_sha256': digest,
              'source': 'au_betting_reflector', 'runners': candidate['runners'],
              'status': 'final', 'winner': winner}
    return core._prototype_settle(path, key, result)
