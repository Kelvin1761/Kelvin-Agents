"""Offline shadow replay and comparison; never writes to the legacy sources."""
import argparse
from collections import Counter
from datetime import date
import json
import math
from pathlib import Path
import sys
import tempfile

from . import adapters, ledger


def _ladbrokes_expected(folders):
    """Gather game tags and failure details from capture files and scheduler logs."""
    expected, failures = set(), {}
    decoder = json.JSONDecoder()
    for folder in folders:
        for path in folder.glob('Ladbrokes_Odds_*.json'):
            expected.add(path.stem.removeprefix('Ladbrokes_Odds_'))
        log = folder / 'Ladbrokes_Capture.log'
        if not log.is_file():
            continue
        text = log.read_text(encoding='utf-8')
        for line in range(len(text)):
            if text[line] != '{':
                continue
            try:
                entry, _ = decoder.raw_decode(text[line:])
            except ValueError:
                continue
            if not isinstance(entry, dict) or 'capture' not in entry:
                continue
            for section, lists, mappings in (
                (entry.get('capture'), ('written', 'existing', 'unmatched'), ('errors',)),
                (entry.get('paper_arm'), ('written', 'existing'), ('skipped',)),
            ):
                if not isinstance(section, dict):
                    continue
                for key in lists:
                    values = section.get(key, [])
                    if isinstance(values, list):
                        expected.update(tag for tag in values if isinstance(tag, str) and tag)
                        if key == 'unmatched':
                            failures.update({tag: 'unmatched' for tag in values if isinstance(tag, str) and tag})
                for key in mappings:
                    values = section.get(key, {})
                    if isinstance(values, dict):
                        expected.update(tag for tag in values if isinstance(tag, str) and tag)
                        failures.update(values)
    return expected, failures


def _production_games(folders):
    """Expected games = Sportsbet odds in the day's production snapshot (as nba_ladbrokes.main uses)."""
    games, found = set(), False
    for folder in folders:
        for manifest in folder.rglob('manifest.json'):
            try:
                role = json.loads(manifest.read_text(encoding='utf-8')).get('snapshot_role')
            except (OSError, ValueError, AttributeError):
                continue
            if role != 'production':
                continue
            found = True
            games.update(p.stem.removeprefix('Sportsbet_Odds_') for p in manifest.parent.glob('Sportsbet_Odds_*.json'))
    return games, found


