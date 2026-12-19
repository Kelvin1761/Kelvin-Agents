#!/usr/bin/env python3
"""Observe a verified, already-public snapshot. The comparison path never seals a build.

The caller supplies the trusted live projection after its normal guard has
verified it. Never call this on a proposed build or historical projection.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

REPO = Path(__file__).resolve().parents[2]
for directory in (Path(__file__).resolve().parent, REPO, REPO / '.agents/skills/shared_racing/scripts',
                  REPO / '.agents/skills/shared_wong_choi',
                  REPO / '.agents/skills/hkjc_racing/hkjc_daily_auto',
                  REPO / '.agents/skills/hkjc_racing/hkjc_wong_choi_auto/scripts'):
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))

import leader_paper as paper
import leader_paper_au as au
import wongchoi_paths as paths


def _field(race, region, now):
    if race.get('abandoned'):
        raise ValueError('abandoned')
    start = race.get('start_time')
    if isinstance(start, bool) or not isinstance(start, (int, float)) or not math.isfinite(start) or now.timestamp() >= start:
        raise ValueError('missing or started')
    horses = race.get('horses') or []
    field = {}
    for horse in horses:
        number = str(horse['horse_number'])
        name = horse['horse_name']
        rank = horse['rank']
        score = horse['ability_score']
        if (not number.isdigit() or int(number) < 1 or number in field or not isinstance(name, str) or not name.strip()
                or isinstance(rank, bool) or not isinstance(rank, int) or isinstance(score, bool)
                or not isinstance(score, (int, float)) or not math.isfinite(score)
                or horse.get('scratched') or horse.get('is_scratched') or horse.get('withdrawn')):
            raise ValueError('invalid public field')
        field[number] = (name.strip(), rank, float(score))
    if len(field) < 2 or len({x[0] for x in field.values()}) != len(field):
        raise ValueError('ambiguous public field')
    ranked = sorted((v[1], k, v[2]) for k, v in field.items())
    if [r[0] for r in ranked] != list(range(1, len(ranked) + 1)):
        raise ValueError('ambiguous public rank')
    gap = paper.classify_gap(ranked[0][2], ranked[1][2], region)
    shown = race.get('leader_gap') or {}
    if (gap['category'] != 'clear' or shown.get('category') != 'clear' or shown.get('gap') != gap['gap']
            or str(shown.get('leader')) != ranked[0][1] or str(shown.get('second')) != ranked[1][1]):
        raise ValueError('gap mismatch')
    picks = race.get('top_picks') or []
    if len(picks) < 2 or any(str(picks[i].get('horse_number')) != ranked[i][1]
                             or picks[i].get('horse_name') != field[ranked[i][1]][0]
                             or picks[i].get('rank') != i + 1 for i in range(2)):
        raise ValueError('public picks mismatch')
    return field, ranked, float(start)


def _same(field, source):
    if set(field) != set(source):
        return False
    return all(field[n][0] == source[n][0] and field[n][1] == source[n][1]
               and math.isclose(field[n][2], source[n][2], rel_tol=0, abs_tol=1e-6)
               for n in field)


def _hk_manifest(meeting, race, field, start, now):
    import hkjc_benter_stage2 as stage2
    candidates = stage2.scoring_candidates(paths.hkjc_prediction_snapshot_dir(meeting), as_of=now).get(race, [])
    matches = []
    for created, source_start, _, manifest, raw in candidates:
        if source_start.timestamp() != start:
            continue
        try:
            horses = json.loads(raw)['horses']
            source = {str(n): (h['horse_name'].strip(), h['python_auto']['rank'], float(h['python_auto']['ability_score']))
                      for n, h in horses.items()}
            if _same(field, source):
                matches.append((created, hashlib.sha256(manifest.read_bytes()).hexdigest()))
        except (ValueError, TypeError, KeyError, AttributeError):
            continue
    return _latest(matches)


def _latest(matches):
    if not matches:
        raise ValueError('no matching immutable scoring snapshot')
    latest = max(x[0] for x in matches)
    digests = {digest for created, digest in matches if created == latest}
    if len(digests) != 1:
        raise ValueError('ambiguous immutable scoring snapshot')
    return digests.pop()


def _au_manifest(meeting, race, field, start, now):
    root = paths.prediction_snapshot_dir(meeting)
    matches = []
    for manifest in root.glob('*/manifest.json'):
        try:
            if manifest.is_symlink() or manifest.parent.is_symlink():
                continue
            raw = manifest.read_bytes()
            data = json.loads(raw)
            if data.get('domain') != 'au' or data.get('event_id') != meeting.name:
                continue
            created = paper._time(data['created_at'])
            completed = paper._time(data['sealed_completed_at'])
            if created > completed or completed > now:
                continue
            entries = data['files']
            def read(name):
                items = [x for x in entries if x.get('name') == name]
                p = manifest.parent / name
                if len(items) != 1 or p.is_symlink():
                    raise ValueError('manifest file')
                body = p.read_bytes()
                if hashlib.sha256(body).hexdigest() != items[0]['sha256'] or len(body) != items[0]['bytes']:
                    raise ValueError('manifest checksum')
                return body
            if any(x.get('name') == 'Race_Snapshot_Scope.json' for x in entries):
                scope = json.loads(read('Race_Snapshot_Scope.json'))
                if scope.get('scope') != 'per_race' or scope.get('race') != race:
                    continue
            times = json.loads(read('Race_Start_Times.sealed.json'))
            if paper._time(times['races'][str(race)]).timestamp() != start:
                continue
            rows = list(csv.DictReader(io.StringIO(read(f'Race_{race}_Auto_Scoring.csv').decode('utf-8-sig'))))
            source = {str(int(r['horse_number'])): (r['horse_name'].strip(), int(r['rank']), float(r['ability_score'])) for r in rows}
            if len(source) == len(rows) and all(int(r['race_number']) == race for r in rows) and _same(field, source):
                matches.append((completed, hashlib.sha256(raw).hexdigest()))
        except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError):
            continue
    return _latest(matches)


def _folder(domain, day, venue, *, include_archive=False):
    if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', day):
        raise ValueError('invalid date')
    if domain == 'hkjc':
        if venue not in ('ShaTin', 'HappyValley'):
            raise ValueError('invalid venue')
        candidate = paths.HK_RACING / f'{day}_{venue}'
        if candidate.is_symlink() or not candidate.is_dir():
            raise ValueError('meeting unavailable')
        return candidate
    if not isinstance(venue, str) or not re.fullmatch(r"[A-Za-z0-9 .&'()\-]+", venue):
        raise ValueError('invalid venue')
    prefix = f'{day} {venue} Race 1-'
    roots = [paths.AU_RACING]
    archive = paths.AU_RACING / 'Archive'
    if include_archive and archive.is_dir() and not archive.is_symlink():
        roots.append(archive)
    matches = [p for root in roots for p in root.iterdir() if p.name.startswith(prefix)
               and p.name[len(prefix):].isdigit() and p.is_dir() and not p.is_symlink()]
    if len(matches) != 1:
        raise ValueError('meeting unavailable or ambiguous')
    return matches[0]


def _settle_pending(domain, ledger):
    if not ledger.exists():
        return 0
    events = paper.read_events(ledger)
    settled = {e['key'] for e in events if e.get('kind') == 'settlement'}
    count = 0
    for event in events:
        if event.get('kind') != 'seal' or event['key'] in settled:
            continue
        try:
            candidate = event['candidate']
            name = candidate['meeting']
            if domain == 'hkjc':
                m = re.fullmatch(r'(\d{4}-\d{2}-\d{2})_(ShaTin|HappyValley)', name)
                if not m: continue
                meeting = _folder(domain, *m.groups())
                found = [p for p in meeting.glob('*全日賽果.json') if not p.is_symlink()]
                if len(found) != 1: continue
                count += bool(paper.settle_hkjc(ledger, event['key'], found[0]))
            else:
                m = re.fullmatch(r"(\d{4}-\d{2}-\d{2}) ([A-Za-z0-9 .&'()\-]+) Race 1-([1-9]\d*)", name)
                if not m: continue
                meeting = _folder(domain, m.group(1), m.group(2), include_archive=True)
                count += bool(au.settle_au(ledger, event['key'], meeting / 'Race_Results_Reflector.md'))
        except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError):
            continue
    return count


def observe(payload, *, ledger_root=None):
    if not isinstance(payload, dict) or not isinstance(payload.get('meetings'), list) or not isinstance(payload.get('races'), dict):
        raise ValueError('invalid live snapshot')
    root = Path(ledger_root) if ledger_root is not None else paths.control_state_root() / 'leader_paper'
    stats = {domain: {'sealed': 0, 'settled': 0, 'skipped': 0} for domain in ('au', 'hkjc')}
    for domain in stats:
        try:
            stats[domain]['settled'] = _settle_pending(domain, root / f'{domain}.jsonl')
        except (OSError, ValueError, TypeError, KeyError, RuntimeError):
            stats[domain]['skipped'] += 1
    for item in payload['meetings']:
        if not isinstance(item, dict): continue
        domain, day, venue = str(item.get('region', '')).lower(), item.get('date'), item.get('venue')
        if domain not in stats or not isinstance(day, str) or not isinstance(venue, str): continue
        key = f'{day}|{venue}'
        try:
            entry = payload['races'][key]
            meta = entry['meeting']
            if (meta.get('date'), meta.get('venue'), str(meta.get('region', '')).lower()) != (day, venue, domain):
                raise ValueError('public meeting mismatch')
            meeting = _folder(domain, day, venue)
            races = entry['races_by_analyst']['Kelvin']
            if not isinstance(races, list): raise ValueError('invalid races')
            numbers = [r.get('race_number') for r in races if isinstance(r, dict)]
            if len(numbers) != len(races) or len(numbers) != len(set(numbers)):
                raise ValueError('ambiguous race list')
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            stats[domain]['skipped'] += 1
            continue
        for race in races:
            try:
                now = datetime.now(timezone.utc)
                n = race['race_number']
                if isinstance(n, bool) or not isinstance(n, int) or n < 1: raise ValueError('race number')
                field, ranked, start = _field(race, domain, now)
                digest = (_hk_manifest(meeting, n, field, start, now) if domain == 'hkjc'
                          else _au_manifest(meeting, n, field, start, now))
                ledger = root / f'{domain}.jsonl'
                recorded = (paper.seal_hkjc(ledger, meeting, n, digest, ranked[0][1]) if domain == 'hkjc'
                            else au.seal_au(ledger, meeting, n, digest, ranked[0][1]))
                # Persist proof of this observer's successful public match.
                paper.mark_public_observation(ledger, f'{domain}:{meeting.name}:{n}')
                stats[domain]['sealed'] += bool(recorded)
            except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError, OverflowError):
                stats[domain]['skipped'] += 1
    return stats


def _open_selections(payload, now):
    """Only a hint for deciding whether a second public read is warranted."""
    for key, rd in (payload.get('races') or {}).items():
        for race in (rd.get('races_by_analyst') or {}).get('Kelvin') or []:
            gap = race.get('leader_gap') or {}
            if (not race.get('abandoned') and gap.get('category') == 'clear'
                    and (race.get('start_time') or 0) > now):
                yield key, race.get('race_number'), race.get('start_time'), tuple(
                    (h.get('rank'), h.get('horse_number'), h.get('horse_name'), h.get('ability_score'))
                    for h in race.get('horses') or [])


def after_publication(previous, proposed, *, fetch=None, observer=None):
    now = datetime.now(timezone.utc).timestamp()
    if not set(_open_selections(proposed, now)).difference(_open_selections(previous, now)):
        return {'changed': False}
    from fetch_live_snapshot import DEFAULT_URL, fetch_snapshot
    with TemporaryDirectory(prefix='wc-paper-public-') as folder:
        # Only a fresh read from the fixed public endpoint can supply the entries.
        published = (fetch or fetch_snapshot)(DEFAULT_URL, Path(folder) / 'checked.json', timeout=7)
        return (observer or observe)(published)


def main():
    if len(sys.argv) == 4 and sys.argv[1] == '--after-publication':
        previous, proposed = [json.loads(Path(p).read_bytes()) for p in sys.argv[2:]]
        print(json.dumps(after_publication(previous, proposed), ensure_ascii=False, sort_keys=True))
        return
    if len(sys.argv) != 2:
        raise SystemExit('usage: observe_leader_paper.py VERIFIED_LIVE_JSON')
    payload = json.loads(Path(sys.argv[1]).read_text(encoding='utf-8'))
    print(json.dumps(observe(payload), ensure_ascii=False, sort_keys=True))


if __name__ == '__main__':
    main()
