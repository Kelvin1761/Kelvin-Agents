"""EXP-20261203-01 input coverage audit; study calculations are NOT implemented.

Run from repository root:
  PATH="/usr/bin:$PATH" PYTHONDONTWRITEBYTECODE=1 python3 docs/experiments/patches/nba_m3_study/study.py
Reads ESPN closed-game caches and snapshot manifests, never the holdout dates.
Outputs only under .scratch/m3_study. This audit does not nominate any cells.
"""
import hashlib
import json
import subprocess
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[4]
HOME = Path.home()
BOX = HOME / '.cache/wongchoi/espn_box'
RESPONSES = HOME / '.cache/wongchoi/espn_http/responses'
SNAPSHOTS = HOME / 'WongChoiData/NBA_ESPN_Snapshots'
OUT = ROOT / '.scratch/m3_study'
URL = 'https://site.api.espn.com/apis/site/v2/sports/basketball/nba/summary?event='


def in_dev(day):
    return date(2025, 10, 1) <= day <= date(2026, 2, 8)


def choose_snapshot(day, rows):
    """Latest complete injury capture within 12 hours before Sydney 21:00."""
    cutoff = datetime.combine(day, time(21), tzinfo=ZoneInfo('Australia/Sydney'))
    eligible = []
    for row in rows:
        try:
            captured = datetime.fromisoformat(row['captured_sydney'])
        except (KeyError, TypeError, ValueError):
            continue
        if captured.tzinfo is None or row.get('status') != 'complete' or not row.get('injuries_present'):
            continue
        if cutoff - timedelta(hours=12) <= captured <= cutoff:
            eligible.append((captured, row))
    return max(eligible, key=lambda item: item[0])[1] if eligible else None


def audit_dev():
    counts = dict(days=0, games=0, parsed_game=0, raw_summary=0,
                  raw_with_box=0, raw_with_pickcenter=0, raw_with_dnp=0)
    missing = []
    for file in sorted((BOX / 'scoreboard').glob('*.json')):
        try:
            day = date.fromisoformat(file.stem)
        except ValueError:
            continue
        if not in_dev(day):
            continue
        counts['days'] += 1
        for event in json.loads(file.read_text()):
            if event.get('season_type') != 2 or not event.get('final'):
                continue
            eid = str(event['id'])
            counts['games'] += 1
            counts['parsed_game'] += (BOX / 'games' / (eid + '.json')).exists()
            raw = RESPONSES / (hashlib.sha256((URL + eid).encode()).hexdigest() + '.json')
            if not raw.exists():
                missing.append(eid)
                continue
            counts['raw_summary'] += 1
            payload = json.loads(raw.read_text()).get('payload') or {}
            sides = (payload.get('boxscore') or {}).get('players') or []
            counts['raw_with_box'] += bool(sides)
            counts['raw_with_pickcenter'] += bool(payload.get('pickcenter'))
            counts['raw_with_dnp'] += any(a.get('didNotPlay') for side in sides
                for block in side.get('statistics') or [] for a in block.get('athletes') or [])
    return {'counts': counts, 'missing_raw_ids': missing}


def audit_snapshots():
    rows = []
    for file in sorted(SNAPSHOTS.glob('2026-*/manifest.json')):
        manifest = json.loads(file.read_text())
        try:
            captured = datetime.fromisoformat(manifest['captured_at'].replace('Z', '+00:00'))
            local = captured.astimezone(ZoneInfo('Australia/Sydney'))
            day = date.fromisoformat(manifest['day'])
        except (KeyError, ValueError):
            continue
        if day < date(2026, 11, 1) or local.date() != day:
            continue
        rows.append({'day': str(day), 'captured_sydney': local.isoformat(),
                     'exact_2100': local.time().replace(tzinfo=None) == time(21),
                     'status': manifest.get('status'),
                     'injuries_present': (file.parent / 'injuries.json').exists()})
    return rows


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    result = {'status': 'INCOMPLETE_INPUT_AUDIT_ONLY',
              'commit': subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip(),
              'command': 'PATH="/usr/bin:$PATH" PYTHONDONTWRITEBYTECODE=1 python3 docs/experiments/patches/nba_m3_study/study.py',
              'paths': {'box_cache': str(BOX), 'response_cache': str(RESPONSES), 'snapshots': str(SNAPSHOTS),
                        'market_ledger': str(HOME / 'WongChoiData/NBA_Market_Eval/ledger')},
              'dev': audit_dev(), 'snapshots': audit_snapshots(),
              'limitations': ['Coverage audit only: no event classification, matches, estimates, CIs, folds, nominations or proxy error rates.',
                              'A raw pickcenter field does not establish a pregame timestamp.',
                              'Daily injury capture times must not be treated as 21:00 snapshots.',
                              'Control matching thresholds, replacement ranking ties and statistical outcome-specific nominations need explicit conservative operational definitions.']}
    (OUT / 'coverage.json').write_text(json.dumps(result, indent=2, ensure_ascii=False) + '\n')
    print(json.dumps({'dev': result['dev']['counts'], 'snapshot_count': len(result['snapshots']),
                      'snapshot_exact_2100': sum(r['exact_2100'] for r in result['snapshots'])}, indent=2))


if __name__ == '__main__':
    main()
