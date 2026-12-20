"""Public projection of already-observed paper selections; never writes data."""
from __future__ import annotations

import math
import re
import sys
from pathlib import Path

_REPO = Path(__file__).resolve().parents[3]
for directory in (_REPO, _REPO / '.agents/skills/shared_racing/scripts', _REPO / '.agents/skills/shared_wong_choi'):
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))

import leader_paper as paper
from wongchoi_paths import control_state_root


def _empty():
    return {'status': 'ok', 'pending': 0, 'settled': 0, 'void': 0, 'hits': 0, 'roi': None, 'pnl': 0.0, 'records': [], 'cumulative': {'pending': 0, 'settled': 0, 'void': 0, 'hits': 0, 'roi': None, 'pnl': 0.0}}


def _visible(meetings):
    visible = set()
    for item in meetings:
        if not isinstance(item, dict):
            continue
        day, venue, region = item.get('date'), item.get('venue'), item.get('region')
        if (isinstance(day, str) and re.fullmatch(r'\d{4}-\d{2}-\d{2}', day)
                and isinstance(venue, str) and 0 < len(venue) <= 80
                and isinstance(region, str) and region.lower() in ('au', 'hkjc')):
            if region.lower() == 'hkjc':
                try:
                    _, venue = paper._hkjc_meeting(f'{day}_{venue}')
                except ValueError:
                    continue
            visible.add((region.lower(), day, venue))
    return visible


def build(meetings, *, root=None):
    """Summarize only meetings already in the caller's public projection.

    `root` is a control root (optional for isolated tests), not a JSON-supplied path.
    Never includes private source paths, odds, manifest metadata or unseen meetings.
    """
    out = {domain: _empty() for domain in ('hkjc', 'au')}
    visible = _visible(meetings)
    base = Path(root) if root is not None else control_state_root()
    for domain in out:
        try:
            ledger = base / 'leader_paper' / (domain + '.jsonl')
            events = paper.read_events(ledger)
            cumulative = paper.summarize_events(events, observed_only=True)
            observed = {e['key'] for e in events if e.get('kind') == 'public_observation'
                        and e.get('source') == 'guard_live_v1'}
            seals = {e['key']: e for e in events if e.get('kind') == 'seal' and e['key'] in observed}
            settlements = {e['key']: e for e in events if e.get('kind') == 'settlement'}
            summary = out[domain]
            summary['cumulative'] = {key: cumulative[key] for key in ('pending', 'settled', 'void', 'hits', 'roi', 'pnl')}
            for key, seal in seals.items():
                candidate = seal['candidate']
                name = candidate.get('meeting')
                if not isinstance(name, str) or candidate.get('platform') != domain:
                    continue
                if domain == 'hkjc':
                    try:
                        day, venue = paper._hkjc_meeting(name)
                    except ValueError:
                        continue
                else:
                    match = re.fullmatch(r"(\d{4}-\d{2}-\d{2}) ([A-Za-z0-9 .&'()\-]+) Race 1-[1-9]\d*", name)
                    if not match:
                        continue
                    day, venue = match.groups()
                if (domain, day, venue) not in visible:
                    continue
                race, leader = candidate.get('race'), str(candidate.get('leader', ''))
                if (isinstance(race, bool) or not isinstance(race, int) or race < 1
                        or not leader.isdigit() or key != f'{domain}:{name}:{race}'):
                    continue
                runners = paper._runners(candidate['runners'])
                horse = runners.get(leader)
                if (not isinstance(horse, str) or not horse.strip() or len(horse) > 80
                        or '/' in horse or '\\' in horse or any(ord(c) < 32 for c in horse)):
                    continue
                settlement = settlements.get(key)
                if settlement is None:
                    status = 'pending'
                    summary['pending'] += 1
                elif settlement['result'].get('status') == 'void':
                    status = 'void'
                    summary['void'] += 1
                elif settlement['result'].get('status') == 'final':
                    pnl = settlement.get('pnl')
                    if isinstance(pnl, bool) or not isinstance(pnl, (int, float)) or not math.isfinite(pnl):
                        continue
                    won = str(settlement['result'].get('winner')) == leader
                    status = 'won' if won else 'lost'
                    summary['settled'] += 1
                    summary['hits'] += int(won)
                    summary['pnl'] += pnl
                else:
                    continue
                summary['records'].append({'day': day, 'venue': venue, 'race': race,
                                           'leader': leader, 'name': horse, 'status': status})
            summary['records'].sort(key=lambda r: (r['day'], r['venue'], r['race']), reverse=True)
            if summary['settled']:
                summary['roi'] = summary['pnl'] / summary['settled']
        except FileNotFoundError:
            # No observed log yet is not evidence of a successful zero-bet day.
            out[domain]['status'] = 'not_started'
            continue
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            # Corrupt domain cannot masquerade as partially verified data.
            out[domain] = _empty()
            out[domain]['status'] = 'unavailable'
    return out
