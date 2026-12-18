"""HKJC wall forward: evidence-only progress; evaluation is disabled pending provenance.

No f/j features are read by status. This module cannot issue a verdict until
historical trainer and horse inputs have independently verified provenance.
"""
import hashlib
import json
import re
import sys
from datetime import date
from pathlib import Path

REPO = Path(__file__).resolve().parents[4]
for _path in (REPO, REPO / '.agents/skills/hkjc_racing/hkjc_daily_auto',
              REPO / '.agents/skills/shared_wong_choi'):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))
from wongchoi_paths import HK_RACING, prediction_snapshot_dir
from learning_racing_time import parse_hkjc_card
import hkjc_benter_stage2 as stage

SINCE = '2026-10-19'
MINIMUM = 60


def _cards(snapshot_root, meeting):
    """Find hash-verified pre-race racecards with unambiguous start times."""
    cards = {}
    for path in sorted(snapshot_root.glob('*/manifest.json')):
        try:
            manifest = json.loads(path.read_bytes())
            if manifest.get('immutable_prediction_snapshot') is not True:
                continue
            created = stage.timestamp(manifest['created_at'])
            entries = manifest['files']
            for entry in entries:
                name = entry['name']
                match = re.fullmatch(r'.+ Race (\d+) 排位表\.md', name)
                if not match or Path(name).name != name:
                    continue
                number = int(match[1])
                raw = (path.parent / name).read_bytes()
                if hashlib.sha256(raw).hexdigest() != entry['sha256']:
                    continue
                start = parse_hkjc_card(raw, meeting, number)
                if created >= start:
                    continue
                names = {}
                for block in re.split(r'(?m)^馬號:\s*', raw.decode('utf-8'))[1:]:
                    no = re.match(r'(\d+)', block)
                    horse = re.search(r'(?m)^馬名:\s*(\S+)\s*$', block)
                    if not no or not horse or no[1] in names:
                        raise ValueError('invalid card runners')
                    names[no[1]] = horse[1]
                if len(names) < 2:
                    continue
                cards.setdefault(number, []).append((created, start, names))
        except (OSError, ValueError, KeyError, TypeError, AttributeError, UnicodeError):
            continue
    return {n: rows for n, rows in cards.items() if len({r[1] for r in rows}) == 1}


def _race_eligible(number, candidates, history, result):
    start = candidates[0][1]
    quotes = []
    for snapshot in history['snapshots']:
        try:
            at = stage.timestamp(snapshot['captured_at'])
            pool = snapshot['races'][str(number)]
            if (pool.get('pre_race') is True and at < start
                    and at.astimezone(stage.HK).date() == start.astimezone(stage.HK).date()):
                quotes.append((at, pool))
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
    if not quotes:
        return False
    at = max(item[0] for item in quotes)
    selected = [p for t, p in quotes if t == at]
    if len(selected) != 1:
        return False
    eligible_cards = [row for row in candidates if row[0] <= at]
    if not eligible_cards:
        return False
    latest = max(row[0] for row in eligible_cards)
    same = [row for row in eligible_cards if row[0] == latest]
    if len(same) != 1:
        return False
    names = same[0][2]
    stage.market_probs(selected[0], list(names))
    rows = []
    for row in result['results']:
        pos = str(row.get('pos', '')).strip()
        placing = stage.result_position(pos)
        rows.append({'number': str(row.get('horse_no', '')).strip(),
                     'name': row.get('horse_name'),
                     'status': 'finished' if placing is not None else stage.result_status(pos),
                     'placing': placing})
    return stage.match_result(names, rows) is not None


def status(root=None, since=SINCE):
    """Count distinct dates with at least one verified quote/card/result race."""
    root = Path(root) if root is not None else Path(HK_RACING)
    days = set()
    for meeting in sorted(root.iterdir()):
        if not meeting.is_dir():
            continue
        try:
            day = date.fromisoformat(meeting.name[:10]).isoformat()
            if day < since or meeting.name[10:11] != '_':
                continue
            venue = meeting.name[11:]
            history = json.loads((meeting / 'HKJC_Odds_History.json').read_text())
            stage.validate_history(history, day, venue)
            results = json.loads(stage.official_result_file(root, day, venue).read_text())
        except (OSError, ValueError, KeyError, TypeError):
            continue
        # SnapshotArchiveOffline is intentionally propagated; an offline archive
        # must not be silently reported as an empty cohort.
        cards = _cards(prediction_snapshot_dir(meeting, 'Prediction_Snapshots'), meeting.name)
        for number, candidates in cards.items():
            try:
                if _race_eligible(number, candidates, history, results[str(number)]):
                    days.add(day)
                    break
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
    return {'count': len(days), 'minimum': MINIMUM, 'days': sorted(days)}


def evaluate(root=None):
    progress = status(root)
    if progress['count'] < MINIMUM:
        raise ValueError(f"insufficient eligible days: {progress['count']}/{MINIMUM}")
    raise NotImplementedError('historical f/j point-in-time provenance not verified; no verdict')