def _legacy(day, cache_dir=None):
    repo = Path(__file__).resolve().parents[5]
    sys.path.insert(0, str(repo / 'Horse_Racing_Dashboard'))
    from backend.services.nba_tracking import export_tracking, _tracking_roots
    from nba_daily_auto import nba_bonus_sgm as bonus, nba_market_ledger
    tracking = export_tracking(repo, clv_cache_dir=cache_dir)
    reasons = []
    if not (nba_market_ledger.read_root() / 'ledger' / (day + '.jsonl')).is_file():
        reasons.append('market ledger source missing for day')
    if not bonus.RECORDS.is_file():
        reasons.append('Bet Return source file missing')
    if tracking.get('status') != 'valid' or day not in tracking.get('covered_dates', []):
        reasons.append('tracking source missing for day')
    reasons.extend(tracking.get('warnings', []))
    if day in tracking.get('ladbrokes_failed_days', []):
        reasons.append('ladbrokes source failed')
    if day >= tracking.get('ladbrokes_inception_date', '9999-12-31') and day not in tracking.get('ladbrokes_scanned_days', []):
        reasons.append('ladbrokes source not scanned for day')
    if (day >= tracking.get('ladbrokes_inception_date', '9999-12-31')
            and day not in tracking.get('ladbrokes_cleared_days', [])):
        folders = [folder for root in _tracking_roots(repo)
                   for folder in root.glob(day + ' NBA Analysis*') if folder.is_dir()]
        if not any(next(folder.glob('Ladbrokes_SGM_*.json'), None) for folder in folders):
            reasons.append('ladbrokes source files missing for day')
        expected, failures = _ladbrokes_expected(folders)
        production, found = _production_games(folders)
        if not found:
            reasons.append('ladbrokes production snapshot unavailable')
        expected.update(production)
        activity = [row for row in tracking.get('ladbrokes_activity', []) if row.get('day') == day]
        records = [row for row in tracking.get('ladbrokes_records', []) if row.get('day') == day]
        expected.update(row.get('game_tag') for row in activity + records if row.get('game_tag'))
        excluded = set(tracking.get('ladbrokes_excluded_ids', []))
        resolved = {row.get('game_tag') for row in records}
        resolved.update(row.get('game_tag') for row in activity if row.get('decision') == 'NO_BET')
        for tag in sorted(expected - resolved):
            if f'nba:{day}:{tag}:ladbrokes_sgm' in excluded:
                continue
            reasons.append(f'ladbrokes incomplete game {tag}: {failures.get(tag, "missing valid SGM result")}')
        if not expected:
            reasons.append('ladbrokes expected games unavailable')
    path = bonus.RECORDS
    cards = bonus.records(path) if path.exists() else []
    matching = [c for c in cards if c.get('target_date') == day]
    if not matching:
        reasons.append('Bet Return frozen card missing')
    if len(matching) > 1:
        reasons.append('duplicate Bet Return frozen cards')
    settled = [r for r in bonus.settled_records(path) if r.get('target_date') == day] if matching else []
    groups = {'sgm': [r for r in tracking.get('records', []) if r.get('day') == day],
              'featured': [r for r in tracking.get('featured_records', []) if r.get('day') == day],
              'ladbrokes': ([r for r in tracking.get('ladbrokes_records', []) if r.get('day') == day]
                            + [r for r in tracking.get('ladbrokes_activity', [])
                               if r.get('day') == day and r.get('decision') == 'NO_BET']),
              'return': settled}
    return groups, reasons, matching


def _buckets(pairs):
    buckets = {}
    for decision, event in pairs:
        if decision['kind'] == 'return_card' or not event:
            continue
        source, outcome = decision['source'], event['source']
        key = '|'.join(str(x) for x in (decision['kind'], source.get('rule') or source.get('model_version') or 'legacy-unknown', source.get('book') or source.get('platform') or ('ladbrokes' if decision['kind'] == 'ladbrokes' else 'sportsbet')))
        bucket = buckets.setdefault(key, {'slips': 0, 'states': {}, 'bets': 0, 'wins': 0, 'stake': 0., 'profit': 0., 'roi': None})
        bucket['slips'] += 1
        state = outcome.get('state', 'unknown')
        bucket['states'][state] = bucket['states'].get(state, 0) + 1
        value = outcome.get('profit')
        if state in ('won', 'lost', 'one_miss') and isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
            stake = source.get('stake', 1)
            if not isinstance(stake, (int, float)) or isinstance(stake, bool) or not math.isfinite(stake):
                continue
            bucket['bets'] += 1
            bucket['wins'] += state == 'won'
            bucket['stake'] += stake
            bucket['profit'] += value
    for bucket in buckets.values():
        if bucket['stake']:
            bucket['roi'] = bucket['profit'] / bucket['stake']
    return buckets


def reconcile(day, root, groups, incomplete=(), cards=()):
    date.fromisoformat(day)
    expected, conflicts = {}, []
    for kind, rows in groups.items():
        for row in rows:
            decision, event = adapters.adapt(kind, row)
            key = decision['slip_id']
            if key in expected:
                conflicts.append({'slip_id': key, 'reason': 'duplicate legacy slot'})
                continue
            expected[key] = (decision, event)
            result = ledger.append_decision(root, decision)
            if result == 'conflict':
                conflicts.append({'slip_id': key, 'reason': 'decision hash conflict'})
                continue
            ledger.append_settlement(root, event)
    for card in cards:
        version = card.get('rule') or 'legacy-unknown'
        identity = ledger.slip_id(day, version, 'all', 'return:daily-card')
        decision = {'day': day, 'slip_id': identity, 'schema_version': 1,
                    'kind': 'return_card', 'legacy_id': None, 'tracking_kind': None,
                    'roi_scope': 'bet_return', 'source': card}
        event = {'day': day, 'slip_id': identity, 'source': {}}
        if identity in expected:
            conflicts.append({'slip_id': identity, 'reason': 'duplicate legacy card'})
            continue
        expected[identity] = (decision, event)
        if ledger.append_decision(root, decision) == 'conflict':
            conflicts.append({'slip_id': identity, 'reason': 'decision hash conflict'})
        else:
            ledger.append_settlement(root, event)
    projected = ledger.project(root, day)
    actual = {r['decision']['slip_id']: r for r in projected}
    differences = list(conflicts)
    for key, count in Counter(r['decision']['slip_id'] for r in projected).items():
        if count > 1:
            differences.append({'slip_id': key, 'reason': 'duplicate ledger decision'})
    for key in sorted(set(expected) | set(actual)):
        if key not in expected or key not in actual:
            differences.append({'slip_id': key, 'reason': 'missing or extra slip'})
            continue
        decision, event = expected[key]
        observed = actual[key]
        if (ledger.evidence_hash(decision) != ledger.evidence_hash(observed['decision'])
                or ledger.evidence_hash(observed['decision']) != observed['decision'].get('evidence_hash')):
            differences.append({'slip_id': key, 'reason': 'decision mismatch'})
        if (not observed['settlement'] or ledger.evidence_hash(event) != ledger.evidence_hash(observed['settlement'])
                or ledger.evidence_hash(observed['settlement']) != observed['settlement'].get('evidence_hash')):
            differences.append({'slip_id': key, 'reason': 'settlement mismatch'})
    legacy_buckets = _buckets(expected.values())
    projected_buckets = _buckets((value['decision'], value['settlement']) for value in actual.values())
    if legacy_buckets != projected_buckets:
        differences.append({'reason': 'daily strategy and book totals mismatch'})
    counts = {kind: dict(Counter(str(row.get('state', 'unknown')) for row in rows)) for kind, rows in groups.items()}
    report = {'day': day, 'status': 'incomplete' if incomplete else ('different' if differences else 'matched'),
              'incomplete': list(incomplete), 'differences': differences, 'difference_count': len(differences),
              'legacy_counts': {k: len(v) for k, v in groups.items()}, 'states': counts,
              'return_cards': len(cards), 'legacy_buckets': legacy_buckets, 'projected_buckets': projected_buckets}
    ledger.write_report(root, day, report)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--day', required=True, type=lambda x: date.fromisoformat(x).isoformat())
    parser.add_argument('--root', type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--dry-run', action='store_true')
    mode.add_argument('--write', action='store_true')
    args = parser.parse_args(argv)
    with tempfile.TemporaryDirectory(prefix='nba-slips-reconcile-') as tmp:
        try:
            groups, incomplete, cards = _legacy(args.day, cache_dir=Path(tmp) / 'cache')
        except (OSError, ValueError, KeyError, TypeError) as exc:
            groups, cards = {}, []
            incomplete = [f'legacy source unavailable: {type(exc).__name__}: {exc}']
        if not args.write:
            report = reconcile(args.day, tmp, groups, incomplete, cards)
        else:
            from nba_daily_auto import nba_market_ledger
            root = args.root or nba_market_ledger.ledger_root() / 'slips' / 'v1'
            print(f'write root: {root}', file=sys.stderr)
            report = reconcile(args.day, root, groups, incomplete, cards)
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    return 0 if report['status'] == 'matched' else 1


if __name__ == '__main__':
    raise SystemExit(main())
